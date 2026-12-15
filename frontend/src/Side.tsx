import { useMemo, useState } from "react";
import { BigOrder, EXCHANGE_LABEL, Instrument, LiqMapData, LiqMarket, MARKET_LABEL, Wall, ago, fmtCompact, fmtNum, fmtPrice, hhmm } from "./lib";
import { PANEL_INFO, PanelCfg, Settings, UNAVAILABLE } from "./state";
import { OptionsTab, SummaryTab, WhalesTab } from "./Ext";

interface Props {
  instruments: Instrument[];
  statuses: Record<string, { status: string; last: number | null; change_pct: number | null; volume_quote: number | null; volume_base?: number | null }>;
  settings: Settings;
  update: (patch: Partial<Settings>) => void;
  openInst: (key: string) => void;
  isPerp: boolean;
  big: BigOrder[];
  walls: Wall[];
  activeWalls: Wall[];
  tick?: string;
  quote: string;
  auto: { big: number; wall: number };
  liqMarket: LiqMarket | null;
  liqMap: LiqMapData | null;
  base: string;
}

type Tab = "inst" | "ev" | "mkt" | "opt" | "whales" | "sum" | "ind";
const TAB_TITLES: [Tab, string][] = [["inst", "Инструменты"], ["ev", "События"], ["mkt", "Ликвидации"], ["opt", "Опционы"],
  ["whales", "Киты"], ["sum", "Сводка"], ["ind", "Индикаторы"]];

export function RightColumn(p: Props) {
  const [q, setQ] = useState("");
  const [tab, setTab] = useState<Tab>("inst");
  const groups = useMemo(() => {
    const m = new Map<string, Instrument[]>();
    for (const i of p.instruments) {
      if (q && !i.symbol.toLowerCase().includes(q.toLowerCase()) && !i.exchange.includes(q.toLowerCase())) continue;
      const g = `${EXCHANGE_LABEL[i.exchange] || i.exchange} · ${MARKET_LABEL[i.market] || i.market}`;
      if (!m.has(g)) m.set(g, []);
      m.get(g)!.push(i);
    }
    return [...m.entries()];
  }, [p.instruments, q]);
  const fav = new Set(p.settings.favorites);
  const toggleFav = (k: string) => p.update({ favorites: fav.has(k) ? p.settings.favorites.filter((x) => x !== k) : [...p.settings.favorites, k] });
  const favList = p.instruments.filter((i) => fav.has(i.key));

  const row = (i: Instrument) => {
    const st = p.statuses[i.key];
    const last = st?.last ?? i.last_price ?? i.ticker?.last ?? null;
    const ch = st?.change_pct ?? i.ticker?.change_pct ?? null;
    const vol = st?.volume_quote ?? i.ticker?.volume_quote ?? null;
    // OKX swaps publish the 24h volume only in the base coin (and contracts), not in the quote currency
    const volBase = vol === null ? st?.volume_base ?? i.ticker?.volume_base ?? null : null;
    return (
      <div key={i.key} className={"inst-row" + (p.settings.inst === i.key ? " active" : "")} onClick={() => p.openInst(i.key)} role="button" tabIndex={0}
        onKeyDown={(e) => { if (e.key === "Enter") p.openInst(i.key); }}>
        <button className={"star" + (fav.has(i.key) ? " on" : "")} title="Избранное" onClick={(e) => { e.stopPropagation(); toggleFav(i.key); }}>★</button>
        <span className="sym">{i.symbol}<span className={"dot s-" + (st?.status || i.status)} title={st?.status || i.status} /></span>
        <span className="num">{fmtPrice(last, i.tickSize)}</span>
        <span className={"num " + (ch === null ? "" : ch >= 0 ? "up" : "dn")}>{ch === null ? "—" : `${ch >= 0 ? "+" : ""}${fmtNum(ch, 2)}%`}</span>
        <span className="num muted" title={volBase !== null ? `Объём за 24 ч в ${i.base}: биржа не публикует его в ${i.quote}` : i.quote ? `Объём за 24 ч, ${i.quote}` : "Объём за 24 ч"}>
          {vol !== null ? `${fmtCompact(vol)} ${i.quote}` : volBase !== null ? `${fmtCompact(volBase)} ${i.base}` : "—"}</span>
      </div>
    );
  };

  return (
    <aside className="right">
      <div className="seg rtabs" role="tablist">
        {TAB_TITLES.map(([id, title]) => (
          <button key={id} role="tab" aria-selected={tab === id} aria-pressed={tab === id} onClick={() => setTab(id)}>{title}</button>))}
      </div>
      {tab === "mkt" ? (
        <Market lm={p.liqMarket} map={p.liqMap} tick={p.tick} />
      ) : tab === "opt" ? (
        <OptionsTab base={p.base} />
      ) : tab === "whales" ? (
        <WhalesTab base={p.base} />
      ) : tab === "sum" ? (
        <SummaryTab inst={p.settings.inst} base={p.base} />
      ) : tab === "ev" ? (
        <Events big={p.big} walls={p.walls} activeWalls={p.activeWalls} settings={{ ...p.settings, bigMin: p.auto.big, wallMin: p.auto.wall }} tick={p.tick} quote={p.quote} />
      ) : tab === "inst" ? (
        <div className="inst-list">
          <input id="inst-search" className="search" placeholder="Найти инструмент" value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="inst-head"><span /><span>Символ</span><span>Цена</span><span>24 ч</span><span>Объём 24 ч</span></div>
          {favList.length > 0 && <><div className="group">Избранное</div>{favList.map(row)}</>}
          {groups.map(([g, items]) => (<div key={g}><div className="group">{g}</div>{items.map(row)}</div>))}
          {!p.instruments.length && <div className="empty">Коллектор запускается…</div>}
          <p className="hint">Инструменты задаются в <code>flowlens.config.json</code>: для каждого коллектор держит локальный стакан и копит историю.</p>
        </div>
      ) : (
        <IndicatorManager settings={p.settings} update={p.update} isPerp={p.isPerp} auto={p.auto} />
      )}
    </aside>
  );
}

function IndicatorManager({ settings, update, isPerp, auto }: { settings: Settings; update: (p: Partial<Settings>) => void; isPerp: boolean; auto: { big: number; wall: number } }) {
  const panels = settings.panels;
  const set = (i: number, patch: Partial<PanelCfg>) => update({ panels: panels.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
  const move = (i: number, dir: number) => {
    const j = i + dir;
    if (j < 0 || j >= panels.length) return;
    const arr = [...panels];
    [arr[i], arr[j]] = [arr[j], arr[i]];
    update({ panels: arr });
  };
  const [open, setOpen] = useState<string | null>(null);
  const prm = settings.params;
  const setP = (k: string, v: unknown) => update({ params: { ...prm, [k]: v } });
  return (
    <div className="ind-list">
      <div className="group">На графике</div>
      <label className="ind-row"><input type="checkbox" checked={settings.profile} onChange={(e) => update({ profile: e.target.checked })} />
        <span>Профиль объёма<small>реальные исполнения по цене, POC и Value Area 70 %</small></span></label>
      <label className="ind-row"><input type="checkbox" checked={settings.bookLayer !== "off"} onChange={(e) => update({ bookLayer: e.target.checked ? "bands" : "off" })} />
        <span>Слой стакана<small>полосы дисбаланса или карта глубины под ценой</small></span></label>
      <label className="ind-row"><input type="checkbox" checked={settings.showBig} onChange={(e) => update({ showBig: e.target.checked })} />
        <span>Крупные рыночные ордера<small>кружки по цене исполнения, размер ~ сумме</small></span></label>
      {settings.showBig && <div className="ind-opts"><label>Показывать от, $ (0 — авто, сейчас {fmtCompact(auto.big)})<input id="big-min" type="number" min={0} step={50000} value={settings.bigMin}
        onChange={(e) => update({ bigMin: Math.max(0, Number(e.target.value) || 0) })} /></label></div>}
      <label className="ind-row"><input type="checkbox" checked={settings.showWalls} onChange={(e) => update({ showWalls: e.target.checked })} />
        <span>Стенки стакана<small>линия от появления до конца; × — снята, точка — съедена</small></span></label>
      {settings.showWalls && <div className="ind-opts">
        <label>Размер от, $ (0 — авто, сейчас {fmtCompact(auto.wall)})<input id="wall-min" type="number" min={0} step={500000} value={settings.wallMin}
          onChange={(e) => update({ wallMin: Math.max(0, Number(e.target.value) || 0) })} /></label>
        <label>Стояли не меньше, с<input id="wall-dur" type="number" min={30} step={30} value={settings.wallMinDur}
          onChange={(e) => update({ wallMinDur: Math.max(30, Number(e.target.value) || 30) })} /></label>
      </div>}
      <label className="ind-row"><input type="checkbox" checked={settings.showBookNow} onChange={(e) => update({ showBookNow: e.target.checked })} />
        <span>Стакан сейчас<small>текущая глубина у шкалы цены</small></span></label>
      <label className="ind-row"><input type="checkbox" checked={settings.showLiqMap} onChange={(e) => update({ showLiqMap: e.target.checked })} />
        <span>Карта ликвидаций (оценка)<small>модель по росту открытого интереса и плечам, не реальные позиции</small></span></label>
      <label className="ind-row"><input type="checkbox" checked={settings.showOptLevels} onChange={(e) => update({ showOptLevels: e.target.checked })} />
        <span>Опционные уровни Deribit<small>страйки с наибольшим OI коллов и путов, max pain ближайшей пятничной экспирации; BTC и ETH</small></span></label>
      <div className="group">Панели (порядок, настройки, удаление)</div>
      {panels.map((pc, i) => {
        const info = PANEL_INFO[pc.kind];
        const na = info.perp && !isPerp;
        return (
          <div key={pc.id} className="ind-item">
            <div className="ind-row">
              <input type="checkbox" checked={pc.enabled} onChange={(e) => set(i, { enabled: e.target.checked })} aria-label={info.title} />
              <span className={na ? "muted" : ""}>{info.title}<small>{na ? "неприменимо на споте" : info.desc}</small></span>
              <div className="ind-btns">
                <button title="Выше" onClick={() => move(i, -1)}>↑</button>
                <button title="Ниже" onClick={() => move(i, 1)}>↓</button>
                <button title="Настройки" aria-pressed={open === pc.id} onClick={() => setOpen(open === pc.id ? null : pc.id)}>⚙</button>
                <button title="Удалить с экрана" onClick={() => set(i, { enabled: false })}>×</button>
              </div>
            </div>
            {open === pc.id && (
              <div className="ind-opts">
                {pc.kind === "dominance" && (<label>Формула<select value={prm.dom_mode} onChange={(e) => setP("dom_mode", e.target.value)}>
                  <option value="imbalance">Imbalance = 100·(B−A)/(B+A), −100…100</option><option value="bid_share">Bid Share = 100·B/(B+A), 0…100</option></select></label>)}
                {pc.kind === "dynamics" && (<>
                  <label>Δt, свечей<input type="number" min={1} max={100} value={prm.dyn_lag} onChange={(e) => setP("dyn_lag", Number(e.target.value))} /></label>
                  <label>EMA, период (0 — выкл.)<input type="number" min={0} max={200} value={prm.dyn_ema} onChange={(e) => setP("dyn_ema", Number(e.target.value))} /></label></>)}
                {pc.kind === "anomaly" && (<>
                  <label>Окно, завершённых свечей<input type="number" min={10} max={1000} value={prm.anom_window} onChange={(e) => setP("anom_window", Number(e.target.value))} /></label>
                  <label>Порог, ×<input type="number" step={0.5} min={1} max={20} value={prm.anom_threshold} onChange={(e) => setP("anom_threshold", Number(e.target.value))} /></label></>)}
                {pc.kind === "cvd" && (<>
                  <label>Сброс<select value={prm.cvd_reset} onChange={(e) => setP("cvd_reset", e.target.value)}>
                    <option value="utc_day">UTC-день</option><option value="session">сессия</option><option value="history">начало загруженной истории</option></select></label>
                  {prm.cvd_reset === "session" && <label>Начало сессии, мин после 00:00 UTC<input type="number" min={0} max={1439} value={prm.cvd_session_start} onChange={(e) => setP("cvd_session_start", Number(e.target.value))} /></label>}</>)}
                {pc.kind === "rsi" && <label>Период<input type="number" min={2} max={100} value={prm.rsi_period} onChange={(e) => setP("rsi_period", Number(e.target.value))} /></label>}
                {pc.kind === "macd" && (<>
                  <label>Быстрая EMA<input type="number" min={2} value={prm.macd_fast} onChange={(e) => setP("macd_fast", Number(e.target.value))} /></label>
                  <label>Медленная EMA<input type="number" min={3} value={prm.macd_slow} onChange={(e) => setP("macd_slow", Number(e.target.value))} /></label>
                  <label>Сигнальная<input type="number" min={2} value={prm.macd_signal} onChange={(e) => setP("macd_signal", Number(e.target.value))} /></label></>)}
                {pc.kind === "obdelta" && (<>
                  <label>Глубина<select value={pc.opts.depth || "0.01"} onChange={(e) => set(i, { opts: { ...pc.opts, depth: e.target.value } })}>
                    <option value="0.0025">0.25 %</option><option value="0.005">0.5 %</option><option value="0.01">1 %</option>
                    <option value="0.03">3 % (если покрыто)</option><option value="0.05">5 % (если покрыто)</option><option value="0.1">10 % (если покрыто)</option></select></label>
                  <label>Вид<select value={pc.opts.style || "lines"} onChange={(e) => set(i, { opts: { ...pc.opts, style: e.target.value } })}>
                    <option value="lines">линии B, A, B−A</option><option value="hist">гистограмма B−A</option></select></label></>)}
                {pc.kind === "vdelta" && (<>
                  <label>Метрика<select value={pc.opts.metric || "delta"} onChange={(e) => set(i, { opts: { ...pc.opts, metric: e.target.value } })}>
                    <option value="volume">Объём</option><option value="delta">Дельта объёма</option><option value="buysell">Покупки/продажи</option>
                    <option value="trades">Сделки</option><option value="tdelta">Дельта сделок</option></select></label>
                  <label className="check"><input type="checkbox" checked={!!pc.opts.cumulative} onChange={(e) => set(i, { opts: { ...pc.opts, cumulative: e.target.checked } })} />Накопительно (CVD)</label></>)}
                {pc.kind === "premium" && <label>Показывать<select value={pc.opts.which || "both"} onChange={(e) => set(i, { opts: { ...pc.opts, which: e.target.value } })}>
                  <option value="both">Coinbase и Корея</option><option value="cb">только Coinbase</option><option value="kr">только Корея</option></select></label>}
                {["oi", "funding", "liq", "vdelta", "obdelta", "rsi", "macd", "cvd", "anomaly", "dominance", "dynamics", "premium", "dvol"].includes(pc.kind) && (
                  <label>Высота, px<input type="number" min={60} max={600} value={pc.height} onChange={(e) => set(i, { height: Number(e.target.value) })} /></label>)}
              </div>
            )}
          </div>
        );
      })}
      <div className="group">Недоступно</div>
      {UNAVAILABLE.map((u) => (
        <div key={u.name} className="ind-row disabled" title="Формула закрытого модуля неизвестна">
          <input type="checkbox" disabled aria-label={u.name} />
          <span>{u.name}<small>{u.desc} — нужна спецификация алгоритма</small></span>
        </div>
      ))}
    </div>
  );
}

function Events({ big, walls, activeWalls, settings, tick, quote }: { big: BigOrder[]; walls: Wall[]; activeWalls: Wall[]; settings: Settings; tick?: string; quote: string }) {
  const now = Date.now();
  const orders = big.filter((o) => o.notional >= settings.bigMin).slice(-60).reverse();
  const active = activeWalls.filter((w) => w.max_notional >= settings.wallMin)
    .sort((a, b) => b.max_notional - a.max_notional);
  const ended = walls.filter((w) => w.max_notional >= settings.wallMin && w.t_end !== null &&
    (w.t_end - w.t_start) / 1000 >= settings.wallMinDur).slice(-30).reverse();
  const dur = (ms: number) => (ms >= 3600_000 ? `${Math.floor(ms / 3600_000)} ч ${Math.round((ms % 3600_000) / 60_000)} мин`
    : ms >= 60_000 ? `${Math.round(ms / 60_000)} мин` : `${Math.round(ms / 1000)} с`);
  const reason = (r: string | null) => ({ filled: "съедена", pulled: "снята", range: "ушла из диапазона", gap: "разрыв данных" }[r || ""] || "стоит");
  return (
    <div className="ev-list">
      <div className="group">Стенки сейчас · от {fmtCompact(settings.wallMin)}</div>
      {active.length ? active.map((w) => (
        <div key={`${w.side}${w.price_lo}${w.t_start}`} className="ev-row">
          <span className={w.side === "bid" ? "up" : "dn"}>{w.side === "bid" ? "бид" : "аск"}</span>
          <span className="num">{fmtPrice(w.price_lo, tick)}</span>
          <span className="num">{fmtCompact(w.last_notional ?? w.max_notional)}</span>
          <span className="num muted">{dur(now - w.t_start)}</span>
        </div>
      )) : <div className="empty small">Сейчас стенок выше порога нет</div>}
      <div className="group">Крупные рыночные ордера · от {fmtCompact(settings.bigMin)}</div>
      {orders.length ? orders.map((o) => (
        <div key={`${o.t}:${o.side}`} className="ev-row" title={`${o.fills} исполн., цены ${fmtPrice(o.p_min, tick)}–${fmtPrice(o.p_max, tick)}`}>
          <span className="muted num">{hhmm(o.t)}</span>
          <span className={o.side === "buy" ? "up" : "dn"}>{o.side === "buy" ? "покупка" : "продажа"}</span>
          <span className="num">{fmtPrice(o.price, tick)}</span>
          <span className="num"><b>{fmtCompact(o.notional)}</b> {quote}</span>
        </div>
      )) : <div className="empty small">Нет ордеров выше порога за период</div>}
      <div className="group">Закончившиеся стенки</div>
      {ended.length ? ended.map((w) => (
        <div key={`${w.side}${w.price_lo}${w.t_start}`} className="ev-row">
          <span className={w.side === "bid" ? "up" : "dn"}>{w.side === "bid" ? "бид" : "аск"}</span>
          <span className="num">{fmtPrice(w.price_lo, tick)}</span>
          <span className="num">{fmtCompact(w.max_notional)}</span>
          <span className="muted">{reason(w.end_reason)}, {dur((w.t_end as number) - w.t_start)}</span>
        </div>
      )) : <div className="empty small">Пока нет</div>}
      <p className="hint">Крупный ордер — сделки с одним временем биржи и одной стороной агрессора, сведённые в одну заявку (оценка). Стенка — ценовой бакет стакана с суммой не меньше max(порог, 2,5 × 90-й перцентиль).</p>
    </div>
  );
}

function Market({ lm, map, tick }: { lm: LiqMarket | null; map: LiqMapData | null; tick?: string }) {
  const c = (v: number) => fmtCompact(v).replace(" ", "");
  const ex = (e: string) => ({ binance: "Binance", okx: "OKX", bybit: "Bybit", demo: "DEMO" }[e] || e);
  const st = (s: string) => ({ LIVE: "s-LIVE", DEMO: "s-DEMO", STALE: "s-STALE", CONNECTING: "s-CONNECTING" }[s] || "");
  const hmax = lm ? Math.max(1, ...lm.hourly.map((h) => Math.max(h.long, h.short))) : 1;
  return (
    <div className="ev-list">
      <div className="group">Ликвидации по рынку · все символы</div>
      {lm ? (
        <>
          <div className="feeds">
            {Object.entries(lm.feeds).map(([k, f]) => (
              <span key={k} title={f.note + (f.errors.length ? ` · ${f.errors[f.errors.length - 1][1]}` : "")}>
                <span className={"dot " + st(f.status)} /> {ex(k)} <span className="muted">{f.events}</span>
              </span>
            ))}
          </div>
          <table className="mini">
            <thead><tr><th /><th>лонги</th><th>шорты</th><th>баланс</th></tr></thead>
            <tbody>{Object.entries(lm.windows).map(([w, v]) => {
              const tot = v.long + v.short || 1;
              return (
                <tr key={w}>
                  <td>{w.replace("h", " ч")}</td>
                  <td className="num dn">{v.partial ? "≥ " : ""}{fmtCompact(v.long)}</td>
                  <td className="num up">{v.partial ? "≥ " : ""}{fmtCompact(v.short)}</td>
                  <td><span className="bal"><i className="l" style={{ width: `${(v.long / tot) * 100}%` }} /><i className="s" style={{ width: `${(v.short / tot) * 100}%` }} /></span></td>
                </tr>
              );
            })}</tbody>
          </table>
          <div className="hist" title="По часам за 48 ч: лонги вверх, шорты вниз">
            {lm.hourly.map((h) => (
              <span key={h.t} className="hcol" title={`${hhmm(h.t)}: лонги ${fmtCompact(h.long)}, шорты ${fmtCompact(h.short)}`}>
                <span className="top"><i className="l" style={{ height: `${(h.long / hmax) * 100}%` }} /></span>
                <span className="bot"><i className="s" style={{ height: `${(h.short / hmax) * 100}%` }} /></span>
              </span>
            ))}
          </div>
          <div className="muted small">по часам, 48 ч: лонги вверх, шорты вниз{lm.history_hours < 48 ? ` · данные за ${fmtNum(lm.history_hours, 1)} ч` : ""}</div>
          <table className="mini">
            <thead><tr><th>24 ч</th><th>лонги</th><th>шорты</th></tr></thead>
            <tbody>{lm.top24h.map((t) => (
              <tr key={t.base}><td><b>{t.base}</b></td><td className="num dn">{fmtCompact(t.long)}</td><td className="num up">{fmtCompact(t.short)}</td></tr>
            ))}</tbody>
          </table>
          <p className="hint">Суммы в USD по сделкам ликвидации. {Object.values(lm.feeds).map((f) => f.note).filter(Boolean).join(". ")}.</p>
        </>
      ) : <div className="empty small">Загрузка…</div>}

      <div className="group">Ключевые уровни карты ликвидаций · оценка</div>
      {map && map.available && map.key_levels ? (
        <>
          <table className="mini">
            <thead><tr><th>уровень</th><th>цена</th><th>от цены</th><th>$</th></tr></thead>
            <tbody>
              {map.key_levels.filter((k) => k.side === "short").map((k) => (
                <tr key={"s" + k.price}><td className="up">▲ шорты</td><td className="num">{fmtPrice(k.price, tick)}</td><td className="num">+{fmtNum(k.dist_pct, 1)}%</td><td className="num">{fmtCompact(k.notional)}</td></tr>
              ))}
              <tr className="pricerow"><td>цена</td><td className="num"><b>{fmtPrice(map.price ?? null, tick)}</b></td><td colSpan={2} className="muted">{map.time ? ago(map.time) : ""}</td></tr>
              {map.key_levels.filter((k) => k.side === "long").map((k) => (
                <tr key={"l" + k.price}><td className="dn">▼ лонги</td><td className="num">{fmtPrice(k.price, tick)}</td><td className="num">{fmtNum(k.dist_pct, 1)}%</td><td className="num">{fmtCompact(k.notional)}</td></tr>
              ))}
            </tbody>
          </table>
          {map.moves && (
            <table className="mini">
              <thead><tr><th>ход</th>{map.moves.map((m) => <th key={m.move_pct}>{Math.round(m.move_pct)}%</th>)}</tr></thead>
              <tbody>
                <tr><td className="up">▲</td>{map.moves.map((m) => <td key={m.move_pct} className="num">{c(m.up)}</td>)}</tr>
                <tr><td className="dn">▼</td>{map.moves.map((m) => <td key={m.move_pct} className="num">{c(m.down)}</td>)}</tr>
              </tbody>
            </table>
          )}
          {map.skew && map.skew.map((k) => (
            <div key={k.range_pct} className="small">±{k.range_pct}%: лонги ниже {fmtCompact(k.longs_below)} / шорты выше {fmtCompact(k.shorts_above)} · {k.ratio === null ? "—" : fmtNum(k.ratio, 2)}</div>
          ))}
          <p className="hint">Оценка, а не реальные позиции: рост открытого интереса ({map.source}) делится поровну на лонги и шорты,
            по плечам {map.assumptions.leverages.map((l) => `${l[0]}× ${Math.round(l[1] * 100)}%`).join(", ")}, поддерживающая маржа {map.assumptions.mmr * 100}%;
            уровень снимается, когда цена до него дошла.</p>
        </>
      ) : <div className="empty small">{map ? map.reason || "Нет данных" : "Загрузка…"}</div>}
    </div>
  );
}
