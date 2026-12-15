"""Configuration: defaults < JSON file (FLOWLENS_CONFIG or ./flowlens.config.json) < env vars.

No secrets live here. Telegram credentials are entered in the UI and stored
in the local database only.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class InstrumentCfg:
    exchange: str
    market: str
    symbol: str
    # optional overrides of storage steps (price units, e.g. "10" USDT)
    heatmap_step: Optional[str] = None
    footprint_step: Optional[str] = None
    depth: Optional[int] = None          # Bybit orderbook depth / Binance snapshot limit (OKX: fixed 400)
    big_order_usd: Optional[float] = None  # large market order threshold, quote units
    wall_usd: Optional[float] = None       # minimum wall size (bucket notional), quote units


DEFAULT_INSTRUMENTS = [
    {"exchange": "binance", "market": "spot", "symbol": "BTCUSDT"},
    {"exchange": "binance", "market": "spot", "symbol": "ETHUSDT"},
    {"exchange": "binance", "market": "perp", "symbol": "BTCUSDT"},
    {"exchange": "bybit", "market": "spot", "symbol": "BTCUSDT"},
    {"exchange": "bybit", "market": "perp", "symbol": "BTCUSDT"},
    {"exchange": "okx", "market": "spot", "symbol": "BTCUSDT"},     # BTC-USDT
    {"exchange": "okx", "market": "perp", "symbol": "BTCUSDT"},     # BTC-USDT-SWAP
]

DEMO_INSTRUMENTS = [
    {"exchange": "demo", "market": "spot", "symbol": "BTCUSDT"},
    {"exchange": "demo", "market": "perp", "symbol": "ETHUSDT"},
]


@dataclass
class Config:
    host: str = "127.0.0.1"
    port: int = 8000
    db_path: str = "data/flowlens.db"
    demo: bool = False
    instruments: List[Dict[str, Any]] = field(default_factory=lambda: [dict(x) for x in DEFAULT_INSTRUMENTS])
    sample_ms: int = 1000                 # book sampling period
    heatmap_range_pct: float = 3.0        # heatmap rows recorded within ±% of mid
    big_order_usd: float = 250_000.0      # taker orders at least this large are stored as events
    liq_feeds: List[str] = field(default_factory=lambda: ["binance", "okx", "bybit"])  # market-wide liquidations
    bybit_liq_symbols: int = 50           # Bybit: most traded USDT perpetuals to subscribe
    liq_retention_days: float = 7.0
    liqmap_days: float = 7.0              # history used by the liquidation map estimate
    # leverage tiers and their share of newly opened interest (estimate assumptions)
    liqmap_leverages: List[List[float]] = field(default_factory=lambda: [[10, 0.30], [25, 0.30], [50, 0.25], [100, 0.15]])
    liqmap_mmr: float = 0.005             # maintenance margin rate used for liquidation prices
    wall_usd: float = 1_000_000.0         # floor for walls (also >= 5x the median bucket)
    kline_backfill_days: float = 3.0      # candle history from exchange klines at startup
    retention_days: float = 14.0
    flush_ms: int = 2000
    live_push_ms: int = 250               # UI update period (4 Hz)
    stale_after_s: float = 10.0           # no messages -> STALE
    reconnect_after_s: float = 30.0       # no messages -> reconnect
    coverage_refresh_min_s: float = 300.0
    demo_history_hours: float = 6.0       # DEMO only: synthetic history (always labelled DEMO)
    record_raw: bool = False              # record raw exchange messages for replay
    raw_dir: str = "data/raw"
    raw_retention_hours: float = 6.0
    # REST/WS endpoints (overridable to point at the mock exchange in tests)
    binance_spot_rest: str = "https://api.binance.com"
    binance_spot_ws: str = "wss://stream.binance.com:9443"
    binance_perp_rest: str = "https://fapi.binance.com"
    # USD-M futures WebSocket is split into routes since the 2026 upgrade notice:
    # depth on /public, aggTrade / markPrice / forceOrder on /market.
    binance_perp_ws_public: str = "wss://fstream.binance.com/public"
    binance_perp_ws_market: str = "wss://fstream.binance.com/market"
    bybit_rest: str = "https://api.bybit.com"
    okx_rest: str = "https://www.okx.com"
    okx_ws: str = "wss://ws.okx.com"      # port 443; OKX is retiring port 8443
    okx_deep_levels: int = 5000           # OKX: REST snapshot levels beyond the streamed 400 (0 = off)
    okx_deep_refresh_s: float = 10.0      # OKX: deep snapshot period (~55 KB gzip per 5000 levels)
    bybit_ws: str = "wss://stream.bybit.com"
    binance_weight_limit: int = 6000      # REQUEST_WEIGHT per minute (spot); we use at most 70%
    # ---- market-wide sources (public, no keys); remove a name from ext_sources to disable it
    ext_sources: List[str] = field(default_factory=lambda: ["options", "hyperliquid", "premiums", "fng", "calendar"])
    ext_retention_days: float = 30.0      # premiums / options / sentiment series, Hyperliquid events
    options_currencies: List[str] = field(default_factory=lambda: ["BTC", "ETH"])   # Deribit
    options_poll_s: float = 300.0
    hl_coins: List[str] = field(default_factory=list)  # trade stream; empty = instrument bases + most traded
    hl_auto_coins: int = 8
    hl_big_trade_usd: float = 250_000.0   # merged taker order at least this large = large trade
    hl_leaderboard_top: int = 100         # largest accounts tracked (0 = do not download the leaderboard)
    hl_leaderboard_hours: float = 6.0
    hl_track_max: int = 150               # wallets polled for positions (leaderboard + large-trade takers)
    hl_poll_rps: float = 1.0              # clearinghouseState requests per second (weight 2 of 1200/min)
    hl_mm_positions: int = 25             # more open positions = market maker / vault, excluded
    hl_event_usd: float = 500_000.0       # position change at least this large = whale event
    hl_whale_min_usd: float = 1_000_000.0 # positions shown in the whale lists
    hl_near_liq_pct: float = 5.0          # "near liquidation" = mark within this % of the liquidation price
    premium_coins: List[str] = field(default_factory=lambda: ["BTC", "ETH"])
    premium_poll_s: float = 15.0
    premium_backfill_hours: float = 24.0  # history from 1-minute candles at startup
    fng_poll_s: float = 1800.0
    calendar_poll_s: float = 3600.0       # the weekly export is rate limited (never below 600 s)
    calendar_countries: List[str] = field(default_factory=lambda: ["USD"])
    calendar_min_impact: str = "Medium"   # Low | Medium | High
    deribit_rest: str = "https://www.deribit.com"
    hl_rest: str = "https://api.hyperliquid.xyz"
    hl_ws: str = "wss://api.hyperliquid.xyz/ws"
    hl_stats: str = "https://stats-data.hyperliquid.xyz"
    coinbase_rest: str = "https://api.exchange.coinbase.com"
    upbit_rest: str = "https://api.upbit.com"
    fng_url: str = "https://api.alternative.me/fng/"
    calendar_url: str = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    static_dir: Optional[str] = None

    def instrument_cfgs(self) -> List[InstrumentCfg]:
        items = DEMO_INSTRUMENTS if self.demo else self.instruments
        return [InstrumentCfg(**x) for x in items]

    def public(self) -> Dict[str, Any]:
        d = asdict(self)
        d.pop("static_dir", None)
        return d


def _coerce(cur: Any, raw: str) -> Any:
    if isinstance(cur, bool):
        return raw.lower() in ("1", "true", "yes", "on")
    if isinstance(cur, int):
        return int(raw)
    if isinstance(cur, float):
        return float(raw)
    if isinstance(cur, list):
        return json.loads(raw)
    return raw


def load(path: Optional[str] = None, **overrides: Any) -> Config:
    cfg = Config()
    p = path or os.environ.get("FLOWLENS_CONFIG") or "flowlens.config.json"
    if Path(p).exists():
        data = json.loads(Path(p).read_text("utf-8"))
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
    for k in list(vars(cfg)):
        env = os.environ.get("FLOWLENS_" + k.upper())
        if env is not None:
            setattr(cfg, k, _coerce(getattr(cfg, k), env))
    for k, v in overrides.items():
        if v is not None and hasattr(cfg, k):
            setattr(cfg, k, v)
    return cfg
