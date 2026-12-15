"""Synthetic market-wide data in the real wire formats of Deribit, Hyperliquid,
Coinbase, Upbit, alternative.me and the Forex Factory export.

Used by DEMO mode (always labelled DEMO in the UI) and by the mock exchange in
tests. Nothing here is real market data.
"""
from __future__ import annotations

import json
import math
import random
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .options import MONTHS

MON = {v: k for k, v in MONTHS.items()}
DEMO_PRICES = {"BTC": 77000.0, "ETH": 2300.0, "SOL": 180.0, "XRP": 2.4, "DOGE": 0.2, "HYPE": 30.0, "BNB": 650.0,
               "LINK": 20.0}


def _code(t: datetime) -> str:
    return f"{t.day}{MON[t.month]}{t.year % 100:02d}"


def _expiries(now: datetime) -> List[datetime]:
    out = set()
    d0 = now.replace(hour=8, minute=0, second=0, microsecond=0)
    if d0 <= now:
        d0 += timedelta(days=1)
    for i in range(3):                                  # dailies
        out.add(d0 + timedelta(days=i))
    fri = d0 + timedelta(days=(4 - d0.weekday()) % 7)
    for i in range(4):                                  # weeklies
        out.add(fri + timedelta(days=7 * i))
    for m in range(1, 8):                               # monthlies / quarterlies: last Friday
        y, mo = now.year + (now.month - 1 + m) // 12, (now.month - 1 + m) % 12 + 1
        last = datetime(y + (mo // 12), mo % 12 + 1, 1, 8, tzinfo=timezone.utc) - timedelta(days=1)
        last -= timedelta(days=(last.weekday() - 4) % 7)
        if m <= 3 or mo in (3, 6, 9, 12):
            out.add(last)
    return sorted(out)


def deribit_chain(currency: str, spot: float, now_ms: int, seed: int = 7) -> List[Dict[str, Any]]:
    """Book summaries for a synthetic option chain (Deribit field names)."""
    rng = random.Random(f"{seed}:{currency}:{now_ms // 3600_000}")
    now = datetime.fromtimestamp(now_ms / 1000, timezone.utc)
    rows = []
    for exp in _expiries(now):
        t_years = max((exp - now).total_seconds() / (365 * 86400), 1e-4)
        fwd = spot * (1 + 0.04 * t_years)
        atm = 48 + 10 * math.exp(-t_years * 12) + rng.uniform(-1.5, 1.5)
        skew, curv = -14 + rng.uniform(-3, 3), 25 / math.sqrt(t_years + 0.02)
        width = min(0.6, 0.12 + 0.9 * math.sqrt(t_years))
        step = spot * (0.0125 if t_years < 0.05 else 0.025 if t_years < 0.3 else 0.05)
        mag = 10 ** math.floor(math.log10(step))
        step = round(step / mag) * mag
        total_oi = (spot ** -0.2) * (300 if t_years < 0.02 else 3000 if t_years < 0.1 else 9000) * rng.uniform(0.6, 1.4) * 60
        k = math.floor(fwd * (1 - width) / step) * step
        while k <= fwd * (1 + width):
            if k > 0:
                x = math.log(k / fwd)
                iv = max(15.0, atm + skew * x + curv * x * x)
                w = math.exp(-(x / 0.18) ** 2) * (1.6 if (k / step) % 4 == 0 else 1.0)
                for typ in ("C", "P"):
                    bias = 1.3 if (typ == "C") == (x > 0) else 0.6
                    oi = round(total_oi * w * bias * rng.uniform(0.5, 1.5) / 20, 1)
                    vol = round(oi * rng.uniform(0, 0.08), 1)
                    rows.append({"instrument_name": f"{currency}-{_code(exp)}-{int(k)}-{typ}", "open_interest": oi,
                                 "volume": vol, "volume_usd": round(vol * spot, 2), "mark_iv": round(iv, 2),
                                 "underlying_price": round(fwd, 2), "estimated_delivery_price": round(spot, 2),
                                 "creation_timestamp": now_ms, "base_currency": currency, "quote_currency": currency})
            k += step
    return rows


def dvol_data(now_ms: int, level: float, hours: int = 192, seed: int = 3) -> Dict[str, Any]:
    rng = random.Random(f"{seed}:{level}")
    t0 = now_ms - now_ms % 3600_000 - (hours - 1) * 3600_000
    v = level
    data = []
    for i in range(hours):
        o = v
        v = max(20.0, v + rng.gauss(0, 0.8) + (level - v) * 0.05)
        data.append([t0 + i * 3600_000, round(o, 2), round(max(o, v) + 0.3, 2), round(min(o, v) - 0.3, 2), round(v, 2)])
    return {"jsonrpc": "2.0", "result": {"data": data, "continuation": None}}


class HlSynth:
    """A tiny synthetic Hyperliquid: prices, whale wallets with positions,
    a trade tape with wallet addresses and a leaderboard."""

    def __init__(self, seed: int = 11, n_wallets: int = 40, prices: Optional[Dict[str, float]] = None) -> None:
        self.rng = random.Random(seed)
        self.prices = dict(prices or DEMO_PRICES)
        self.t = 0.0
        self.wallets: Dict[str, Dict[str, List[float]]] = {}
        self.values: Dict[str, float] = {}
        for i in range(n_wallets):
            a = f"0x{'0' * 30}{i + 1:010x}"
            self.values[a] = min(2.5e8, 2e6 * self.rng.paretovariate(1.1))
            self.wallets[a] = {}
            for _ in range(self.rng.randint(1, 4)):
                self._open(a)
        coins = list(self.prices)
        for j in range(2):                               # market makers: 30 small positions each
            a = f"0x{'f' * 30}{j + 1:010x}"
            self.values[a] = 5e8
            self.wallets[a] = {}
            for k in range(30):
                c = coins[k % len(coins)]
                self.wallets[a][c if k < len(coins) else f"{c}{k}"] = [self.rng.uniform(-50, 50) * 1e5 / self.prices[c],
                                                                        self.prices[c], 3]

    def _open(self, a: str) -> None:
        c = self.rng.choice(list(self.prices))
        usd = self.values[a] * self.rng.uniform(0.5, 4)
        lev = self.rng.choice([3, 5, 10, 20, 25, 40])
        side = 1 if self.rng.random() < 0.55 else -1
        # entry near the current price, never beyond the liquidation price of the new position
        e = max(-0.6 / lev, min(0.6 / lev, self.rng.gauss(0, 0.03)))
        self.wallets[a][c] = [side * usd / self.prices[c], self.prices[c] * (1 + e), lev]

    @staticmethod
    def liq_px(size: float, entry: float, lev: float) -> float:
        return entry * (1 - 1 / lev + 0.005) if size > 0 else entry * (1 + 1 / lev - 0.005)

    def meta(self) -> List[Any]:
        names = list(self.prices)
        return [{"universe": [{"name": c, "szDecimals": 3, "maxLeverage": 40} for c in names]},
                [{"markPx": f"{self.prices[c]:.6g}", "oraclePx": f"{self.prices[c]:.6g}", "openInterest": "1000",
                  "funding": "0.0000125", "dayNtlVlm": f"{1e9 / (i + 1):.1f}", "prevDayPx": f"{self.prices[c]:.6g}"}
                 for i, c in enumerate(names)]]

    def clearinghouse(self, a: str) -> Dict[str, Any]:
        pos = []
        for c, (size, entry, lev) in self.wallets.get(a, {}).items():
            base = c.rstrip("0123456789") or c
            mark = self.prices.get(base, entry)
            liq = self.liq_px(size, entry, lev)
            pos.append({"type": "oneWay", "position": {
                "coin": c, "szi": f"{size:.6f}", "entryPx": f"{entry:.6g}", "positionValue": f"{abs(size) * mark:.2f}",
                "unrealizedPnl": f"{size * (mark - entry):.2f}", "leverage": {"type": "cross", "value": lev},
                "liquidationPx": f"{liq:.6g}", "marginUsed": f"{abs(size) * mark / lev:.2f}"}})
        return {"marginSummary": {"accountValue": f"{self.values.get(a, 0):.2f}"}, "assetPositions": pos,
                "time": 0}

    def leaderboard_json(self) -> bytes:
        rows = [{"ethAddress": a, "accountValue": f"{v:.4f}", "windowPerformances": [["day", {"pnl": "0", "roi": "0", "vlm": "0"}]],
                 "prize": 0, "displayName": None} for a, v in self.values.items()]
        return json.dumps({"leaderboardRows": rows}, indent=2).encode()

    def step(self, dt: float, now_ms: Optional[int] = None) -> List[Dict[str, Any]]:
        """Advance prices and positions; return trades in the WebSocket format."""
        self.t += dt
        t = now_ms if now_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
        for c in self.prices:
            self.prices[c] *= math.exp(self.rng.gauss(0, 0.0004 * math.sqrt(dt)))
        trades = []
        whales = [a for a in self.wallets if not a.startswith("0x" + "f" * 30)]
        for _ in range(self.rng.randint(0, 6)):
            c = self.rng.choice(list(self.prices))
            px = self.prices[c]
            trades.append(self._trade(c, px, 20000 * self.rng.paretovariate(1.4) / px, t, None))
        if self.rng.random() < dt / 8:                   # a whale sends a large market order
            a = self.rng.choice(whales)
            c = self.rng.choice(list(self.prices)[:4])
            px = self.prices[c]
            usd = 300_000 * self.rng.paretovariate(1.3)
            side = "B" if self.rng.random() < 0.5 else "A"
            for i in range(self.rng.randint(1, 6)):
                trades.append(self._trade(c, px * (1 + (0.0002 * i if side == "B" else -0.0002 * i)),
                                          usd / 6 / px, t, a, side))
            delta = (usd / px) * (1 if side == "B" else -1)
            pos = self.wallets[a].get(c)
            if pos is None or (pos[0] > 0) != (pos[0] + delta > 0):      # new position or a flip: entry at this price
                self.wallets[a][c] = [(pos[0] if pos else 0.0) + delta, px, pos[2] if pos else 10]
            else:
                new = pos[0] + delta
                if abs(new) > abs(pos[0]):                               # increase: volume-weighted entry
                    pos[1] = (pos[1] * abs(pos[0]) + px * abs(delta)) / abs(new)
                pos[0] = new
            if abs(self.wallets[a][c][0]) * px < 1000:
                del self.wallets[a][c]
        for a in whales:                                 # positions crossed by the mark price are liquidated
            for c, (size, entry, lev) in list(self.wallets[a].items()):
                mark = self.prices.get(c)
                if mark is not None and (mark <= self.liq_px(size, entry, lev) if size > 0 else mark >= self.liq_px(size, entry, lev)):
                    del self.wallets[a][c]
        if self.rng.random() < dt / 30:                  # positions drift between polls
            a = self.rng.choice(whales)
            if self.wallets[a] and self.rng.random() < 0.4:
                self.wallets[a].pop(self.rng.choice(list(self.wallets[a])))
            else:
                self._open(a)
        return trades

    def _trade(self, coin: str, px: float, sz: float, t: int, taker: Optional[str], side: Optional[str] = None) -> Dict[str, Any]:
        side = side or ("B" if self.rng.random() < 0.5 else "A")
        other = f"0x{self.rng.getrandbits(160):040x}"
        taker = taker or f"0x{self.rng.getrandbits(160):040x}"
        users = [taker, other] if side == "B" else [other, taker]
        return {"coin": coin, "side": side, "px": f"{px:.6g}", "sz": f"{sz:.5f}", "time": t, "tid": self.rng.getrandbits(48),
                "hash": "0x" + "0" * 64, "users": users}


def premium_paths(now_ms: int, minutes: int, coins: List[str], seed: int = 5) -> List[Tuple[str, int, float]]:
    rng = random.Random(seed)
    out = []
    t0 = now_ms - now_ms % 60_000 - minutes * 60_000
    for c in coins:
        cb, kr = 0.02, 1.2
        for i in range(minutes + 1):
            cb += (0.01 - cb) * 0.02 + rng.gauss(0, 0.006)
            kr += (1.0 - kr) * 0.01 + rng.gauss(0, 0.02)
            t = t0 + i * 60_000
            out += [(f"prem.cb.{c}", t, cb), (f"prem.cbadj.{c}", t, cb - 0.1), (f"prem.kr.{c}", t, kr)]
    return out


def fng_history(now_ms: int, days: int = 31, seed: int = 9) -> List[Tuple[int, int, str]]:
    rng = random.Random(seed)
    v = 45.0
    out = []
    d0 = now_ms - now_ms % 86400_000
    for i in range(days - 1, -1, -1):
        v = min(95, max(5, v + rng.gauss(0, 6)))
        n = int(round(v))
        cls = ("Extreme Fear" if n < 25 else "Fear" if n < 46 else "Neutral" if n < 55 else "Greed" if n < 76 else "Extreme Greed")
        out.append((d0 - i * 86400_000, n, cls))
    return out


def calendar_rows(now_ms: int) -> List[Dict[str, Any]]:
    base = now_ms - now_ms % 3600_000
    items = [(-26, "CPI m/m", "High"), (-3, "Unemployment Claims", "Medium"), (2, "Core PPI m/m", "High"),
             (5, "FOMC Member Speaks", "Medium"), (26, "Retail Sales m/m", "High"), (50, "FOMC Statement", "High"),
             (50.5, "FOMC Press Conference", "High"), (74, "Existing Home Sales", "Medium"), (98, "Non-Farm Employment Change", "High")]
    out = []
    for h, title, imp in items:
        t = datetime.fromtimestamp((base + h * 3600_000) / 1000, timezone(timedelta(hours=-5)))
        out.append({"title": f"DEMO: {title}", "country": "USD", "date": t.isoformat(), "impact": imp,
                    "forecast": "0.2%", "previous": "0.3%"})
    out.append({"title": "DEMO: ECB Press Conference", "country": "EUR",
                "date": datetime.fromtimestamp((base + 30 * 3600_000) / 1000, timezone.utc).isoformat(), "impact": "High",
                "forecast": "", "previous": ""})
    return out
