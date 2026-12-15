"""Market-wide liquidations from several exchanges (all symbols), aggregated
per exchange, base asset and minute, in quote-currency (USD) notional.

Sources (public streams, no key):
  Binance USD-M  `!forceOrder@arr` on the /market route. Binance pushes at most
                 one liquidation per symbol per second (a snapshot), so its sums
                 are understated.
  OKX            `liquidation-orders` channel, instType SWAP (all swaps). Sizes
                 are in contracts and are converted with each instrument's
                 contract value from /api/v5/public/instruments.
  Bybit          `liquidation.{symbol}` for the most traded USDT perpetuals
                 (Bybit has no all-symbol topic in its v5 docs); side `Buy`
                 means a long position was liquidated (per the docs).
  DEMO           synthetic events, always labelled DEMO.

Side convention everywhere: "long" = a long position was liquidated (the
liquidation order sells), "short" = a short position was liquidated.
"""
from __future__ import annotations

import asyncio
import logging
import math
import random
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import aiohttp

from .adapters.base import RestClient, WsConn, now_ms

log = logging.getLogger("flowlens.liq")

QUOTES = ("USDT", "USDC", "BUSD", "FDUSD", "USD")


def base_of(symbol: str) -> str:
    s = symbol.upper().replace("-SWAP", "")
    if "-" in s:
        return s.split("-")[0]
    for q in QUOTES:
        if s.endswith(q) and len(s) > len(q):
            return s[: -len(q)]
    return s


@dataclass(slots=True)
class LiqEvent:
    exchange: str
    symbol: str
    base: str
    side: str          # long | short (position liquidated)
    price: float
    qty: float         # base units (for inverse contracts: notional / price)
    notional: float    # quote units (USD)
    t: int             # exchange time, ms UTC


# ---- parsers (pure) -------------------------------------------------------------

def parse_binance(d: dict) -> Optional[LiqEvent]:
    o = d.get("o") or {}
    try:
        qty = float(o.get("z") or o.get("q") or 0)
        px = float(o.get("ap") or o.get("p") or 0)
    except (TypeError, ValueError):
        return None
    if qty <= 0 or px <= 0:
        return None
    sym = o.get("s", "")
    return LiqEvent("binance", sym, base_of(sym), "long" if o.get("S") == "SELL" else "short", px, qty, qty * px,
                    int(o.get("T") or d.get("E") or now_ms()))


def parse_okx(msg: dict, specs: Dict[str, dict]) -> List[LiqEvent]:
    out: List[LiqEvent] = []
    for item in msg.get("data") or []:
        inst = item.get("instId", "")
        spec = specs.get(inst)
        for det in item.get("details") or []:
            try:
                sz = float(det.get("sz") or 0)
                px = float(det.get("bkPx") or 0)
            except (TypeError, ValueError):
                continue
            if sz <= 0 or px <= 0 or spec is None:
                continue
            ct_val = float(spec.get("ctVal") or 0) * float(spec.get("ctMult") or 1)
            if spec.get("ctType") == "inverse":
                notional = sz * ct_val                 # contract value is in USD
                qty = notional / px
            else:
                qty = sz * ct_val                      # contract value is in the base coin
                notional = qty * px
            pos = det.get("posSide")
            side = pos if pos in ("long", "short") else ("long" if det.get("side") == "sell" else "short")
            out.append(LiqEvent("okx", inst, base_of(inst), side, px, qty, notional, int(det.get("ts") or now_ms())))
    return out


def parse_bybit(msg: dict) -> List[LiqEvent]:
    d = msg.get("data")
    items = d if isinstance(d, list) else [d] if isinstance(d, dict) else []
    out: List[LiqEvent] = []
    for x in items:
        try:
            qty = float(x.get("size") or x.get("v") or 0)
            px = float(x.get("price") or x.get("p") or 0)
        except (TypeError, ValueError):
            continue
        if qty <= 0 or px <= 0:
            continue
        sym = x.get("symbol") or x.get("s") or ""
        side = x.get("side") or x.get("S")
        out.append(LiqEvent("bybit", sym, base_of(sym), "long" if side == "Buy" else "short", px, qty, qty * px,
                            int(x.get("updateTime") or x.get("T") or msg.get("ts") or now_ms())))
    return out


# ---- aggregation ---------------------------------------------------------------------

class MarketLiq:
    """Minute buckets per (exchange, base): [long_usd, short_usd, long_n, short_n]."""

    def __init__(self, keep_minutes: int = 49 * 60) -> None:
        self.keep_minutes = keep_minutes
        self.buckets: Dict[Tuple[str, str, int], List[float]] = {}
        self.dirty: set = set()
        self.recent: Deque[LiqEvent] = deque(maxlen=300)
        self.started: Dict[str, int] = {}
        self.counts: Dict[str, int] = {}

    def add(self, ev: LiqEvent) -> None:
        m = ev.t - ev.t % 60_000
        k = (ev.exchange, ev.base, m)
        b = self.buckets.get(k)
        if b is None:
            b = self.buckets[k] = [0.0, 0.0, 0, 0]
        if ev.side == "long":
            b[0] += ev.notional
            b[2] += 1
        else:
            b[1] += ev.notional
            b[3] += 1
        self.dirty.add(k)
        self.recent.append(ev)
        self.counts[ev.exchange] = self.counts.get(ev.exchange, 0) + 1

    def take_dirty(self) -> List[dict]:
        rows = [{"exchange": k[0], "base": k[1], "t": k[2], "long_usd": self.buckets[k][0],
                 "short_usd": self.buckets[k][1], "long_n": self.buckets[k][2], "short_n": self.buckets[k][3]}
                for k in sorted(self.dirty) if k in self.buckets]
        self.dirty.clear()
        return rows

    def evict(self, now: int) -> None:
        cut = now - self.keep_minutes * 60_000
        for k in [k for k in self.buckets if k[2] < cut]:
            del self.buckets[k]


# ---- feeds ---------------------------------------------------------------------------------

class FeedRuntime:
    """The small runtime interface WsConn needs, for feeds that are not instruments."""

    def __init__(self, name: str, cfg, session: aiohttp.ClientSession) -> None:
        self.name = name
        self.cfg = cfg
        self.session = session
        self.errors: Deque[Tuple[int, str]] = deque(maxlen=20)
        self.events: Deque[Tuple[int, str, str]] = deque(maxlen=50)
        self.stale: Dict[str, bool] = {}
        self.last_event: Optional[int] = None
        self.connected = False

    def error(self, msg: str) -> None:
        self.errors.append((now_ms(), msg))
        log.warning("%s: %s", self.name, msg)

    def quality(self, kind: str, detail: str = "") -> None:
        self.events.append((now_ms(), kind, detail))

    def set_stale(self, name: str, flag: bool) -> None:
        self.stale[name] = flag

    def status(self) -> str:
        if not self.connected:
            return "CONNECTING"
        return "STALE" if any(self.stale.values()) else "LIVE"


NOTES = {
    "binance": "Binance отдаёт не больше одной ликвидации в секунду на символ: суммы занижены",
    "okx": "OKX: все бессрочные свопы, размер переведён из контрактов (ctVal × ctMult); по документации OKX поток показывает не все ликвидации",
    "bybit": "Bybit: самые торгуемые USDT-фьючерсы, по одной подписке на символ",
    "demo": "DEMO: синтетические события",
}


class LiqFeeds:
    def __init__(self, cfg, session: aiohttp.ClientSession, rest: Callable[..., RestClient], agg: MarketLiq) -> None:
        self.cfg = cfg
        self.session = session
        self.rest = rest
        self.agg = agg
        self.rts: Dict[str, FeedRuntime] = {}
        self.conns: List[WsConn] = []
        self.tasks: List[asyncio.Task] = []
        self.okx_specs: Dict[str, dict] = {}

    def _on_event(self, rt: FeedRuntime, evs: List[LiqEvent]) -> None:
        if evs:
            rt.last_event = now_ms()
        for ev in evs:
            self.agg.add(ev)

    async def start(self) -> None:
        names = ["demo"] if self.cfg.demo else list(self.cfg.liq_feeds)
        for name in names:
            rt = self.rts[name] = FeedRuntime(name, self.cfg, self.session)
            self.agg.started.setdefault(name, now_ms())
            starter = getattr(self, f"_start_{name}", None)
            if starter is None:
                rt.error("unknown feed")
                continue
            self.tasks.append(asyncio.ensure_future(starter(rt)))

    def stop(self) -> None:
        for c in self.conns:
            c.stop()
        for t in self.tasks:
            t.cancel()

    def _conn(self, rt: FeedRuntime, url: str, on_msg, subscribe=None, ping=None, ping_s: float = 20.0) -> WsConn:
        async def on_open(ws):
            rt.connected = True
            rt.quality("connect", url)
            if subscribe:
                for m in subscribe():
                    await ws.send_json(m)

        def on_close():
            rt.connected = False
            rt.quality("disconnect", url)

        c = WsConn(rt, rt.name, lambda: url, on_open, on_msg, on_close, app_ping=ping, app_ping_s=ping_s)
        self.conns.append(c)
        return c

    # -- Binance USD-M: all symbols in one stream
    async def _start_binance(self, rt: FeedRuntime) -> None:
        url = f"{self.cfg.binance_perp_ws_market}/stream?streams=!forceOrder@arr"

        def on_msg(msg: Any, recv: int) -> None:
            d = msg.get("data") if isinstance(msg, dict) else None
            if isinstance(d, dict) and d.get("e") == "forceOrder":
                ev = parse_binance(d)
                self._on_event(rt, [ev] if ev else [])

        await self._conn(rt, url, on_msg).run()

    # -- OKX: all swaps in one channel
    async def _start_okx(self, rt: FeedRuntime) -> None:
        client = self.rest("okx", self.cfg.okx_rest, 400, None)

        async def load_specs() -> None:
            while True:
                try:
                    d = await client.get("/api/v5/public/instruments", {"instType": "SWAP"})
                    self.okx_specs = {x["instId"]: x for x in d.get("data") or []}
                except Exception as e:
                    rt.error(f"instruments: {e}")
                await asyncio.sleep(3600 if self.okx_specs else 30)

        self.tasks.append(asyncio.ensure_future(load_specs()))

        def on_msg(msg: Any, recv: int) -> None:
            if isinstance(msg, dict) and (msg.get("arg") or {}).get("channel") == "liquidation-orders":
                self._on_event(rt, parse_okx(msg, self.okx_specs))

        sub = lambda: [{"op": "subscribe", "args": [{"channel": "liquidation-orders", "instType": "SWAP"}]}]
        # liquidations are sparse: a "pong" more often than stale_after_s keeps a healthy connection LIVE
        ping_s = max(2.0, min(20.0, self.cfg.stale_after_s * 0.8))
        await self._conn(rt, f"{self.cfg.okx_ws.rstrip('/')}/ws/v5/public", on_msg, sub, ping=lambda: "ping",
                         ping_s=ping_s).run()

    # -- Bybit: one topic per symbol for the most traded USDT perpetuals
    async def _start_bybit(self, rt: FeedRuntime) -> None:
        client = self.rest("bybit", self.cfg.bybit_rest, 400, None)
        symbols: List[str] = []
        while not symbols:
            try:
                d = await client.get("/v5/market/tickers", {"category": "linear"})
                rows = [x for x in d.get("result", {}).get("list") or [] if x.get("symbol", "").endswith("USDT")]
                rows.sort(key=lambda x: float(x.get("turnover24h") or 0), reverse=True)
                symbols = [x["symbol"] for x in rows[: int(self.cfg.bybit_liq_symbols)]]
            except Exception as e:
                rt.error(f"tickers: {e}")
                await asyncio.sleep(30)

        def sub():
            topics = [f"liquidation.{s}" for s in symbols]
            return [{"op": "subscribe", "args": topics[i:i + 10]} for i in range(0, len(topics), 10)]

        def on_msg(msg: Any, recv: int) -> None:
            if isinstance(msg, dict) and str(msg.get("topic", "")).startswith("liquidation."):
                self._on_event(rt, parse_bybit(msg))

        await self._conn(rt, f"{self.cfg.bybit_ws}/v5/public/linear", on_msg, sub, ping=lambda: {"op": "ping"}).run()

    # -- DEMO: synthetic liquidations across a few coins, with cascades
    async def _start_demo(self, rt: FeedRuntime) -> None:
        rng = random.Random(5)
        coins = {"BTC": 77000.0, "ETH": 2300.0, "SOL": 180.0, "XRP": 2.4, "DOGE": 0.2, "BNB": 650.0, "LINK": 20.0}
        weights = {"BTC": 1.0, "ETH": 0.6, "SOL": 0.25, "XRP": 0.12, "DOGE": 0.1, "BNB": 0.05, "LINK": 0.04}
        rt.connected = True

        def gen(t: int, cascade: float) -> List[LiqEvent]:
            out = []
            n = int(rng.expovariate(1.0) * 2 * cascade)
            side = "long" if rng.random() < 0.55 else "short"
            for _ in range(n):
                c = rng.choices(list(weights), list(weights.values()))[0]
                usd = min(5e6, 2_000 * rng.paretovariate(1.15) * (3 if c in ("BTC", "ETH") else 1))
                px = coins[c] * (1 + rng.gauss(0, 0.004))
                ex = rng.choice(["binance", "okx", "bybit"])
                s = side if rng.random() < 0.8 else ("short" if side == "long" else "long")
                out.append(LiqEvent("demo", f"{c}USDT@{ex}", c, s, px, usd / px, usd, t - rng.randrange(1000)))
            return out

        # synthetic history so the panel is filled right away (DEMO only)
        t = now_ms() - 48 * 3600_000
        cascade = 1.0
        while t < now_ms():
            cascade = max(1.0, cascade * 0.97) if rng.random() > 0.002 else rng.uniform(5, 25)
            self._on_event(rt, gen(t, cascade))
            t += 10_000
        while True:
            await asyncio.sleep(2.0)
            cascade = max(1.0, cascade * 0.98) if rng.random() > 0.004 else rng.uniform(5, 25)
            self._on_event(rt, gen(now_ms(), cascade / 5))

    def status(self) -> Dict[str, Any]:
        return {name: {"status": rt.status() if name != "demo" else "DEMO", "events": self.agg.counts.get(name, 0),
                       "last_event": rt.last_event, "since": self.agg.started.get(name),
                       "errors": list(rt.errors)[-3:], "note": NOTES.get(name, "")}
                for name, rt in self.rts.items()}
