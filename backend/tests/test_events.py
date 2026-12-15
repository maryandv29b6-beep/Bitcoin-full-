"""Large market orders (grouped taker fills) and wall lifetime tracking."""
from flowlens import numeric
from flowlens.book import BookSample
from flowlens.events import BigOrderTracker, WallTracker
from flowlens.models import BUY, SELL, Trade

P = numeric.parse


def tr(t, side, price, qty, recv=None):
    return Trade(trade_id=t, seq=None, t_exch=t, t_recv=recv if recv is not None else t, price=P(price),
                 qty=P(qty), side=side, count=1, granularity="aggregate")


def test_sweep_fills_are_grouped_into_one_order():
    b = BigOrderTracker(min_notional=100_000)
    for px in ("100000", "100001", "100002"):            # one taker order eating three levels
        b.add(tr(1000, BUY, px, "0.5"))
    b.add(tr(1001, BUY, "100002", "0.1"))                # next order: closes the previous one
    out = b.take()
    assert len(out) == 1
    o = out[0]
    assert o["side"] == "buy" and o["records"] == 3 and abs(o["qty"] - 1.5) < 1e-12
    assert o["p_min"] == 100000 and o["p_max"] == 100002
    assert abs(o["price"] - 100001) < 1e-6                # volume-weighted price
    assert abs(o["notional"] - 150001.5) < 1e-6


def test_small_orders_and_side_changes():
    b = BigOrderTracker(min_notional=100_000)
    b.add(tr(1000, BUY, "100000", "0.5"))
    b.add(tr(1000, SELL, "100000", "2"))                 # same time, other side -> separate order
    b.flush(5000)                                         # idle -> closes the sell order
    out = b.take()
    assert [o["side"] for o in out] == ["sell"]           # the 50k buy stays below the threshold


def sample(bids, asks, lo=0, hi=10**9):
    """bids/asks: {bucket index: qty (base units)} with a bucket step of 10."""
    return BookSample(best_bid=0, best_ask=0, mid=0.0, bids=[], asks=[],
                      heat_bid={k: P(str(v)) for k, v in bids.items()},
                      heat_ask={k: P(str(v)) for k, v in asks.items()}, heat_lo_idx=lo, heat_hi_idx=hi)


def normal_bids():
    return {i: 1 for i in range(9900, 9990)}             # 90 ordinary buckets around $100k


def test_wall_lifetime_pulled_and_filled():
    w = WallTracker(step=P("10"), min_notional=1_000_000, min_duration_ms=30_000)
    bids = normal_bids()
    bids[9950] = 50                                       # $4.98M wall at 99,500..99,510
    t = 0
    for _ in range(40):                                   # stands for 40 s
        w.on_sample(t, sample(bids, {10010: 1}))
        t += 1000
    assert len(w.active_walls(t)) == 1
    del bids[9950]                                        # removed without trades in the bucket
    for _ in range(3):
        w.on_sample(t, sample(bids, {10010: 1}))
        t += 1000
    out = w.take()
    assert len(out) == 1 and out[0]["end_reason"] == "pulled" and out[0]["side"] == "bid"
    assert out[0]["t_end"] - out[0]["t_start"] == 39_000
    # a second wall that price trades through
    bids[9940] = 60
    for _ in range(35):
        w.on_sample(t, sample(bids, {10010: 1}))
        t += 1000
    w.on_trade(P("99405"))                                # sells reached the wall
    del bids[9940]
    w.on_sample(t, sample(bids, {10010: 1}))
    out = w.take()
    assert len(out) == 1 and out[0]["end_reason"] == "filled"


def test_short_dips_do_not_split_a_wall_and_short_walls_are_ignored():
    w = WallTracker(step=P("10"), min_notional=1_000_000, min_duration_ms=30_000)
    bids = normal_bids()
    t = 0
    for i in range(60):
        b = dict(bids)
        if i != 20:                                       # one sample without the wall
            b[9950] = 50
        w.on_sample(t, sample(b, {}))
        t += 1000
    assert len(w.active_walls(t)) == 1 and w.take() == []
    bids[9960] = 50                                       # a 5-second wall is not recorded
    for _ in range(5):
        w.on_sample(t, sample(bids, {}))
        t += 1000
    del bids[9960]
    for _ in range(4):
        w.on_sample(t, sample(bids, {}))
        t += 1000
    assert all(x["price_lo"] != 99600 for x in w.take())
