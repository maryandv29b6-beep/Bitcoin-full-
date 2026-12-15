"""Discrete market events derived from trades and book samples.

* Large market orders: fills that share the exchange trade time and the
  aggressor side are grouped into one taker order. Binance splits one taker
  order into one aggTrade per price level, all with the same trade time, so
  this reconstructs sweeps. It is a heuristic: two different taker orders on
  the same side in the same millisecond are merged.
* Walls: price buckets of the book (the heatmap buckets) whose resting
  notional is far above the typical bucket: at least max(floor, 2.5 x the
  90th percentile of non-empty buckets). A wall is tracked from the first
  sample above the threshold until it stays below 60 % of it for 3 samples
  in a row (short dips from order churn do not split it). It ends as
  "filled" when trades reached its price during the last interval, otherwise
  as "pulled" (removed without being traded), "range" when price moved away
  so far that the bucket left the recorded range, or "gap" when the book was
  not valid for a while.

Both trackers are driven only by their inputs (trades, samples with times),
like the rest of the pipeline, so replays are deterministic.
"""
from __future__ import annotations

from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

from .models import BUY, SELL, UNKNOWN, Trade
from .numeric import NOTIONAL_SCALE, SCALE


class BigOrderTracker:
    def __init__(self, min_notional: float, idle_ms: int = 1000, keep: int = 300) -> None:
        self.min_notional = float(min_notional)
        self.idle_ms = idle_ms
        self.cur: Optional[dict] = None
        self.out: List[dict] = []
        self.recent: Deque[dict] = deque(maxlen=keep)
        self.total = 0

    def add(self, tr: Trade) -> None:
        if tr.side == UNKNOWN:
            self._finish()
            return
        n = tr.price * tr.qty / NOTIONAL_SCALE
        c = self.cur
        if c is not None and c["t"] == tr.t_exch and c["side"] == tr.side:
            c["qty"] += tr.qty
            c["notional"] += n
            c["fills"] += tr.count
            c["records"] += 1
            if tr.price < c["p_min"]:
                c["p_min"] = tr.price
            if tr.price > c["p_max"]:
                c["p_max"] = tr.price
            c["t_recv"] = tr.t_recv
            return
        self._finish()
        self.cur = {"t": tr.t_exch, "side": tr.side, "qty": tr.qty, "notional": n, "fills": tr.count, "records": 1,
                    "p_min": tr.price, "p_max": tr.price, "p_first": tr.price, "t_recv": tr.t_recv}

    def flush(self, now: int) -> None:
        """Close the current order when no fill arrived for ``idle_ms``."""
        if self.cur is not None and now - self.cur["t_recv"] >= self.idle_ms:
            self._finish()

    def _finish(self) -> None:
        c, self.cur = self.cur, None
        if c is None or c["notional"] < self.min_notional:
            return
        qty = c["qty"] / SCALE
        lo, hi = c["p_min"] / SCALE, c["p_max"] / SCALE
        vwap = c["notional"] / qty if qty else c["p_first"] / SCALE
        rec = {"t": c["t"], "side": "buy" if c["side"] == BUY else "sell",
               "price": min(hi, max(lo, vwap)),            # keep float rounding inside the fill range
               "p_min": c["p_min"] / SCALE, "p_max": c["p_max"] / SCALE,
               "qty": qty, "notional": c["notional"], "fills": c["fills"], "records": c["records"]}
        self.out.append(rec)
        self.recent.append(rec)
        self.total += 1

    def take(self) -> List[dict]:
        out, self.out = self.out, []
        return out


class WallTracker:
    def __init__(self, step: int, min_notional: float, rel_k: float = 2.5, end_ratio: float = 0.6,
                 min_duration_ms: int = 30_000, gap_ms: int = 10_000, grace: int = 3, keep: int = 300) -> None:
        self.step = step                      # bucket size, price scaled 1e8
        self.min_notional = float(min_notional)
        self.rel_k = rel_k
        self.end_ratio = end_ratio
        self.min_duration_ms = min_duration_ms
        self.gap_ms = gap_ms
        self.grace = grace
        self.active: Dict[Tuple[int, int], dict] = {}   # (side, bucket) -> wall
        self.out: List[dict] = []
        self.recent: Deque[dict] = deque(maxlen=keep)
        self.last_t: Optional[int] = None
        self.threshold: Optional[float] = None
        self.trade_lo: Optional[int] = None
        self.trade_hi: Optional[int] = None

    def on_trade(self, price: int) -> None:
        if self.trade_lo is None or price < self.trade_lo:
            self.trade_lo = price
        if self.trade_hi is None or price > self.trade_hi:
            self.trade_hi = price

    def _notional(self, idx: int, qty: int) -> float:
        return qty / SCALE * ((idx + 0.5) * self.step / SCALE)

    def on_sample(self, now: int, sample) -> None:
        if sample is None:
            if self.active and self.last_t is not None and now - self.last_t > self.gap_ms:
                for key in list(self.active):
                    self._end(key, self.last_t, "gap")
            return
        cur: Dict[Tuple[int, int], float] = {}
        vals = []
        for side, book in ((BUY, sample.heat_bid), (SELL, sample.heat_ask)):
            for idx, q in book.items():
                n = self._notional(idx, q)
                if n > 0:
                    cur[(side, idx)] = n
                    vals.append(n)
        if not vals:
            self.last_t = now
            return
        vals.sort()
        p90 = vals[min(len(vals) - 1, int(len(vals) * 0.9))]
        thr = max(self.min_notional, self.rel_k * p90)
        self.threshold = thr
        lo_b, hi_b = sample.heat_lo_idx, sample.heat_hi_idx
        # update / start walls
        for key, n in cur.items():
            w = self.active.get(key)
            if w is None:
                if n >= thr:
                    self.active[key] = {"side": key[0], "idx": key[1], "t_start": now, "t_last": now,
                                        "max": n, "sum": n, "cnt": 1, "last": n, "miss": 0}
            elif n >= self.end_ratio * thr:
                w["t_last"] = now
                w["sum"] += n
                w["cnt"] += 1
                w["last"] = n
                w["miss"] = 0
                if n > w["max"]:
                    w["max"] = n
        # end walls that fell below the hysteresis level or disappeared
        for key in list(self.active):
            n = cur.get(key, 0.0)
            if n >= self.end_ratio * thr:
                continue
            side, idx = key
            w = self.active[key]
            b_lo, b_hi = idx * self.step, (idx + 1) * self.step
            if side == BUY:
                traded = self.trade_lo is not None and self.trade_lo < b_hi
            else:
                traded = self.trade_hi is not None and self.trade_hi >= b_lo
            if traded:
                w["traded"] = True
            if idx < lo_b or idx > hi_b:
                self._end(key, w["t_last"], "range")
                continue
            w["miss"] += 1
            if w["miss"] < self.grace and not traded:
                continue
            # the end time is the last sample where the wall still stood
            self._end(key, w["t_last"], "filled" if w.get("traded") else "pulled")
        self.last_t = now
        self.trade_lo = self.trade_hi = None

    def _end(self, key: Tuple[int, int], t_end: int, reason: str) -> None:
        w = self.active.pop(key)
        if t_end - w["t_start"] < self.min_duration_ms:
            return
        rec = self._record(w, t_end, reason)
        self.out.append(rec)
        self.recent.append(rec)

    def _record(self, w: dict, t_end: Optional[int], reason: Optional[str]) -> dict:
        return {"side": "bid" if w["side"] == BUY else "ask",
                "price_lo": w["idx"] * self.step / SCALE, "price_hi": (w["idx"] + 1) * self.step / SCALE,
                "t_start": w["t_start"], "t_end": t_end, "max_notional": w["max"],
                "avg_notional": w["sum"] / w["cnt"], "last_notional": w.get("last", w["max"]), "end_reason": reason}

    def active_walls(self, now: int) -> List[dict]:
        return [self._record(w, None, None) for w in self.active.values()
                if now - w["t_start"] >= self.min_duration_ms]

    def take(self) -> List[dict]:
        out, self.out = self.out, []
        return out
