"""Market-wide sources end to end against the mock exchange: Deribit options,
Hyperliquid trades (WebSocket) and positions, Coinbase / Upbit premiums,
Fear & Greed and the calendar, through the collector and the API."""
import asyncio
import json
import time

import aiohttp
from aiohttp import web

from flowlens.api import Api
from flowlens.collector import Collector
from flowlens.config import Config
from flowlens.mockexchange import MockExchange
from flowlens.storage import Storage, q_hl_trades

from test_integration import free_port, wait_for


async def scenario(tmp_path):
    mport = free_port()
    mx = MockExchange(["BTCUSDT"], levels=600)
    mrunner = web.AppRunner(mx.app())
    await mrunner.setup()
    await web.TCPSite(mrunner, "127.0.0.1", mport).start()
    m = f"http://127.0.0.1:{mport}"
    cfg = Config(db_path=str(tmp_path / "s.db"), instruments=[{"exchange": "binance", "market": "spot", "symbol": "BTCUSDT"}],
                 binance_spot_rest=m, binance_spot_ws=f"ws://127.0.0.1:{mport}", kline_backfill_days=0.02,
                 flush_ms=500, liq_feeds=[],
                 ext_sources=["options", "hyperliquid", "premiums", "fng", "calendar"],
                 options_currencies=["BTC", "SOL"], deribit_rest=m,
                 hl_rest=m, hl_ws=f"ws://127.0.0.1:{mport}/hlws", hl_stats=m, hl_coins=["BTC", "ETH"],
                 hl_big_trade_usd=100_000, hl_poll_rps=20, hl_leaderboard_top=10, hl_event_usd=1,
                 premium_coins=["BTC"], premium_poll_s=1, premium_backfill_hours=0.5,
                 coinbase_rest=m, upbit_rest=m, fng_url=f"{m}/fng/", calendar_url=f"{m}/ff_calendar_thisweek.json",
                 okx_rest=m)
    storage = Storage(cfg.db_path)
    col = Collector(cfg, storage)
    await col.start()
    api = Api(col, None)
    arunner = web.AppRunner(api.app())
    await arunner.setup()
    aport = free_port()
    await web.TCPSite(arunner, "127.0.0.1", aport).start()
    base = f"http://127.0.0.1:{aport}"
    res = {}
    try:
        ext = col.ext
        rt = col.runtimes["binance:spot:BTCUSDT"]
        assert await wait_for(lambda: rt.status() == "LIVE", 20)
        assert await wait_for(lambda: all(ext.states[k].status() == "LIVE" for k in
                                          ("options", "premiums", "fng", "calendar", "hl_trades", "hl_positions", "hl_leaderboard")), 30), \
            {k: st.as_dict() for k, st in ext.states.items()}
        assert await wait_for(lambda: ext.premiums.current.get("BTC", {}).get("ref") == "binance (стакан FlowLens)", 15)
        assert await wait_for(lambda: len(ext.hl.big.recent) > 0 and ext.hl.tracker.wallets
                              and all(w.polls >= 2 for w in ext.hl.tracker.wallets.values()), 30)
        ext.flush()
        res["db_trades"] = storage.db.execute("SELECT COUNT(*) FROM hl_trades WHERE src='hyperliquid'").fetchone()[0]
        res["mock_requests"] = dict(mx.ext.requests)
        async with aiohttp.ClientSession() as s:
            for name, params in (("options", {"currency": "BTC"}), ("options", {"currency": "SOL"}),
                                 ("whales", {}), ("whales", {"coin": "BTC", "min": "100000"}), ("overview", {}),
                                 ("context", {"inst": "binance:spot:BTCUSDT"}),
                                 ("depth-agg", {"inst": "binance:spot:BTCUSDT"})):
                async with s.get(f"{base}/api/{name}", params=params) as r:
                    res[f"{name}:{json.dumps(params)}"] = (r.status, await r.json())
            sel = res['options:{"currency": "BTC"}'][1]["expiries"][-1]["expiry"]
            async with s.get(f"{base}/api/options", params={"currency": "BTC", "expiry": sel}) as r:
                res["options_sel"] = await r.json()
            now = int(time.time() * 1000)
            async with s.get(f"{base}/api/chart", params={"inst": "binance:spot:BTCUSDT", "tf": "1m", "from": now - 3600_000,
                                                          "params": json.dumps({"z_base": "1h"})}) as r:
                res["chart"] = await r.json()
            async with s.get(f"{base}/api/health") as r:
                res["health"] = await r.json()
    finally:
        await col.stop()
        await arunner.cleanup()
        await mrunner.cleanup()
        storage.close()
    return res


def test_market_sources_end_to_end(tmp_path):
    res = asyncio.run(scenario(tmp_path))
    st, o = res['options:{"currency": "BTC"}']
    assert st == 200 and o["available"] and o["source"] == "deribit" and not o["demo"]
    assert o["totals"]["calls_oi"] > 0 and o["totals"]["pc_oi"] > 0 and o["dvol"]["value"] > 0
    assert o["nearest_friday"] and o["strikes"] and o["levels"]["max_pain"]
    ex = o["expiries"][0]
    assert ex["atm_iv"] and ex["rr25"] is not None and ex["rr25"] < 0          # the synthetic chain has a put skew
    assert o["headline"]["atm_iv_30d"] > 0
    assert res["options_sel"]["selected"] == o["expiries"][-1]["expiry"]
    st, sol = res['options:{"currency": "SOL"}']
    assert sol["available"] and sol["dvol"] is None                          # no DVOL for SOL: reported, not invented
    st, w = res["whales:{}"]
    assert st == 200 and w["available"] and w["source"] == "hyperliquid"
    assert w["wallets"]["excluded_mm"] == 2                                  # the two synthetic market makers
    assert w["wallets"]["tracked"] >= 10 and w["top_positions"] and w["aggregates"]
    big = [t for t in w["trades"] if t["coin"] == "BTC" and t["fills"] == 3 and abs(t["qty"] - 6.0) < 1e-9]
    assert big and big[0]["side"] == "buy", w["trades"][:3]
    assert w["trade_sums"]["buy"]["count"] >= 1
    st, wb = res['whales:{"coin": "BTC", "min": "100000"}']
    assert all(t["coin"] == "BTC" for t in wb["trades"])
    assert res["db_trades"] >= 1
    st, ov = res["overview:{}"]
    cur = ov["premiums"]["current"]["BTC"]
    assert abs(cur["coinbase"] - 0.05) < 0.02, cur
    assert abs(cur["coinbase_adj"] - 0.10) < 0.03, cur                      # 1.0005 / 0.9995
    assert abs(cur["korea"] - 1.0) < 0.05, cur
    assert ov["premiums"]["series"]["cb.BTC"] and ov["fng"]["value"] is not None
    assert ov["calendar"]["events"] and all(e["country"] == "USD" for e in ov["calendar"]["events"])
    st, ctx = res['context:{"inst": "binance:spot:BTCUSDT"}']
    e = ctx["ext"]
    assert e["premiums"]["coin"] == "BTC" and e["options"]["pc_oi"] and e["fng"]["value"] is not None
    assert e["next_event"]["impact"] == "High" and e["whales"] is not None
    st, da = res['depth-agg:{"inst": "binance:spot:BTCUSDT"}']
    assert st == 200 and da["rows"][0]["available"] and da["totals"]["all"]["bids"][0] > 0
    ind = res["chart"]["indicators"]
    n = len(res["chart"]["t"])
    assert "prem_cb" in ind["ext"] and len(ind["ext"]["prem_cb"]) == n
    assert any(v is not None for v in ind["ext"]["prem_cb"])
    assert "dvol" in ind["ext"] and len(ind["ext"]["dvol"]) == n
    assert set(res["health"]["market_sources"]) >= {"options", "premiums", "fng", "calendar", "hl_trades"}
    assert res["mock_requests"]["calendar"] == 1                              # the rate-limited export is fetched once
