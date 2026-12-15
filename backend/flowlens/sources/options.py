"""Options analytics from Deribit public book summaries (our specification).

Input: rows of /public/get_book_summary_by_currency?kind=option, one per option.
Output per expiry: open interest of calls and puts (coins and USD), put/call
ratios, max pain, ATM implied volatility, 25-delta risk reversal and butterfly.

Definitions (documented in docs/FORMULAS.md):
  * expiry          08:00 UTC of the date in the instrument name (Deribit rule)
  * forward F       median `underlying_price` of the expiry's options
  * OI, USD         open interest (contracts = coins) x index price
  * P/C (OI)        put OI / call OI;  P/C (vol) = put 24h volume USD / call 24h volume USD
  * max pain        strike S minimising sum(callOI * max(S-K,0) + putOI * max(K-S,0))
  * ATM IV          mark IV interpolated at K = F in ln K (puts below F, calls above)
  * delta           Black-76 delta on the forward, r = 0, sigma = mark IV, T in years of 365 days
  * RR25            IV(25-delta call) - IV(25-delta put), IVs interpolated in delta
  * BF25            (IV(25d call) + IV(25d put)) / 2 - ATM IV
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from statistics import median
from typing import Any, Dict, Iterable, List, Optional, Tuple

MONTHS = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
NAME_RE = re.compile(r"^([A-Z0-9_]+)-(\d{1,2})([A-Z]{3})(\d{2})-([0-9d.]+)-([CP])$")
YEAR_MS = 365.0 * 86400_000


def parse_name(name: str) -> Optional[Tuple[str, str, int, float, str]]:
    """'BTC-27DEC26-45000-C' -> ('BTC', '27DEC26', expiry_ms, 45000.0, 'C')."""
    m = NAME_RE.match(name or "")
    if not m or m.group(3) not in MONTHS:
        return None
    cur, day, mon, yy, k, typ = m.groups()
    try:
        expiry = datetime(2000 + int(yy), MONTHS[mon], int(day), 8, tzinfo=timezone.utc)
        strike = float(k.replace("d", "."))
    except ValueError:
        return None
    return cur, f"{int(day)}{mon}{yy}", int(expiry.timestamp() * 1000), strike, typ


def ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_delta(fwd: float, strike: float, t_years: float, sigma: float, call: bool) -> Optional[float]:
    if fwd <= 0 or strike <= 0 or t_years <= 0 or sigma <= 0:
        return None
    st = sigma * math.sqrt(t_years)
    d1 = (math.log(fwd / strike) + 0.5 * sigma * sigma * t_years) / st
    n = ncdf(d1)
    return n if call else n - 1.0


def max_pain(strikes: Dict[float, Tuple[float, float]]) -> Optional[float]:
    """strikes: K -> (call OI, put OI). Candidate settlement prices are the strikes."""
    ks = sorted(k for k, (c, p) in strikes.items() if c > 0 or p > 0)
    if not ks:
        return None
    best_k, best = None, math.inf
    for s in ks:
        pay = 0.0
        for k, (c, p) in strikes.items():
            if s > k:
                pay += c * (s - k)
            elif k > s:
                pay += p * (k - s)
        if pay < best - 1e-9:
            best_k, best = s, pay
    return best_k


def _interp(x0: float, y0: float, x1: float, y1: float, x: float) -> float:
    if x1 == x0:
        return y0
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def atm_iv(fwd: float, calls: Dict[float, float], puts: Dict[float, float]) -> Optional[float]:
    """IV at K = F from the out-of-the-money smile (puts below F, calls at/above F)."""
    lo = [(k, v) for k, v in puts.items() if k < fwd and v > 0]
    hi = [(k, v) for k, v in calls.items() if k >= fwd and v > 0]
    if not lo or not hi:
        return None
    k0, v0 = max(lo)
    k1, v1 = min(hi)
    return _interp(math.log(k0), v0, math.log(k1), v1, math.log(fwd))


def iv_at_delta(fwd: float, t_years: float, smile: Dict[float, float], call: bool, target: float = 0.25) -> Optional[float]:
    """Implied vol of the |delta| = target option, interpolated linearly in delta
    between the two out-of-the-money strikes that bracket it."""
    pts = []
    for k, iv in smile.items():
        if iv <= 0 or (call and k < fwd) or (not call and k > fwd):
            continue
        d = bs_delta(fwd, k, t_years, iv / 100.0, call)
        if d is not None:
            pts.append((abs(d), iv))
    pts.sort()                                  # |delta| ascending (far OTM first)
    for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
        if d0 <= target <= d1:
            return _interp(d0, v0, d1, v1, target)
    return None


def analyze(rows: Iterable[Dict[str, Any]], now_ms: int, levels_days: float = 45.0, strike_band: float = 0.3,
            expiry: Optional[str] = None) -> Dict[str, Any]:
    """Full options summary for one currency. `expiry` selects the strike
    distribution returned in `strikes` (default: the nearest Friday expiry)."""
    by_exp: Dict[str, Dict[str, Any]] = {}
    index_px: List[float] = []
    for r in rows:
        p = parse_name(str(r.get("instrument_name", "")))
        if p is None:
            continue
        cur, code, t_exp, k, typ = p
        if t_exp <= now_ms:
            continue
        e = by_exp.setdefault(code, {"code": code, "t": t_exp, "fwd": [], "c_oi": {}, "p_oi": {}, "c_iv": {}, "p_iv": {},
                                     "c_vol": 0.0, "p_vol": 0.0})
        oi = float(r.get("open_interest") or 0.0)
        iv = r.get("mark_iv")
        u = r.get("underlying_price")
        if u:
            e["fwd"].append(float(u))
        if r.get("estimated_delivery_price"):
            index_px.append(float(r["estimated_delivery_price"]))
        vol_usd = float(r.get("volume_usd") or 0.0)
        side = "c" if typ == "C" else "p"
        e[f"{side}_oi"][k] = e[f"{side}_oi"].get(k, 0.0) + oi
        if iv is not None and float(iv) > 0:
            e[f"{side}_iv"][k] = float(iv)
        e[f"{side}_vol"] += vol_usd
    index = median(index_px) if index_px else None
    term: List[Dict[str, Any]] = []
    agg_levels: Dict[float, List[float]] = {}
    tot = {"c_oi": 0.0, "p_oi": 0.0, "c_vol": 0.0, "p_vol": 0.0}
    for code, e in by_exp.items():
        fwd = median(e["fwd"]) if e["fwd"] else index
        t_years = (e["t"] - now_ms) / YEAR_MS
        dte = (e["t"] - now_ms) / 86400_000
        c_oi, p_oi = sum(e["c_oi"].values()), sum(e["p_oi"].values())
        strikes = {k: (e["c_oi"].get(k, 0.0), e["p_oi"].get(k, 0.0)) for k in set(e["c_oi"]) | set(e["p_oi"])}
        a = atm_iv(fwd, e["c_iv"], e["p_iv"]) if fwd else None
        c25 = iv_at_delta(fwd, t_years, e["c_iv"], True) if fwd else None
        p25 = iv_at_delta(fwd, t_years, e["p_iv"], False) if fwd else None
        weekday = datetime.fromtimestamp(e["t"] / 1000, timezone.utc).weekday()
        term.append({
            "expiry": code, "t": e["t"], "dte": round(dte, 3), "friday": weekday == 4, "forward": fwd,
            "calls_oi": c_oi, "puts_oi": p_oi,
            "calls_oi_usd": c_oi * index if index else None, "puts_oi_usd": p_oi * index if index else None,
            "pc_oi": p_oi / c_oi if c_oi > 0 else None,
            "calls_vol_usd": e["c_vol"], "puts_vol_usd": e["p_vol"],
            "pc_vol": e["p_vol"] / e["c_vol"] if e["c_vol"] > 0 else None,
            "max_pain": max_pain(strikes), "atm_iv": a,
            "iv_c25": c25, "iv_p25": p25,
            "rr25": c25 - p25 if (c25 is not None and p25 is not None) else None,
            "bf25": (c25 + p25) / 2 - a if (c25 is not None and p25 is not None and a is not None) else None,
        })
        tot["c_oi"] += c_oi
        tot["p_oi"] += p_oi
        tot["c_vol"] += e["c_vol"]
        tot["p_vol"] += e["p_vol"]
        if dte <= levels_days:
            for k, (c, p) in strikes.items():
                lv = agg_levels.setdefault(k, [0.0, 0.0])
                lv[0] += c
                lv[1] += p
    term.sort(key=lambda x: x["t"])
    # headline tenors
    fridays = [x for x in term if x["friday"] and x["dte"] > 0.25]
    nearest_friday = fridays[0] if fridays else (term[0] if term else None)
    cands = [x for x in term if x["dte"] >= 7] or term
    tenor30 = min(cands, key=lambda x: abs(x["dte"] - 30)) if cands else None
    sel = next((x for x in term if x["expiry"] == expiry), None) or nearest_friday
    strikes_out: List[Dict[str, float]] = []
    if sel is not None:
        e = by_exp[sel["expiry"]]
        f = sel["forward"] or index or 0
        for k in sorted(set(e["c_oi"]) | set(e["p_oi"])):
            if f and abs(k / f - 1) > strike_band:
                continue
            strikes_out.append({"k": k, "c": e["c_oi"].get(k, 0.0), "p": e["p_oi"].get(k, 0.0)})
    top_c = sorted(((k, v[0]) for k, v in agg_levels.items() if v[0] > 0), key=lambda x: -x[1])[:5]
    top_p = sorted(((k, v[1]) for k, v in agg_levels.items() if v[1] > 0), key=lambda x: -x[1])[:5]
    return {
        "index": index, "expiries": term,
        "totals": {"calls_oi": tot["c_oi"], "puts_oi": tot["p_oi"],
                   "calls_oi_usd": tot["c_oi"] * index if index else None,
                   "puts_oi_usd": tot["p_oi"] * index if index else None,
                   "pc_oi": tot["p_oi"] / tot["c_oi"] if tot["c_oi"] > 0 else None,
                   "calls_vol_usd": tot["c_vol"], "puts_vol_usd": tot["p_vol"],
                   "pc_vol": tot["p_vol"] / tot["c_vol"] if tot["c_vol"] > 0 else None},
        "nearest_friday": nearest_friday["expiry"] if nearest_friday else None,
        "tenor30": tenor30["expiry"] if tenor30 else None,
        "selected": sel["expiry"] if sel else None,
        "strikes": strikes_out,
        "levels": {"days": levels_days,
                   "calls": [{"k": k, "oi": v} for k, v in top_c],
                   "puts": [{"k": k, "oi": v} for k, v in top_p],
                   "max_pain": nearest_friday["max_pain"] if nearest_friday else None,
                   "max_pain_expiry": nearest_friday["expiry"] if nearest_friday else None},
    }


def parse_dvol(resp: Dict[str, Any]) -> List[Tuple[int, float]]:
    """get_volatility_index_data -> [(t, close)] ascending."""
    data = ((resp or {}).get("result") or {}).get("data") or []
    out = []
    for row in data:
        try:
            out.append((int(row[0]), float(row[4])))
        except (TypeError, ValueError, IndexError):
            continue
    out.sort()
    return out


def const_maturity(term: List[Dict[str, Any]], key: str, days: float = 30.0, variance: bool = True) -> Optional[float]:
    """Value at a constant maturity: total variance (or linear, for skew measures)
    interpolated between the two expiries that bracket `days`."""
    pts = sorted((x["dte"], x[key]) for x in term if x.get(key) is not None and x["dte"] > 0.5)
    if not pts:
        return None
    below = [p for p in pts if p[0] <= days]
    above = [p for p in pts if p[0] >= days]
    if not below:
        return above[0][1]
    if not above:
        return below[-1][1]
    (d0, v0), (d1, v1) = below[-1], above[0]
    if d1 == d0:
        return v0
    w = (days - d0) / (d1 - d0)
    if variance:
        return math.sqrt(max((1 - w) * v0 * v0 * d0 + w * v1 * v1 * d1, 0.0) / days)
    return v0 + (v1 - v0) * w


def headline(summary: Dict[str, Any]) -> Dict[str, Any]:
    term = summary["expiries"]
    return {"atm_iv_30d": const_maturity(term, "atm_iv"), "rr25_30d": const_maturity(term, "rr25", variance=False),
            "bf25_30d": const_maturity(term, "bf25", variance=False)}


class OptionsSource:
    def __init__(self, ext) -> None:
        self.ext = ext
        self.cfg = ext.cfg
        self.currencies = [c.upper() for c in self.cfg.options_currencies]
        self.st = ext.state("options", self.cfg.options_poll_s, "Deribit: сводка опционов и индекс DVOL")
        self.rows: Dict[str, List[Dict[str, Any]]] = {}
        self.summary: Dict[str, Dict[str, Any]] = {}
        self.dvol: Dict[str, List[Tuple[int, float]]] = {}
        self.t: Dict[str, int] = {}

    def set(self, cur: str, rows: List[Dict[str, Any]], dvol: List[Tuple[int, float]], now: int) -> None:
        s = analyze(rows, now)
        s["headline"] = headline(s)
        self.rows[cur], self.summary[cur], self.dvol[cur], self.t[cur] = rows, s, dvol, now
        m = now - now % 60_000
        series = [(f"opt.dvol.{cur}", t, v) for t, v in dvol[-48:]]
        if dvol:
            series.append((f"opt.dvol.{cur}", m, dvol[-1][1]))
        for key, val in (("pc", s["totals"]["pc_oi"]), ("atm30", s["headline"]["atm_iv_30d"]),
                         ("rr30", s["headline"]["rr25_30d"])):
            if val is not None:
                series.append((f"opt.{key}.{cur}", m, val))
        self.ext.put_series(series)

    def dvol_view(self, cur: str) -> Optional[Dict[str, Any]]:
        d = self.dvol.get(cur) or []
        if not d:
            return None
        t, v = d[-1]
        prev = next((vv for tt, vv in reversed(d) if tt <= t - 24 * 3600_000), None)
        return {"value": v, "t": t, "change_24h": v - prev if prev is not None else None,
                "series": [[tt, vv] for tt, vv in d[-7 * 24:]]}

    def view(self, cur: str, expiry: Optional[str] = None) -> Optional[Dict[str, Any]]:
        if cur not in self.summary:
            return None
        s = self.summary[cur]
        if expiry and expiry != s.get("selected"):
            s = dict(analyze(self.rows[cur], self.t[cur], expiry=expiry), headline=s["headline"])
        return {"currency": cur, "t": self.t[cur], "dvol": self.dvol_view(cur), **s}

    async def poll(self) -> None:
        client = self.ext.rest("deribit", self.cfg.deribit_rest, 600)
        errors = []
        for cur in self.currencies:
            try:
                d = await client.get("/api/v2/public/get_book_summary_by_currency", {"currency": cur, "kind": "option"},
                                     timeout=30)
                rows = (d or {}).get("result") or []
                now = self.ext.now()
                dvol: List[Tuple[int, float]] = []
                try:
                    dvol = parse_dvol(await client.get("/api/v2/public/get_volatility_index_data", {
                        "currency": cur, "start_timestamp": now - 8 * 86400_000, "end_timestamp": now, "resolution": "3600"}))
                except Exception as e:     # DVOL exists only for some currencies
                    errors.append(f"DVOL {cur}: {type(e).__name__}")
                self.set(cur, rows, dvol, now)
            except Exception as e:
                errors.append(f"{cur}: {type(e).__name__}: {e}")
        if errors and len(errors) >= len(self.currencies):
            raise RuntimeError("; ".join(errors))
        for e in errors:
            self.st.note_event(e)

    async def run(self) -> None:
        await self.ext.every(self.st, self.poll, self.cfg.options_poll_s, retry_s=60)
