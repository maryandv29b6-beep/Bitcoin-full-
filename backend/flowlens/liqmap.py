"""Liquidation map: an ESTIMATE of where leveraged positions would be
liquidated, built from open interest (OI) changes and prices.

Exchanges do not publish other traders' positions, so this is a model with
explicit assumptions (all configurable, returned with every answer):

* When OI grows by dOI (base units) during a minute, dOI of new longs and dOI of
  new shorts were opened at that minute's close price P (every contract has a
  long and a short side).
* The new notional dOI x P is split across leverage tiers (default 10x 30 %,
  25x 30 %, 50x 25 %, 100x 15 %). A tier L liquidates longs at
  P x (1 - 1/L + mmr) and shorts at P x (1 + 1/L - mmr) (mmr = maintenance
  margin rate, default 0.5 %).
* When OI falls, positions were closed: every open level shrinks in the same
  proportion (we cannot know which ones were closed).
* A level is removed (liquidated) when a later candle's low reaches a long
  level or its high reaches a short level.

The result is not an observation of real positions. It is labelled
"оценка" in the UI and should be read as a rough map of crowded leverage.
"""
from __future__ import annotations

import heapq
import math
from typing import Dict, List, Optional, Sequence, Tuple

MOVES = (0.01, 0.02, 0.03, 0.05, 0.07, 0.10)


class _Entry:
    __slots__ = ("side", "px", "raw", "t_open", "t_end", "eff_end", "lev", "alive")

    def __init__(self, side: str, px: float, raw: float, t_open: int, lev: float) -> None:
        self.side = side
        self.px = px
        self.raw = raw          # notional / G at creation (see the scale factor below)
        self.t_open = t_open
        self.t_end: Optional[int] = None
        self.eff_end = 0.0
        self.lev = lev
        self.alive = True


def build(oi: Sequence[Tuple[int, float]], candles: Sequence[Tuple[int, float, float, float]],
          leverages: Sequence[Sequence[float]], mmr: float = 0.005, t_from: Optional[int] = None) -> dict:
    """oi: (minute, open interest in base units), sorted; candles: (minute, high, low, close), sorted.

    Returns the open levels and the closed ones (with end time) as entries.
    """
    oi_at: Dict[int, float] = {t - t % 60_000: v for t, v in oi if v is not None}
    tiers = [(float(L), float(w)) for L, w in leverages if L > 1 and w > 0]
    wsum = sum(w for _, w in tiers) or 1.0
    tiers = [(L, w / wsum) for L, w in tiers]
    longs: List[Tuple[float, int, _Entry]] = []    # max-heap by price (stored negative)
    shorts: List[Tuple[float, int, _Entry]] = []   # min-heap by price
    entries: List[_Entry] = []
    G = 1.0               # global scale: effective notional = raw x G (proportional closing)
    active_raw = 0.0      # sum of raw notional of open entries
    prev_oi: Optional[float] = None
    seq = 0
    for t, h, l, c in candles:
        # 1) levels reached by this minute's range are liquidated
        while longs and -longs[0][0] >= l:
            _, _, e = heapq.heappop(longs)
            if e.alive:
                e.alive, e.t_end, e.eff_end = False, t, e.raw * G
                active_raw -= e.raw
        while shorts and shorts[0][0] <= h:
            _, _, e = heapq.heappop(shorts)
            if e.alive:
                e.alive, e.t_end, e.eff_end = False, t, e.raw * G
                active_raw -= e.raw
        # 2) open interest change at the minute close
        v = oi_at.get(t)
        if v is None:
            continue
        if prev_oi is not None:
            d = v - prev_oi
            if d > 0 and c > 0:
                for L, w in tiers:
                    for side in ("long", "short"):
                        px = c * (1 - 1 / L + mmr) if side == "long" else c * (1 + 1 / L - mmr)
                        e = _Entry(side, px, d * c * w / G, t, L)
                        seq += 1
                        entries.append(e)
                        active_raw += e.raw
                        if side == "long":
                            heapq.heappush(longs, (-px, seq, e))
                        else:
                            heapq.heappush(shorts, (px, seq, e))
            elif d < 0 and active_raw > 0:
                # positions closed: shrink every open level by the closed share of open notional
                open_notional = active_raw * G
                closed = -d * c * 2                           # both sides of the closed contracts
                if closed >= open_notional * 0.999:
                    # everything the model holds was closed: end all open levels (not liquidations)
                    for heap in (longs, shorts):
                        for _, _, e in heap:
                            if e.alive:
                                e.alive, e.t_end, e.eff_end = False, t, e.raw * G
                        heap.clear()
                    active_raw, G = 0.0, 1.0
                else:
                    G *= 1 - closed / open_notional
                    if G < 1e-6:
                        # renormalise so new levels keep full precision
                        for heap in (longs, shorts):
                            for _, _, e in heap:
                                e.raw *= G
                        active_raw *= G
                        G = 1.0
        prev_oi = v
    out = []
    for e in entries:
        if t_from is not None and e.t_end is not None and e.t_end < t_from:
            continue
        out.append({"side": e.side, "price": e.px, "lev": e.lev, "t_open": e.t_open, "t_end": e.t_end,
                    "notional": e.eff_end if e.t_end is not None else e.raw * G})
    return {"entries": out}


def summarize(entries: List[dict], price: float, bucket_pct: float = 0.001, key_n: int = 4,
              max_streaks: int = 4000) -> dict:
    """Key levels, cumulative liquidations by price move, skew and drawable streaks."""
    if price <= 0:
        return {"key_levels": [], "moves": [], "skew": [], "streaks": []}
    width = price * bucket_pct
    open_b: Dict[Tuple[str, int], float] = {}
    for e in entries:
        if e["t_end"] is None and e["notional"] > 0:
            k = (e["side"], int(math.floor(e["price"] / width)))
            open_b[k] = open_b.get(k, 0.0) + e["notional"]
    key = []
    for side, above in (("short", True), ("long", False)):
        items = [(b, v) for (s, b), v in open_b.items() if s == side and ((b + 0.5) * width > price) == above]
        items.sort(key=lambda x: -x[1])
        for b, v in items[:key_n]:
            px = (b + 0.5) * width
            key.append({"side": side, "price": px, "dist_pct": (px / price - 1) * 100, "notional": v})
    key.sort(key=lambda x: -x["price"])
    moves = []
    for m in MOVES:
        up = sum(v for (s, b), v in open_b.items() if s == "short" and price < (b + 0.5) * width <= price * (1 + m))
        dn = sum(v for (s, b), v in open_b.items() if s == "long" and price * (1 - m) <= (b + 0.5) * width < price)
        moves.append({"move_pct": round(m * 100, 2), "up": up, "down": dn})
    skew = []
    for m in (0.05, 0.10):
        mv = next(x for x in moves if abs(x["move_pct"] - m * 100) < 1e-9)
        skew.append({"range_pct": m * 100, "longs_below": mv["down"], "shorts_above": mv["up"],
                     "ratio": (mv["down"] / mv["up"]) if mv["up"] > 0 else None})
    # streaks: merge entries by side, price bucket, opening hour and end minute
    st: Dict[Tuple[str, int, int, Optional[int]], float] = {}
    for e in entries:
        if e["notional"] <= 0:
            continue
        k = (e["side"], int(math.floor(e["price"] / width)), e["t_open"] - e["t_open"] % 3_600_000, e["t_end"])
        st[k] = st.get(k, 0.0) + e["notional"]
    streaks = [{"side": k[0], "price": (k[1] + 0.5) * width, "t_open": k[2], "t_end": k[3], "notional": v}
               for k, v in st.items()]
    streaks.sort(key=lambda x: -x["notional"])
    if streaks:
        floor = streaks[0]["notional"] * 0.002
        streaks = [x for x in streaks if x["notional"] >= floor][:max_streaks]
    return {"key_levels": key, "moves": moves, "skew": skew, "streaks": streaks, "bucket_width": width}
