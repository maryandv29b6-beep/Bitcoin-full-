-- v3: discrete events. Large market orders (grouped taker fills) and walls
-- (price buckets with large resting notional, with lifetime and end reason).
CREATE TABLE IF NOT EXISTS big_orders (
    instrument_id INTEGER NOT NULL,
    t        INTEGER NOT NULL,          -- exchange trade time, ms UTC
    side     TEXT NOT NULL,             -- buy | sell (aggressor)
    price    REAL NOT NULL,             -- volume-weighted price of the fills
    p_min    REAL, p_max REAL,
    qty      REAL NOT NULL,             -- base units
    notional REAL NOT NULL,             -- quote units
    fills    INTEGER NOT NULL,
    PRIMARY KEY (instrument_id, t, side)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS walls (
    instrument_id INTEGER NOT NULL,
    side      TEXT NOT NULL,            -- bid | ask
    price_lo  REAL NOT NULL,
    price_hi  REAL NOT NULL,
    t_start   INTEGER NOT NULL,         -- local sampling time, ms UTC
    t_end     INTEGER NOT NULL,
    max_notional REAL NOT NULL,
    avg_notional REAL NOT NULL,
    end_reason TEXT NOT NULL,           -- filled | pulled | range | gap
    PRIMARY KEY (instrument_id, side, price_lo, t_start)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS walls_t_end ON walls (instrument_id, t_end);
