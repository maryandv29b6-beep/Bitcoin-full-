"""HTTP + WebSocket API of the FlowLens server (our own routes, not exchange URLs).

Every data response carries units, source, time range, validity and the
algorithm version.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import struct
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from aiohttp import WSMsgType, web

from . import __version__
from . import indicators as ind
from .alerts import METRICS, OPS, AlertEngine, Telegram, validate_rule
from .collector import Collector
from .numeric import NOTIONAL_SCALE, SCALE, fmt
from .pipeline import MIN_MS, minute_of
from .screener import Screener, sample_metrics
from .series import (BASE_MS, DEFAULT_PARAMS, TF_MS, aggregate_candles, aggregate_deriv, aggregate_depth,
                     clean, compute_indicators, grid)
from . import liqmap
from .storage import (q_big_orders, q_candles, q_deriv, q_depth, q_ext, q_first, q_footprint, q_heat, q_hl_events,
                      q_hl_trade_sums, q_hl_trades, q_market_liq, q_quality, q_sizes, q_walls)

log = logging.getLogger("flowlens.api")


def jresp(data: Any, status: int = 200) -> web.Response:
    return web.json_response(clean(data), status=status, dumps=lambda o: json.dumps(o, separators=(",", ":")))


def err(msg: str, status: int = 400) -> web.Response:
    return jresp({"error": msg}, status)


class Api:
    def __init__(self, collector: Collector, static_dir: Optional[str]) -> None:
        self.c = collector
        self.storage = collector.storage
        self.static_dir = Path(static_dir) if static_dir else None
        self.screener = Screener(collector)
        self.telegram = Telegram(self.storage, lambda: collector.session)
        self.alerts = AlertEngine(self.storage, self.screener, self.telegram)
        self.clients: set = set()
        self.bucket_cache: Dict[Tuple[str, str], Tuple[int, Dict[str, Any]]] = {}
        collector.listeners.append(self._on_event)
        self.alerts.listeners.append(self._on_event)

    # ---- helpers -------------------------------------------------------------
    def _rt(self, request: web.Request):
        key = request.query.get("inst")
        rt = self.c.runtimes.get(key or "")
        if rt is None or rt.iid < 0:
            raise web.HTTPNotFound(text=json.dumps({"error": f"unknown or not ready instrument {key}"}),
                                   content_type="application/json")
        return rt

    @staticmethod
    def _range(request: web.Request, tf: int) -> Tuple[int, int]:
        now = int(time.time() * 1000)
        t1 = int(request.query.get("to") or now + 1)   # exclusive; includes the forming candle
        t0 = int(request.query.get("from") or t1 - 86400_000)
        if t1 <= t0:
            raise web.HTTPBadRequest(text='{"error":"empty range"}', content_type="application/json")
        if (t1 - t0) / tf > 20000:
            raise web.HTTPBadRequest(text='{"error":"range too large for timeframe"}', content_type="application/json")
        return t0, t1

    @staticmethod
    def _tf(request: web.Request) -> Tuple[str, int]:
        name = request.query.get("tf", "5m")
        if name not in TF_MS:
            raise web.HTTPBadRequest(text='{"error":"bad tf"}', content_type="application/json")
        return name, TF_MS[name]

    @staticmethod
    def _params(request: web.Request) -> Dict[str, Any]:
        raw = request.query.get("params")
        if not raw:
            return {}
        try:
            p = json.loads(raw)
        except ValueError:
            raise web.HTTPBadRequest(text='{"error":"bad params"}', content_type="application/json")
        return {k: v for k, v in p.items() if k in DEFAULT_PARAMS}

    def _availability(self, rt, first: Dict[str, Optional[int]]) -> Dict[str, Any]:
        return {"candles_from": first.get("candles_1m"), "trades_from": first.get("trades"),
                "book_from": first.get("depth_1m"), "heatmap_from": first.get("heatmap_1m"),
                "footprint_from": first.get("footprint_1m"), "deriv_from": first.get("deriv_1m"),
                "note": "История стакана собирается с момента запуска коллектора; биржа не отдаёт её задним числом.",
                "book_source": getattr(rt.adapter, "book_note", "")}

    async def _series(self, rt, tf: int, t0: int, t1: int, params: Dict[str, Any]) -> Dict[str, Any]:
        p = {**DEFAULT_PARAMS, **params}
        warm = max(BASE_MS[p["z_base"]], (int(p["anom_window"]) + 2) * tf,
                   (int(p["macd_slow"]) + int(p["macd_signal"]) + 2) * tf, (int(p["rsi_period"]) * 4) * tf)
        warm = min(warm, 15 * 86400_000)
        w0 = t0 - t0 % tf - warm
        times = grid(w0, t1, tf)
        crow = await self.storage.run(q_candles, rt.iid, w0, t1)
        drow = await self.storage.run(q_depth, rt.iid, w0, t1)
        cur = rt.pipeline.current_depth_row() if rt.pipeline else None
        if cur and w0 <= cur["t"] < t1:
            drow = [r for r in drow if r["t"] != cur["t"]] + [cur]
        dv = None
        if rt.inst.market == "perp":
            dv = aggregate_deriv(await self.storage.run(q_deriv, rt.iid, w0, t1), times, tf)
        c = aggregate_candles(crow, times, tf)
        d = aggregate_depth(drow, times, tf, float(p["book_min_time_cov"]))
        now = int(time.time() * 1000)
        live_index = len(times) - 1 if times and times[-1] <= now < times[-1] + tf else None
        indic = compute_indicators(c, d, dv, tf, p, live_index)
        indic["ext"] = await self._ext_aligned(rt.inst.base, times, tf, w0, t1)
        # trim to the requested view
        k0 = next((i for i, t in enumerate(times) if t >= t0 - t0 % tf), len(times))

        def trim(o: Any) -> Any:
            if isinstance(o, list):
                if len(o) == len(times):
                    return o[k0:]
                return [trim(v) for v in o]   # e.g. belts.items: list of per-belt dicts
            if isinstance(o, dict):
                return {k: trim(v) for k, v in o.items()}
            return o

        peaks = [q for q in indic["anomaly"].pop("peaks") if q["t"] >= times[k0]] if k0 < len(times) else []
        out_c = trim(c)
        out_d = trim({k: v for k, v in d.items() if k != "bands"})
        out_i = trim(indic)
        out_i["anomaly"]["peaks"] = peaks
        return {"t": times[k0:], "candles": out_c, "depth": out_d, "indicators": out_i,
                "live_index": (live_index - k0) if live_index is not None and live_index >= k0 else None}

    async def _ext_aligned(self, base: str, times: List[int], tf: int, t0: int, t1: int) -> Dict[str, Any]:
        """Market-wide series of the base asset on the chart grid (last value of each bucket)."""
        ext = self.c.ext
        out: Dict[str, Any] = {}
        b = (base or "").upper()
        if ext is None or not times:
            return out
        keys = []
        if ext.premiums is not None and b in ext.premiums.coins:
            keys += [("prem_cb", f"prem.cb.{b}"), ("prem_kr", f"prem.kr.{b}")]
        if ext.options is not None and b in ext.options.currencies:
            keys += [("dvol", f"opt.dvol.{b}")]
        idx = {t: i for i, t in enumerate(times)}
        for name, key in keys:
            arr: List[Optional[float]] = [None] * len(times)
            for t, v in await self.storage.run(q_ext, ext.k(key), t0, t1):
                i = idx.get(t - t % tf)
                if i is not None:
                    arr[i] = v
            if any(v is not None for v in arr):
                out[name] = arr
        return out

    # ---- routes ----------------------------------------------------------------
    async def meta(self, request: web.Request) -> web.Response:
        return jresp({"name": "FlowLens", "version": __version__, "algorithm": ind.ALGORITHM_VERSION,
                      "demo": self.c.cfg.demo, "timeframes": list(TF_MS), "bases": list(BASE_MS),
                      "defaults": DEFAULT_PARAMS, "alert_metrics": METRICS, "alert_ops": OPS,
                      "time": int(time.time() * 1000)})

    async def instruments(self, request: web.Request) -> web.Response:
        out = []
        for key, rt in self.c.runtimes.items():
            d = rt.inst.public()
            d["status"] = rt.status()
            d["ready"] = rt.iid >= 0
            d["ticker"] = rt.ticker
            d["last_price"] = rt.pipeline.last_trade.price / SCALE if rt.pipeline and rt.pipeline.last_trade else None
            d["steps"] = {"footprint": fmt(int(rt.meta.get("footprint_step", 0))) if rt.meta else None,
                          "heatmap": fmt(int(rt.meta.get("heatmap_step", 0))) if rt.meta else None}
            d["sync_rules"] = rt.sync.name
            d["last_error"] = rt.errors[-1][1] if rt.errors else None
            out.append(d)
        return jresp({"instruments": out})

    async def chart(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        tf_name, tf = self._tf(request)
        t0, t1 = self._range(request, tf)
        params = self._params(request)
        s = await self._series(rt, tf, t0, t1, params)
        first = await self.storage.run(q_first, rt.iid)
        quality = await self.storage.run(q_quality, rt.iid, t0, t1)
        return jresp({"inst": rt.inst.key, "tf": tf_name, "from": t0, "to": t1, "status": rt.status(),
                      "source": {"exchange": rt.inst.exchange, "market": rt.inst.market, "sync_rules": rt.sync.name,
                                 "demo": rt.inst.is_demo},
                      "units": {"price": rt.inst.quote, "base": rt.inst.base, "quote": rt.inst.quote},
                      "availability": self._availability(rt, first), "quality": quality, **s})

    async def candles(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        tf_name, tf = self._tf(request)
        t0, t1 = self._range(request, tf)
        times = grid(t0, t1, tf)
        c = aggregate_candles(await self.storage.run(q_candles, rt.iid, t0, t1), times, tf)
        return jresp({"inst": rt.inst.key, "tf": tf_name, "from": t0, "to": t1,
                      "units": {"price": rt.inst.quote, "volume": rt.inst.base, "notional": rt.inst.quote},
                      "candles": c})

    async def depth_history(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        tf_name, tf = self._tf(request)
        t0, t1 = self._range(request, tf)
        times = grid(t0, t1, tf)
        d = aggregate_depth(await self.storage.run(q_depth, rt.iid, t0, t1), times, tf,
                            float(self._params(request).get("book_min_time_cov", DEFAULT_PARAMS["book_min_time_cov"])))
        return jresp({"inst": rt.inst.key, "tf": tf_name, "from": t0, "to": t1,
                      "units": {"qty": rt.inst.base, "notional": rt.inst.quote},
                      "bands_definition": "cumulative ranges B_r = bids in [mid*(1-r), mid], A_r = asks in [mid, mid*(1+r)]",
                      "depth": d})

    async def indicators(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        tf_name, tf = self._tf(request)
        t0, t1 = self._range(request, tf)
        s = await self._series(rt, tf, t0, t1, self._params(request))
        names = [x for x in (request.query.get("names") or "").split(",") if x]
        ind_out = s["indicators"]
        if names:
            ind_out = {k: v for k, v in ind_out.items() if k in names or k in ("params", "params_hash", "algorithm", "units")}
        return jresp({"inst": rt.inst.key, "tf": tf_name, "t": s["t"], "live_index": s["live_index"], "indicators": ind_out})

    async def heatmap(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        tf_name, tf = self._tf(request)
        t0, t1 = self._range(request, tf)
        agg = request.query.get("agg", "mean")
        rows = await self.storage.run(q_heat, rt.iid, t0 - t0 % tf, t1)
        cur = rt.pipeline.current_heat_row() if rt.pipeline else None
        if cur is not None and t0 - t0 % tf <= cur["t"] < t1 and not any(r["t"] == cur["t"] for r in rows):
            rows.append({**cur, "step": rt.pipeline.heat_step})
        base_step = int(rt.meta["heatmap_step"])
        k = max(1, int(round(float(request.query.get("step") or 0) * SCALE / base_step))) if request.query.get("step") else 1
        times = grid(t0, t1, tf)
        if not rows:
            return jresp({"inst": rt.inst.key, "tf": tf_name, "t": times, "rows": 0, "step": fmt(base_step * k),
                          "agg": agg, "units": rt.inst.base, "empty": True})
        lo = min(r["origin"] for r in rows) // k
        hi = max((r["origin"] + len(r["bid_mean"]) - 1) for r in rows) // k
        nrows = hi - lo + 1
        # cap the payload: coarsen price buckets if needed
        while nrows * len(times) > 2_500_000:
            k *= 2
            lo = min(r["origin"] for r in rows) // k
            hi = max((r["origin"] + len(r["bid_mean"]) - 1) for r in rows) // k
            nrows = hi - lo + 1
        ncol = len(times)
        col_of = {t: i for i, t in enumerate(times)}
        nan = float("nan")
        bid = [nan] * (ncol * nrows)
        ask = [nan] * (ncol * nrows)
        wsum = [0.0] * (ncol * nrows)
        use_max = agg == "max"
        src_b = "bid_max" if use_max else "bid_mean"
        src_a = "ask_max" if use_max else "ask_mean"
        # first merge price buckets within each minute, then aggregate minutes into columns
        for r in rows:
            ci = col_of.get(r["t"] - r["t"] % tf)
            if ci is None:
                continue
            merged: Dict[int, List[float]] = {}
            o = r["origin"]
            bm, am = r[src_b], r[src_a]
            for j in range(len(bm)):
                vb, va = bm[j], am[j]
                if vb != vb:  # NaN: not covered in this minute
                    continue
                ri = (o + j) // k - lo
                m = merged.get(ri)
                if m is None:
                    merged[ri] = [vb, va]
                else:
                    m[0] += vb
                    m[1] += va
            w = r["samples"]
            base = ci * nrows
            for ri, (vb, va) in merged.items():
                idx = base + ri
                if use_max:
                    cb = bid[idx]
                    bid[idx] = vb if cb != cb or vb > cb else cb
                    ca = ask[idx]
                    ask[idx] = va if ca != ca or va > ca else ca
                else:
                    if wsum[idx] == 0.0:
                        bid[idx] = 0.0
                        ask[idx] = 0.0
                    bid[idx] += vb * w
                    ask[idx] += va * w
                    wsum[idx] += w
        if not use_max:
            for idx in range(len(bid)):
                w = wsum[idx]
                if w:
                    bid[idx] /= w
                    ask[idx] /= w
        b64 = lambda arr: base64.b64encode(struct.pack(f"<{len(arr)}f", *arr)).decode()
        step = base_step * k
        return jresp({"inst": rt.inst.key, "tf": tf_name, "t": times, "agg": agg, "step": fmt(step),
                      "step_value": step / SCALE, "lo_price": lo * step / SCALE, "rows": nrows, "cols": ncol,
                      "units": rt.inst.base, "layout": "column-major: index = col*rows + row, row 0 = lo_price",
                      "bid": b64(bid), "ask": b64(ask),
                      "note": "NaN = цена вне покрытого диапазона стакана или нет данных за интервал",
                      "max_mode": "сумма поминутных максимумов по объединённым бакетам" if use_max and k > 1 else None})

    async def footprint(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        tf_name, tf = self._tf(request)
        t0, t1 = self._range(request, tf)
        base_step = int(rt.meta["footprint_step"])
        req = request.query.get("step")
        k = max(1, int(round(float(req) * SCALE / base_step))) if req else 1
        rows = await self.storage.run(q_footprint, rt.iid, t0 - t0 % tf, t1)
        cols: Dict[int, Dict[int, List[int]]] = {}
        partial: Dict[int, bool] = {}
        for r in rows:
            t = r["t"] - r["t"] % tf
            col = cols.setdefault(t, {})
            partial[t] = partial.get(t, False) or r["partial"]
            for idx, bq, sq, bn, sn in r["rows"]:
                b = col.setdefault(idx // k, [0, 0, 0, 0])
                b[0] += bq; b[1] += sq; b[2] += bn; b[3] += sn
        step = base_step * k
        out = []
        for t in sorted(cols):
            out.append({"t": t, "partial": partial[t],
                        "rows": [[i * step / SCALE, v[0] / SCALE, v[1] / SCALE, v[2], v[3]] for i, v in sorted(cols[t].items())]})
        return jresp({"inst": rt.inst.key, "tf": tf_name, "step": fmt(step), "step_value": step / SCALE,
                      "base_step": fmt(base_step), "units": {"qty": rt.inst.base, "count": "trades"},
                      "row_format": ["price_lo", "buy_qty", "sell_qty", "buy_trades", "sell_trades"],
                      "note": "Кол-во сделок — исполнения по данным биржи (у Binance: l-f+1 агрегированной записи).",
                      "candles": out})

    async def profile(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        now = int(time.time() * 1000)
        t1 = int(request.query.get("to") or now + MIN_MS)
        t0 = int(request.query.get("from") or t1 - 86400_000)
        base_step = int(rt.meta["footprint_step"])
        req = request.query.get("step")
        k = max(1, int(round(float(req) * SCALE / base_step))) if req else 1
        share = float(request.query.get("va", 0.7))
        rows = await self.storage.run(q_footprint, rt.iid, t0, t1)
        acc: Dict[int, List[int]] = {}
        partial = False
        for r in rows:
            partial |= r["partial"]
            for idx, bq, sq, bn, sn in r["rows"]:
                b = acc.setdefault(idx // k, [0, 0])
                b[0] += bq
                b[1] += sq
        step = base_step * k
        buckets = sorted(acc.items())
        va = ind.value_area([(i, (v[0] + v[1]) / SCALE) for i, v in buckets], share)
        return jresp({"inst": rt.inst.key, "from": t0, "to": t1, "step": fmt(step), "step_value": step / SCALE,
                      "units": rt.inst.base, "partial": partial, "minutes": len(rows),
                      "buckets": [[i * step / SCALE, v[0] / SCALE, v[1] / SCALE] for i, v in buckets],
                      "poc": va["poc"] * step / SCALE if va else None,
                      "val": va["val"] * step / SCALE if va else None,
                      "vah": (va["vah"] + 1) * step / SCALE if va else None,
                      "va_share": va["share"] if va else None,
                      "algorithm": "POC = max bucket (tie: lower price); VA: expand from POC adding the larger neighbour, tie adds both"})

    async def big_orders(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        now = int(time.time() * 1000)
        t1 = int(request.query.get("to") or now + 1)
        t0 = int(request.query.get("from") or t1 - 86400_000)
        mn = float(request.query.get("min") or 0)
        rows = await self.storage.run(q_big_orders, rt.iid, t0, t1, mn)
        seen = {(r["t"], r["side"]) for r in rows}
        if rt.pipeline is not None:
            for r in list(rt.pipeline.big.recent):
                if t0 <= r["t"] < t1 and r["notional"] >= mn and (r["t"], r["side"]) not in seen:
                    rows.append({k: r[k] for k in ("t", "side", "price", "p_min", "p_max", "qty", "notional", "fills")})
            rows.sort(key=lambda r: r["t"])
        thr = rt.pipeline.big.min_notional if rt.pipeline else None
        return jresp({"inst": rt.inst.key, "from": t0, "to": t1, "min_stored": thr,
                      "units": {"price": rt.inst.quote, "qty": rt.inst.base, "notional": rt.inst.quote},
                      "definition": "fills with the same exchange trade time and aggressor side grouped into one taker order",
                      "orders": rows})

    async def walls(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        now = int(time.time() * 1000)
        t1 = int(request.query.get("to") or now + 1)
        t0 = int(request.query.get("from") or t1 - 86400_000)
        mn = float(request.query.get("min") or 0)
        rows = await self.storage.run(q_walls, rt.iid, t0, t1, mn)
        seen = {(r["side"], r["price_lo"], r["t_start"]) for r in rows}
        active = []
        if rt.pipeline is not None:
            for r in list(rt.pipeline.walls.recent):
                k = (r["side"], r["price_lo"], r["t_start"])
                if r["t_end"] >= t0 and r["t_start"] < t1 and r["max_notional"] >= mn and k not in seen:
                    rows.append(r)
                    seen.add(k)
            active = [w for w in rt.pipeline.walls.active_walls(now) if w["max_notional"] >= mn]
        rows.sort(key=lambda r: r["t_start"])
        thr = rt.pipeline.walls.threshold if rt.pipeline else None
        return jresp({"inst": rt.inst.key, "from": t0, "to": t1, "threshold_now": thr,
                      "min_floor": rt.pipeline.walls.min_notional if rt.pipeline else None,
                      "units": {"price": rt.inst.quote, "notional": rt.inst.quote},
                      "definition": "heatmap bucket with resting notional >= max(floor, 5 x median bucket); ends below 60 %",
                      "walls": rows, "active": active})

    async def context(self, request: web.Request) -> web.Response:
        """Market context for the base asset of an instrument, from the collected instruments."""
        rt = self._rt(request)
        base = rt.inst.base
        same = [r for r in self.c.runtimes.values() if r.inst.base == base and r.iid >= 0 and r.pipeline is not None]
        now = int(time.time() * 1000)
        spot_px: Dict[str, float] = {}
        for r in same:
            if r.inst.market == "spot" and r.pipeline.last_trade is not None:
                spot_px[r.inst.exchange] = r.pipeline.last_trade.price / SCALE
        any_spot = next(iter(spot_px.values()), None)
        perps = []
        liq = {"1h": [0.0, 0.0], "24h": [0.0, 0.0]}
        liq_sources = []
        for r in same:
            if r.inst.market != "perp":
                continue
            ds = r.deriv_state
            rows = await self.storage.run(q_deriv, r.iid, now - 25 * 3600_000, now + 60_000)
            if r.pipeline is not None:
                live = {d["t"]: d for d in (r.pipeline.deriv[m].row() for m in r.pipeline.deriv)}
                rows = [x for x in rows if x["t"] not in live] + list(live.values())
                rows.sort(key=lambda x: x["t"])
            oi_now = ds.open_interest

            def oi_at(t: int):
                best = None
                for x in rows:
                    if x["oi"] is not None and x["t"] <= t:
                        best = x["oi"]
                return best

            oi_1h, oi_24h = oi_at(now - 3600_000), oi_at(now - 86400_000)
            for x in rows:
                for key, span in (("1h", 3600_000), ("24h", 86400_000)):
                    if x["t"] >= now - span:
                        liq[key][0] += x.get("liq_long_v") or 0.0
                        liq[key][1] += x.get("liq_short_v") or 0.0
            liq_sources.append(r.inst.key)
            spot = spot_px.get(r.inst.exchange, any_spot)
            mark = ds.mark_price or (r.pipeline.last_trade.price / SCALE if r.pipeline.last_trade else None)
            perps.append({"key": r.inst.key, "exchange": r.inst.exchange, "funding": ds.funding_rate,
                          "next_funding": ds.next_funding_time, "funding_interval_h": ds.funding_interval_h,
                          "mark": mark, "basis_pct": (mark - spot) / spot * 100 if (mark and spot) else None,
                          "basis_vs": next((k for k, v in spot_px.items() if v == spot), None) if spot else None,
                          "oi": oi_now, "oi_value": ds.open_interest_value,
                          "oi_change_1h_pct": (oi_now / oi_1h - 1) * 100 if (oi_now and oi_1h) else None,
                          "oi_change_24h_pct": (oi_now / oi_24h - 1) * 100 if (oi_now and oi_24h) else None,
                          "demo": r.inst.is_demo})
        spots = [{"key": r.inst.key, "exchange": r.inst.exchange, "price": spot_px.get(r.inst.exchange)}
                 for r in same if r.inst.market == "spot"]
        return jresp({"inst": rt.inst.key, "base": base, "quote": rt.inst.quote, "time": now, "perps": perps,
                      "spots": spots,
                      "liquidations": {"1h": {"long": liq["1h"][0], "short": liq["1h"][1]},
                                       "24h": {"long": liq["24h"][0], "short": liq["24h"][1]},
                                       "sources": liq_sources,
                                       "note": "только собираемые фьючерсы; Binance отдаёт не все ликвидации"},
                      "ext": self.c.ext.context(base) if self.c.ext else None,
                      "units": {"funding": "fraction per funding period", "basis": "% of spot", "oi": base,
                                "liquidations": rt.inst.quote, "premiums": "%", "dvol": "annualised vol, %"}})

    async def liquidations(self, request: web.Request) -> web.Response:
        """Market-wide liquidations (all symbols) from the configured exchanges."""
        now = int(time.time() * 1000)
        hours = max(1, min(168, int(request.query.get("hours") or 48)))
        srcs = self.c.liq_sources
        rows = [r for r in await self.storage.run(q_market_liq, now - hours * 3600_000 - 60_000, now + 60_000)
                if r["exchange"] in srcs]
        first = min((r["t"] for r in rows), default=None)
        have_h = (now - first) / 3600_000 if first else 0.0
        windows = {}
        for h in (1, 4, 12, 24, 48):
            if h > hours:
                continue
            lo = now - h * 3600_000
            sel = [r for r in rows if r["t"] >= lo]
            windows[f"{h}h"] = {"long": sum(r["long_usd"] for r in sel), "short": sum(r["short_usd"] for r in sel),
                                "partial": have_h < h}
        hstart = now - now % 3600_000
        hourly = []
        for i in range(hours - 1, -1, -1):
            a = hstart - i * 3600_000
            sel = [r for r in rows if a <= r["t"] < a + 3600_000]
            hourly.append({"t": a, "long": sum(r["long_usd"] for r in sel), "short": sum(r["short_usd"] for r in sel)})
        by_base: Dict[str, List[float]] = {}
        by_ex: Dict[str, List[float]] = {}
        for r in rows:
            if r["t"] < now - 86400_000:
                continue
            b = by_base.setdefault(r["base"], [0.0, 0.0])
            b[0] += r["long_usd"]
            b[1] += r["short_usd"]
            x = by_ex.setdefault(r["exchange"], [0.0, 0.0])
            x[0] += r["long_usd"]
            x[1] += r["short_usd"]
        top = sorted(({"base": k, "long": v[0], "short": v[1]} for k, v in by_base.items()),
                     key=lambda x: -(x["long"] + x["short"]))[:12]
        recent = [{"exchange": e.exchange, "symbol": e.symbol, "base": e.base, "side": e.side, "price": e.price,
                   "notional": e.notional, "t": e.t} for e in list(self.c.market_liq.recent)[-40:]
                  if e.exchange in srcs][::-1]
        return jresp({"time": now, "hours": hours, "history_hours": round(have_h, 2), "windows": windows,
                      "hourly": hourly, "top24h": top,
                      "by_exchange24h": {k: {"long": v[0], "short": v[1]} for k, v in by_ex.items()},
                      "recent": recent, "feeds": self.c.liq_feeds.status() if self.c.liq_feeds else {},
                      "demo": self.c.cfg.demo, "units": "USD (quote currency)",
                      "side": "long = a long position was liquidated, short = a short position was liquidated"})

    def _perp_for(self, rt):
        if rt.inst.market == "perp":
            return rt
        cands = [r for r in self.c.runtimes.values()
                 if r.inst.market == "perp" and r.inst.base == rt.inst.base and r.iid >= 0 and r.pipeline is not None]
        cands.sort(key=lambda r: r.inst.exchange != rt.inst.exchange)
        return cands[0] if cands else None

    async def liqmap_route(self, request: web.Request) -> web.Response:
        rt = self._rt(request)
        perp = self._perp_for(rt)
        cfg = self.c.cfg
        assumptions = {"leverages": cfg.liqmap_leverages, "mmr": cfg.liqmap_mmr, "days": cfg.liqmap_days,
                       "model": "new OI opens equal long and short notional at the minute close; split by leverage tiers; "
                                "falling OI shrinks all open levels proportionally; a level is removed when price reaches it"}
        if perp is None:
            return jresp({"available": False, "reason": f"нет собираемого фьючерса на {rt.inst.base}",
                          "assumptions": assumptions})
        now = int(time.time() * 1000)
        t0 = now - int(cfg.liqmap_days * 86400_000)
        drows = await self.storage.run(q_deriv, perp.iid, t0, now + 60_000)
        live = {d["t"]: d for d in (perp.pipeline.deriv[m].row() for m in list(perp.pipeline.deriv))}
        merged = {r["t"]: r for r in drows}
        for t, d in live.items():
            if d.get("oi") is not None:
                merged[t] = d
        oi_pts = sorted((t, r["oi"]) for t, r in merged.items() if r.get("oi") is not None)
        crows = await self.storage.run(q_candles, perp.iid, t0, now + 60_000)
        candles = [(r["t"], r["h"] / SCALE, r["l"] / SCALE, r["c"] / SCALE) for r in crows if r["o"] is not None]
        if not oi_pts or not candles:
            return jresp({"available": False, "reason": "мало данных: нужна история открытого интереса и свечей",
                          "source": perp.inst.key, "assumptions": assumptions})
        price = perp.pipeline.last_trade.price / SCALE if perp.pipeline.last_trade else candles[-1][3]
        view_from = int(request.query.get("from") or t0)
        res = liqmap.build(oi_pts, candles, cfg.liqmap_leverages, cfg.liqmap_mmr, t_from=view_from)
        summ = liqmap.summarize(res["entries"], price)
        return jresp({"available": True, "estimate": True, "source": perp.inst.key, "price": price, "time": now,
                      "history_from": oi_pts[0][0], "oi_points": len(oi_pts), "assumptions": assumptions,
                      "units": {"notional": perp.inst.quote, "price": perp.inst.quote}, **summ})

    # ---- market-wide sources ---------------------------------------------------------------
    def _ext_off(self, name: str) -> Optional[web.Response]:
        ext = self.c.ext
        if ext is None or getattr(ext, name) is None:
            return jresp({"available": False, "reason": "источник выключен в настройках (ext_sources)", "demo": self.c.cfg.demo})
        return None

    async def options_route(self, request: web.Request) -> web.Response:
        off = self._ext_off("options")
        if off:
            return off
        src = self.c.ext.options
        cur = (request.query.get("currency") or (src.currencies[0] if src.currencies else "BTC")).upper()
        st = self.c.ext.states["options"].as_dict()
        v = src.view(cur, request.query.get("expiry") or None)
        if v is None:
            return jresp({"available": False, "currency": cur, "currencies": src.currencies, "status": st,
                          "reason": st["last_error"] or "данные ещё не получены", "demo": self.c.cfg.demo})
        return jresp({"available": True, "currencies": src.currencies, "status": st, "demo": self.c.cfg.demo,
                      "source": "demo" if self.c.cfg.demo else "deribit", **v,
                      "units": {"oi": f"{cur} (contracts)", "usd": "USD = OI x index price", "iv": "% annualised",
                                "rr25": "vol points", "price": "USD"},
                      "definitions": {"pc_oi": "put OI / call OI", "pc_vol": "put 24h volume / call 24h volume (USD)",
                                      "max_pain": "strike minimising the payout to option holders at expiry",
                                      "atm_iv": "mark IV interpolated at the forward",
                                      "rr25": "IV of the 25-delta call minus IV of the 25-delta put (Black-76 delta)",
                                      "bf25": "average of the 25-delta IVs minus ATM IV",
                                      "x_30d": "constant 30-day maturity: total variance (IV) or linear (RR, BF) between expiries"}})

    async def whales_route(self, request: web.Request) -> web.Response:
        off = self._ext_off("hl")
        if off:
            return off
        ext, cfg = self.c.ext, self.c.cfg
        hl = ext.hl
        coin = (request.query.get("coin") or "").upper() or None
        try:
            min_usd = float(request.query.get("min") or cfg.hl_big_trade_usd)
        except ValueError:
            min_usd = float(cfg.hl_big_trade_usd)
        hours = max(1, min(168, int(request.query.get("hours") or 24)))
        now = int(time.time() * 1000)
        t0 = now - hours * 3600_000
        trades = await self.storage.run(q_hl_trades, ext.src, t0, now + 60_000, min_usd, coin, 200)
        sums = await self.storage.run(q_hl_trade_sums, ext.src, t0, now + 60_000, min_usd, coin)
        events = await self.storage.run(q_hl_events, ext.src, t0, now + 60_000, coin, 100)
        st = {k: ext.states[k].as_dict() for k in ("hl_trades", "hl_positions", "hl_leaderboard", "hl_meta") if k in ext.states}
        return jresp({"available": True, "time": now, "hours": hours, "coin": coin, "min_usd": min_usd,
                      "demo": cfg.demo, "source": ext.src, "status": st, **hl.view(coin),
                      "trades": trades, "trade_sums": sums, "events": events,
                      "params": {"big_trade_usd": cfg.hl_big_trade_usd, "whale_min_usd": cfg.hl_whale_min_usd,
                                 "near_liq_pct": cfg.hl_near_liq_pct, "event_usd": cfg.hl_event_usd,
                                 "mm_positions": cfg.hl_mm_positions, "poll_rps": cfg.hl_poll_rps},
                      "notes": ["Крупная сделка: заявка тейкера, собранная из исполнений с одним временем и кошельком.",
                                "Позиции: крупнейшие счета leaderboard и тейкеры крупных сделок; опрос по кругу.",
                                "События позиций обнаруживаются при опросе: время — момент обнаружения.",
                                f"Счета с более чем {cfg.hl_mm_positions} позициями считаются маркет-мейкерами и исключены."]})

    async def overview_route(self, request: web.Request) -> web.Response:
        ext = self.c.ext
        now = int(time.time() * 1000)
        if ext is None:
            return jresp({"time": now, "available": False})
        out: Dict[str, Any] = {"time": now, "available": True, "demo": self.c.cfg.demo, "status": ext.status()}
        if ext.premiums is not None:
            series: Dict[str, List[List[float]]] = {}
            for c in ext.premiums.coins:
                for name in ("cb", "cbadj", "kr"):
                    rows = await self.storage.run(q_ext, ext.k(f"prem.{name}.{c}"), now - 24 * 3600_000, now + 60_000)
                    b: Dict[int, float] = {}
                    for t, v in rows:                     # 5-minute closes for sparklines
                        b[t - t % 300_000] = v
                    series[f"{name}.{c}"] = [[t, v] for t, v in sorted(b.items())]
            out["premiums"] = {"coins": ext.premiums.coins, "current": ext.premiums.current, "series": series,
                               "ref": ext.premiums.ref_name}
        if ext.fng is not None:
            out["fng"] = ext.fng.view()
        if ext.calendar is not None:
            out["calendar"] = ext.calendar.view(now)
        return jresp(out)

    async def depth_agg(self, request: web.Request) -> web.Response:
        """Current book depth around mid by exchange and market for the base asset of an instrument."""
        rt = self._rt(request)
        base = rt.inst.base
        bands = [r * 100 for r in rt.pipeline.bands] if rt.pipeline else []
        rows = []
        for r in self.c.runtimes.values():
            if r.inst.base != base or r.pipeline is None:
                continue
            s = r.pipeline.last_sample
            st = r.status()
            if s is None or st not in ("LIVE", "DEMO"):
                rows.append({"key": r.inst.key, "exchange": r.inst.exchange, "market": r.inst.market, "status": st,
                             "available": False})
                continue
            rows.append({"key": r.inst.key, "exchange": r.inst.exchange, "market": r.inst.market, "status": st,
                         "available": True, "mid": s.mid / SCALE, "spread_bps": (s.best_ask - s.best_bid) / s.mid * 1e4,
                         "bids": [b[1] / NOTIONAL_SCALE for b in s.bids], "asks": [a[1] / NOTIONAL_SCALE for a in s.asks],
                         "cov_bid": [b[2] for b in s.bids], "cov_ask": [a[2] for a in s.asks]})
        totals = {}
        for name, sel in (("all", lambda x: True), ("perp", lambda x: x["market"] == "perp"),
                          ("spot", lambda x: x["market"] == "spot")):
            rs = [x for x in rows if x["available"] and sel(x)]
            if not rs:
                continue
            tb = [sum(x["bids"][k] for x in rs) for k in range(len(bands))]
            ta = [sum(x["asks"][k] for x in rs) for k in range(len(bands))]
            partial = [any(min(x["cov_bid"][k], x["cov_ask"][k]) < 0.9 for x in rs) for k in range(len(bands))]
            totals[name] = {"bids": tb, "asks": ta, "partial": partial, "n": len(rs),
                            "imbalance": [(b - a) / (b + a) if (b + a) > 0 else None for b, a in zip(tb, ta)]}
        return jresp({"base": base, "time": int(time.time() * 1000), "bands_pct": bands, "rows": rows, "totals": totals,
                      "units": "quote currency (USDT-like), cumulative from mid",
                      "note": "только инструменты, которые собирает FlowLens; покрытие < 90 % — нижняя оценка"})

    async def screener_route(self, request: web.Request) -> web.Response:
        return jresp({"rows": await self.screener.rows(), "time": int(time.time() * 1000),
                      "units": "quote currency of each instrument; spread in bps; dynamics in percentage points",
                      "disclaimer": "Исследовательские фильтры, не торговые рекомендации."})

    async def health(self, request: web.Request) -> web.Response:
        h = self.c.health()
        h["db_rows"] = await self.storage.run(q_sizes)
        h["ws_clients"] = len(self.clients)
        try:
            h["db_size_mb"] = round(Path(self.storage.path).stat().st_size / 1e6, 2)
        except OSError:
            h["db_size_mb"] = None
        return jresp(h)

    async def get_setting(self, request: web.Request) -> web.Response:
        key = request.match_info["key"]
        if key == "telegram":
            return err("use /api/telegram", 403)
        return jresp({"key": key, "value": self.storage.get_setting("ui:" + key)})

    async def put_setting(self, request: web.Request) -> web.Response:
        key = request.match_info["key"]
        if key == "telegram":
            return err("use /api/telegram", 403)
        body = await request.json()
        self.storage.set_setting("ui:" + key, body.get("value"))
        return jresp({"ok": True})

    async def alerts_list(self, request: web.Request) -> web.Response:
        return jresp({"rules": self.storage.alert_rules(), "metrics": METRICS, "ops": OPS})

    async def alerts_create(self, request: web.Request) -> web.Response:
        body = await request.json()
        inst = body.get("instrument")
        if inst not in self.c.runtimes:
            return err("unknown instrument")
        try:
            rule = validate_rule(body.get("rule") or {})
        except (ValueError, TypeError, KeyError) as e:
            return err(str(e))
        rid = self.storage.add_alert_rule(inst, rule)
        return jresp({"id": rid, "rule": rule})

    async def alerts_patch(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.storage.update_alert_rule(int(request.match_info["id"]), enabled=bool(body.get("enabled")))
        return jresp({"ok": True})

    async def alerts_delete(self, request: web.Request) -> web.Response:
        self.storage.delete_alert_rule(int(request.match_info["id"]))
        return jresp({"ok": True})

    async def alerts_log(self, request: web.Request) -> web.Response:
        return jresp({"log": self.storage.alert_log(int(request.query.get("limit", 200)))})

    async def telegram_get(self, request: web.Request) -> web.Response:
        return jresp(self.telegram.public_config())

    async def telegram_put(self, request: web.Request) -> web.Response:
        body = await request.json()
        cur = self.telegram.config()
        if body.get("token"):
            cur["token"] = str(body["token"]).strip()
        if "chat_id" in body:
            cur["chat_id"] = str(body["chat_id"]).strip()
        if "enabled" in body:
            cur["enabled"] = bool(body["enabled"])
        self.storage.set_setting("telegram", cur)
        return jresp(self.telegram.public_config())

    async def telegram_test(self, request: web.Request) -> web.Response:
        res = await self.telegram.send("FlowLens: тестовое сообщение")
        return jresp({"result": res})

    # ---- live stream ---------------------------------------------------------------
    def _on_event(self, kind: str, data: Dict[str, Any]) -> None:
        msg = json.dumps({"type": kind, **data})
        for ws in list(self.clients):
            sub = getattr(ws, "_flowlens_sub", None)
            if kind == "bar_closed" and (not sub or sub.get("inst") != data.get("inst")):
                continue
            asyncio.ensure_future(self._send(ws, msg))

    async def _send(self, ws: web.WebSocketResponse, msg: str) -> None:
        try:
            await ws.send_str(msg)
        except Exception:
            self.clients.discard(ws)

    def _live_candle(self, rt, tf_name: str) -> Optional[Dict[str, Any]]:
        p = rt.pipeline
        if p is None:
            return None
        tf = TF_MS[tf_name]
        now = int(time.time() * 1000)
        b0 = now - now % tf
        mins = [p.candles[m] for m in sorted(p.candles) if m >= b0]
        cache_key = (rt.inst.key, tf_name)
        older = None
        if tf > MIN_MS and (not mins or mins[0].t > b0):
            cached = self.bucket_cache.get(cache_key)
            if cached and cached[0] == b0:
                older = cached[1]
        if not mins and older is None:
            return None
        o = h = l = c = None
        qb = qs = vb = vs = 0.0
        nb = ns = 0
        complete = True
        if older:
            o, h, l, c = older["o"], older["h"], older["l"], older["c"]
            qb, qs, vb, vs = older["q_buy"], older["q_sell"], older["v_buy"], older["v_sell"]
            nb, ns = older["n_buy"], older["n_sell"]
            complete = older["complete"]
        for m in mins:
            if m.n_rec == 0:
                continue
            if o is None:
                o, h, l = m.o / SCALE, m.h / SCALE, m.l / SCALE
            h = max(h, m.h / SCALE)
            l = min(l, m.l / SCALE)
            c = m.c / SCALE
            qb += m.q_buy / NOTIONAL_SCALE
            qs += m.q_sell / NOTIONAL_SCALE
            vb += m.v_buy / SCALE
            vs += m.v_sell / SCALE
            if nb is not None:
                nb += m.n_buy
                ns += m.n_sell
            complete &= m.complete and m.gap_count == 0
        if o is None:
            return None
        return {"t": b0, "o": o, "h": h, "l": l, "c": c, "q_buy": qb, "q_sell": qs, "v_buy": vb, "v_sell": vs,
                "n_buy": nb, "n_sell": ns, "complete_so_far": complete, "provisional": True}

    async def _refresh_bucket_cache(self, rt, tf_name: str) -> None:
        tf = TF_MS[tf_name]
        if tf <= MIN_MS or rt.pipeline is None:
            return
        now = int(time.time() * 1000)
        b0 = now - now % tf
        mem0 = min(rt.pipeline.candles) if rt.pipeline.candles else now
        if mem0 <= b0:
            return
        rows = await self.storage.run(q_candles, rt.iid, b0, mem0)
        if not rows:
            return
        c = aggregate_candles(rows, [b0], tf)
        self.bucket_cache[(rt.inst.key, tf_name)] = (b0, {k: c[k][0] for k in ("o", "h", "l", "c", "q_buy", "q_sell", "v_buy", "v_sell", "n_buy", "n_sell")} | {"complete": False})

    async def stream(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        self.clients.add(ws)
        ws._flowlens_sub = None  # type: ignore[attr-defined]
        pusher = asyncio.ensure_future(self._push_loop(ws))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                if data.get("op") == "sub":
                    inst = data.get("inst")
                    tf = data.get("tf", "5m")
                    if inst in self.c.runtimes and tf in TF_MS:
                        # one subscription per connection: a new one replaces the old one
                        ws._flowlens_sub = {"inst": inst, "tf": tf}  # type: ignore[attr-defined]
                        await self._refresh_bucket_cache(self.c.runtimes[inst], tf)
                        await ws.send_str(json.dumps({"type": "subscribed", "inst": inst, "tf": tf}))
                    else:
                        await ws.send_str(json.dumps({"type": "error", "error": "bad subscription"}))
                elif data.get("op") == "unsub":
                    ws._flowlens_sub = None  # type: ignore[attr-defined]
        finally:
            pusher.cancel()
            self.clients.discard(ws)
        return ws

    async def _push_loop(self, ws: web.WebSocketResponse) -> None:
        period = self.c.cfg.live_push_ms / 1000.0
        n = 0
        while not ws.closed:
            await asyncio.sleep(period)
            n += 1
            sub = getattr(ws, "_flowlens_sub", None)
            now = int(time.time() * 1000)
            try:
                if n % int(max(1, 2 / period)) == 0:
                    await ws.send_str(json.dumps(clean({"type": "statuses", "now": now, "items": {
                        k: {"status": rt.status(), "last": (rt.pipeline.last_trade.price / SCALE) if rt.pipeline and rt.pipeline.last_trade else (rt.ticker or {}).get("last"),
                            "change_pct": (rt.ticker or {}).get("change_pct"), "volume_quote": (rt.ticker or {}).get("volume_quote"),
                            "volume_base": (rt.ticker or {}).get("volume_base")}
                        for k, rt in self.c.runtimes.items()}})))
                if not sub:
                    continue
                rt = self.c.runtimes.get(sub["inst"])
                if rt is None or rt.pipeline is None:
                    continue
                if n % int(max(1, 60 / period)) == 0:
                    await self._refresh_bucket_cache(rt, sub["tf"])
                st = rt.live_status()
                msg: Dict[str, Any] = {"type": "live", "inst": sub["inst"], "tf": sub["tf"], "now": now,
                                       "status": {k: st[k] for k in ("status", "book_status", "last_event", "latency_ms",
                                                                      "book_epoch", "generating", "trade_holes", "sync")},
                                       "candle": self._live_candle(rt, sub["tf"]),
                                       "book": sample_metrics(rt.pipeline.last_sample)}
                if n % int(max(1, 1 / period)) == 0:
                    p = rt.pipeline
                    msg["big"] = [dict(r) for r in list(p.big.recent)[-30:]]
                    msg["walls"] = p.walls.active_walls(now)
                    msg["walls_threshold"] = p.walls.threshold
                if n % int(max(1, 1 / period)) == 0 and rt.pipeline.last_sample is not None:
                    s = rt.pipeline.last_sample
                    if s.heat_bid or s.heat_ask:
                        lo = s.heat_lo_idx
                        hi = s.heat_hi_idx
                        if hi - lo < 4000:
                            msg["heat"] = {"t": minute_of(now), "origin": lo, "step": rt.pipeline.heat_step / SCALE,
                                           "bid": [s.heat_bid.get(i, 0) / SCALE for i in range(lo, hi + 1)],
                                           "ask": [s.heat_ask.get(i, 0) / SCALE for i in range(lo, hi + 1)],
                                           "instant": True}
                await ws.send_str(json.dumps(clean(msg), separators=(",", ":")))
            except (ConnectionResetError, RuntimeError):
                return
            except Exception as e:  # pragma: no cover
                log.warning("push failed: %s", e)

    # ---- app -----------------------------------------------------------------------
    def app(self) -> web.Application:
        app = web.Application(client_max_size=2 * 1024 * 1024)
        r = app.router
        r.add_get("/api/meta", self.meta)
        r.add_get("/api/instruments", self.instruments)
        r.add_get("/api/chart", self.chart)
        r.add_get("/api/candles", self.candles)
        r.add_get("/api/depth-history", self.depth_history)
        r.add_get("/api/indicators", self.indicators)
        r.add_get("/api/heatmap", self.heatmap)
        r.add_get("/api/footprint", self.footprint)
        r.add_get("/api/profile", self.profile)
        r.add_get("/api/big-orders", self.big_orders)
        r.add_get("/api/walls", self.walls)
        r.add_get("/api/context", self.context)
        r.add_get("/api/liquidations", self.liquidations)
        r.add_get("/api/liqmap", self.liqmap_route)
        r.add_get("/api/options", self.options_route)
        r.add_get("/api/whales", self.whales_route)
        r.add_get("/api/overview", self.overview_route)
        r.add_get("/api/depth-agg", self.depth_agg)
        r.add_get("/api/screener", self.screener_route)
        r.add_get("/api/health", self.health)
        r.add_get("/api/settings/{key}", self.get_setting)
        r.add_put("/api/settings/{key}", self.put_setting)
        r.add_get("/api/alerts", self.alerts_list)
        r.add_post("/api/alerts", self.alerts_create)
        r.add_patch("/api/alerts/{id}", self.alerts_patch)
        r.add_delete("/api/alerts/{id}", self.alerts_delete)
        r.add_get("/api/alerts/log", self.alerts_log)
        r.add_get("/api/telegram", self.telegram_get)
        r.add_put("/api/telegram", self.telegram_put)
        r.add_post("/api/telegram/test", self.telegram_test)
        r.add_get("/api/stream", self.stream)
        if self.static_dir and (self.static_dir / "index.html").exists():
            index = self.static_dir / "index.html"

            async def spa(request: web.Request) -> web.StreamResponse:
                return web.FileResponse(index)

            r.add_get("/", spa)
            r.add_static("/assets", self.static_dir / "assets", show_index=False)
            for f in self.static_dir.iterdir():
                if f.is_file() and f.name != "index.html":
                    r.add_get("/" + f.name, lambda req, f=f: web.FileResponse(f))
        else:
            async def no_ui(request: web.Request) -> web.Response:
                return web.Response(text="FlowLens API is running. Frontend build not found: run `npm run build` in frontend/.",
                                    content_type="text/plain")
            r.add_get("/", no_ui)
        return app
