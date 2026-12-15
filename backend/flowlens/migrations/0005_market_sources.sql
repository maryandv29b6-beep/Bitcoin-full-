-- v5: market-wide sources: premiums, options and sentiment series (one value per
-- key and minute), Hyperliquid large trades and whale position changes.
CREATE TABLE IF NOT EXISTS ext_series (
    key TEXT NOT NULL,                  -- e.g. prem.cb.BTC, opt.dvol.ETH, fng; DEMO keys start with "demo:"
    t   INTEGER NOT NULL,               -- ms UTC (minute start; daily for fng, hourly for DVOL history)
    v   REAL NOT NULL,
    PRIMARY KEY (key, t)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ext_series_t ON ext_series (t);

CREATE TABLE IF NOT EXISTS hl_trades (
    src         TEXT NOT NULL,          -- hyperliquid | demo
    t           INTEGER NOT NULL,       -- exchange time of the taker order, ms UTC
    coin        TEXT NOT NULL,
    side        TEXT NOT NULL,          -- taker side: buy | sell
    price       REAL NOT NULL,          -- volume-weighted
    qty         REAL NOT NULL,          -- coins
    notional    REAL NOT NULL,          -- USD
    fills       INTEGER NOT NULL,
    taker       TEXT NOT NULL,
    maker       TEXT,                   -- largest counterparty
    maker_share REAL
);
CREATE INDEX IF NOT EXISTS hl_trades_t ON hl_trades (t);

CREATE TABLE IF NOT EXISTS hl_events (
    src            TEXT NOT NULL,       -- hyperliquid | demo
    t              INTEGER NOT NULL,    -- detection time (poll), ms UTC
    address        TEXT NOT NULL,
    coin           TEXT NOT NULL,
    kind           TEXT NOT NULL,       -- open | close | increase | reduce | flip
    side           TEXT NOT NULL,       -- long | short (after the change; for close: the closed side)
    size_before    REAL,
    size_after     REAL,
    notional       REAL,                -- USD value of the change at mark
    price          REAL,
    position_value REAL
);
CREATE INDEX IF NOT EXISTS hl_events_t ON hl_events (t);
