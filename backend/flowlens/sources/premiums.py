"""Coinbase and Korea (Upbit) premiums (our specification).

  Coinbase premium, %   = (Coinbase COIN-USD mid / reference COIN-USDT mid - 1) * 100
  adjusted for USDT, %  = (Coinbase COIN-USD mid / (reference COIN-USDT mid * Coinbase USDT-USD mid) - 1) * 100
  Korea premium, %      = (Upbit KRW-COIN / Upbit KRW-USDT / reference COIN-USDT - 1) * 100

Reference COIN-USDT: the Binance spot book collected by FlowLens when it is
live, else Binance REST bookTicker, else OKX spot ticker (when Binance is not
reachable). The Korea premium is measured through KRW-USDT, so it excludes the
USDT premium in Korea (no bank FX rate is used).

History: 1-minute candle closes of the same markets (Coinbase, Upbit, Binance
or OKX), then one live value per minute (the last poll of that minute).
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from ..numeric import SCALE

if TYPE_CHECKING:  # pragma: no cover
    from . import ExtSources

log = logging.getLogger("flowlens.premiums")
MIN = 60_000


# ---- pure parsers ----------------------------------------------------------------------

def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def coinbase_mid(d: Dict[str, Any]) -> Optional[float]:
    b, a = _f(d.get("bid")), _f(d.get("ask"))
    return (b + a) / 2 if b and a else _f(d.get("price"))


def upbit_prices(rows: Any) -> Dict[str, float]:
    out = {}
    for x in rows if isinstance(rows, list) else []:
        p = _f(x.get("trade_price"))
        if p:
            out[str(x.get("market"))] = p
    return out


def binance_mids(d: Any) -> Dict[str, float]:
    rows = d if isinstance(d, list) else [d]
    out = {}
    for x in rows:
        if isinstance(x, dict):
            b, a = _f(x.get("bidPrice")), _f(x.get("askPrice"))
            if b and a:
                out[str(x.get("symbol"))] = (b + a) / 2
    return out


def okx_mid(d: Dict[str, Any]) -> Optional[float]:
    rows = (d or {}).get("data") or []
    if not rows:
        return None
    b, a = _f(rows[0].get("bidPx")), _f(rows[0].get("askPx"))
    return (b + a) / 2 if b and a else _f(rows[0].get("last"))


def premium_pct(px: Optional[float], ref: Optional[float]) -> Optional[float]:
    return (px / ref - 1) * 100 if px and ref else None


def korea_pct(krw_coin: Optional[float], krw_usdt: Optional[float], ref: Optional[float]) -> Optional[float]:
    return (krw_coin / krw_usdt / ref - 1) * 100 if krw_coin and krw_usdt and ref else None


def coinbase_closes(rows: Any) -> Dict[int, float]:
    """[[time_s, low, high, open, close, volume], ...] -> {minute_ms: close}"""
    out = {}
    for r in rows if isinstance(rows, list) else []:
        try:
            out[int(r[0]) * 1000] = float(r[4])
        except (TypeError, ValueError, IndexError):
            continue
    return out


def upbit_closes(rows: Any) -> Dict[int, float]:
    out = {}
    for r in rows if isinstance(rows, list) else []:
        try:
            t = datetime.fromisoformat(r["candle_date_time_utc"]).replace(tzinfo=timezone.utc)
            out[int(t.timestamp() * 1000)] = float(r["trade_price"])
        except (TypeError, ValueError, KeyError):
            continue
    return out


def binance_closes(rows: Any) -> Dict[int, float]:
    out = {}
    for r in rows if isinstance(rows, list) else []:
        try:
            out[int(r[0])] = float(r[4])
        except (TypeError, ValueError, IndexError):
            continue
    return out


def okx_closes(d: Any) -> Dict[int, float]:
    out = {}
    for r in (d or {}).get("data") or []:
        try:
            out[int(r[0])] = float(r[4])
        except (TypeError, ValueError, IndexError):
            continue
    return out


def history_rows(coin: str, cb: Dict[int, float], ref: Dict[int, float], usdt: Dict[int, float],
                 krw: Dict[int, float], krw_usdt: Dict[int, float]) -> List[Tuple[str, int, float]]:
    out = []
    for t, r in ref.items():
        p = premium_pct(cb.get(t), r)
        if p is not None:
            out.append((f"prem.cb.{coin}", t, p))
            if usdt.get(t):
                out.append((f"prem.cbadj.{coin}", t, premium_pct(cb[t], r * usdt[t])))
        k = korea_pct(krw.get(t), krw_usdt.get(t), r)
        if k is not None:
            out.append((f"prem.kr.{coin}", t, k))
    return out


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- source --------------------------------------------------------------------------------

class PremiumsSource:
    def __init__(self, ext: "ExtSources") -> None:
        self.ext = ext
        self.cfg = ext.cfg
        self.coins = [c.upper() for c in self.cfg.premium_coins]
        self.st = ext.state("premiums", self.cfg.premium_poll_s,
                            "Coinbase и Upbit к COIN-USDT (Binance, при недоступности OKX)")
        self.current: Dict[str, Dict[str, Any]] = {}
        self.binance_down_until = 0
        self.ref_name: Optional[str] = None

    # reference price ------------------------------------------------------------------------
    def _live_ref(self, coin: str) -> Optional[float]:
        rt = self.ext.collector.runtimes.get(f"binance:spot:{coin}USDT") if self.ext.collector else None
        if rt is None or rt.status() != "LIVE" or not rt.book.bids or not rt.book.asks:
            return None
        bb, ba = rt.book.best_bid(), rt.book.best_ask()
        if bb is None or ba is None:
            return None
        return (bb + ba) / 2 / SCALE

    async def _ref_now(self) -> Tuple[Dict[str, float], str]:
        live = {c: self._live_ref(c) for c in self.coins}
        if all(live.values()):
            return {c: v for c, v in live.items() if v}, "binance (стакан FlowLens)"
        now = self.ext.now()
        if now >= self.binance_down_until:
            try:
                d = await self.ext.rest("binance_ref", self.cfg.binance_spot_rest, 1200).get(
                    "/api/v3/ticker/bookTicker", {"symbols": json.dumps([f"{c}USDT" for c in self.coins], separators=(",", ":"))},
                    weight=4)
                mids = binance_mids(d)
                out = {c: mids.get(f"{c}USDT") for c in self.coins}
                if all(out.values()):
                    return {c: v for c, v in out.items() if v}, "binance"
            except Exception as e:
                self.binance_down_until = now + 3600_000
                self.st.note_event(f"Binance недоступен ({type(e).__name__}), опорная цена с OKX на 1 ч")
        okx = self.ext.rest("okx", self.cfg.okx_rest, 400)
        out = {}
        for c in self.coins:
            out[c] = okx_mid(await okx.get("/api/v5/market/ticker", {"instId": f"{c}-USDT"}))
        return {c: v for c, v in out.items() if v}, "okx"

    async def _ref_candles(self, coin: str, t0: int, t1: int) -> Dict[int, float]:
        out: Dict[int, float] = {}
        if self.ext.now() >= self.binance_down_until:
            try:
                client = self.ext.rest("binance_ref", self.cfg.binance_spot_rest, 1200)
                t = t0
                while t < t1:
                    rows = await client.get("/api/v3/klines", {"symbol": f"{coin}USDT", "interval": "1m", "startTime": t,
                                                               "endTime": t1 - 1, "limit": 1000}, weight=2)
                    got = binance_closes(rows)
                    if not got:
                        break
                    out.update(got)
                    t = max(got) + MIN
                return out
            except Exception as e:
                self.binance_down_until = self.ext.now() + 3600_000
                self.st.note_event(f"Binance недоступен ({type(e).__name__}), история опорной цены с OKX")
        okx = self.ext.rest("okx", self.cfg.okx_rest, 400)
        after = t1
        while after > t0:
            d = await okx.get("/api/v5/market/history-candles", {"instId": f"{coin}-USDT", "bar": "1m", "after": str(after),
                                                                  "limit": "100"})
            got = okx_closes(d)
            if not got:
                break
            out.update({t: v for t, v in got.items() if t >= t0})
            after = min(got)
            await asyncio.sleep(0.12)
        return out

    async def _coinbase_candles(self, product: str, t0: int, t1: int) -> Dict[int, float]:
        cb = self.ext.rest("coinbase", self.cfg.coinbase_rest, 600)
        out: Dict[int, float] = {}
        a = t0
        while a < t1:
            b = min(t1, a + 300 * MIN)
            out.update(coinbase_closes(await cb.get(f"/products/{product}/candles",
                                                    {"granularity": "60", "start": iso(a), "end": iso(b - MIN)})))
            a = b
            await asyncio.sleep(0.2)
        return {t: v for t, v in out.items() if t0 <= t < t1}

    async def _upbit_candles(self, market: str, t0: int, t1: int) -> Dict[int, float]:
        up = self.ext.rest("upbit", self.cfg.upbit_rest, 600)
        out: Dict[int, float] = {}
        to = t1
        while to > t0:
            got = upbit_closes(await up.get("/v1/candles/minutes/1", {"market": market, "to": iso(to), "count": "200"}))
            if not got:
                break
            out.update({t: v for t, v in got.items() if t0 <= t < t1})
            to = min(got)
            await asyncio.sleep(0.15)
        return out

    async def backfill(self) -> None:
        hours = float(self.cfg.premium_backfill_hours)
        if hours <= 0:
            return
        now = self.ext.now()
        t1 = now - now % MIN
        for coin in self.coins:
            last = self.ext.storage.last_ext_t(self.ext.k(f"prem.cb.{coin}"))
            t0 = max(t1 - int(hours * 3600_000), (last + MIN) if last else 0)
            if t1 - t0 < 5 * MIN:
                continue
            try:
                ref = await self._ref_candles(coin, t0, t1)
                cb = await self._coinbase_candles(f"{coin}-USD", t0, t1)
                usdt = await self._coinbase_candles("USDT-USD", t0, t1)
                krw = await self._upbit_candles(f"KRW-{coin}", t0, t1)
                krw_usdt = await self._upbit_candles("KRW-USDT", t0, t1)
            except Exception as e:
                self.st.fail(f"история {coin}: {type(e).__name__}: {e}")
                continue
            rows = history_rows(coin, cb, ref, usdt, krw, krw_usdt)
            self.ext.put_series(rows)
            self.st.note_event(f"история {coin}: {len(rows)} точек за {hours:g} ч (закрытия 1м свечей)")

    async def poll(self) -> None:
        cb = self.ext.rest("coinbase", self.cfg.coinbase_rest, 600)
        up = self.ext.rest("upbit", self.cfg.upbit_rest, 600)
        ref, ref_name = await self._ref_now()
        usdt = coinbase_mid(await cb.get("/products/USDT-USD/ticker"))
        krw = upbit_prices(await up.get("/v1/ticker", {"markets": ",".join([f"KRW-{c}" for c in self.coins] + ["KRW-USDT"])}))
        now = self.ext.now()
        m = now - now % MIN
        rows = []
        for c in self.coins:
            px = coinbase_mid(await cb.get(f"/products/{c}-USD/ticker"))
            r = ref.get(c)
            cur = {"coin": c, "t": now, "ref": ref_name, "ref_px": r, "coinbase_px": px, "usdt_usd": usdt,
                   "upbit_krw": krw.get(f"KRW-{c}"), "upbit_krw_usdt": krw.get("KRW-USDT"),
                   "coinbase": premium_pct(px, r),
                   "coinbase_adj": premium_pct(px, r * usdt) if (r and usdt) else None,
                   "korea": korea_pct(krw.get(f"KRW-{c}"), krw.get("KRW-USDT"), r)}
            self.current[c] = cur
            for key, name in (("coinbase", "cb"), ("coinbase_adj", "cbadj"), ("korea", "kr")):
                if cur[key] is not None:
                    rows.append((f"prem.{name}.{c}", m, cur[key]))
        self.ext.put_series(rows)
        self.ref_name = ref_name

    async def run(self) -> None:
        try:
            await self.backfill()
        except Exception as e:  # pragma: no cover
            self.st.fail(f"история: {e}")
        await self.ext.every(self.st, self.poll, self.cfg.premium_poll_s, retry_s=30)
