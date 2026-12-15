// Types, API client, live stream and formatting helpers.

export type Num = number | null;

export interface Instrument {
  key: string; exchange: string; market: string; symbol: string; base: string; quote: string;
  tickSize: string; quantityStep: string; demo: boolean; status: string; ready: boolean;
  last_price: Num; ticker: { last?: number; change_pct?: number; volume_quote?: number | null; volume_base?: number | null } | null;
  steps: { footprint: string | null; heatmap: string | null }; sync_rules: string; last_error: string | null;
  contractSpec: Record<string, unknown>;
}

export interface Belt { lo: number; hi: number; bid: { value: Num[]; z: Num[]; status: string[] }; ask: { value: Num[]; z: Num[]; status: string[] } }

export interface ChartData {
  inst: string; tf: string; from: number; to: number; status: string;
  source: { exchange: string; market: string; sync_rules: string; demo: boolean };
  units: { price: string; base: string; quote: string };
  availability: Record<string, Num | string>;
  quality: { t_start: number; kind: string; detail: string }[];
  t: number[];
  live_index: number | null;
  candles: {
    o: Num[]; h: Num[]; l: Num[]; c: Num[]; v_buy: Num[]; v_sell: Num[]; q_buy: Num[]; q_sell: Num[];
    n_buy: Num[]; n_sell: Num[]; n_total: Num[]; complete: boolean[]; minutes: number[]; source: string[][];
  };
  depth: { samples: number[]; time_cov: number[]; mid: Num[]; spread_bps: Num[]; lag_ms: Num[]; epoch_start: boolean[] };
  indicators: {
    params: Record<string, unknown>; params_hash: string; algorithm: string; units: { book: string; trades: string };
    flow: { buy: Num[]; sell: Num[]; delta: Num[]; total: Num[]; trades_delta: Num[]; trades_buy: Num[]; trades_sell: Num[]; trades_total: Num[]; cvd: Num[]; cvd_partial: boolean[] };
    anomaly: { buy: { ratio: Num[]; z: Num[]; status: string[] }; sell: { ratio: Num[]; z: Num[]; status: string[] };
      peaks: { t: number; t0: number; t1: number; side: string; sum: number; ratio: number; candles: number }[] };
    ob_delta: Record<string, { bid: Num[]; ask: Num[]; delta: Num[]; cov_bid: Num[]; cov_ask: Num[] }>;
    ob_delta_ext: Record<string, { bid: Num[]; ask: Num[]; delta: Num[]; cov_bid: Num[]; cov_ask: Num[] }>;
    dominance: { mode: string; lines: Record<string, Num[]>; range: [number, number]; neutral: number };
    dynamics: { lag: number; ema: number; lines: Record<string, Num[]>; unit: string };
    belts: { base: string; slots: number; threshold: number; items: Belt[] };
    rsi: { period: number; values: Num[]; live?: Num };
    macd: { macd: Num[]; signal: Num[]; hist: Num[]; live?: { macd: Num; signal: Num; hist: Num } };
    deriv?: { oi: Num[]; oi_value: Num[]; oi_change: Num[]; funding: Num[]; next_funding: Num[]; mark: Num[];
      liq_long: Num[]; liq_short: Num[]; liq_long_n: Num[]; liq_short_n: Num[] };
    ext?: { prem_cb?: Num[]; prem_kr?: Num[]; dvol?: Num[] };
  };
}

export interface Heatmap {
  t: number[]; rows: number; cols: number; step: string; step_value: number; lo_price: number; units: string;
  bid?: string; ask?: string; empty?: boolean; agg: string;
}

export interface Footprint { step: string; step_value: number; candles: { t: number; partial: boolean; rows: number[][] }[] }
export interface Profile { buckets: number[][]; step_value: number; poc: Num; val: Num; vah: Num; va_share: Num; partial: boolean; units: string }

export interface LiveMsg {
  type: "live"; inst: string; tf: string; now: number;
  status: { status: string; book_status: string; last_event: Num; latency_ms: { book: Num; trades: Num }; generating: boolean; book_epoch: number };
  candle: { t: number; o: number; h: number; l: number; c: number; q_buy: number; q_sell: number; v_buy: number; v_sell: number; n_buy: Num; n_sell: Num } | null;
  book: { mid: number; best_bid: number; best_ask: number; spread_bps: number;
    bands: Record<string, { bid: Num; ask: Num; bid_qty: Num; ask_qty: Num; cov_bid: number; cov_ask: number; imbalance: Num; delta: Num }> } | null;
  heat?: { t: number; origin: number; step: number; bid: number[]; ask: number[] };
  big?: BigOrder[];
  walls?: Wall[];
  walls_threshold?: number | null;
}

/** A large market order: fills with the same exchange time and aggressor side. */
export interface BigOrder { t: number; side: "buy" | "sell"; price: number; p_min: number; p_max: number; qty: number; notional: number; fills: number }

/** A wall: a book bucket with large resting notional, from appearance to end. */
export interface Wall {
  side: "bid" | "ask"; price_lo: number; price_hi: number; t_start: number; t_end: number | null;
  max_notional: number; avg_notional: number; last_notional?: number; end_reason: string | null;
}

export interface ContextPerp {
  key: string; exchange: string; funding: Num; next_funding: Num; funding_interval_h: Num; mark: Num;
  basis_pct: Num; basis_vs: string | null; oi: Num; oi_value: Num; oi_change_1h_pct: Num; oi_change_24h_pct: Num; demo: boolean;
}

export interface LiqWindow { long: number; short: number; partial: boolean }
export interface LiqMarket {
  time: number; hours: number; history_hours: number; demo: boolean;
  windows: Record<string, LiqWindow>;
  hourly: { t: number; long: number; short: number }[];
  top24h: { base: string; long: number; short: number }[];
  by_exchange24h: Record<string, { long: number; short: number }>;
  recent: { exchange: string; symbol: string; base: string; side: "long" | "short"; price: number; notional: number; t: number }[];
  feeds: Record<string, { status: string; events: number; last_event: number | null; since: number | null; errors: [number, string][]; note: string }>;
}
export interface LiqMapData {
  available: boolean; reason?: string; estimate?: boolean; source?: string; price?: number; time?: number;
  history_from?: number; oi_points?: number;
  assumptions: { leverages: number[][]; mmr: number; days: number; model: string };
  key_levels?: { side: "long" | "short"; price: number; dist_pct: number; notional: number }[];
  moves?: { move_pct: number; up: number; down: number }[];
  skew?: { range_pct: number; longs_below: number; shorts_above: number; ratio: number | null }[];
  streaks?: { side: "long" | "short"; price: number; t_open: number; t_end: number | null; notional: number }[];
  bucket_width?: number;
}

export interface ContextData {
  base: string; quote: string; time: number; perps: ContextPerp[];
  spots: { key: string; exchange: string; price: Num }[];
  liquidations: { "1h": { long: number; short: number }; "24h": { long: number; short: number }; sources: string[]; note: string };
  ext?: ExtContext | null;
}

// ---- market-wide sources (options, whales, premiums, sentiment, calendar) ------------------
export interface SourceStatus {
  status: string; last_ok: number | null; last_error: string | null; errors: [number, string][]; events: [number, string][];
  note: string; interval_s: number; demo: boolean;
}
export interface CalEvent { t: number; title: string; country: string; impact: string; forecast: string | null; previous: string | null }
export interface PremiumNow {
  coin: string; t: number; ref: string; ref_px: Num; coinbase: Num; coinbase_adj: Num; korea: Num;
  coinbase_px: Num; usdt_usd: Num; upbit_krw: Num; upbit_krw_usdt: Num;
}
export interface ExtContext {
  demo: boolean; status: Record<string, string>;
  premiums?: PremiumNow;
  fng?: { t: number; value: number; class: string; d1: Num };
  options?: { t: number; index: Num; pc_oi: Num; pc_vol: Num; dvol: Num; dvol_change_24h: Num; atm_iv_30d: Num; rr25_30d: Num;
    bf25_30d: Num; max_pain: Num; max_pain_expiry: string | null };
  whales?: { long_usd: number; short_usd: number; net_usd: number; n_long: number; n_short: number };
  next_event?: CalEvent | null;
}
export interface OptExpiry {
  expiry: string; t: number; dte: number; friday: boolean; forward: Num; calls_oi: number; puts_oi: number; calls_oi_usd: Num;
  puts_oi_usd: Num; pc_oi: Num; calls_vol_usd: number; puts_vol_usd: number; pc_vol: Num; max_pain: Num; atm_iv: Num;
  iv_c25: Num; iv_p25: Num; rr25: Num; bf25: Num;
}
export interface OptionsData {
  available: boolean; reason?: string; demo: boolean; currency: string; currencies: string[]; status: SourceStatus; source?: string; t?: number;
  dvol?: { value: number; t: number; change_24h: Num; series: [number, number][] } | null;
  index?: Num; expiries?: OptExpiry[];
  totals?: { calls_oi: number; puts_oi: number; calls_oi_usd: Num; puts_oi_usd: Num; pc_oi: Num; calls_vol_usd: number; puts_vol_usd: number; pc_vol: Num };
  nearest_friday?: string | null; tenor30?: string | null; selected?: string | null;
  strikes?: { k: number; c: number; p: number }[];
  levels?: { days: number; calls: { k: number; oi: number }[]; puts: { k: number; oi: number }[]; max_pain: Num; max_pain_expiry: string | null };
  headline?: { atm_iv_30d: Num; rr25_30d: Num; bf25_30d: Num };
}
export interface WhalePos {
  address: string; coin: string; side: "long" | "short"; size: number; value: number; entry: Num; mark: Num; upnl: Num; lev: Num;
  lev_type: string; liq_px: Num; liq_dist_pct: Num; account_value: Num; sources: string[]; polled: number;
}
export interface WhaleAgg {
  coin: string; long_usd: number; short_usd: number; net_usd: number; n_long: number; n_short: number; upnl_long: number;
  upnl_short: number; avg_entry_long: Num; avg_entry_short: Num; mark: Num;
}
export interface WhaleTrade { t: number; coin: string; side: "buy" | "sell"; price: number; qty: number; notional: number; fills: number; taker: string; maker: string | null; maker_share: Num }
export interface WhaleEvent { t: number; address: string; coin: string; kind: string; side: "long" | "short"; size_before: number; size_after: number; notional: number; price: number; position_value: number }
export interface WhalesData {
  available: boolean; reason?: string; demo: boolean; time: number; hours: number; min_usd: number; source: string;
  status: Record<string, SourceStatus>; coins: string[];
  wallets: { tracked: number; polled: number; leaderboard: number; from_trades: number; excluded_mm: number; leaderboard_at: number | null };
  aggregates: WhaleAgg[]; near_liq: WhalePos[]; top_positions: WhalePos[]; trades: WhaleTrade[]; events: WhaleEvent[];
  trade_sums: Record<string, { notional: number; count: number }>;
  params: { big_trade_usd: number; whale_min_usd: number; near_liq_pct: number; event_usd: number; mm_positions: number; poll_rps: number };
  notes: string[];
}
export interface OverviewData {
  time: number; available: boolean; demo: boolean; status: Record<string, SourceStatus>;
  premiums?: { coins: string[]; current: Record<string, PremiumNow>; series: Record<string, [number, number][]>; ref: string | null };
  fng?: { t: number; value: number; class: string; d1: Num; d7: Num; d30: Num; history: [number, number][]; demo: boolean } | null;
  calendar?: { events: CalEvent[]; next: CalEvent | null; next_high: CalEvent | null; week_total: number; cached_at: number | null;
    countries: string[]; min_impact: string; demo: boolean };
}
export interface DepthAgg {
  base: string; time: number; bands_pct: number[]; note: string;
  rows: { key: string; exchange: string; market: string; status: string; available: boolean; mid?: number; spread_bps?: number;
    bids?: number[]; asks?: number[]; cov_bid?: number[]; cov_ask?: number[] }[];
  totals: Record<string, { bids: number[]; asks: number[]; partial: boolean[]; n: number; imbalance: Num[] }>;
}

export const TF_MS: Record<string, number> = { "1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000 };
export const RANGES: Record<string, number> = { "1d": 86_400_000, "2d": 172_800_000, "3d": 259_200_000, "7d": 604_800_000, "14d": 1_209_600_000 };
export const BASES = ["1h", "4h", "12h", "1d", "3d", "7d", "14d"];

/** Snapshot build (VITE_SNAPSHOT=1): the UI reads JSON files exported from a running
 * server instead of the API, and is read-only. Used to publish a static preview. */
export const SNAPSHOT: boolean = (import.meta as any).env?.VITE_SNAPSHOT === "1";

const slug = (s: string) => s.replace(/[^A-Za-z0-9]+/g, "_");

function snapshotFile(path: string, p: Record<string, string | number | undefined>): string | null {
  const inst = slug(String(p.inst || ""));
  switch (path) {
    case "/api/meta": return "data/meta.json";
    case "/api/instruments": return "data/instruments.json";
    case "/api/chart": return `data/chart/${inst}_${p.tf}.json`;
    case "/api/heatmap": return `data/heat/${inst}_${p.tf}_${p.agg || "mean"}.json`;
    case "/api/footprint": return `data/fp/${inst}_${p.tf}.json`;
    case "/api/profile": return `data/profile/${inst}.json`;
    case "/api/screener": return "data/screener.json";
    case "/api/big-orders": return `data/big/${inst}.json`;
    case "/api/walls": return `data/walls/${inst}.json`;
    case "/api/context": return `data/context/${inst}.json`;
    case "/api/liquidations": return "data/liquidations.json";
    case "/api/liqmap": return `data/liqmap/${inst}.json`;
    case "/api/options": return `data/options/${slug(String(p.currency || "BTC"))}${p.expiry ? "_" + slug(String(p.expiry)) : ""}.json`;
    case "/api/whales": return "data/whales.json";
    case "/api/overview": return "data/overview.json";
    case "/api/depth-agg": return `data/depthagg/${inst}.json`;
    case "/api/health": return "data/health.json";
    case "/api/alerts": return "data/alerts.json";
    case "/api/alerts/log": return "data/alerts_log.json";
    case "/api/telegram": return "data/telegram.json";
  }
  return null;
}

async function getJSON<T>(path: string, params?: Record<string, string | number | undefined>): Promise<T> {
  if (SNAPSHOT) {
    const f = snapshotFile(path, params || {});
    if (!f) throw new Error("нет в снимке");
    const r = await fetch(f);
    if (!r.ok) throw new Error(`нет в снимке (${f})`);
    return r.json() as Promise<T>;
  }
  const q = params ? "?" + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)])).toString() : "";
  const r = await fetch(path + q);
  if (!r.ok) {
    let msg = `HTTP ${r.status}`;
    try { msg = (await r.json()).error || msg; } catch { /* keep */ }
    throw new Error(msg);
  }
  return r.json() as Promise<T>;
}

async function sendJSON<T>(method: string, path: string, body: unknown): Promise<T> {
  if (SNAPSHOT) throw new Error("это статичный снимок, изменения доступны при локальном запуске FlowLens");
  const r = await fetch(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((data as { error?: string }).error || `HTTP ${r.status}`);
  return data as T;
}

export const api = {
  meta: () => getJSON<{ demo: boolean; version: string; defaults: Record<string, unknown>; alert_metrics: Record<string, string>; alert_ops: string[];
    snapshot?: { created: number; params: Record<string, unknown>; note: string } }>("/api/meta"),
  instruments: () => getJSON<{ instruments: Instrument[] }>("/api/instruments"),
  chart: (inst: string, tf: string, from: number, params: Record<string, unknown>) =>
    getJSON<ChartData>("/api/chart", { inst, tf, from, params: JSON.stringify(params) }),
  heatmap: (inst: string, tf: string, from: number, agg: string, step?: number) =>
    getJSON<Heatmap>("/api/heatmap", { inst, tf, from, agg, step }),
  footprint: (inst: string, tf: string, from: number, to: number, step?: number) =>
    getJSON<Footprint>("/api/footprint", { inst, tf, from, to, step }),
  profile: (inst: string, from: number, to: number, step?: number) => getJSON<Profile>("/api/profile", { inst, from, to, step }),
  screener: () => getJSON<{ rows: ScreenerRow[]; disclaimer: string }>("/api/screener"),
  bigOrders: (inst: string, from: number) => getJSON<{ orders: BigOrder[]; min_stored: number | null }>("/api/big-orders", { inst, from }),
  walls: (inst: string, from: number) =>
    getJSON<{ walls: Wall[]; active: Wall[]; threshold_now: number | null; min_floor: number | null }>("/api/walls", { inst, from }),
  context: (inst: string) => getJSON<ContextData>("/api/context", { inst }),
  liquidations: (hours = 48) => getJSON<LiqMarket>("/api/liquidations", { hours }),
  liqmap: (inst: string) => getJSON<LiqMapData>("/api/liqmap", { inst }),
  options: (currency: string, expiry?: string) => getJSON<OptionsData>("/api/options", { currency, expiry }),
  whales: () => getJSON<WhalesData>("/api/whales"),
  overview: () => getJSON<OverviewData>("/api/overview"),
  depthAgg: (inst: string) => getJSON<DepthAgg>("/api/depth-agg", { inst }),
  health: () => getJSON<Record<string, unknown>>("/api/health"),
  getSetting: (key: string) => getJSON<{ value: unknown }>(`/api/settings/${key}`),
  putSetting: (key: string, value: unknown) => sendJSON("PUT", `/api/settings/${key}`, { value }),
  alerts: () => getJSON<{ rules: AlertRule[]; metrics: Record<string, string>; ops: string[] }>("/api/alerts"),
  addAlert: (instrument: string, rule: Record<string, unknown>) => sendJSON("POST", "/api/alerts", { instrument, rule }),
  patchAlert: (id: number, enabled: boolean) => sendJSON("PATCH", `/api/alerts/${id}`, { enabled }),
  deleteAlert: (id: number) => (SNAPSHOT ? Promise.reject(new Error("снимок")) : fetch(`/api/alerts/${id}`, { method: "DELETE" })),
  alertLog: () => getJSON<{ log: { id: number; rule_id: number; t: number; message: string; data: Record<string, unknown>; delivery: string }[] }>("/api/alerts/log"),
  telegram: () => getJSON<{ enabled: boolean; chat_id: string; token_set: boolean; token_hint: string }>("/api/telegram"),
  putTelegram: (body: Record<string, unknown>) => sendJSON<{ enabled: boolean; chat_id: string; token_set: boolean; token_hint: string }>("PUT", "/api/telegram", body),
  testTelegram: () => sendJSON<{ result: string }>("POST", "/api/telegram/test", {}),
};

export interface AlertRule { id: number; created: number; enabled: boolean; instrument: string; last_fired: number | null;
  rule: { metric: string; op: string; value: number; confirm_s: number; cooldown_s: number; note: string; telegram: boolean } }

export interface ScreenerRow {
  key: string; exchange: string; market: string; symbol: string; base: string; quote: string; status: string; demo: boolean;
  price: Num; change_24h_pct: Num; volume_24h_quote: Num; volume_unit: string; spread_bps: Num;
  bands: Record<string, { bid: Num; ask: Num; imbalance: Num; cov_bid: number; cov_ask: number }> | null;
  dynamics_5m: Record<string, Num> | null; delta_5m?: Num; delta_1h?: Num; delta_partial?: boolean;
  cvd_day?: Num; cvd_day_partial?: boolean; z_bid_1?: Num; z_ask_1?: Num; z_bid_1_status?: string; z_ask_1_status?: string;
  freshness_s: Num; coverage_1: [number, number] | null; oi?: Num; oi_value?: Num; funding?: Num; next_funding?: Num; funding_interval_h?: Num;
}

// ---- live stream -------------------------------------------------------------------
export class Live {
  ws: WebSocket | null = null;
  sub: { inst: string; tf: string } | null = null;
  handlers = new Set<(m: any) => void>();
  connected = false;
  private retry = 1000;
  private closed = false;

  constructor() { if (!SNAPSHOT) this.open(); }

  private open() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/api/stream`);
    this.ws = ws;
    ws.onopen = () => {
      this.connected = true; this.retry = 1000;
      if (this.sub) ws.send(JSON.stringify({ op: "sub", ...this.sub }));
      this.emit({ type: "ui_conn", connected: true });
    };
    ws.onmessage = (ev) => { try { this.emit(JSON.parse(ev.data)); } catch { /* ignore */ } };
    ws.onclose = () => {
      this.connected = false;
      this.emit({ type: "ui_conn", connected: false });
      if (!this.closed) setTimeout(() => this.open(), this.retry);
      this.retry = Math.min(this.retry * 2, 15000);
    };
  }

  subscribe(inst: string, tf: string) {
    this.sub = { inst, tf };
    if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ op: "sub", inst, tf }));
  }

  on(fn: (m: any) => void) { this.handlers.add(fn); return () => this.handlers.delete(fn); }
  private emit(m: any) { this.handlers.forEach((h) => h(m)); }
}

// ---- formatting ----------------------------------------------------------------------
export function fmtNum(v: Num | undefined, digits = 2): string {
  if (v === null || v === undefined || !isFinite(v)) return "—";
  return v.toLocaleString("ru-RU", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function fmtCompact(v: Num | undefined, digits = 1): string {
  if (v === null || v === undefined || !isFinite(v)) return "—";
  const a = Math.abs(v);
  const s = v < 0 ? "−" : "";
  if (a >= 1e9) return s + (a / 1e9).toFixed(digits) + " B";
  if (a >= 1e6) return s + (a / 1e6).toFixed(digits) + " M";
  if (a >= 1e3) return s + (a / 1e3).toFixed(digits) + " K";
  if (a >= 100) return s + a.toFixed(0);
  if (a >= 1) return s + a.toFixed(2);
  return s + a.toPrecision(3);
}

export function fmtSigned(v: Num | undefined, digits = 1): string {
  if (v === null || v === undefined || !isFinite(v)) return "—";
  return (v > 0 ? "+" : "") + fmtCompact(v, digits);
}

export function fmtPrice(v: Num | undefined, tick?: string): string {
  if (v === null || v === undefined || !isFinite(v)) return "—";
  const d = tick ? Math.max(0, (tick.split(".")[1] || "").replace(/0+$/, "").length) : v >= 1000 ? 1 : v >= 1 ? 3 : 5;
  return v.toLocaleString("ru-RU", { minimumFractionDigits: Math.min(d, 6), maximumFractionDigits: Math.min(d, 6) });
}

export function hhmm(t: number, utc = false): string {
  const d = new Date(t);
  const h = utc ? d.getUTCHours() : d.getHours();
  const m = utc ? d.getUTCMinutes() : d.getMinutes();
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

export function dateTime(t: number): string {
  const d = new Date(t);
  return `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")} ${hhmm(t)}`;
}

export function ago(t: Num, now = Date.now()): string {
  if (!t) return "нет событий";
  const s = Math.max(0, (now - t) / 1000);
  if (s < 1) return "только что";
  if (s < 60) return `${Math.round(s)} с назад`;
  if (s < 3600) return `${Math.round(s / 60)} мин назад`;
  return `${Math.round(s / 3600)} ч назад`;
}

export function decodeF32(b64: string): Float32Array {
  const bin = atob(b64);
  const buf = new ArrayBuffer(bin.length);
  const u8 = new Uint8Array(buf);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  return new Float32Array(buf);
}

export const MARKET_LABEL: Record<string, string> = { spot: "спот", perp: "бессрочный фьючерс" };
export const EXCHANGE_LABEL: Record<string, string> = { binance: "Binance", bybit: "Bybit", demo: "DEMO", okx: "OKX", hyperliquid: "Hyperliquid" };

export function fmtPct(v: Num | undefined, digits = 2, signed = true): string {
  if (v === null || v === undefined || !isFinite(v)) return "—";
  const s = signed ? (v > 0 ? "+" : v < 0 ? "−" : "") : v < 0 ? "−" : "";
  return `${s}${fmtNum(Math.abs(v), digits)}%`;
}

/** "через 2 ч 14 мин" / "15 мин назад" */
export function until(t: number, now = Date.now()): string {
  const ms = t - now;
  const a = Math.abs(ms);
  const txt = a >= 86_400_000 ? `${Math.floor(a / 86_400_000)} д ${Math.round((a % 86_400_000) / 3_600_000)} ч`
    : a >= 3_600_000 ? `${Math.floor(a / 3_600_000)} ч ${Math.round((a % 3_600_000) / 60_000)} мин` : `${Math.max(1, Math.round(a / 60_000))} мин`;
  return ms >= 0 ? `через ${txt}` : `${txt} назад`;
}

export function shortAddr(a: string | null | undefined): string {
  if (!a) return "—";
  return a.length > 12 ? `${a.slice(0, 6)}…${a.slice(-4)}` : a;
}

export function dayTime(t: number): string {
  const d = new Date(t);
  const wd = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"][d.getDay()];
  return `${wd} ${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")} ${hhmm(t)}`;
}
