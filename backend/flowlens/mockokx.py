"""OKX v5 emulation for the mock exchange (synthetic data, tests only).

Speaks the subset the OKX adapter uses:
  WS   /ws/v5/public  text "ping" -> "pong"; op subscribe/unsubscribe;
       books (snapshot with prevSeqId -1, then updates with seqId/prevSeqId,
       sizes in contracts for SWAP), trades, tickers, open-interest,
       funding-rate, mark-price, liquidation-orders (instType SWAP)
  REST /api/v5/public/instruments, /api/v5/market/ticker,
       /api/v5/market/books-full (whole synthetic book, up to sz levels),
       /api/v5/market/history-candles, /api/v5/public/funding-rate,
       /api/v5/public/funding-rate-history,
       /api/v5/rubik/stat/contracts/open-interest-history

Fault (POST /admin/fault on the mock exchange): kind "okx_seq_gap" withholds
the next N book updates while the sequence advances, so the client sees a
prevSeqId that does not match its last seqId.
"""
from __future__ import annotations

import json
import time
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from aiohttp import web

from . import numeric

if TYPE_CHECKING:  # pragma: no cover
    from .mockexchange import MockExchange
    from .simulator import MarketSim

DEPTH = 400


def ct_val(price: float) -> str:
    return "0.01" if price > 10000 else "0.1" if price > 100 else "1"


class OkxMock:
    def __init__(self, mx: "MockExchange") -> None:
        self.mx = mx
        self.clients: List[dict] = []     # {"ws", "subs": set, "books": {instId: (bids, asks)}}
        self.seq: Dict[str, int] = {}     # per instId, shared by all clients like the real feed
        self.view: Dict[str, Tuple[Dict[int, int], Dict[int, int]]] = {}  # last pushed top-400 per instId
        self.pending_liq: List[dict] = []
        self.gaps = 0
        self.requests: Dict[str, int] = {}

    # ---- ids and units ----------------------------------------------------------
    def resolve(self, inst_id: str) -> Tuple[Optional[str], bool]:
        """instId -> (sim symbol, is_swap)."""
        parts = inst_id.split("-")
        swap = parts[-1] == "SWAP"
        if swap:
            parts = parts[:-1]
        if len(parts) != 2:
            return None, swap
        s = parts[0] + parts[1]
        return (s if s in self.mx.sims else None), swap

    def _ctv(self, s: str) -> Decimal:
        return Decimal(ct_val(self.mx.sims[s].mid))

    def sz(self, s: str, swap: bool, q: int) -> str:
        """Scaled base quantity -> OKX size string (contracts for SWAP)."""
        if not swap:
            return numeric.fmt(q)
        v = Decimal(numeric.fmt(q)) / self._ctv(s)
        return format(v.normalize(), "f")

    def _levels(self, s: str, swap: bool, side: Dict[int, int]) -> List[List[str]]:
        return [[numeric.fmt(p), self.sz(s, swap, q), "0", "1"] for p, q in side.items()]

    def _count(self, name: str) -> None:
        self.requests[name] = self.requests.get(name, 0) + 1

    @staticmethod
    def ok(data: Any) -> web.Response:
        return web.json_response({"code": "0", "msg": "", "data": data})

    @staticmethod
    def err(code: str, msg: str) -> web.Response:
        return web.json_response({"code": code, "msg": msg, "data": []})

    # ---- push from the simulation loop ------------------------------------------
    async def push(self, s: str, sim: "MarketSim", trades: List[dict], now: int) -> None:
        from .mockexchange import MockExchange
        if not s.endswith("USDT"):
            return
        f = self.mx.faults.get(s, {})
        gap = f.get("okx_seq_gap", 0) > 0
        used_gap = False
        for swap in (False, True):
            inst = s[:-4] + "-USDT" + ("-SWAP" if swap else "")
            subs = [c for c in self.clients if ("books", inst) in c["subs"]]
            if subs:
                nb, na = MockExchange._top(sim, DEPTH)
                ob, oa = self.view.get(inst, (nb, na))
                self.view[inst] = (nb, na)
                db = [[numeric.fmt(p), self.sz(s, swap, q), "0", "1"] for p, q in nb.items() if ob.get(p) != q]
                db += [[numeric.fmt(p), "0", "0", "0"] for p in ob if p not in nb]
                da = [[numeric.fmt(p), self.sz(s, swap, q), "0", "1"] for p, q in na.items() if oa.get(p) != q]
                da += [[numeric.fmt(p), "0", "0", "0"] for p in oa if p not in na]
                if db or da:
                    prev = self.seq.get(inst, 1000)
                    self.seq[inst] = prev + 1
                    if gap:
                        used_gap = True              # withheld update: the next prevSeqId will not match
                        self.gaps += 1
                    else:
                        for c in subs:
                            await self._send(c, {"arg": {"channel": "books", "instId": inst}, "action": "update",
                                                 "data": [{"asks": da, "bids": db, "ts": str(now), "checksum": 0,
                                                           "prevSeqId": prev, "seqId": prev + 1}]})
            liq = [x for x in self.pending_liq if x["instId"] == inst]
            for c in self.clients:
                if ("trades", inst) in c["subs"] and trades:
                    for d in trades:
                        await self._send(c, {"arg": {"channel": "trades", "instId": inst}, "data": [{
                            "instId": inst, "tradeId": str(d["a"]), "px": d["p"],
                            "sz": self.sz(s, swap, numeric.parse(d["q"])), "side": "sell" if d["m"] else "buy",
                            "ts": str(d["T"]), "count": str(d["l"] - d["f"] + 1), "source": "0", "seqId": d["a"]}]})
                if ("tickers", inst) in c["subs"] and now % 1000 < 100:
                    vol_base = Decimal("12345.6")
                    t = {"instType": "SWAP" if swap else "SPOT", "instId": inst, "last": f"{sim.mid:.2f}",
                         "open24h": f"{sim.mid / 1.0042:.2f}", "high24h": f"{sim.mid * 1.01:.2f}",
                         "low24h": f"{sim.mid * 0.99:.2f}", "ts": str(now)}
                    if swap:
                        t.update({"volCcy24h": str(vol_base), "vol24h": str(vol_base / self._ctv(s))})
                    else:
                        t.update({"vol24h": str(vol_base), "volCcy24h": f"{float(vol_base) * sim.mid:.2f}"})
                    await self._send(c, {"arg": {"channel": "tickers", "instId": inst}, "data": [t]})
                if not swap:
                    continue
                if ("open-interest", inst) in c["subs"] and now % 3000 < 100:
                    oi = Decimal("51234.5")
                    await self._send(c, {"arg": {"channel": "open-interest", "instId": inst}, "data": [{
                        "instId": inst, "instType": "SWAP", "oi": str(oi / self._ctv(s)), "oiCcy": str(oi),
                        "oiUsd": f"{float(oi) * sim.mid:.2f}", "ts": str(now)}]})
                if ("funding-rate", inst) in c["subs"] and now % 30000 < 100:
                    await self._send(c, {"arg": {"channel": "funding-rate", "instId": inst},
                                         "data": [self._funding(inst, now)]})
                if ("mark-price", inst) in c["subs"] and now % 1000 < 100:
                    await self._send(c, {"arg": {"channel": "mark-price", "instId": inst}, "data": [{
                        "instType": "SWAP", "instId": inst, "markPx": f"{sim.mid:.2f}", "ts": str(now)}]})
                if ("liquidation-orders", "SWAP") in c["subs"]:
                    for x in liq:
                        await self._send(c, {"arg": {"channel": "liquidation-orders", "instType": "SWAP"},
                                             "data": [{"instId": inst, "instType": "SWAP", "uly": inst[:-5],
                                                       "instFamily": inst[:-5], "details": [x["det"]]}]})
            if liq:
                self.pending_liq = [x for x in self.pending_liq if x["instId"] != inst]
        if used_gap:
            f["okx_seq_gap"] -= 1

    def add_liquidation(self, s: str, sell: bool, q: str, px: str, now: int) -> None:
        if not self.clients or not s.endswith("USDT"):
            return
        inst = s[:-4] + "-USDT-SWAP"
        sz = self.sz(s, True, numeric.parse(q))
        self.pending_liq.append({"instId": inst, "det": {"bkLoss": "0", "bkPx": px, "ccy": "", "posSide": "net",
                                                         "side": "sell" if sell else "buy", "sz": sz, "ts": str(now)}})

    def _funding(self, inst: str, now: int) -> dict:
        ft = now - now % 28800000 + 28800000
        return {"instId": inst, "instType": "SWAP", "fundingRate": "0.0001", "fundingTime": str(ft),
                "nextFundingTime": str(ft + 28800000), "method": "current_period", "formulaType": "withRate",
                "settState": "settled", "ts": str(now)}

    async def _send(self, c: dict, msg: dict) -> None:
        try:
            await c["ws"].send_str(json.dumps(msg))
            self.mx.sent += 1
        except Exception:
            pass

    async def close_all(self) -> None:
        for c in list(self.clients):
            await c["ws"].close()

    # ---- WS -------------------------------------------------------------------------
    async def ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        c: Dict[str, Any] = {"ws": ws, "subs": set()}
        self.clients.append(c)
        try:
            async for msg in ws:
                if msg.data == "ping":
                    await ws.send_str("pong")
                    continue
                try:
                    data = json.loads(msg.data)
                except (ValueError, TypeError):
                    continue
                op = data.get("op")
                for arg in data.get("args") or []:
                    ch = arg.get("channel")
                    key = (ch, arg.get("instId") or arg.get("instType"))
                    if op == "unsubscribe":
                        c["subs"].discard(key)
                        await self._send(c, {"event": "unsubscribe", "arg": arg, "connId": "mock"})
                        continue
                    if op != "subscribe":
                        continue
                    if ch == "liquidation-orders":
                        c["subs"].add(key)
                        await self._send(c, {"event": "subscribe", "arg": arg, "connId": "mock"})
                        continue
                    s, swap = self.resolve(arg.get("instId") or "")
                    if s is None:
                        await self._send(c, {"event": "error", "code": "60018",
                                             "msg": f"Wrong URL or channel:{ch},instId:{arg.get('instId')} doesn't exist",
                                             "connId": "mock"})
                        continue
                    c["subs"].add(key)
                    await self._send(c, {"event": "subscribe", "arg": arg, "connId": "mock"})
                    if ch == "books":
                        from .mockexchange import MockExchange
                        inst = arg["instId"]
                        if inst not in self.view:
                            self.view[inst] = MockExchange._top(self.mx.sims[s], DEPTH)
                        nb, na = self.view[inst]
                        seq = self.seq.get(inst, 1000)
                        await self._send(c, {"arg": arg, "action": "snapshot", "data": [{
                            "asks": self._levels(s, swap, na), "bids": self._levels(s, swap, nb),
                            "ts": str(int(time.time() * 1000)), "checksum": 0, "prevSeqId": -1, "seqId": seq}]})
                    elif ch == "funding-rate":
                        await self._send(c, {"arg": arg, "data": [self._funding(arg["instId"], int(time.time() * 1000))]})
        finally:
            if c in self.clients:
                self.clients.remove(c)
        return ws

    # ---- REST -----------------------------------------------------------------------
    def _inst(self, request: web.Request) -> Tuple[Optional[str], bool, str]:
        inst = request.query.get("instId", "")
        s, swap = self.resolve(inst)
        return s, swap, inst

    async def instruments(self, request: web.Request) -> web.Response:
        self._count("instruments")
        s, swap, inst = self._inst(request)
        if s is None or swap != (request.query.get("instType") == "SWAP"):
            return self.ok([])
        sim = self.mx.sims[s]
        base = s[:-4]
        if swap:
            return self.ok([{"instType": "SWAP", "instId": inst, "uly": f"{base}-USDT", "instFamily": f"{base}-USDT",
                             "baseCcy": "", "quoteCcy": "", "settleCcy": "USDT", "ctVal": ct_val(sim.mid),
                             "ctMult": "1", "ctValCcy": base, "ctType": "linear", "tickSz": sim.tick_s,
                             "lotSz": "0.01", "minSz": "0.01", "state": "live"}])
        return self.ok([{"instType": "SPOT", "instId": inst, "baseCcy": base, "quoteCcy": "USDT", "settleCcy": "",
                         "ctVal": "", "ctMult": "", "ctValCcy": "", "ctType": "", "tickSz": sim.tick_s,
                         "lotSz": sim.step_s, "minSz": sim.step_s, "state": "live"}])

    async def ticker(self, request: web.Request) -> web.Response:
        self._count("ticker")
        s, swap, inst = self._inst(request)
        if s is None:
            return self.err("51001", "Instrument ID does not exist")
        sim = self.mx.sims[s]
        bb, ba = max(sim.bids), min(sim.asks)
        return self.ok([{"instType": "SWAP" if swap else "SPOT", "instId": inst, "last": f"{sim.mid:.2f}",
                         "bidPx": numeric.fmt(bb), "askPx": numeric.fmt(ba), "ts": str(int(time.time() * 1000))}])

    async def books_full(self, request: web.Request) -> web.Response:
        self._count("books-full")
        s, swap, inst = self._inst(request)
        if s is None:
            return self.err("51001", "Instrument ID does not exist")
        from .mockexchange import MockExchange
        sz = min(5000, int(request.query.get("sz", 1)))
        nb, na = MockExchange._top(self.mx.sims[s], sz)
        return self.ok([{"asks": [lv[:2] + [lv[3]] for lv in self._levels(s, swap, na)],
                         "bids": [lv[:2] + [lv[3]] for lv in self._levels(s, swap, nb)],
                         "ts": str(int(time.time() * 1000)), "seqId": self.seq.get(inst, 1000)}])

    async def history_candles(self, request: web.Request) -> web.Response:
        self._count("history-candles")
        s, swap, inst = self._inst(request)
        if s is None:
            return self.err("51001", "Instrument ID does not exist")
        now = int(time.time() * 1000)
        cur = now - now % 60000
        limit = min(300, int(request.query.get("limit", 100)))
        after = int(request.query.get("after") or cur + 60000)
        end = after if after % 60000 == 0 else after - after % 60000 + 60000   # candles with ts < after
        end = min(end, cur + 60000)
        start = end - limit * 60000
        rows = self.mx.sims[s].klines(start, end, seed=11)
        ctv = self._ctv(s)
        out = []
        for r in rows:
            vol = Decimal(r[5])
            out.append([str(r[0]), r[1], r[2], r[3], r[4], format((vol / ctv).normalize(), "f") if swap else r[5],
                        r[5] if swap else r[7], r[7], "0" if r[0] >= cur else "1"])
        return self.ok(out[::-1])

    async def funding_rate(self, request: web.Request) -> web.Response:
        self._count("funding-rate")
        s, swap, inst = self._inst(request)
        if s is None or not swap:
            return self.err("51001", "Instrument ID does not exist")
        return self.ok([self._funding(inst, int(time.time() * 1000))])

    async def funding_history(self, request: web.Request) -> web.Response:
        self._count("funding-rate-history")
        s, swap, inst = self._inst(request)
        if s is None or not swap:
            return self.err("51001", "Instrument ID does not exist")
        now = int(time.time() * 1000)
        last = now - now % 28800000
        return self.ok([{"instId": inst, "instType": "SWAP", "fundingTime": str(last - i * 28800000),
                         "fundingRate": "0.0001", "realizedRate": f"{0.0001 - i * 0.00001:.8f}",
                         "method": "current_period", "formulaType": "withRate"} for i in range(3)])

    async def oi_history(self, request: web.Request) -> web.Response:
        self._count("open-interest-history")
        s, swap, inst = self._inst(request)
        if s is None or not swap:
            return self.err("51001", "Instrument ID does not exist")
        now = int(time.time() * 1000)
        end = int(request.query.get("end") or now)
        last = (end - 1) - (end - 1) % 300000
        limit = min(100, int(request.query.get("limit", 100)))
        ctv = self._ctv(s)
        rows = []
        for i in range(limit):
            t = last - i * 300000
            if t < now - 1440 * 300000:      # rubik keeps the latest 1440 points
                break
            oi = Decimal("50000") + Decimal(i % 7) * 10
            rows.append([str(t), str(oi / ctv), str(oi), f"{float(oi) * self.mx.sims[s].mid:.2f}"])
        return self.ok(rows)

    def routes(self, r) -> None:
        r.add_get("/ws/v5/public", self.ws)
        r.add_get("/api/v5/public/instruments", self.instruments)
        r.add_get("/api/v5/market/ticker", self.ticker)
        r.add_get("/api/v5/market/books-full", self.books_full)
        r.add_get("/api/v5/market/history-candles", self.history_candles)
        r.add_get("/api/v5/public/funding-rate", self.funding_rate)
        r.add_get("/api/v5/public/funding-rate-history", self.funding_history)
        r.add_get("/api/v5/rubik/stat/contracts/open-interest-history", self.oi_history)
