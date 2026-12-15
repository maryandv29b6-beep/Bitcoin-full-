"""Market-wide sources beyond the collected instruments (stage 3):
Deribit options, Hyperliquid whales, Coinbase / Korea premiums, the Fear &
Greed index and the economic calendar. All public, no API keys.

Each source reports its own status; nothing is shown as live unless it was
received. In DEMO mode every source is synthetic and labelled DEMO.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from ..adapters.base import RestClient
from ..numeric import SCALE

log = logging.getLogger("flowlens.sources")

ALL_SOURCES = ("options", "hyperliquid", "premiums", "fng", "calendar")


class SourceState:
    def __init__(self, name: str, interval_s: float, note: str = "", demo: bool = False) -> None:
        self.name = name
        self.interval_s = float(interval_s)
        self.note = note
        self.demo = demo
        self.started = int(time.time() * 1000)
        self.last_ok: Optional[int] = None
        self.last_try: Optional[int] = None
        self.last_error: Optional[str] = None
        self.errors: Deque[Tuple[int, str]] = deque(maxlen=10)
        self.events: Deque[Tuple[int, str]] = deque(maxlen=10)

    def ok(self) -> None:
        self.last_ok = self.last_try = int(time.time() * 1000)
        self.last_error = None

    def fail(self, msg: str) -> None:
        t = int(time.time() * 1000)
        self.last_try = t
        self.last_error = msg[:300]
        self.errors.append((t, msg[:300]))
        log.warning("%s: %s", self.name, msg[:300])

    def note_event(self, msg: str) -> None:
        self.events.append((int(time.time() * 1000), msg))

    def status(self) -> str:
        if self.demo:
            return "DEMO"
        if self.last_ok is None:
            return "ERROR" if self.last_error else "CONNECTING"
        age = time.time() * 1000 - self.last_ok
        if age > (3 * self.interval_s + 60) * 1000:
            return "STALE" if not self.last_error else "ERROR"
        return "LIVE"

    def as_dict(self) -> Dict[str, Any]:
        return {"status": self.status(), "last_ok": self.last_ok, "last_error": self.last_error,
                "errors": list(self.errors)[-3:], "events": list(self.events)[-3:], "note": self.note,
                "interval_s": self.interval_s, "demo": self.demo}


class ExtSources:
    def __init__(self, cfg, storage, session, collector=None) -> None:
        self.cfg = cfg
        self.storage = storage
        self.session = session
        self.collector = collector
        self.states: Dict[str, SourceState] = {}
        self._rest: Dict[str, RestClient] = {}
        self.series_dirty: Dict[Tuple[str, int], float] = {}
        self.tasks: List[asyncio.Task] = []
        self.enabled = [s for s in (cfg.ext_sources or []) if s in ALL_SOURCES]
        self.prefix = "demo:" if cfg.demo else ""          # DEMO rows never mix with real ones
        self.src = "demo" if cfg.demo else "hyperliquid"
        self.options = self.hl = self.premiums = self.fng = self.calendar = None
        from .options import OptionsSource
        from .premiums import PremiumsSource
        from .sentiment import CalendarSource, FngSource
        from .hyperliquid import HyperliquidSource
        if "options" in self.enabled:
            self.options = OptionsSource(self)
        if "premiums" in self.enabled:
            self.premiums = PremiumsSource(self)
        if "fng" in self.enabled:
            self.fng = FngSource(self)
        if "calendar" in self.enabled:
            self.calendar = CalendarSource(self)
        if "hyperliquid" in self.enabled:
            synth = None
            if cfg.demo:
                from .synth import HlSynth
                synth = HlSynth()
            self.hl = HyperliquidSource(self, synth)

    # plumbing -----------------------------------------------------------------------------
    @staticmethod
    def now() -> int:
        return int(time.time() * 1000)

    def state(self, name: str, interval_s: float, note: str = "") -> SourceState:
        st = self.states.get(name)
        if st is None:
            st = self.states[name] = SourceState(name, interval_s, ("DEMO: синтетические данные. " if self.cfg.demo else "") + note,
                                                 demo=bool(self.cfg.demo))
        return st

    def rest(self, name: str, url: str, budget: int) -> "_Bound":
        """REST client for a host; `url` may carry a path (then get("") fetches it)."""
        u = urlsplit(url)
        base = f"{u.scheme}://{u.netloc}"
        if name not in self._rest:
            if self.collector is not None:
                self._rest[name] = self.collector.rest(name, base, budget, None)
            else:
                self._rest[name] = RestClient(self.session, base, budget, None, name)
        return _Bound(self._rest[name], u.path if u.path not in ("", "/") else "")

    async def every(self, st: SourceState, fn: Callable[[], Awaitable[None]], interval_s: float, retry_s: float = 60.0,
                    first_delay: float = 0.0) -> None:
        if first_delay:
            await asyncio.sleep(first_delay)
        while True:
            try:
                await fn()
                st.ok()
                await asyncio.sleep(interval_s)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                st.fail(f"{type(e).__name__}: {e}")
                await asyncio.sleep(min(interval_s, retry_s))

    def k(self, key: str) -> str:
        return self.prefix + key

    def put_series(self, rows: List[Tuple[str, int, float]]) -> None:
        for k, t, v in rows:
            if v is not None and v == v:
                self.series_dirty[(self.prefix + k, int(t))] = float(v)

    def flush(self) -> None:
        if self.series_dirty:
            rows = [(k, t, v) for (k, t), v in self.series_dirty.items()]
            self.series_dirty = {}
            self.storage.upsert_ext(rows)
        if self.hl is not None:
            self.hl.big.flush(self.now())
            trades = self.hl.big.take()
            if trades:
                self.storage.insert_hl_trades(self.src, trades)
            evs = self.hl.tracker.take_events()
            if evs:
                self.storage.insert_hl_events(self.src, evs)

    # lifecycle -------------------------------------------------------------------------------
    def demo_price(self, coin: str) -> Optional[float]:
        if self.collector is None:
            return None
        for rt in self.collector.runtimes.values():
            if rt.inst.base == coin and rt.pipeline is not None and rt.pipeline.last_trade is not None:
                return rt.pipeline.last_trade.price / SCALE
        return None

    async def start(self) -> None:
        if self.cfg.demo:
            self.storage.delete_demo_ext()
        runs = []
        if self.options:
            runs.append(self._demo_options() if self.cfg.demo else self.options.run())
        if self.premiums:
            runs.append(self._demo_premiums() if self.cfg.demo else self.premiums.run())
        if self.fng:
            runs.append(self._demo_fng() if self.cfg.demo else self.fng.run())
        if self.calendar:
            runs.append(self._demo_calendar() if self.cfg.demo else self.calendar.run())
        if self.hl:
            runs.append(self._demo_hl() if self.cfg.demo else self.hl.run())
        for r in runs:
            self.tasks.append(asyncio.ensure_future(self._guard(r)))

    async def _guard(self, coro) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - a source must never take the server down
            log.exception("source task failed")

    def stop(self) -> None:
        if self.hl:
            self.hl.stop()
        for t in self.tasks:
            t.cancel()
        try:
            self.flush()
        except Exception:  # pragma: no cover
            log.exception("final flush failed")

    # DEMO -----------------------------------------------------------------------------------------
    async def _demo_options(self) -> None:
        from .options import parse_dvol
        from .synth import DEMO_PRICES, deribit_chain, dvol_data
        for _ in range(30):                     # wait for the DEMO instruments' first prices
            if all(self.demo_price(c) for c in self.options.currencies if c in ("BTC", "ETH")):
                break
            await asyncio.sleep(1)
        while True:
            now = self.now()
            for cur in self.options.currencies:
                spot = self.demo_price(cur) or DEMO_PRICES.get(cur, 100.0)
                self.options.set(cur, deribit_chain(cur, spot, now), parse_dvol(dvol_data(now, 55.0 if cur == "BTC" else 70.0)), now)
            self.options.st.ok()
            await asyncio.sleep(60)

    async def _demo_premiums(self) -> None:
        from .synth import premium_paths
        coins = self.premiums.coins
        now = self.now()
        hist = premium_paths(now, int(self.cfg.premium_backfill_hours * 60), coins)
        self.put_series(hist)
        last = {}
        for k, t, v in hist:
            last[k] = v
        import random
        rng = random.Random(17)
        while True:
            now = self.now()
            m = now - now % 60_000
            rows = []
            for c in coins:
                cb = last[f"prem.cb.{c}"] = last[f"prem.cb.{c}"] * 0.995 + rng.gauss(0, 0.003)
                kr = last[f"prem.kr.{c}"] = last[f"prem.kr.{c}"] + (1.0 - last[f"prem.kr.{c}"]) * 0.005 + rng.gauss(0, 0.01)
                self.premiums.current[c] = {"coin": c, "t": now, "ref": "demo", "ref_px": self.demo_price(c), "coinbase": cb,
                                            "coinbase_adj": cb - 0.1, "korea": kr, "coinbase_px": None, "usdt_usd": None,
                                            "upbit_krw": None, "upbit_krw_usdt": None}
                rows += [(f"prem.cb.{c}", m, cb), (f"prem.cbadj.{c}", m, cb - 0.1), (f"prem.kr.{c}", m, kr)]
            self.put_series(rows)
            self.premiums.st.ok()
            await asyncio.sleep(float(self.cfg.premium_poll_s))

    async def _demo_fng(self) -> None:
        from .synth import fng_history
        while True:
            self.fng.set_history(fng_history(self.now()))
            self.fng.st.ok()
            await asyncio.sleep(3600)

    async def _demo_calendar(self) -> None:
        from .sentiment import parse_calendar
        from .synth import calendar_rows
        while True:
            self.calendar.events = parse_calendar(calendar_rows(self.now()), self.cfg.calendar_countries,
                                                  self.cfg.calendar_min_impact)
            self.calendar.st.ok()
            await asyncio.sleep(3600)

    async def _demo_hl(self) -> None:
        synth = self.hl.synth
        for c in list(synth.prices):
            p = self.demo_price(c)
            if p:
                synth.prices[c] = p
        await self.hl.run()

    # views -------------------------------------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        return {k: st.as_dict() for k, st in self.states.items()}

    def context(self, base: str) -> Dict[str, Any]:
        b = (base or "").upper()
        now = self.now()
        out: Dict[str, Any] = {"demo": bool(self.cfg.demo), "status": {k: st.status() for k, st in self.states.items()}}
        if self.premiums and b in self.premiums.current:
            p = self.premiums.current[b]
            if now - p["t"] < 10 * 60_000:
                out["premiums"] = p
        if self.fng:
            v = self.fng.view()
            if v:
                out["fng"] = {k: v[k] for k in ("t", "value", "class", "d1")}
        if self.options and b in self.options.summary:
            s = self.options.summary[b]
            dv = self.options.dvol_view(b)
            out["options"] = {"t": self.options.t[b], "index": s["index"], "pc_oi": s["totals"]["pc_oi"],
                              "pc_vol": s["totals"]["pc_vol"], "dvol": dv["value"] if dv else None,
                              "dvol_change_24h": dv["change_24h"] if dv else None, **s["headline"],
                              "max_pain": s["levels"]["max_pain"], "max_pain_expiry": s["levels"]["max_pain_expiry"]}
        if self.hl and self.hl.tracker.wallets:
            agg = next((a for a in self.hl.tracker.aggregates(self.hl.tracker.positions(0.0)) if a["coin"] == b), None)
            if agg:
                out["whales"] = {k: agg[k] for k in ("long_usd", "short_usd", "net_usd", "n_long", "n_short")}
        if self.calendar and self.calendar.events:
            v = self.calendar.view(now)
            out["next_event"] = v["next_high"] or v["next"]
        return out


class _Bound:
    """A RestClient bound to a default path (for sources configured by full URL)."""

    def __init__(self, client: RestClient, path: str) -> None:
        self.client = client
        self.path = path

    async def get(self, path: str = "", params: Optional[Dict[str, Any]] = None, weight: int = 1, timeout: float = 15.0) -> Any:
        return await self.client.get(path or self.path, params, weight=weight, timeout=timeout)

    async def post(self, path: str, body: Any, weight: int = 1, timeout: float = 15.0) -> Any:
        return await self.client.post(path or self.path, body, weight=weight, timeout=timeout)
