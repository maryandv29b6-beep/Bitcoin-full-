-- v4: market-wide liquidations from several exchanges, per exchange, base asset
-- and minute. Notional in quote currency (USD-like); side = liquidated position.
CREATE TABLE IF NOT EXISTS liq_market_1m (
    exchange  TEXT NOT NULL,
    base      TEXT NOT NULL,
    t         INTEGER NOT NULL,         -- minute start, exchange time, ms UTC
    long_usd  REAL NOT NULL,
    short_usd REAL NOT NULL,
    long_n    INTEGER NOT NULL,
    short_n   INTEGER NOT NULL,
    PRIMARY KEY (exchange, base, t)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS liq_market_t ON liq_market_1m (t);
