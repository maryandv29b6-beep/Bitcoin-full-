"""Mock routes for the market-wide sources (Deribit, Hyperliquid, Coinbase,
Upbit, alternative.me, Forex Factory export), served by the mock exchange.
Synthetic data only, in the real wire formats; prices follow the simulated
BTCUSDT market when it exists so premiums are known in tests:
Coinbase = mid x 1.0005 (USDT-USD 0.9995), Upbit KRW = mid x 1400 x 1.01 (KRW-USDT 1400).
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from aiohttp import WSMsgType, web

from .sources.synth import HlSynth, calendar_rows, deribit_chain, dvol_data, fng_history

CB_PREMIUM = 1.0005
USDT_USD = 0.9995
KRW_USDT = 1400.0
KR_PREMIUM = 1.01


class ExtMock:
    def __init__(self, mx) -> None:
        self.mx = mx
        self.hl = HlSynth(seed=21, n_wallets=12, prices={"BTC": self.px("BTC"), "ETH": self.px("ETH"), "SOL": 180.0})
        self.hl_clients: List[Dict[str, Any]] = []
        self.task = None
        self.requests: Dict[str, int] = {}

    def px(self, coin: str) -> float:
        sim = self.mx.sims.get(f"{coin}USDT")
        return sim.mid if sim is not None else {"BTC": 77000.0, "ETH": 2300.0}.get(coin, 100.0)

    def _count(self, name: str) -> None:
        self.requests[name] = self.requests.get(name, 0) + 1

    # Deribit -----------------------------------------------------------------------
    async def deribit_book(self, request: web.Request) -> web.Response:
        self._count("deribit")
        cur = request.query.get("currency", "BTC")
        now = int(time.time() * 1000)
        return web.json_response({"jsonrpc": "2.0", "result": deribit_chain(cur, self.px(cur), now), "usIn": now * 1000})

    async def deribit_dvol(self, request: web.Request) -> web.Response:
        cur = request.query.get("currency", "BTC")
        if cur not in ("BTC", "ETH"):
            return web.json_response({"jsonrpc": "2.0", "error": {"code": 10022, "message": "invalid currency"}}, status=400)
        return web.json_response(dvol_data(int(time.time() * 1000), 55.0 if cur == "BTC" else 70.0))

    # Hyperliquid -------------------------------------------------------------------
    async def hl_info(self, request: web.Request) -> web.Response:
        body = await request.json()
        self._count("hl_" + str(body.get("type")))
        for c in ("BTC", "ETH"):
            self.hl.prices[c] = self.px(c)
        if body.get("type") == "metaAndAssetCtxs":
            return web.json_response(self.hl.meta())
        if body.get("type") == "clearinghouseState":
            return web.json_response(self.hl.clearinghouse(str(body.get("user", "")).lower()))
        return web.json_response({"error": "unsupported"}, status=422)

    async def hl_leaderboard(self, request: web.Request) -> web.Response:
        return web.Response(body=self.hl.leaderboard_json(), content_type="application/json")

    async def hl_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        client = {"ws": ws, "coins": set(), "scripted": False}
        self.hl_clients.append(client)
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                d = json.loads(msg.data)
                if d.get("method") == "ping":
                    await ws.send_json({"channel": "pong"})
                elif d.get("method") == "subscribe":
                    sub = d.get("subscription") or {}
                    client["coins"].add(sub.get("coin"))
                    await ws.send_json({"channel": "subscriptionResponse", "data": d})
        finally:
            self.hl_clients.remove(client)
        return ws

    async def hl_loop(self) -> None:
        whale = next(iter(self.hl.wallets))
        while True:
            await asyncio.sleep(0.5)
            now = int(time.time() * 1000)
            trades = self.hl.step(0.5, now)
            for c in list(self.hl_clients):
                out = [t for t in trades if t["coin"] in c["coins"]]
                if not c["scripted"] and "BTC" in c["coins"]:
                    # a deterministic large market buy (3 fills, 6 BTC) by a known wallet
                    px = self.px("BTC")
                    for i in range(3):
                        out.append({"coin": "BTC", "side": "B", "px": f"{px + i:.1f}", "sz": "2.0", "time": now, "tid": 900 + i,
                                    "hash": "0x" + "0" * 64, "users": [whale, f"0x{'a' * 39}{i}"]})
                    c["scripted"] = True
                if out:
                    try:
                        await c["ws"].send_json({"channel": "trades", "data": out})
                    except Exception:
                        pass

    # Coinbase -----------------------------------------------------------------------
    def _cb_px(self, product: str) -> float:
        base = product.split("-")[0]
        return USDT_USD if base == "USDT" else self.px(base) * CB_PREMIUM

    async def cb_ticker(self, request: web.Request) -> web.Response:
        self._count("coinbase")
        p = self._cb_px(request.match_info["pid"])
        return web.json_response({"bid": f"{p * 0.99999:.5f}", "ask": f"{p * 1.00001:.5f}", "price": f"{p:.5f}",
                                  "time": datetime.now(timezone.utc).isoformat()})

    async def cb_candles(self, request: web.Request) -> web.Response:
        p = self._cb_px(request.match_info["pid"])
        start = int(datetime.fromisoformat(request.query["start"].replace("Z", "+00:00")).timestamp())
        end = int(datetime.fromisoformat(request.query["end"].replace("Z", "+00:00")).timestamp())
        rows = [[t, p, p, p, p, 1.0] for t in range(start - start % 60, min(end, int(time.time()) - 60) + 1, 60)]
        return web.json_response(rows[::-1][:300])

    # Upbit ---------------------------------------------------------------------------
    def _krw(self, market: str) -> float:
        base = market.split("-")[1]
        return KRW_USDT if base == "USDT" else self.px(base) * KRW_USDT * KR_PREMIUM

    async def upbit_ticker(self, request: web.Request) -> web.Response:
        self._count("upbit")
        return web.json_response([{"market": m, "trade_price": self._krw(m)} for m in request.query["markets"].split(",")])

    async def upbit_candles(self, request: web.Request) -> web.Response:
        m = request.query["market"]
        to = int(datetime.fromisoformat(request.query["to"].replace("Z", "+00:00")).timestamp()) // 60 * 60
        n = int(request.query.get("count", 200))
        now = int(time.time()) // 60 * 60
        rows = []
        for i in range(1, n + 1):
            t = to - i * 60
            if t >= now:
                continue
            rows.append({"market": m, "candle_date_time_utc": datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
                         "trade_price": self._krw(m)})
        return web.json_response(rows)

    # Binance spot book ticker (reference price) ------------------------------------------
    async def book_ticker(self, request: web.Request) -> web.Response:
        syms = json.loads(request.query.get("symbols", "[]")) or [request.query.get("symbol")]
        out = []
        for s in syms:
            sim = self.mx.sims.get(s)
            if sim is not None:
                out.append({"symbol": s, "bidPrice": f"{sim.mid * 0.99999:.2f}", "askPrice": f"{sim.mid * 1.00001:.2f}"})
        return web.json_response(out)

    # sentiment -----------------------------------------------------------------------------
    async def fng(self, request: web.Request) -> web.Response:
        rows = fng_history(int(time.time() * 1000))
        n = int(request.query.get("limit", 1))
        return web.json_response({"name": "Fear and Greed Index", "data": [
            {"value": str(v), "value_classification": c, "timestamp": str(t // 1000)} for t, v, c in rows[::-1][:n]],
            "metadata": {"error": None}})

    async def calendar(self, request: web.Request) -> web.Response:
        self._count("calendar")
        return web.json_response(calendar_rows(int(time.time() * 1000)))

    def routes(self, r) -> None:
        r.add_get("/api/v2/public/get_book_summary_by_currency", self.deribit_book)
        r.add_get("/api/v2/public/get_volatility_index_data", self.deribit_dvol)
        r.add_post("/info", self.hl_info)
        r.add_get("/Mainnet/leaderboard", self.hl_leaderboard)
        r.add_get("/hlws", self.hl_ws)
        r.add_get("/products/{pid}/ticker", self.cb_ticker)
        r.add_get("/products/{pid}/candles", self.cb_candles)
        r.add_get("/v1/ticker", self.upbit_ticker)
        r.add_get("/v1/candles/minutes/1", self.upbit_candles)
        r.add_get("/api/v3/ticker/bookTicker", self.book_ticker)
        r.add_get("/fng/", self.fng)
        r.add_get("/ff_calendar_thisweek.json", self.calendar)
