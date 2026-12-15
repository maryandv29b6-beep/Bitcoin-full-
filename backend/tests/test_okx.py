"""OKX adapter: book sync by seqId/prevSeqId, contract-size conversion, parsers
checked against recorded public responses, and an end-to-end run against the
mock exchange (spot + swap, sequence gap, re-subscription)."""
import asyncio
import json
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web

from flowlens import numeric
from flowlens.adapters.okx import OkxAdapter, kline_row, okx_inst_id, parse_liquidations, parse_trade, q8
from flowlens.book import LocalBook
from flowlens.collector import Collector
from flowlens.config import Config
from flowlens.mockexchange import MockExchange
from flowlens.models import BUY, SELL, DerivState, Instrument
from flowlens.series import aggregate_candles
from flowlens.storage import Storage, q_candles
from flowlens.sync import OkxSync, scale_size

from test_integration import free_port, wait_for

FX = Path(__file__).parent / "fixtures" / "okx"


def fx(name):
    return json.loads((FX / f"{name}.json").read_text("utf-8"))


def P(x):
    return numeric.parse(x)


def snap(seq, bids, asks):
    return {"arg": {"channel": "books", "instId": "BTC-USDT-SWAP"}, "action": "snapshot",
            "data": [{"bids": bids, "asks": asks, "ts": "1", "checksum": 0, "prevSeqId": -1, "seqId": seq}]}


def upd(prev, seq, bids=(), asks=()):
    return {"arg": {"channel": "books", "instId": "BTC-USDT-SWAP"}, "action": "update",
            "data": [{"bids": list(bids), "asks": list(asks), "ts": "2", "checksum": 0, "prevSeqId": prev, "seqId": seq}]}


# ---- instrument ids ---------------------------------------------------------------
def test_inst_id_mapping():
    assert okx_inst_id("BTCUSDT", "spot") == "BTC-USDT"
    assert okx_inst_id("BTCUSDT", "perp") == "BTC-USDT-SWAP"
    assert okx_inst_id("ethusdc", "perp") == "ETH-USDC-SWAP"
    assert okx_inst_id("BTC-USDT-SWAP", "perp") == "BTC-USDT-SWAP"
    assert okx_inst_id("BTC-USDT", "perp") == "BTC-USDT-SWAP"
    assert okx_inst_id("ETHBTC", "spot") == "ETH-BTC"
    for sym, market in (("BTC-USDT-SWAP", "spot"), ("XYZ", "spot")):
        try:
            okx_inst_id(sym, market)
            raise AssertionError("expected ValueError")
        except ValueError:
            pass


# ---- book sync ----------------------------------------------------------------------
def test_okx_sync_snapshot_update_heartbeat_reset_gap():
    book = LocalBook()
    s = OkxSync(book, 400)
    s.size_mult = Decimal("0.01")                  # BTC-USDT-SWAP: ctVal 0.01 x ctMult 1
    assert s.on_message(upd(5, 6, [["100", "1", "0", "1"]])) == []        # before a snapshot: ignored
    assert s.stats.ignored == 1
    assert s.on_message(snap(10, [["100", "413.76", "0", "37"], ["99", "2", "0", "1"]],
                             [["101", "5", "0", "1"]])) == ["synced"]
    assert book.valid and book.bids[P("100")] == P("4.1376")             # contracts -> base, exact
    assert book.asks[P("101")] == P("0.05")
    # update: prevSeqId == last seqId; "0" deletes; absolute sizes
    assert s.on_message(upd(10, 11, [["100", "0", "0", "0"], ["100.5", "3", "0", "2"]], [["101", "7", "0", "1"]])) == []
    assert P("100") not in book.bids and book.bids[P("100.5")] == P("0.03") and book.asks[P("101")] == P("0.07")
    # heartbeat: empty, seqId == prevSeqId == last seqId
    assert s.on_message(upd(11, 11)) == [] and s.seq == 11 and book.valid
    # maintenance reset: seqId < prevSeqId while prevSeqId matches -> accepted, counted
    assert s.on_message(upd(11, 3, [["99", "4", "0", "1"]])) == []
    assert s.stats.seq_jumps == 1 and book.bids[P("99")] == P("0.04") and s.seq == 3
    # gap: prevSeqId != last seqId -> invalidated, adapter must re-subscribe
    assert s.on_message(upd(7, 8, [["99", "5", "0", "1"]])) == ["gap", "need_snapshot"]
    assert not book.valid and s.stats.gaps == 1 and book.bids[P("99")] == P("0.04")
    assert s.on_message(upd(8, 9, [["99", "6", "0", "1"]])) == []        # still waiting for a snapshot
    epoch = book.epoch
    assert s.on_message(snap(20, [["98", "1", "0", "1"]], [["102", "1", "0", "1"]])) == ["synced"]
    assert book.valid and book.epoch == epoch + 1 and list(book.bids) == [P("98")]


def test_okx_sync_keeps_top_400_window():
    book = LocalBook()
    s = OkxSync(book, 3)
    s.on_message(snap(1, [[str(100 - i), "1", "0", "1"] for i in range(5)], [[str(101 + i), "1", "0", "1"] for i in range(5)]))
    assert sorted(book.bids) == [P("98"), P("99"), P("100")] and len(book.asks) == 3
    assert book.known_range() == (P("98"), P("103"))                       # coverage = the held window
    s.on_message(upd(1, 2, [["100.5", "2", "0", "1"]], [["100.8", "2", "0", "1"]]))
    assert max(book.bids) == P("100.5") and len(book.bids) == 3 and P("98") not in book.bids
    assert min(book.asks) == P("100.8") and len(book.asks) == 3 and P("103") not in book.asks


def _deep_book():
    """Streamed window of 3 levels per side (100..98 / 101..103) plus a deep snapshot."""
    book = LocalBook()
    s = OkxSync(book, 3)
    s.on_message(snap(1, [[str(100 - i), "1", "0", "1"] for i in range(3)], [[str(101 + i), "1", "0", "1"] for i in range(3)]))
    return book, s


def test_deep_layer_merges_only_beyond_the_window():
    book, _ = _deep_book()
    assert book.known_range() == (P("98"), P("103"))
    # snapshot of 6 levels per side, older than the stream: inside the window it disagrees (5 vs 1)
    bids = [[str(100 - i), "5"] for i in range(6)]          # 100..95
    asks = [[str(101 + i), "5"] for i in range(6)]          # 101..106
    book.set_deep(bids, asks, 6, 1000, 77)
    assert book.known_range() == (P("95"), P("106"))         # truncated snapshot: known down to its last level
    s = book.sample([0.02, 0.05], 10.0, P("1"))
    # 2 % band: bids >= 98.01 -> 100, 99 from the stream (1 each); the snapshot's 5s inside the window are ignored
    assert s.bids[0] == (P("2"), P("100") * P("1") + P("99") * P("1"), 1.0)
    # 5 % band: + 98 (stream, 1) + 97, 96 (deep, 5 each) -> 13; 95.0 < 100.5*0.95=95.475 is outside
    assert s.bids[1][0] == P("13") and s.bids[1][2] == 1.0
    assert s.asks[1][0] == P("3") + P("10") and s.asks[1][2] == 1.0   # 101..103 stream + 104, 105 deep
    assert s.heat_bid[P("97") // P("1")] == P("5") and s.heat_bid[P("99") // P("1")] == P("1")
    # whole side in the snapshot (fewer levels than requested): nothing beyond it -> unbounded
    book.set_deep(bids, asks, 50, 1000, 78)
    assert book.known_range() == (0, None)
    book.clear_deep()
    assert book.known_range() == (P("98"), P("103")) and book.deep_t is None
    s = book.sample([0.02, 0.05], 10.0, P("1"))
    assert s.bids[1][0] == P("3") and s.bids[1][2] < 1.0 and s.asks[1][2] < 1.0   # back to null


def test_deep_layer_must_overlap_the_window():
    book, sync = _deep_book()
    # snapshot taken when the market was far lower: its best bid (90) is below the window (98..100)
    book.set_deep([[str(90 - i), "5"] for i in range(6)], [[str(91 + i), "5"] for i in range(6)], 6, 1000, 1)
    lo, hi = book.known_range()
    assert lo == P("98")                    # gap 90..98 is unknown, not empty: no extension
    assert hi == P("103")                   # asks 91..96 do not reach beyond the window either
    s = book.sample([0.02, 0.05], 10.0, P("1"))
    assert s.bids[1][2] < 1.0
    # the stream moves the window; the deep layer survives a resync (it is REST data)
    sync.on_message(snap(9, [["100", "1", "0", "1"]], [["101", "1", "0", "1"]]))
    assert book.deep_t == 1000


def test_okx_book_note_and_deep_settings():
    rt = fake_rt("perp", None)
    a = OkxAdapter(rt)
    assert a.deep_levels == 5000 and "5000" in a.book_note and "10 с" in a.book_note
    rt.cfg.okx_deep_levels = 0
    assert "глубже данных нет" in OkxAdapter(rt).book_note
    rt.cfg.okx_deep_levels, rt.cfg.okx_deep_refresh_s = 99999, 0.5
    b = OkxAdapter(rt)
    assert b.deep_levels == 5000 and b.deep_every == 2.0      # clamped to the API maximum / a sane period


def test_okx_deep_loop_scales_contracts_and_expires(monkeypatch):
    import flowlens.adapters.okx as okxmod
    clock = [1_000_000]
    monkeypatch.setattr(okxmod, "now_ms", lambda: clock[0])
    calls = []

    class Rest:
        async def get(self, path, params):
            calls.append((path, dict(params)))
            if len(calls) == 1:
                return {"code": "0", "msg": "", "data": [{"bids": [["100", "250", "3"]], "asks": [["101", "7", "1"]],
                                                          "ts": "1", "seqId": 5}]}
            raise RuntimeError("HTTP 429")

    rt = fake_rt("perp", Rest())
    quality, errors = [], []
    rt.quality = lambda k, d="": quality.append(k)
    rt.error = lambda m: errors.append(m)
    a = OkxAdapter(rt)
    a.mult, a.deep_every = Decimal("0.01"), 0.01

    async def go():
        t = asyncio.ensure_future(a._deep_loop())
        await asyncio.sleep(0.05)
        got = (dict(rt.book.deep_bids), dict(rt.book.deep_asks), rt.book.deep_seq, rt.book.deep_t)
        clock[0] += 31_000                   # no fresh snapshot for > 3 periods (and > 30 s)
        await asyncio.sleep(0.05)
        t.cancel()
        return got

    bids, asks, seq, t = asyncio.run(go())
    assert bids == {P("100"): P("2.5")} and asks == {P("101"): P("0.07")} and seq == 5 and t == 1_000_000
    assert calls[0] == ("/api/v5/market/books-full", {"instId": "BTC-USDT-SWAP", "sz": 5000})
    assert rt.book.deep_t is None and quality.count("deep_stale") == 1 and any("429" in e for e in errors)


def test_scale_size_rounding():
    assert scale_size("413.76", Decimal("0.01")) == "4.1376"
    assert scale_size("0", Decimal("0.01")) == "0"
    assert scale_size("7", None) == "7"
    assert scale_size("0.000000001", Decimal(1)) == "0.00000001"          # a live level never rounds to zero
    assert q8("131817.228913392") == P("131817.22891339")


# ---- parsers against recorded public responses -----------------------------------------
def test_okx_parsers_on_recorded_responses():
    mult = Decimal("0.01")
    t = parse_trade(fx("trades_swap_btc_usdt")["data"][0], 5, mult)
    assert t.side == BUY and t.qty == P("0.0133") and t.granularity == "aggregate" and t.seq is None
    t = parse_trade({"instId": "BTC-USDT", "tradeId": "1", "px": "42219.9", "sz": "0.12060306", "side": "sell",
                     "ts": "1630048897897", "count": "3", "source": "0", "seqId": 1234}, 1, None)
    assert t.side == SELL and t.count == 3 and t.qty == P("0.12060306")
    sp = fx("history_candles_spot_btc_usdt")["data"]
    assert kline_row(sp[0], True) is None                                  # confirm "0": minute not closed
    r = kline_row(sp[1], True)
    assert r["v_unknown"] == P(sp[1][5]) and abs(r["q_unknown"] - float(sp[1][7])) < 1e-6 and r["v_buy"] is None
    sw = fx("history_candles_swap_btc_usdt")["data"]
    r = kline_row(sw[1], False)
    assert r["v_unknown"] == P(sw[1][6])                                   # swap: volCcy is the base volume
    assert numeric.to_float(r["v_unknown"]) == float(sw[1][5]) * 0.01        # = contracts x ctVal
    liq = parse_liquidations({"data": [
        {"instId": "BTC-USDT-SWAP", "details": [{"bkPx": "45000.1", "posSide": "net", "side": "sell", "sz": "13", "ts": "9"},
                                                {"bkPx": "46000", "posSide": "short", "side": "buy", "sz": "2.5", "ts": "10"}]},
        {"instId": "ETH-USDT-SWAP", "details": [{"bkPx": "1", "side": "buy", "sz": "1", "ts": "1"}]}]}, "BTC-USDT-SWAP", mult, 5)
    assert [(x.side, x.qty) for x in liq] == [("long", P("0.13")), ("short", P("0.025"))]


class FakeRest:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    async def get(self, path, params=None, weight=1, timeout=15.0):
        self.calls.append((path, dict(params or {})))
        return self.routes[path]


def fake_rt(market, rest):
    book = LocalBook()
    rt = SimpleNamespace(cfg=Config(), inst=Instrument("okx", market, "BTCUSDT"), book=book, sync=OkxSync(book),
                         deriv_state=DerivState(), quality=lambda *a: None, error=lambda *a: None)
    rt.shared_rest = lambda *a: rest
    return rt


def test_okx_describe_from_recorded_instruments():
    rest = FakeRest({"/api/v5/public/instruments": fx("instruments_swap_btc_usdt")})
    rt = fake_rt("perp", rest)
    ad = OkxAdapter(rt)
    d = asyncio.run(ad.describe())
    assert rest.calls[0][1] == {"instType": "SWAP", "instId": "BTC-USDT-SWAP"}
    assert (d["base"], d["quote"]) == ("BTC", "USDT") and d["tick"] == P("0.1")
    assert d["step"] == P("0.0001")                                        # lotSz 0.01 contracts x 0.01 BTC
    assert d["contract"]["multiplier"] == "0.01" and rt.sync.size_mult == Decimal("0.01")
    rest = FakeRest({"/api/v5/public/instruments": fx("instruments_spot_btc_usdt")})
    rt = fake_rt("spot", rest)
    d = asyncio.run(OkxAdapter(rt).describe())
    assert (d["base"], d["quote"], d["step"]) == ("BTC", "USDT", P("0.00000001")) and rt.sync.size_mult is None
    inverse = fx("instruments_swap_btc_usdt")
    inverse["data"][0]["ctType"] = "inverse"
    try:
        asyncio.run(OkxAdapter(fake_rt("perp", FakeRest({"/api/v5/public/instruments": inverse}))).describe())
        raise AssertionError("inverse swaps must be rejected")
    except ValueError:
        pass
    err = FakeRest({"/api/v5/public/instruments": {"code": "51001", "msg": "Instrument ID does not exist", "data": []}})
    try:
        asyncio.run(OkxAdapter(fake_rt("perp", err)).describe())
        raise AssertionError("an OKX error code must raise")
    except Exception as e:
        assert "51001" in str(e)


def test_okx_ticker_and_deriv_messages():
    rt = fake_rt("perp", FakeRest({}))
    seen = {}
    rt.ticker = None
    rt.on_deriv = lambda ts, **kw: seen.update({k: v for k, v in kw.items() if v is not None})
    ad = OkxAdapter(rt)
    ad._on_message(fx("ticker_swap_btc_usdt") | {"arg": {"channel": "tickers", "instId": "BTC-USDT-SWAP"}}, 1)
    tk = rt.ticker
    assert tk["volume_quote"] is None and tk["volume_base"] == 226022.8403 and tk["volume_contracts"] == 22602284.03
    assert abs(tk["change_pct"] - (45044 / 46771.6 - 1) * 100) < 1e-9
    ad._on_message(fx("open_interest_swap_btc_usdt") | {"arg": {"channel": "open-interest", "instId": "BTC-USDT-SWAP"}}, 1)
    ad._on_message(fx("funding_rate_swap_btc_usdt") | {"arg": {"channel": "funding-rate", "instId": "BTC-USDT-SWAP"}}, 1)
    ad._on_message(fx("mark_price_swap_btc_usdt") | {"arg": {"channel": "mark-price", "instId": "BTC-USDT-SWAP"}}, 1)
    assert seen["oi"] == 30804.8450000000756 and seen["oi_value"] > 1e9
    assert seen["funding"] == 0.0000510488732596 and seen["next_funding"] == 1797379200000 and seen["mark"] == 45039.8
    assert rt.deriv_state.funding_interval_h == 8.0
    spot = fake_rt("spot", FakeRest({}))
    spot.ticker = None
    OkxAdapter(spot)._on_message(fx("ticker_spot_btc_usdt") | {"arg": {"channel": "tickers", "instId": "BTC-USDT"}}, 1)
    assert spot.ticker["volume_quote"] == 733311776.575489598 and spot.ticker["volume_base"] == 16262.88040451


# ---- end to end against the mock exchange ---------------------------------------------------
async def okx_scenario(tmp_path):
    mport = free_port()
    mx = MockExchange(["BTCUSDT"], levels=800)
    mx.liq_rate = 0.3
    mr = web.AppRunner(mx.app())
    await mr.setup()
    await web.TCPSite(mr, "127.0.0.1", mport).start()
    cfg = Config(ext_sources=[], db_path=str(tmp_path / "o.db"),
                 instruments=[{"exchange": "okx", "market": "spot", "symbol": "BTCUSDT"},
                              {"exchange": "okx", "market": "perp", "symbol": "BTCUSDT"}],
                 okx_rest=f"http://127.0.0.1:{mport}", okx_ws=f"ws://127.0.0.1:{mport}",
                 kline_backfill_days=0.02, liqmap_days=0.05, flush_ms=500, liq_feeds=[])
    storage = Storage(cfg.db_path)
    col = Collector(cfg, storage)
    await col.start()
    out = {}
    try:
        spot = col.runtimes["okx:spot:BTCUSDT"]
        perp = col.runtimes["okx:perp:BTCUSDT"]
        assert await wait_for(lambda: spot.status() == "LIVE" and perp.status() == "LIVE"
                              and spot.pipeline.trades_total > 20 and perp.deriv_state.open_interest is not None
                              and perp.deriv_state.mark_price is not None, 25)
        out["meta"] = (perp.inst.base, perp.inst.quote, perp.inst.step, perp.inst.contract.get("multiplier"))
        out["epoch0"] = (spot.book.epoch, perp.book.epoch)
        # sequence gap: OKX books updates withheld -> prevSeqId mismatch -> re-subscribe -> new snapshot
        mx.faults["BTCUSDT"]["okx_seq_gap"] = 1
        assert await wait_for(lambda: spot.sync.stats.gaps >= 1 and perp.sync.stats.gaps >= 1
                              and spot.book_status == "LIVE" and perp.book_status == "LIVE"
                              and spot.book.epoch > out["epoch0"][0] and perp.book.epoch > out["epoch0"][1], 15)
        out["quality"] = [k for _, k, _ in perp.events]
        assert await wait_for(lambda: sum(d.liq_long_n + d.liq_short_n for d in perp.pipeline.deriv.values()) > 0, 15)
        await asyncio.sleep(1.5)
        out["levels"] = (len(perp.book.bids), len(perp.book.asks))
        out["range"] = perp.book.known_range()
        out["sample"] = perp.pipeline.last_sample
        out["deep"] = perp.live_status()["deep_book"]
        out["source"] = perp.live_status()["book_source"]
        perp.book.clear_deep()                       # the same book without the deep layer
        out["sample_stream"] = perp.book.sample(perp.pipeline.bands, perp.pipeline.heat_pct, perp.pipeline.heat_step)
        out["range_stream"] = perp.book.known_range()
        out["deriv"] = (perp.deriv_state.open_interest, perp.deriv_state.funding_rate,
                        perp.deriv_state.funding_interval_h)
        out["ticker"] = (dict(spot.ticker), dict(perp.ticker))
        out["trades"] = (spot.pipeline.trades_total, perp.pipeline.trades_total)
        # freeze the market and compare the local books with the exchange's last view (base units)
        mx.task.cancel()
        await asyncio.sleep(0.6)
        vs, vp = mx.okx.view["BTC-USDT"], mx.okx.view["BTC-USDT-SWAP"]
        out["equal"] = (spot.book.bids == vs[0] and spot.book.asks == vs[1],
                        perp.book.bids == vp[0] and perp.book.asks == vp[1])
        out["sync"] = (spot.sync.stats.as_dict(), perp.sync.stats.as_dict())
        out["errors"] = list(perp.errors) + list(spot.errors)
        now = int(time.time() * 1000)
        out["rows"] = await storage.run(q_candles, spot.iid, now - 3600_000, now + 60_000)
        out["requests"] = dict(mx.okx.requests)
    finally:
        await col.stop()
        await mr.cleanup()
        storage.close()
    return out


def test_okx_end_to_end(tmp_path):
    out = asyncio.run(okx_scenario(tmp_path))
    base, quote, step, mult = out["meta"]
    assert (base, quote, step, mult) == ("BTC", "USDT", P("0.0001"), "0.01")
    assert out["equal"] == (True, True)            # contract sizes converted exactly, sequence kept
    assert out["levels"] == (400, 400)             # the books channel is a top-400 view
    # deep layer: books-full returned the whole mock side (< 5000 levels requested) -> nothing beyond it
    assert out["range"] == (0, None)
    assert min(out["deep"]["levels"]) > 400 and out["deep"]["age_ms"] < 30_000 and "5000" in out["source"]
    s = out["sample"]
    assert s.bids[4][2] == 1.0 and s.asks[4][2] == 1.0
    lo, hi = out["range_stream"]
    assert lo > 0 and hi is not None
    s = out["sample_stream"]
    assert s.bids[0][2] == 1.0 and s.bids[4][2] < 1.0 and s.asks[4][2] < 1.0   # 400 levels alone: 5 % -> null
    sp, pp = out["sync"]
    assert sp["gaps"] >= 1 and pp["gaps"] >= 1 and pp["applied"] > 5 and pp["resyncs"] >= 2
    assert "book_gap" in out["quality"] and "resync" in out["quality"]
    oi, funding, interval = out["deriv"]
    assert oi == 51234.5 and funding == 0.0001 and interval == 8.0
    tks, tkp = out["ticker"]
    assert tks["volume_quote"] is not None and tkp["volume_quote"] is None and tkp["volume_base"] == 12345.6
    assert out["trades"][0] > 20 and out["trades"][1] > 20
    assert not [e for e in out["errors"] if "OKX" in e[1]], out["errors"]
    kl = [r for r in out["rows"] if r["source"] == "kline"]
    tr = [r for r in out["rows"] if r["source"] == "trades"]
    assert kl and tr
    agg = aggregate_candles(kl, [r["t"] for r in kl], 60_000)
    assert all(v is None for v in agg["q_buy"])    # klines have no taker split: null, never 0
    assert out["requests"].get("open-interest-history", 0) >= 1 and out["requests"].get("funding-rate-history") == 1
    assert out["requests"].get("books-full", 0) >= 2               # spot + perp
