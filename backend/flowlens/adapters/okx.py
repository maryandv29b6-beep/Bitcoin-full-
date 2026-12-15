"""OKX v5 adapter (spot and linear USDT/USDC perpetual swaps), public data only.

  WS   wss://ws.okx.com/ws/v5/public (port 443; OKX is retiring port 8443)
       channels books (400 levels: snapshot + updates, seqId/prevSeqId),
       trades, tickers; for swaps also open-interest, funding-rate,
       mark-price and liquidation-orders (instType SWAP, filtered by instId).
       Keep-alive: the text "ping" (the connection drops after 30 s without
       data); the server answers with the text "pong".
  REST https://www.okx.com/api/v5/... (the docs name openapi.okx.com as the
       production REST host; both serve the same API, set with okx_rest)

Differences that matter here:
  * the book channel is a top-400 view (for BTC-USDT-SWAP only ~0.1 % of
    price): levels beyond it come from a REST snapshot of up to 5000 levels
    (/api/v5/market/books-full, refreshed every okx_deep_refresh_s), used only
    beyond the streamed window and dropped when it gets old; without it wide
    bands are reported as not covered (null);
  * continuity of the book is checked with seqId/prevSeqId (sync.OkxSync);
    the checksum field is deprecated by OKX (always 0) and is not used;
  * derivative sizes (book, trades, liquidations, kline `vol`) are in
    contracts; they are converted exactly with ctVal x ctMult from
    /api/v5/public/instruments. Spot sizes are in the base currency;
  * a trades push aggregates the fills of one taker order at one price
    (`count` fills, `tradeId` = the last fill), `side` is the taker side;
  * klines have volume but no taker-buy split (like Bybit): candle history
    from klines has no buy/sell volumes (null), delta exists only from launch;
  * the 24h ticker of a swap has no quote-currency volume (only base coin and
    contracts), so volume_quote stays null instead of an estimate;
  * liquidation-orders: "this data doesn't represent the total number of
    liquidations on OKX" (OKX docs) - the stream is a sample, not a total.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from decimal import Decimal, InvalidOperation
from typing import Any, Deque, Dict, List, Optional

from .. import numeric
from ..models import BUY, SELL, UNKNOWN, Liquidation, Trade
from ..sync import scale_levels, scale_size
from .base import AdapterBase, WsConn, now_ms

QUOTES = ("USDT", "USDC", "USD", "EUR", "BTC", "ETH")
DEPTH = 400                 # the `books` channel always holds 400 levels
RESUB_PER_HOUR = 400        # OKX: 480 subscribe/unsubscribe requests per hour per connection
_ONE = Decimal(1)


def okx_inst_id(symbol: str, market: str) -> str:
    """FlowLens symbol -> OKX instId: BTCUSDT/spot -> BTC-USDT, BTCUSDT/perp ->
    BTC-USDT-SWAP. A native instId (BTC-USDT, BTC-USDT-SWAP) is accepted as is."""
    s = symbol.strip().upper()
    if "-" in s:
        if market == "perp":
            return s if s.endswith("-SWAP") else s + "-SWAP"
        if s.endswith("-SWAP"):
            raise ValueError(f"{symbol}: a SWAP instrument is configured as spot")
        return s
    for q in QUOTES:
        if s.endswith(q) and len(s) > len(q):
            return f"{s[:-len(q)]}-{q}" + ("-SWAP" if market == "perp" else "")
    raise ValueError(f"{symbol}: cannot derive the OKX instId, use the native form like BTC-USDT")


def q8(s: Any) -> int:
    """Parse a decimal string that may carry more than 8 decimals (OKX volumes)
    rounded to the 1e-8 grid; exact for everything with <= 8 decimals."""
    return numeric.parse(scale_size(str(s), _ONE))


def _f(v: Any) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _i(v: Any) -> Optional[int]:
    if v in (None, ""):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def parse_trade(d: dict, recv: int, mult: Optional[Decimal]) -> Trade:
    side = d.get("side")
    try:
        n = int(d.get("count") or 1)
    except (TypeError, ValueError):
        n = 1
    return Trade(trade_id=d.get("tradeId"), seq=None, t_exch=int(d["ts"]), t_recv=recv, price=numeric.parse(d["px"]),
                 qty=numeric.parse(scale_size(d["sz"], mult)),
                 side=BUY if side == "buy" else SELL if side == "sell" else UNKNOWN,
                 count=max(1, n), granularity="aggregate")


def parse_liquidations(msg: dict, inst_id: str, mult: Optional[Decimal], recv: int) -> List[Liquidation]:
    """liquidation-orders push -> liquidations of ``inst_id``. Side convention:
    "long" = a long position was liquidated (the liquidation order sells).
    In hedge mode posSide names the position; in net mode side=sell means a
    long position was closed."""
    out: List[Liquidation] = []
    for item in msg.get("data") or []:
        if item.get("instId") != inst_id:
            continue
        for det in item.get("details") or []:
            try:
                sz, px = det.get("sz"), det.get("bkPx")
                if not sz or not px or Decimal(sz) <= 0 or Decimal(px) <= 0:
                    continue
                pos = det.get("posSide")
                side = pos if pos in ("long", "short") else ("long" if det.get("side") == "sell" else "short")
                out.append(Liquidation(t_exch=int(det.get("ts") or recv), t_recv=recv, side=side,
                                       price=q8(px), qty=numeric.parse(scale_size(sz, mult))))
            except (InvalidOperation, TypeError, ValueError):
                continue
    return out


def kline_row(k: list, spot: bool) -> Optional[dict]:
    """[ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm] -> candle row.
    vol is base (spot) or contracts (swap); volCcy is quote (spot) or base
    (swap); volCcyQuote is always the quote currency."""
    if len(k) > 8 and str(k[8]) == "0":
        return None                            # minute not closed yet
    base_vol = k[5] if spot else k[6]
    return {"t": int(k[0]), "o": numeric.parse(k[1]), "h": numeric.parse(k[2]), "l": numeric.parse(k[3]),
            "c": numeric.parse(k[4]), "v_buy": None, "v_sell": None, "v_unknown": q8(base_vol),
            "q_buy": None, "q_sell": None, "q_unknown": float(k[7]), "n_buy": None, "n_sell": None,
            "n_unknown": None, "n_total": None, "first_id": None, "last_id": None, "source": "kline",
            "complete": 1, "gap_count": 0}


class OkxError(Exception):
    pass


class OkxAdapter(AdapterBase):
    exchange = "okx"

    def __init__(self, rt) -> None:
        super().__init__(rt)
        cfg = rt.cfg
        self.spot = rt.inst.market == "spot"
        self.inst_type = "SPOT" if self.spot else "SWAP"
        self.bad_symbol: Optional[str] = None
        try:
            self.inst_id: str = okx_inst_id(rt.inst.symbol, rt.inst.market)
        except ValueError as e:
            self.inst_id, self.bad_symbol = rt.inst.symbol, str(e)
        self.mult: Optional[Decimal] = None   # contracts -> base units (swaps)
        self.rest = rt.shared_rest("okx", cfg.okx_rest, 600, None)
        self.conn = WsConn(rt, f"okx-{self.inst_type.lower()}", lambda: f"{cfg.okx_ws.rstrip('/')}/ws/v5/public",
                           self._on_open, self._on_message, self._on_close,
                           app_ping=lambda: "ping", app_ping_s=20.0)
        self.conns = [self.conn]
        self.resubs: Deque[float] = deque()
        self.book_wait_since: Optional[float] = None
        self.last_book: Optional[float] = None
        self.deep_levels = max(0, min(5000, int(cfg.okx_deep_levels or 0)))
        self.deep_every = max(2.0, float(cfg.okx_deep_refresh_s or 10.0))
        self.deep_snapshots = 0

    @property
    def book_note(self) -> str:
        if not self.deep_levels:
            return "OKX: 400 уровней потоком (100 мс); глубже данных нет, широкие полосы — null"
        return (f"OKX: 400 уровней потоком (100 мс); глубже — REST-снимок до {self.deep_levels} уровней "
                f"раз в {self.deep_every:g} с: за краем окна данные отстают на возраст снимка")

    # ---- REST ------------------------------------------------------------------
    async def _get(self, path: str, params: Dict[str, Any]) -> List[Any]:
        d = await self.rest.get(path, params)
        if not isinstance(d, dict):
            raise OkxError(f"{path}: unexpected response")
        if str(d.get("code")) != "0":
            raise OkxError(f"{path}: OKX {d.get('code')} {d.get('msg') or ''}".strip())
        return d.get("data") or []

    async def describe(self) -> Dict[str, Any]:
        if self.bad_symbol:
            raise ValueError(self.bad_symbol)
        data = await self._get("/api/v5/public/instruments", {"instType": self.inst_type, "instId": self.inst_id})
        if not data:
            raise ValueError(f"{self.inst_id}: no such OKX {self.inst_type} instrument")
        it = data[0]
        if it.get("state") not in (None, "", "live"):
            self.rt.quality("instrument_state", f"{self.inst_id}: state={it.get('state')}")
        tick = numeric.parse(it["tickSz"])
        if self.spot:
            return {"base": it["baseCcy"], "quote": it["quoteCcy"], "tick": tick, "step": numeric.parse(it["lotSz"]),
                    "contract": {"instId": self.inst_id, "state": it.get("state")}}
        if it.get("ctType") != "linear":
            raise ValueError(f"{self.inst_id}: only linear swaps are supported (ctType={it.get('ctType')})")
        mult = Decimal(it["ctVal"]) * Decimal(it.get("ctMult") or "1")
        if mult <= 0:
            raise ValueError(f"{self.inst_id}: bad contract value {it.get('ctVal')} x {it.get('ctMult')}")
        self.mult = mult
        self.rt.sync.size_mult = mult
        uly = (it.get("uly") or it.get("instFamily") or "-").split("-")
        base = it.get("ctValCcy") or uly[0]
        quote = it.get("settleCcy") or (uly[1] if len(uly) > 1 else "")
        return {"base": base, "quote": quote, "tick": tick, "step": numeric.parse(scale_size(it["lotSz"], mult)),
                "contract": {"type": "linear", "instId": self.inst_id, "ctVal": it.get("ctVal"),
                             "ctMult": it.get("ctMult"), "ctValCcy": it.get("ctValCcy"),
                             "settleCcy": it.get("settleCcy"), "quantityUnit": "base",
                             "multiplier": format(mult.normalize(), "f"),
                             "note": "sizes in contracts x ctVal x ctMult = base units",
                             "state": it.get("state")}}

    async def reference_price(self) -> float:
        data = await self._get("/api/v5/market/ticker", {"instId": self.inst_id})
        return float(data[0]["last"])

    # ---- lifecycle -------------------------------------------------------------
    async def run(self) -> None:
        self.spawn(self._backfill_klines())
        if not self.spot:
            self.spawn(self._deriv_backfill())
        self.spawn(self._maintenance_loop())
        self.spawn(self._book_watch())
        if self.deep_levels:
            self.spawn(self._deep_loop())
        await self.conn.run()

    def _args(self) -> List[Dict[str, str]]:
        args = [{"channel": c, "instId": self.inst_id} for c in ("books", "trades", "tickers")]
        if not self.spot:
            args += [{"channel": c, "instId": self.inst_id} for c in ("open-interest", "funding-rate", "mark-price")]
            args.append({"channel": "liquidation-orders", "instType": "SWAP"})
        return args

    async def _on_open(self, ws) -> None:
        self.rt.reset_sync()
        self.rt.set_book_status("CONNECTING")
        self.resubs.clear()                    # the subscription limit is per connection
        self.book_wait_since = time.monotonic()
        await ws.send_json({"op": "subscribe", "args": self._args()})
        self.rt.quality("connect", self.conn.name)
        self.rt.trade_stream_started(now_ms())

    def _on_close(self) -> None:
        self.rt.reset_sync()
        self.rt.set_book_status("CONNECTING")
        self.book_wait_since = None
        self.last_book = None
        self.rt.quality("disconnect", self.conn.name)

    def _reconnect(self, why: str) -> None:
        ws = self.conn.ws
        if ws is not None:
            self.rt.quality("reconnect", f"{self.conn.name}: {why}")
            asyncio.ensure_future(ws.close())

    def request_snapshot(self, refresh: bool = False) -> None:
        """OKX pushes a new snapshot after a (re)subscription to `books`.
        Only the book channel is re-subscribed, trades keep flowing; past the
        per-connection subscription budget the connection is re-opened."""
        ws = self.conn.ws
        if ws is None:
            return
        now = time.monotonic()
        while self.resubs and self.resubs[0] < now - 3600:
            self.resubs.popleft()
        if len(self.resubs) * 2 + 2 > RESUB_PER_HOUR:
            self._reconnect("лимит переподписок за час")
            return
        self.resubs.append(now)
        self.book_wait_since = now
        arg = [{"channel": "books", "instId": self.inst_id}]

        async def go() -> None:
            try:
                await ws.send_json({"op": "unsubscribe", "args": arg})
                await ws.send_json({"op": "subscribe", "args": arg})
            except Exception:
                await ws.close()

        asyncio.ensure_future(go())

    async def _book_watch(self) -> None:
        """No snapshot within 20 s after (re)subscribing -> reconnect. OKX sends
        a heartbeat on `books` after ~60 s without changes, so a live book
        that is silent for 90 s means the subscription is gone -> reconnect."""
        while True:
            await asyncio.sleep(5)
            now = time.monotonic()
            if self.rt.sync.state == "live":
                self.book_wait_since = None
                if self.last_book is not None and now - self.last_book > 90:
                    self.last_book = None
                    self._reconnect("стакан молчит 90 с")
            elif self.book_wait_since is not None and now - self.book_wait_since > 20:
                self.book_wait_since = None
                self._reconnect("нет снимка стакана 20 с после подписки")

    async def _deep_loop(self) -> None:
        """Levels beyond the streamed 400-level window from /market/books-full
        (OKX refreshes it once a second; 10 requests per 2 s per IP). The layer
        is dropped when no fresh snapshot arrived for 3 refresh periods."""
        book = self.rt.book
        max_age = max(3 * self.deep_every, 30.0) * 1000
        while True:
            try:
                data = await self._get("/api/v5/market/books-full", {"instId": self.inst_id, "sz": self.deep_levels})
                if data:
                    d = data[0]
                    book.set_deep(scale_levels(d.get("bids") or [], self.mult),
                                  scale_levels(d.get("asks") or [], self.mult),
                                  self.deep_levels, now_ms(), _i(d.get("seqId")))
                    self.deep_snapshots += 1
            except Exception as e:
                self.rt.error(f"deep book: {e}")
            if book.deep_t is not None and now_ms() - book.deep_t > max_age:
                book.clear_deep()
                self.rt.quality("deep_stale", "снимок глубины OKX устарел: покрытие сужено до 400 уровней")
            await asyncio.sleep(self.deep_every)

    # ---- messages --------------------------------------------------------------
    def _on_message(self, msg: Any, recv: int) -> None:
        if not isinstance(msg, dict):
            return
        ev = msg.get("event")
        if ev:
            if ev == "error":
                self.rt.error(f"OKX {msg.get('code')}: {msg.get('msg')}")
            elif ev == "notice":
                self.rt.quality("notice", f"OKX {msg.get('code')}: {msg.get('msg')}")
                if str(msg.get("code")) == "64008":      # service upgrade in ~60 s
                    self._reconnect("OKX предупредил об обновлении сервиса")
            return
        ch = (msg.get("arg") or {}).get("channel")
        data = msg.get("data") or []
        if ch == "books":
            self.last_book = time.monotonic()
            self.rt.record("depth", recv, msg)
            self.rt.handle_sync(self.rt.sync.on_message(msg), recv)
            ts = _i(data[-1].get("ts")) if data else None
            self.rt.note_exchange_time(ts, recv, "book")
        elif ch == "trades":
            last = None
            for d in data:
                self.rt.record("trade", recv, d)
                try:
                    tr = parse_trade(d, recv, self.mult)
                except (KeyError, TypeError, ValueError):
                    continue
                self.rt.on_trade(tr)
                last = tr.t_exch
            self.rt.note_exchange_time(last, recv, "trades")
        elif ch == "tickers" and data:
            self._on_ticker(data[0], recv)
        elif ch == "open-interest" and data:
            d = data[0]
            self.rt.on_deriv(recv, oi=_f(d.get("oiCcy")), oi_value=_f(d.get("oiUsd")))
        elif ch == "funding-rate" and data:
            self._on_funding(data[0], recv)
        elif ch == "mark-price" and data:
            self.rt.on_deriv(recv, mark=_f(data[0].get("markPx")))
        elif ch == "liquidation-orders" and self.rt.pipeline is not None:
            for liq in parse_liquidations(msg, self.inst_id, self.mult, recv):
                self.rt.pipeline.on_liquidation(liq)

    def _on_ticker(self, d: dict, recv: int) -> None:
        tk = dict(self.rt.ticker or {})
        last, open24 = _f(d.get("last")), _f(d.get("open24h"))
        if last is not None:
            tk["last"] = last
            if open24:
                tk["change_pct"] = (last / open24 - 1) * 100
        if self.spot:
            tk["volume_base"] = _f(d.get("vol24h"))
            tk["volume_quote"] = _f(d.get("volCcy24h"))
        else:
            tk["volume_base"] = _f(d.get("volCcy24h"))
            tk["volume_quote"] = None              # not published by OKX for swaps
            tk["volume_contracts"] = _f(d.get("vol24h"))
        tk["t"] = recv
        tk["source"] = "exchange 24h ticker"
        self.rt.ticker = tk

    def _on_funding(self, d: dict, recv: int) -> None:
        ft, nft = _i(d.get("fundingTime")), _i(d.get("nextFundingTime"))
        if ft and nft and nft > ft:
            self.rt.deriv_state.funding_interval_h = (nft - ft) / 3_600_000
        self.rt.on_deriv(recv, funding=_f(d.get("fundingRate")), next_funding=ft)

    # ---- history ---------------------------------------------------------------
    async def _fetch_klines(self, start: int, end: int) -> List[dict]:
        out: List[dict] = []
        after = end
        for _ in range(200):
            data = await self._get("/api/v5/market/history-candles",
                                   {"instId": self.inst_id, "bar": "1m", "after": after, "limit": 300})
            if not data:
                break
            for k in data:
                r = kline_row(k, self.spot)
                if r is not None and start <= r["t"] < end:
                    out.append(r)
            oldest = min(int(k[0]) for k in data)
            if oldest <= start or oldest >= after:
                break
            after = oldest
            await asyncio.sleep(0.15)          # 20 requests per 2 s
        out.sort(key=lambda r: r["t"])
        return out

    async def _backfill_klines(self) -> None:
        end = now_ms()
        end -= end % 60000
        start = end - int(self.rt.cfg.kline_backfill_days * 86400_000)
        try:
            rows = await self._fetch_klines(start, end)
            n = self.rt.storage.merge_kline_candles(self.rt.iid, rows)
            self.rt.quality("kline_backfill", f"{len(rows)} klines, {n} inserted (без разбивки buy/sell)")
        except Exception as e:
            self.rt.error(f"klines backfill: {e}")

    async def _maintenance_loop(self) -> None:
        while True:
            await asyncio.sleep(60)
            mins = self.rt.incomplete_closed_minutes()
            if mins:
                try:
                    rows = await self._fetch_klines(min(mins), max(mins) + 60000)
                    want = set(mins)
                    # klines carry no buy/sell split: only OHLC/volume of incomplete minutes is reconciled
                    self.rt.storage.merge_kline_candles(self.rt.iid, [r for r in rows if r["t"] in want])
                except Exception as e:
                    self.rt.error(f"reconcile: {e}")

    async def _deriv_backfill(self) -> None:
        try:
            data = await self._get("/api/v5/public/funding-rate", {"instId": self.inst_id})
            if data:
                self._on_funding(data[0], now_ms())
        except Exception as e:
            self.rt.error(f"funding rate: {e}")
        try:
            # 5-minute OI history (rubik keeps the latest 1440 points = 5 days), 100 per page
            start = now_ms() - int(self.rt.cfg.liqmap_days * 86400_000)
            end: Optional[int] = None
            for _ in range(20):
                params: Dict[str, Any] = {"instId": self.inst_id, "period": "5m", "limit": 100}
                if end is not None:
                    params["end"] = end
                rows = await self._get("/api/v5/rubik/stat/contracts/open-interest-history", params)
                if not rows:
                    break
                for r in rows:
                    t = int(r[0])
                    if t >= start and r[2] not in (None, ""):
                        self.rt.pipeline.on_deriv(t, oi=float(r[2]))
                oldest = min(int(r[0]) for r in rows)
                if oldest <= start or (end is not None and oldest >= end):
                    break
                end = oldest
                await asyncio.sleep(0.5)       # 5 requests per 2 s
        except Exception as e:
            self.rt.error(f"open-interest history: {e}")
        try:
            rows = await self._get("/api/v5/public/funding-rate-history", {"instId": self.inst_id, "limit": 100})
            for r in rows:
                rate = r.get("realizedRate") or r.get("fundingRate")
                if rate not in (None, ""):
                    self.rt.pipeline.on_deriv(int(r["fundingTime"]), funding=float(rate))
        except Exception as e:
            self.rt.error(f"funding history: {e}")
