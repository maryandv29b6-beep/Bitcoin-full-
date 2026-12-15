"""Hyperliquid whales (our specification; public info API and WebSocket, no key).

* Large trades: WebSocket `trades` per coin. Each trade carries the buyer and
  seller wallets (`users = [buyer, seller]`) and the aggressor side (`B` = the
  taker bought, `A` = the taker sold). Fills of one taker order (same coin,
  time, side and taker) are merged; a merged order of at least
  `hl_big_trade_usd` is a large trade.
* Tracked wallets: the largest accounts of the public leaderboard (streamed,
  only address and account value are kept) plus takers of large trades.
  Their positions come from `clearinghouseState`, polled round-robin within
  Hyperliquid's request-weight limit.
* Accounts with more than `hl_mm_positions` open positions are treated as
  market makers or vaults and excluded from whale aggregates.
* Position changes are found by comparing two polls of the same wallet; the
  time of such an event is the time it was detected, not the trade time.
"""
from __future__ import annotations

import heapq
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, Iterable, List, Optional, Set, Tuple


def f(x: Any) -> Optional[float]:
    try:
        return float(x) if x is not None and x != "" else None
    except (TypeError, ValueError):
        return None


# ---- parsers -----------------------------------------------------------------------

@dataclass(slots=True)
class HlTrade:
    coin: str
    side: str        # taker side: buy | sell
    px: float
    sz: float
    t: int
    tid: int
    buyer: str
    seller: str

    @property
    def taker(self) -> str:
        return self.buyer if self.side == "buy" else self.seller

    @property
    def maker(self) -> str:
        return self.seller if self.side == "buy" else self.buyer


def parse_trades(msg: Any) -> List[HlTrade]:
    """WebSocket message {"channel": "trades", "data": [...]} or the list itself."""
    data = msg.get("data") if isinstance(msg, dict) else msg
    out: List[HlTrade] = []
    for x in data or []:
        if not isinstance(x, dict):
            continue
        px, sz = f(x.get("px")), f(x.get("sz"))
        users = x.get("users") or []
        if not px or not sz or px <= 0 or sz <= 0 or len(users) != 2:
            continue
        side = "buy" if x.get("side") == "B" else "sell" if x.get("side") == "A" else None
        if side is None:
            continue
        out.append(HlTrade(str(x.get("coin")), side, px, sz, int(x.get("time") or 0), int(x.get("tid") or 0),
                           str(users[0]).lower(), str(users[1]).lower()))
    return out


def parse_meta_ctxs(resp: Any) -> Dict[str, Dict[str, Optional[float]]]:
    """metaAndAssetCtxs -> coin -> {mark, oracle, oi (coins), funding (per hour), vlm24 (USD), max_lev}."""
    out: Dict[str, Dict[str, Optional[float]]] = {}
    if not isinstance(resp, list) or len(resp) < 2:
        return out
    universe = (resp[0] or {}).get("universe") or []
    for u, c in zip(universe, resp[1] or []):
        if not isinstance(u, dict) or not isinstance(c, dict) or u.get("isDelisted"):
            continue
        out[str(u.get("name"))] = {"mark": f(c.get("markPx")), "oracle": f(c.get("oraclePx")), "oi": f(c.get("openInterest")),
                                   "funding": f(c.get("funding")), "vlm24": f(c.get("dayNtlVlm")),
                                   "max_lev": f(u.get("maxLeverage"))}
    return out


@dataclass(slots=True)
class HlPosition:
    coin: str
    size: float              # signed: > 0 long, < 0 short (coins)
    entry: Optional[float]
    value: float             # USD notional at mark
    upnl: Optional[float]
    lev: Optional[float]
    lev_type: str
    liq_px: Optional[float]
    margin: Optional[float]


def parse_clearinghouse(resp: Any) -> Tuple[Optional[float], List[HlPosition]]:
    if not isinstance(resp, dict):
        return None, []
    acct = f((resp.get("marginSummary") or {}).get("accountValue"))
    out: List[HlPosition] = []
    for ap in resp.get("assetPositions") or []:
        p = (ap or {}).get("position") or {}
        size = f(p.get("szi"))
        if not size:
            continue
        lev = p.get("leverage") or {}
        out.append(HlPosition(str(p.get("coin")), size, f(p.get("entryPx")), abs(f(p.get("positionValue")) or 0.0),
                              f(p.get("unrealizedPnl")), f(lev.get("value")), str(lev.get("type") or ""),
                              f(p.get("liquidationPx")), f(p.get("marginUsed"))))
    return acct, out


TOKEN_RE = re.compile(rb'"(ethAddress|accountValue)"\s*:\s*"([^"]{1,80})"')


class LeaderboardScanner:
    """Streams the (large) leaderboard JSON and keeps only the top-N accounts by
    account value, without building the whole document in memory."""

    def __init__(self, top_n: int) -> None:
        self.top_n = top_n
        self.heap: List[Tuple[float, str]] = []
        self.buf = b""
        self.pending: Dict[bytes, bytes] = {}
        self.rows = 0

    def feed(self, chunk: bytes) -> None:
        buf = self.buf + chunk
        end = 0
        for m in TOKEN_RE.finditer(buf):
            end = m.end()
            key, val = m.group(1), m.group(2)
            if key in self.pending:          # a row without its pair: start over
                self.pending = {}
            self.pending[key] = val
            if len(self.pending) == 2:
                self._row(self.pending[b"ethAddress"], self.pending[b"accountValue"])
                self.pending = {}
        self.buf = buf[max(end, len(buf) - 160):]

    def _row(self, addr: bytes, val: bytes) -> None:
        self.rows += 1
        try:
            v = float(val)
        except ValueError:
            return
        a = addr.decode("ascii", "ignore").lower()
        if not re.fullmatch(r"0x[0-9a-f]{40}", a):
            return
        if len(self.heap) < self.top_n:
            heapq.heappush(self.heap, (v, a))
        elif v > self.heap[0][0]:
            heapq.heapreplace(self.heap, (v, a))

    def result(self) -> List[Tuple[str, float]]:
        return [(a, v) for v, a in sorted(self.heap, reverse=True)]


# ---- large trades ----------------------------------------------------------------------

class BigTrades:
    """Merges fills of one taker order and emits orders >= threshold (USD)."""

    def __init__(self, min_usd: float, keep: int = 2000) -> None:
        self.min_usd = min_usd
        self.open: Dict[Tuple[str, int, str, str], Dict[str, Any]] = {}
        self.recent: Deque[Dict[str, Any]] = deque(maxlen=keep)
        self.out: List[Dict[str, Any]] = []
        self.trades = 0
        self.on_big = None          # callback(row) for every emitted large trade

    def add(self, trades: Iterable[HlTrade], now: int) -> None:
        for tr in trades:
            self.trades += 1
            k = (tr.coin, tr.t, tr.side, tr.taker)
            g = self.open.get(k)
            if g is None:
                g = self.open[k] = {"t": tr.t, "coin": tr.coin, "side": tr.side, "taker": tr.taker, "qty": 0.0,
                                    "notional": 0.0, "fills": 0, "makers": {}, "p_min": tr.px, "p_max": tr.px,
                                    "seen": now}
            g["qty"] += tr.sz
            g["notional"] += tr.px * tr.sz
            g["fills"] += 1
            g["p_min"] = min(g["p_min"], tr.px)
            g["p_max"] = max(g["p_max"], tr.px)
            g["makers"][tr.maker] = g["makers"].get(tr.maker, 0.0) + tr.px * tr.sz
            g["seen"] = now
        self.flush(now)

    def flush(self, now: int, idle_ms: int = 1500) -> None:
        for k in [k for k, g in self.open.items() if now - g["seen"] >= idle_ms]:
            g = self.open.pop(k)
            if g["notional"] < self.min_usd:
                continue
            makers = sorted(g["makers"].items(), key=lambda x: -x[1])
            row = {"t": g["t"], "coin": g["coin"], "side": g["side"], "taker": g["taker"],
                   "price": min(max(g["notional"] / g["qty"], g["p_min"]), g["p_max"]), "qty": g["qty"],
                   "notional": g["notional"], "fills": g["fills"], "maker": makers[0][0] if makers else None,
                   "maker_share": makers[0][1] / g["notional"] if makers else None,
                   "big_makers": [m for m, v in makers if v >= self.min_usd]}
            self.recent.append(row)
            self.out.append(row)
            if self.on_big is not None:
                self.on_big(row)

    def take(self) -> List[Dict[str, Any]]:
        out, self.out = self.out, []
        return out


# ---- whale tracker -----------------------------------------------------------------------

@dataclass
class Wallet:
    address: str
    sources: Set[str] = field(default_factory=set)
    added: int = 0
    last_trade: int = 0
    account_value: Optional[float] = None
    positions: Dict[str, HlPosition] = field(default_factory=dict)
    last_poll: int = 0
    polls: int = 0


class WhaleTracker:
    def __init__(self, max_wallets: int = 150, mm_positions: int = 25, event_min_usd: float = 500_000.0,
                 trade_ttl_ms: int = 24 * 3600_000) -> None:
        self.max_wallets = max_wallets
        self.mm_positions = mm_positions
        self.event_min_usd = event_min_usd
        self.trade_ttl_ms = trade_ttl_ms
        self.wallets: Dict[str, Wallet] = {}
        self.excluded: Dict[str, Tuple[int, str]] = {}     # address -> (time, reason)
        self.marks: Dict[str, float] = {}
        self.events: Deque[Dict[str, Any]] = deque(maxlen=500)
        self.out_events: List[Dict[str, Any]] = []
        self.leaderboard_at: Optional[int] = None

    # membership
    def set_leaderboard(self, rows: List[Tuple[str, float]], now: int) -> None:
        keep = {a for a, _ in rows}
        for a, w in list(self.wallets.items()):
            if "leaderboard" in w.sources and a not in keep:
                w.sources.discard("leaderboard")
                if not w.sources:
                    del self.wallets[a]
        for a, v in rows:
            if a in self.excluded:
                continue
            w = self.wallets.get(a)
            if w is None:
                w = self.wallets[a] = Wallet(a, added=now)
            w.sources.add("leaderboard")
            if w.account_value is None:
                w.account_value = v
        self.leaderboard_at = now
        self._trim()

    def add_trader(self, address: str, now: int) -> None:
        if address in self.excluded:
            return
        w = self.wallets.get(address)
        if w is None:
            w = self.wallets[address] = Wallet(address, added=now)
        w.sources.add("trade")
        w.last_trade = now
        self._trim()

    def _trim(self) -> None:
        if len(self.wallets) <= self.max_wallets:
            return
        # drop trade-only wallets first (smallest positions, oldest trade), then the smallest accounts
        def rank(w: Wallet) -> Tuple[int, float, int]:
            exposure = sum(p.value for p in w.positions.values())
            return (1 if "leaderboard" in w.sources else 0, exposure or (w.account_value or 0.0), w.last_trade)
        for w in sorted(self.wallets.values(), key=rank)[: len(self.wallets) - self.max_wallets]:
            del self.wallets[w.address]

    def expire(self, now: int) -> None:
        for a, w in list(self.wallets.items()):
            if w.sources == {"trade"} and now - w.last_trade > self.trade_ttl_ms and not w.positions:
                del self.wallets[a]

    def next_wallet(self) -> Optional[str]:
        if not self.wallets:
            return None
        return min(self.wallets.values(), key=lambda w: (w.last_poll, w.added)).address

    # polling result
    def on_state(self, address: str, now: int, account_value: Optional[float], positions: List[HlPosition]) -> List[Dict[str, Any]]:
        w = self.wallets.get(address)
        if w is None:
            return []
        if len(positions) > self.mm_positions:
            self.excluded[address] = (now, f"{len(positions)} открытых позиций: маркет-мейкер или хранилище")
            del self.wallets[address]
            return []
        new = {p.coin: p for p in positions}
        evs: List[Dict[str, Any]] = []
        if w.polls > 0:
            for coin in set(w.positions) | set(new):
                ev = self._diff(address, coin, w.positions.get(coin), new.get(coin), now)
                if ev is not None:
                    evs.append(ev)
        w.positions = new
        w.account_value = account_value if account_value is not None else w.account_value
        w.last_poll = now
        w.polls += 1
        for ev in evs:
            self.events.append(ev)
            self.out_events.append(ev)
        return evs

    def _diff(self, address: str, coin: str, old: Optional[HlPosition], new: Optional[HlPosition], now: int) -> Optional[Dict[str, Any]]:
        o = old.size if old else 0.0
        n = new.size if new else 0.0
        if o == n:
            return None
        px = self.marks.get(coin) or (new.entry if new else None) or (old.entry if old else None)
        if not px:
            return None
        if o == 0:
            kind, side, delta = "open", "long" if n > 0 else "short", abs(n)
        elif n == 0:
            kind, side, delta = "close", "long" if o > 0 else "short", abs(o)
        elif (o > 0) != (n > 0):
            kind, side, delta = "flip", "long" if n > 0 else "short", abs(n) + abs(o)
        else:
            d = abs(n) - abs(o)
            if abs(d) < 0.1 * abs(o):
                return None
            kind, side, delta = ("increase" if d > 0 else "reduce"), ("long" if n > 0 else "short"), abs(d)
        notional = delta * px
        if notional < self.event_min_usd:
            return None
        return {"t": now, "address": address, "coin": coin, "kind": kind, "side": side, "size_before": o,
                "size_after": n, "notional": notional, "price": px,
                "position_value": abs(n) * px}

    def take_events(self) -> List[Dict[str, Any]]:
        out, self.out_events = self.out_events, []
        return out

    # views
    def positions(self, min_usd: float = 0.0) -> List[Dict[str, Any]]:
        out = []
        for w in self.wallets.values():
            for p in w.positions.values():
                mark = self.marks.get(p.coin)
                value = abs(p.size) * mark if mark else p.value
                if value < min_usd:
                    continue
                dist = None
                if p.liq_px and mark:
                    dist = (mark - p.liq_px) / mark * 100 if p.size > 0 else (p.liq_px - mark) / mark * 100
                out.append({"address": w.address, "coin": p.coin, "side": "long" if p.size > 0 else "short",
                            "size": p.size, "value": value, "entry": p.entry, "mark": mark, "upnl": p.upnl,
                            "lev": p.lev, "lev_type": p.lev_type, "liq_px": p.liq_px, "liq_dist_pct": dist,
                            "account_value": w.account_value, "sources": sorted(w.sources), "polled": w.last_poll})
        return out

    def aggregates(self, positions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        by: Dict[str, Dict[str, Any]] = {}
        for p in positions:
            a = by.setdefault(p["coin"], {"coin": p["coin"], "long_usd": 0.0, "short_usd": 0.0, "n_long": 0, "n_short": 0,
                                          "upnl_long": 0.0, "upnl_short": 0.0, "_el": 0.0, "_es": 0.0})
            if p["side"] == "long":
                a["long_usd"] += p["value"]
                a["n_long"] += 1
                a["upnl_long"] += p["upnl"] or 0.0
                a["_el"] += (p["entry"] or 0.0) * p["value"]
            else:
                a["short_usd"] += p["value"]
                a["n_short"] += 1
                a["upnl_short"] += p["upnl"] or 0.0
                a["_es"] += (p["entry"] or 0.0) * p["value"]
        out = []
        for a in by.values():
            a["net_usd"] = a["long_usd"] - a["short_usd"]
            el, es = a.pop("_el"), a.pop("_es")
            a["avg_entry_long"] = el / a["long_usd"] if a["long_usd"] else None
            a["avg_entry_short"] = es / a["short_usd"] if a["short_usd"] else None
            a["mark"] = self.marks.get(a["coin"])
            out.append(a)
        out.sort(key=lambda x: -(x["long_usd"] + x["short_usd"]))
        return out


def short_addr(a: Optional[str]) -> Optional[str]:
    if not a or len(a) < 12:
        return a
    return f"{a[:6]}…{a[-4:]}"


def now_ms() -> int:
    return int(time.time() * 1000)


# ---- source -------------------------------------------------------------------------------

import asyncio  # noqa: E402
import aiohttp  # noqa: E402

from ..adapters.base import WsConn  # noqa: E402
from ..liqfeed import FeedRuntime  # noqa: E402


class _WsRuntime(FeedRuntime):
    def __init__(self, st, cfg, session) -> None:
        super().__init__("hyperliquid", cfg, session)
        self.st = st

    def error(self, msg: str) -> None:
        super().error(msg)
        self.st.fail(msg[len("hyperliquid: "):] if msg.startswith("hyperliquid: ") else msg)


class HyperliquidSource:
    """Transport: HTTP + WebSocket to Hyperliquid, or a synthetic DEMO exchange."""

    def __init__(self, ext, synth=None) -> None:
        self.ext = ext
        self.cfg = cfg = ext.cfg
        self.synth = synth
        self.tracker = WhaleTracker(int(cfg.hl_track_max), int(cfg.hl_mm_positions), float(cfg.hl_event_usd))
        self.big = BigTrades(float(cfg.hl_big_trade_usd))
        self.meta: Dict[str, Dict[str, Optional[float]]] = {}
        self.coins: List[str] = []
        self.st_trades = ext.state("hl_trades", 60, "Hyperliquid WebSocket: сделки с адресами покупателя и продавца")
        self.st_pos = ext.state("hl_positions", 60, "Hyperliquid: позиции отслеживаемых кошельков, опрос по кругу")
        self.st_lb = ext.state("hl_leaderboard", float(cfg.hl_leaderboard_hours) * 3600,
                               f"Hyperliquid leaderboard: {int(cfg.hl_leaderboard_top)} крупнейших счетов")
        self.ws_rt = _WsRuntime(self.st_trades, cfg, ext.session)
        self.conn: Optional[WsConn] = None
        self.tasks: List[asyncio.Task] = []

    def _client(self):
        return self.ext.rest("hyperliquid", self.cfg.hl_rest, 600)

    # transport ----------------------------------------------------------------------------------
    async def fetch_meta(self) -> Any:
        if self.synth is not None:
            return self.synth.meta()
        return await self._client().post("/info", {"type": "metaAndAssetCtxs"}, weight=20)

    async def fetch_state(self, addr: str) -> Any:
        if self.synth is not None:
            return self.synth.clearinghouse(addr)
        return await self._client().post("/info", {"type": "clearinghouseState", "user": addr}, weight=2)

    async def fetch_leaderboard(self) -> List[Tuple[str, float]]:
        sc = LeaderboardScanner(int(self.cfg.hl_leaderboard_top))
        if self.synth is not None:
            sc.feed(self.synth.leaderboard_json())
            return sc.result()
        async with self.ext.session.get(self.cfg.hl_stats.rstrip("/") + "/Mainnet/leaderboard",
                                        timeout=aiohttp.ClientTimeout(total=180)) as r:
            if r.status >= 400:
                raise RuntimeError(f"HTTP {r.status}")
            async for chunk in r.content.iter_chunked(1 << 16):
                sc.feed(chunk)
        return sc.result()

    # logic ----------------------------------------------------------------------------------------
    def on_trades(self, trades: List[HlTrade], now: int) -> None:
        if trades:
            self.big.add(trades, now)
            self.st_trades.ok()
            self.ws_rt.last_event = now

    def on_big(self, row: Dict[str, Any]) -> None:
        now = self.ext.now()
        self.tracker.add_trader(row["taker"], now)
        for m in row.get("big_makers") or []:
            self.tracker.add_trader(m, now)

    async def load_meta(self) -> None:
        meta = parse_meta_ctxs(await self.fetch_meta())
        if not meta:
            raise ValueError("пустой metaAndAssetCtxs")
        self.meta = meta
        self.tracker.marks = {c: m["mark"] for c, m in meta.items() if m.get("mark")}

    def pick_coins(self) -> List[str]:
        if self.cfg.hl_coins:
            return [c for c in (x.upper() for x in self.cfg.hl_coins) if c in self.meta]
        coins: List[str] = []
        col = self.ext.collector
        for rt in (col.runtimes.values() if col else []):
            b = (rt.inst.base or "").upper()
            if b in self.meta and b not in coins:
                coins.append(b)
        for c, _ in sorted(self.meta.items(), key=lambda x: -(x[1].get("vlm24") or 0)):
            if len(coins) >= int(self.cfg.hl_auto_coins):
                break
            if c not in coins:
                coins.append(c)
        return coins

    async def _leaderboard_loop(self) -> None:
        if int(self.cfg.hl_leaderboard_top) <= 0:
            self.st_lb.note_event("отключено (hl_leaderboard_top = 0)")
            return
        while True:
            try:
                rows = await self.fetch_leaderboard()
                if not rows:
                    raise ValueError("в ответе нет счетов")
                self.tracker.set_leaderboard(rows, self.ext.now())
                self.st_lb.ok()
                await asyncio.sleep(float(self.cfg.hl_leaderboard_hours) * 3600)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.st_lb.fail(f"{type(e).__name__}: {e}")
                await asyncio.sleep(600)

    async def _poll_loop(self) -> None:
        period = 1.0 / max(0.05, float(self.cfg.hl_poll_rps))
        n = 0
        while True:
            await asyncio.sleep(period)
            addr = self.tracker.next_wallet()
            if addr is None:
                await asyncio.sleep(5)
                continue
            now = self.ext.now()
            try:
                acct, pos = parse_clearinghouse(await self.fetch_state(addr))
                self.tracker.on_state(addr, now, acct, pos)
                self.st_pos.ok()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                w = self.tracker.wallets.get(addr)
                if w is not None:
                    w.last_poll = now
                self.st_pos.fail(f"{type(e).__name__}: {e}")
                await asyncio.sleep(5)
            n += 1
            if n % 50 == 0:
                self.tracker.expire(now)

    async def _ws(self) -> None:
        def sub():
            return [{"method": "subscribe", "subscription": {"type": "trades", "coin": c}} for c in self.coins]

        async def on_open(ws):
            self.ws_rt.connected = True
            self.ws_rt.quality("connect", self.cfg.hl_ws)
            for m in sub():
                await ws.send_json(m)

        def on_close():
            self.ws_rt.connected = False

        def on_msg(msg: Any, recv: int) -> None:
            if isinstance(msg, dict) and msg.get("channel") == "trades":
                self.on_trades(parse_trades(msg), recv)
            elif isinstance(msg, dict) and msg.get("channel") in ("pong", "subscriptionResponse"):
                self.st_trades.ok()

        self.conn = WsConn(self.ws_rt, "hyperliquid", lambda: self.cfg.hl_ws, on_open, on_msg, on_close,
                           app_ping=lambda: {"method": "ping"}, app_ping_s=20)
        await self.conn.run()

    async def _demo_trades(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            self.on_trades(parse_trades(self.synth.step(0.5)), self.ext.now())

    async def run(self) -> None:
        self.big.on_big = self.on_big
        while not self.meta:
            try:
                await self.load_meta()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.st_pos.fail(f"metaAndAssetCtxs: {type(e).__name__}: {e}")
                await asyncio.sleep(15)
        self.coins = self.pick_coins()
        self.tasks.append(asyncio.ensure_future(self.ext.every(self.ext.state("hl_meta", 30, "Hyperliquid: цены и OI"),
                                                               self.load_meta, 30, retry_s=15, first_delay=30)))
        self.tasks.append(asyncio.ensure_future(self._leaderboard_loop()))
        self.tasks.append(asyncio.ensure_future(self._demo_trades() if self.synth is not None else self._ws()))
        await self._poll_loop()

    def stop(self) -> None:
        if self.conn:
            self.conn.stop()
        for t in self.tasks:
            t.cancel()

    def view(self, coin: Optional[str] = None) -> Dict[str, Any]:
        cfg = self.cfg
        positions = self.tracker.positions(0.0)
        aggs = self.tracker.aggregates(positions)
        whales = [p for p in positions if p["value"] >= float(cfg.hl_whale_min_usd) and (not coin or p["coin"] == coin)]
        near = sorted((p for p in whales if p["liq_dist_pct"] is not None and 0 <= p["liq_dist_pct"] <= float(cfg.hl_near_liq_pct)),
                      key=lambda p: p["liq_dist_pct"])[:30]
        top = sorted(whales, key=lambda p: -p["value"])[:30]
        ws = self.tracker.wallets.values()
        return {
            "coins": self.coins,
            "wallets": {"tracked": len(self.tracker.wallets), "polled": sum(1 for w in ws if w.polls),
                        "leaderboard": sum(1 for w in ws if "leaderboard" in w.sources),
                        "from_trades": sum(1 for w in ws if "trade" in w.sources),
                        "excluded_mm": len(self.tracker.excluded), "leaderboard_at": self.tracker.leaderboard_at},
            "aggregates": aggs[:20] if not coin else [a for a in aggs if a["coin"] == coin],
            "near_liq": near, "top_positions": top,
            "marks": {c: self.tracker.marks.get(c) for c in self.coins},
            "trades_seen": self.big.trades,
        }
