"""Market-wide sources: parsers and formulas on fixtures captured from the real
APIs (trimmed; wallet addresses replaced), plus edge cases."""
import json
import math
from pathlib import Path

import pytest

from flowlens.sources import hyperliquid as hl
from flowlens.sources import options as op
from flowlens.sources import premiums as pr
from flowlens.sources import sentiment as se
from flowlens.sources.synth import HlSynth

FX = Path(__file__).parent / "fixtures" / "ext"


def fx(name):
    return json.loads((FX / f"{name}.json").read_text("utf-8"))


# ---- options --------------------------------------------------------------------------

def test_parse_instrument_names():
    assert op.parse_name("BTC-1JAN27-30000-C")[:2] == ("BTC", "1JAN27")
    cur, code, t, k, typ = op.parse_name("ETH-27DEC26-1250-P")
    assert (cur, k, typ) == ("ETH", 1250.0, "P")
    assert t == 1798358400000                      # 2026-12-27 08:00 UTC, Deribit expiry time
    assert op.parse_name("XRP_USDC-30JAN26-0d625-C")[3] == 0.625
    for bad in ("BTC-PERPETUAL", "BTC-27DEC26", "BTC-32DEC26-1-C", "BTC-27XXX26-1-C", "BTC-27DEC26-1-X"):
        assert op.parse_name(bad) is None


def test_black76_delta_parity_and_atm():
    c = op.bs_delta(100.0, 110.0, 0.25, 0.6, True)
    p = op.bs_delta(100.0, 110.0, 0.25, 0.6, False)
    assert c - p == pytest.approx(1.0)
    assert op.bs_delta(100.0, 100.0, 1e-6, 0.5, True) == pytest.approx(0.5, abs=1e-3)
    assert op.bs_delta(100.0, 100.0, 0.0, 0.5, True) is None


def test_max_pain_matches_brute_force():
    strikes = {90.0: (5.0, 40.0), 100.0: (30.0, 30.0), 110.0: (50.0, 2.0), 120.0: (10.0, 0.0)}

    def payout(s):
        return sum(c * max(s - k, 0) + p * max(k - s, 0) for k, (c, p) in strikes.items())
    assert op.max_pain(strikes) == min(strikes, key=payout)
    assert op.max_pain({}) is None


def test_flat_smile_has_zero_risk_reversal():
    fwd, t = 100.0, 30 / 365
    smile = {float(k): 50.0 for k in range(50, 200, 5)}
    c25 = op.iv_at_delta(fwd, t, smile, True)
    p25 = op.iv_at_delta(fwd, t, smile, False)
    assert c25 == pytest.approx(50.0) and p25 == pytest.approx(50.0)
    assert op.atm_iv(fwd, smile, smile) == pytest.approx(50.0)
    assert op.iv_at_delta(fwd, t, {150.0: 50.0}, True) is None        # cannot bracket 25 delta: no guess


def test_options_summary_on_real_deribit_response():
    d = fx("deribit_book_btc")
    now = d["result"][0]["creation_timestamp"]
    a = op.analyze(d["result"], now)
    assert [x["expiry"] for x in a["expiries"]] == ["18DEC26", "25DEC26"]
    e = a["expiries"][0]
    assert e["friday"] and e["dte"] == pytest.approx(2.836, abs=1e-3)
    assert e["calls_oi"] == pytest.approx(18590.9) and e["puts_oi"] == pytest.approx(13527.6)
    assert e["pc_oi"] == pytest.approx(13527.6 / 18590.9)
    assert e["max_pain"] == 51000.0 and a["expiries"][1]["max_pain"] == 62000.0
    # ATM IV: the two OTM strikes around the forward, interpolated in ln K
    rows = [r for r in d["result"] if "-18DEC26-" in r["instrument_name"]]
    fwd = e["forward"]
    puts = {op.parse_name(r["instrument_name"])[3]: r["mark_iv"] for r in rows if r["instrument_name"].endswith("-P")}
    calls = {op.parse_name(r["instrument_name"])[3]: r["mark_iv"] for r in rows if r["instrument_name"].endswith("-C")}
    k0 = max(k for k in puts if k < fwd)
    k1 = min(k for k in calls if k >= fwd)
    w = (math.log(fwd) - math.log(k0)) / (math.log(k1) - math.log(k0))
    assert e["atm_iv"] == pytest.approx(puts[k0] + w * (calls[k1] - puts[k0]))
    assert e["rr25"] == pytest.approx(-17.06, abs=0.01)             # puts richer than calls (steep put skew)
    assert e["bf25"] == pytest.approx(2.01, abs=0.01)
    assert a["totals"]["pc_oi"] == pytest.approx(105549.2 / 136661.8)
    assert a["index"] == pytest.approx(45320.11)
    assert a["levels"]["calls"][0] == {"k": 60000.0, "oi": pytest.approx(9222.8)}
    assert a["levels"]["puts"][0] == {"k": 40000.0, "oi": pytest.approx(10187.8)}
    # past expiries are ignored
    assert op.analyze(d["result"], 1797580800000 + 1)["expiries"][0]["expiry"] == "25DEC26"


def test_constant_maturity_interpolation():
    term = [{"dte": 10.0, "atm_iv": 60.0, "rr25": -10.0}, {"dte": 50.0, "atm_iv": 50.0, "rr25": -6.0}]
    w = 0.5
    var = (1 - w) * 60 ** 2 * 10 + w * 50 ** 2 * 50
    assert op.const_maturity(term, "atm_iv") == pytest.approx(math.sqrt(var / 30))
    assert op.const_maturity(term, "rr25", variance=False) == pytest.approx(-8.0)
    assert op.const_maturity(term[:1], "atm_iv") == 60.0                      # nearest when not bracketed
    assert op.const_maturity([], "atm_iv") is None


def test_dvol_parser():
    rows = op.parse_dvol(fx("deribit_dvol_btc"))
    assert len(rows) == 7 and rows == sorted(rows) and rows[0] == (1797310800000, 72.72)


# ---- Hyperliquid -------------------------------------------------------------------------

def test_trades_side_and_wallets():
    trades = hl.parse_trades(fx("hl_trades_btc"))
    assert len(trades) == 10
    raw = fx("hl_trades_btc")["data"]
    for t, r in zip(trades, raw):
        assert t.buyer == r["users"][0] and t.seller == r["users"][1]
        assert t.side == ("buy" if r["side"] == "B" else "sell")
        assert t.taker == (t.buyer if r["side"] == "B" else t.seller)
    assert hl.parse_trades({"channel": "trades", "data": [{"coin": "BTC", "side": "X", "px": "1", "sz": "1", "users": ["a", "b"]}]}) == []


def test_big_trades_merge_fills_of_one_taker():
    bt = hl.BigTrades(min_usd=100_000)
    mk = lambda px, sz, taker, t=1000, side="B": {"coin": "BTC", "side": side, "px": str(px), "sz": str(sz), "time": t,
                                                  "tid": 1, "users": [taker, "0xm"] if side == "B" else ["0xm", taker]}
    got = []
    bt.on_big = got.append
    bt.add(hl.parse_trades([mk(50000, 1, "0xa"), mk(50010, 1, "0xa"), mk(50000, 0.1, "0xb")]), now=0)
    bt.add(hl.parse_trades([mk(50020, 1, "0xa")]), now=500)        # same order, a later message
    assert got == []                                                # still open: not idle yet
    bt.flush(now=2500)
    assert len(got) == 1
    g = got[0]
    assert g["taker"] == "0xa" and g["fills"] == 3 and g["qty"] == pytest.approx(3.0)
    assert g["price"] == pytest.approx((50000 + 50010 + 50020) / 3)
    assert g["side"] == "buy" and g["maker"] == "0xm" and g["big_makers"] == ["0xm"]
    assert bt.take() == got and bt.take() == []


def test_clearinghouse_parser_real_payload():
    acct, pos = hl.parse_clearinghouse(fx("hl_clearinghouse"))
    assert acct == pytest.approx(29532843.8323329985)
    p = pos[0]
    assert (p.coin, p.size, p.lev, p.lev_type) == ("BTC", -158.00244, 20.0, "cross")
    assert p.value == pytest.approx(7161776.59788) and p.liq_px == pytest.approx(211246.7999526158)
    assert hl.parse_clearinghouse(None) == (None, [])


def test_meta_ctxs_parser():
    m = hl.parse_meta_ctxs(fx("hl_meta_ctxs"))
    assert m["BTC"]["mark"] == 45340.0 and m["BTC"]["oi"] == pytest.approx(45512.57866) and m["BTC"]["max_lev"] == 40


def _lb_bytes(rows):
    return json.dumps({"leaderboardRows": [{"ethAddress": a, "accountValue": v, "windowPerformances": [["day", {"pnl": "1", "roi": "0", "vlm": "2"}]],
                                            "prize": 0, "displayName": None} for a, v in rows]}, indent=2).encode()


@pytest.mark.parametrize("chunk", [1, 7, 64, 4096])
def test_leaderboard_scanner_streams_any_chunking(chunk):
    rows = [(f"0x{i:040x}", f"{(i * 37) % 101 * 1000.5:.4f}") for i in range(1, 60)]
    data = _lb_bytes(rows)
    sc = hl.LeaderboardScanner(5)
    for i in range(0, len(data), chunk):
        sc.feed(data[i:i + chunk])
    want = sorted(((float(v), a) for a, v in rows), reverse=True)[:5]
    assert sc.result() == [(a, v) for v, a in want] and sc.rows == 59


def test_leaderboard_scanner_key_order_independent():
    data = b'{"leaderboardRows":[{"accountValue":"5","ethAddress":"0x' + b"1" * 40 + b'"},{"accountValue":"9","ethAddress":"0x' + b"2" * 40 + b'"}]}'
    sc = hl.LeaderboardScanner(1)
    sc.feed(data)
    assert sc.result() == [("0x" + "2" * 40, 9.0)]


def _pos(coin, size, entry=100.0, liq=None, value=None):
    return hl.HlPosition(coin, size, entry, abs(size) * entry if value is None else value, 0.0, 10.0, "cross", liq, None)


def test_whale_tracker_events_and_market_makers():
    tr = hl.WhaleTracker(max_wallets=10, mm_positions=3, event_min_usd=1000)
    tr.marks = {"BTC": 100.0, "ETH": 10.0}
    tr.add_trader("0xa", 0)
    assert tr.on_state("0xa", 1, 5e4, [_pos("BTC", 50)]) == []                    # first poll: baseline only
    evs = tr.on_state("0xa", 2, 5e4, [_pos("BTC", 80), _pos("ETH", -500)])
    kinds = {(e["coin"], e["kind"], e["side"]) for e in evs}
    assert kinds == {("BTC", "increase", "long"), ("ETH", "open", "short")}
    evs = tr.on_state("0xa", 3, 5e4, [_pos("BTC", -20)])
    assert {(e["coin"], e["kind"]) for e in evs} == {("BTC", "flip"), ("ETH", "close")}
    flip = next(e for e in evs if e["kind"] == "flip")
    assert flip["notional"] == pytest.approx(100 * 100.0) and flip["size_before"] == 80 and flip["size_after"] == -20
    assert tr.on_state("0xa", 4, 5e4, [_pos("BTC", -21)]) == []                    # < 10 % change: no event
    tr.add_trader("0xmm", 5)
    tr.on_state("0xmm", 6, 1e9, [_pos(c, 1) for c in ("A", "B", "C", "D")])
    assert "0xmm" not in tr.wallets and "0xmm" in tr.excluded
    tr.add_trader("0xmm", 7)                                                        # stays excluded
    assert "0xmm" not in tr.wallets


def test_whale_views_near_liquidation_and_aggregates():
    tr = hl.WhaleTracker()
    tr.marks = {"BTC": 100.0}
    tr.add_trader("0xl", 0)
    tr.add_trader("0xs", 0)
    tr.on_state("0xl", 1, 1e6, [_pos("BTC", 30_000, entry=110.0, liq=97.0)])     # long, 3 % above liquidation
    tr.on_state("0xs", 1, 1e6, [_pos("BTC", -10_000, entry=90.0, liq=150.0)])
    ps = {p["address"]: p for p in tr.positions()}
    assert ps["0xl"]["liq_dist_pct"] == pytest.approx(3.0) and ps["0xs"]["liq_dist_pct"] == pytest.approx(50.0)
    assert ps["0xl"]["value"] == pytest.approx(3e6)                                # at mark, not entry
    agg = tr.aggregates(tr.positions())[0]
    assert agg["long_usd"] == pytest.approx(3e6) and agg["short_usd"] == pytest.approx(1e6)
    assert agg["net_usd"] == pytest.approx(2e6) and agg["avg_entry_long"] == pytest.approx(110.0)
    only_long = [p for p in tr.positions() if p["side"] == "long"]
    a1 = tr.aggregates(only_long)[0]                                               # one side empty
    assert a1["avg_entry_short"] is None and not any(k.startswith("_") for k in a1)


def test_tracker_capacity_prefers_leaderboard_wallets():
    tr = hl.WhaleTracker(max_wallets=3)
    tr.set_leaderboard([("0x1", 9e6), ("0x2", 8e6)], 0)
    for a in ("0xt1", "0xt2", "0xt3"):
        tr.add_trader(a, 1)
    assert set(tr.wallets) >= {"0x1", "0x2"} and len(tr.wallets) == 3
    tr.set_leaderboard([("0x2", 8e6)], 2)                                           # 0x1 dropped from the leaderboard
    assert "0x1" not in tr.wallets


def test_synthetic_exchange_is_parseable():
    s = HlSynth(seed=1, n_wallets=5)
    assert hl.parse_meta_ctxs(s.meta())["BTC"]["mark"] > 0
    acct, pos = hl.parse_clearinghouse(s.clearinghouse(next(iter(s.wallets))))
    assert acct > 0 and pos
    assert all(t.taker for t in hl.parse_trades(s.step(5.0, 1)))


def test_synthetic_whales_are_liquidated_when_the_mark_crosses():
    s = HlSynth(seed=4, n_wallets=30)
    for i in range(600):                                     # ~50 minutes of synthetic time
        s.step(5.0, i * 5000)
        for a, ps in s.wallets.items():
            if a.startswith("0x" + "f" * 30):
                continue
            for c, (size, entry, lev) in ps.items():
                liq = HlSynth.liq_px(size, entry, lev)
                assert (s.prices[c] > liq) if size > 0 else (s.prices[c] < liq), (a, c)


# ---- premiums ------------------------------------------------------------------------------

def test_premium_formulas_on_real_tickers():
    cb = pr.coinbase_mid(fx("coinbase_ticker_btc"))
    assert cb == pytest.approx((45321.92 + 45321.93) / 2)
    usdt = pr.coinbase_mid(fx("coinbase_ticker_usdt"))
    ref = pr.okx_mid(fx("okx_ticker_btc"))
    assert ref == pytest.approx((45487 + 45487.1) / 2)
    assert pr.premium_pct(cb, ref) == pytest.approx((cb / ref - 1) * 100)
    assert pr.premium_pct(cb, ref * usdt) > pr.premium_pct(cb, ref)                 # USDT below 1 USD
    up = pr.upbit_prices(fx("upbit_ticker"))
    assert up["KRW-BTC"] == 61664000.0 and "KRW-USDT" in up
    k = pr.korea_pct(up["KRW-BTC"], up["KRW-USDT"], ref)
    assert k == pytest.approx((61664000.0 / up["KRW-USDT"] / ref - 1) * 100)
    assert pr.premium_pct(None, ref) is None and pr.korea_pct(1.0, None, 1.0) is None


def test_candle_parsers_align_on_minutes():
    cb = pr.coinbase_closes(fx("coinbase_candles_btc"))
    up = pr.upbit_closes(fx("upbit_candles_btc"))
    ok = pr.okx_closes(fx("okx_candles_btc"))
    for d in (cb, up, ok):
        assert d and all(t % 60_000 == 0 for t in d)
    t = 1797336180000
    assert cb[t] == 45463.27 and ok[t] == 45473.4
    rows = pr.history_rows("BTC", cb, ok, {t: 0.999}, {}, {})
    got = {k: v for k, tt, v in rows if tt == t}
    assert got["prem.cb.BTC"] == pytest.approx((45463.27 / 45473.4 - 1) * 100)
    assert got["prem.cbadj.BTC"] == pytest.approx((45463.27 / (45473.4 * 0.999) - 1) * 100)
    assert "prem.kr.BTC" not in got                                                  # no Upbit data: no value
    assert pr.binance_closes([[t, "1", "1", "1", "2.5", "0"]]) == {t: 2.5}


# ---- sentiment -----------------------------------------------------------------------------

def test_fear_and_greed_parser():
    rows = se.parse_fng(fx("fng"))
    assert rows == [(1797292800000, 5, "Extreme Fear")]
    assert se.parse_fng({"data": [{"timestamp": "x", "value": "1"}]}) == []


def test_calendar_filters_and_timezones():
    raw = fx("ff_calendar")
    ev = se.parse_calendar(raw, ["USD"], "High")
    assert ev and all(e["country"] == "USD" and e["impact"] == "High" for e in ev)
    ppi = next(e for e in ev if e["title"] == "PPI m/m")
    assert ppi["t"] == 1797341400000                     # 2026-12-15 08:30 at -05:00 = 13:30 UTC
    assert ev == sorted(ev, key=lambda e: e["t"])
    med = se.parse_calendar(raw, ["USD"], "Medium")
    assert len(med) > len(ev)
    assert len(se.parse_calendar(raw, [], "Low")) == len(raw)
