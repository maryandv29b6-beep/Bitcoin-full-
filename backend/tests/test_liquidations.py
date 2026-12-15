"""Market-wide liquidation parsers and aggregation; the liquidation map estimate."""
import pytest

from flowlens import liqmap
from flowlens.liqfeed import MarketLiq, base_of, parse_binance, parse_bybit, parse_okx


def test_base_symbols():
    assert base_of("BTCUSDT") == "BTC" and base_of("1000PEPEUSDT") == "1000PEPE"
    assert base_of("BTC-USDT-SWAP") == "BTC" and base_of("ETH-USD-SWAP") == "ETH"


def test_binance_force_order():
    ev = parse_binance({"e": "forceOrder", "E": 1, "o": {"s": "BTCUSDT", "S": "SELL", "q": "0.014", "p": "9910",
                                                          "ap": "9910", "X": "FILLED", "z": "0.014", "T": 5}})
    assert ev.side == "long" and ev.base == "BTC" and ev.notional == pytest.approx(138.74) and ev.t == 5
    assert parse_binance({"o": {"s": "ETHUSDT", "S": "BUY", "z": "1", "ap": "2000"}}).side == "short"


def test_okx_liquidation_orders_contract_sizes():
    specs = {"BTC-USDT-SWAP": {"ctVal": "0.01", "ctType": "linear"},
             "BTC-USD-SWAP": {"ctVal": "100", "ctType": "inverse"}}
    msg = {"arg": {"channel": "liquidation-orders", "instType": "SWAP"}, "data": [
        {"instId": "BTC-USDT-SWAP", "details": [{"bkPx": "50000", "posSide": "short", "side": "buy", "sz": "10", "ts": "7"}]},
        {"instId": "BTC-USD-SWAP", "details": [{"bkPx": "50000", "posSide": "net", "side": "sell", "sz": "3", "ts": "8"}]},
        {"instId": "UNKNOWN-SWAP", "details": [{"bkPx": "1", "side": "sell", "sz": "1", "ts": "9"}]}]}
    evs = parse_okx(msg, specs)
    assert len(evs) == 2                                        # unknown contract value -> skipped, not guessed
    lin, inv = evs
    assert lin.side == "short" and lin.qty == pytest.approx(0.1) and lin.notional == pytest.approx(5000)
    assert inv.side == "long" and inv.notional == pytest.approx(300) and inv.qty == pytest.approx(0.006)


def test_bybit_liquidation_side_per_docs():
    evs = parse_bybit({"topic": "liquidation.BTCUSDT", "type": "snapshot", "ts": 3,
                       "data": {"updateTime": 2, "symbol": "BTCUSDT", "side": "Buy", "size": "0.5", "price": "60000"}})
    assert evs[0].side == "long" and evs[0].notional == pytest.approx(30000) and evs[0].t == 2


def test_market_aggregation_minutes():
    m = MarketLiq()
    for t, side, px in ((60_000, "SELL", "100"), (61_000, "BUY", "100"), (125_000, "SELL", "100")):
        m.add(parse_binance({"o": {"s": "BTCUSDT", "S": side, "z": "2", "ap": px, "T": t}}))
    rows = {r["t"]: r for r in m.take_dirty()}
    assert rows[60_000]["long_usd"] == 200 and rows[60_000]["short_usd"] == 200 and rows[60_000]["long_n"] == 1
    assert rows[120_000]["long_usd"] == 200 and m.take_dirty() == []


LEV = [[10, 0.3], [25, 0.3], [50, 0.25], [100, 0.15]]


def flat(n, price=100.0, high=None, low=None):
    return [(i * 60_000, high or price, low or price, price) for i in range(n)]


def test_liqmap_levels_from_new_open_interest():
    res = liqmap.build([(0, 1000.0), (60_000, 1100.0)], flat(3), LEV, mmr=0.005)
    ent = res["entries"]
    assert len(ent) == 8
    shorts = sorted(e["price"] for e in ent if e["side"] == "short")
    longs = sorted(e["price"] for e in ent if e["side"] == "long")
    assert shorts == pytest.approx([100.5, 101.5, 103.5, 109.5])   # 100x, 50x, 25x, 10x
    assert longs == pytest.approx([90.5, 96.5, 98.5, 99.5])
    # new notional 100 x 100 = 10,000 per side split 30/30/25/15 %
    assert sum(e["notional"] for e in ent if e["side"] == "long") == pytest.approx(10_000)
    s = liqmap.summarize(ent, 100.0)
    up1 = next(m for m in s["moves"] if m["move_pct"] == 1)
    assert up1["up"] == pytest.approx(1500)                          # only the 100x shorts within +1 %
    assert s["key_levels"][0]["side"] == "short" and s["key_levels"][-1]["side"] == "long"


def test_liqmap_crossing_and_closing():
    candles = flat(2) + [(120_000, 102.0, 100.0, 101.0), (180_000, 101.0, 101.0, 101.0)]
    oi = [(0, 1000.0), (60_000, 1100.0), (180_000, 1050.0)]
    res = liqmap.build(oi, candles, LEV, mmr=0.005)
    ent = res["entries"]
    gone = sorted(e["price"] for e in ent if e["t_end"] is not None)
    assert gone == pytest.approx([100.5, 101.5])                     # the high of 102 reached them
    open_ = [e for e in ent if e["t_end"] is None]
    # open before closing: 20,000 - (0.25 + 0.15) x 10,000 = 16,000; OI -50 at 101 closes 2 x 50 x 101
    left = 16_000 * (1 - 10_100 / 16_000)
    assert sum(e["notional"] for e in open_) == pytest.approx(left)


def test_liqmap_survives_open_interest_drop_below_model():
    # OI rises, then falls further than everything the model opened, then rises again
    oi = [(0, 1000.0), (60_000, 1010.0), (120_000, 900.0), (180_000, 950.0)]
    res = liqmap.build(oi, flat(5), LEV, mmr=0.005)
    ent = res["entries"]
    first = [e for e in ent if e["t_open"] == 60_000]
    assert all(e["t_end"] == 120_000 for e in first)          # closed, not left hanging
    second = [e for e in ent if e["t_open"] == 180_000]
    assert len(second) == 8 and all(e["t_end"] is None for e in second)
    assert sum(e["notional"] for e in second) == pytest.approx(2 * 50 * 100)
