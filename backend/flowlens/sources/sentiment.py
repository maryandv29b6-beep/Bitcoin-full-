"""Crypto Fear & Greed index (alternative.me) and the economic calendar
(Forex Factory weekly export at nfs.faireconomy.media)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

if TYPE_CHECKING:  # pragma: no cover
    from . import ExtSources

IMPACT_RANK = {"Holiday": 0, "Non-Economic": 0, "Low": 1, "Medium": 2, "High": 3}


def parse_fng(d: Any) -> List[Tuple[int, int, str]]:
    """-> [(t_ms, value 0..100, classification)] ascending by time."""
    out = []
    for x in (d or {}).get("data") or []:
        try:
            out.append((int(x["timestamp"]) * 1000, int(x["value"]), str(x.get("value_classification") or "")))
        except (TypeError, ValueError, KeyError):
            continue
    out.sort()
    return out


def parse_calendar(rows: Any, countries: List[str], min_impact: str) -> List[Dict[str, Any]]:
    need = IMPACT_RANK.get(min_impact, 3)
    allowed = {c.upper() for c in countries or []}
    out = []
    for x in rows if isinstance(rows, list) else []:
        if not isinstance(x, dict):
            continue
        if allowed and str(x.get("country", "")).upper() not in allowed:
            continue
        if IMPACT_RANK.get(str(x.get("impact")), 0) < need:
            continue
        try:
            t = datetime.fromisoformat(str(x["date"]))
        except (KeyError, ValueError):
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        out.append({"t": int(t.timestamp() * 1000), "title": str(x.get("title") or ""), "country": x.get("country"),
                    "impact": x.get("impact"), "forecast": x.get("forecast") or None,
                    "previous": x.get("previous") or None})
    out.sort(key=lambda e: e["t"])
    return out


class FngSource:
    def __init__(self, ext: "ExtSources") -> None:
        self.ext = ext
        self.st = ext.state("fng", ext.cfg.fng_poll_s, "alternative.me, обновляется раз в сутки")
        self.history: List[Tuple[int, int, str]] = []

    def view(self) -> Optional[Dict[str, Any]]:
        if not self.history:
            return None
        t, v, c = self.history[-1]

        def ago(days: int) -> Optional[int]:
            target = t - days * 86400_000
            best = None
            for tt, vv, _ in self.history:
                if tt <= target + 3600_000:
                    best = vv
            return best

        return {"t": t, "value": v, "class": c, "d1": ago(1), "d7": ago(7), "d30": ago(30),
                "history": [[tt, vv] for tt, vv, _ in self.history[-31:]], "demo": self.ext.cfg.demo}

    def set_history(self, rows: List[Tuple[int, int, str]]) -> None:
        self.history = rows
        self.ext.put_series([("fng", t, float(v)) for t, v, _ in rows])

    async def poll(self) -> None:
        d = await self.ext.rest("alternative", self.ext.cfg.fng_url, 60).get("", {"limit": "31"})
        rows = parse_fng(d)
        if not rows:
            raise ValueError("пустой ответ")
        self.set_history(rows)

    async def run(self) -> None:
        await self.ext.every(self.st, self.poll, self.ext.cfg.fng_poll_s, retry_s=300)


class CalendarSource:
    def __init__(self, ext: "ExtSources") -> None:
        self.ext = ext
        cfg = ext.cfg
        self.st = ext.state("calendar", cfg.calendar_poll_s,
                            f"Forex Factory, неделя; страны {','.join(cfg.calendar_countries) or 'все'}, важность от {cfg.calendar_min_impact}")
        self.events: List[Dict[str, Any]] = []
        self.cached_at: Optional[int] = None

    def view(self, now: int) -> Dict[str, Any]:
        upcoming = [e for e in self.events if e["t"] >= now - 2 * 3600_000]
        nxt = next((e for e in self.events if e["t"] >= now), None)
        nxt_high = next((e for e in self.events if e["t"] >= now and e["impact"] == "High"), None)
        return {"events": upcoming[:40], "next": nxt, "next_high": nxt_high, "week_total": len(self.events),
                "cached_at": self.cached_at,
                "countries": self.ext.cfg.calendar_countries, "min_impact": self.ext.cfg.calendar_min_impact,
                "demo": self.ext.cfg.demo, "timezone": "UTC (ms)"}

    async def poll(self) -> None:
        rows = await self.ext.rest("calendar", self.ext.cfg.calendar_url, 30).get("")
        if not isinstance(rows, list):
            raise ValueError("неожиданный формат календаря")
        self.events = parse_calendar(rows, self.ext.cfg.calendar_countries, self.ext.cfg.calendar_min_impact)
        self.cached_at = None
        try:
            self.ext.storage.set_setting("cache:calendar", {"t": self.ext.now(), "rows": rows})
        except Exception:  # pragma: no cover
            pass

    def load_cache(self) -> None:
        """The export is rate limited (HTTP 429 on frequent restarts): start from the last copy."""
        try:
            c = self.ext.storage.get_setting("cache:calendar")
        except Exception:  # pragma: no cover
            c = None
        if c and self.ext.now() - int(c.get("t", 0)) < 7 * 86400_000:
            self.events = parse_calendar(c.get("rows") or [], self.ext.cfg.calendar_countries, self.ext.cfg.calendar_min_impact)
            self.cached_at = int(c["t"])
            self.st.note_event("загружена сохранённая копия календаря")

    async def run(self) -> None:
        self.load_cache()
        # the export is rate limited: never poll more often than every 10 minutes
        await self.ext.every(self.st, self.poll, max(600.0, self.ext.cfg.calendar_poll_s), retry_s=900)
