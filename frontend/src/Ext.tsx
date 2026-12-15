// Right-column tabs for market-wide sources: options (Deribit), whales (Hyperliquid),
// and a summary (premiums, Fear & Greed, calendar, book depth by exchange).
import { useEffect, useMemo, useState } from "react";
import {
  CalEvent, DepthAgg, EXCHANGE_LABEL, MARKET_LABEL, Num, OptionsData, OverviewData, SourceStatus, WhalesData,
  SNAPSHOT, ago, api, dateTime, dayTime, fmtCompact, fmtNum, fmtPct, fmtPrice, hhmm, shortAddr, until,
} from "./lib";

/** Poll a loader while the tab is mounted; keeps the last good value on errors. */
function usePoll<T>(load: () => Promise<T>, ms: number, deps: unknown[]): [T | null, string | null] {
  const [data, setData] = useState<T | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let stop = false;
    const get = () => load().then((d) => { if (!stop) { setData(d); setErr(null); } })
      .catch((e: Error) => { if (!stop) setErr(e.message); });
    setData(null);
    get();
    const id = SNAPSHOT ? 0 : window.setInterval(get, ms);   // a static snapshot never changes
    return () => { stop = true; window.clearInterval(id); };
  }, deps);
  return [data, err];
}

export function Spark({ pts, zero = false, color = "var(--accent)", h = 30 }: { pts: [number, number][]; zero?: boolean; color?: string; h?: number }) {
  if (pts.length < 2) return <div className="spark empty small">мало точек</div>;
  const W = 300;
  const t0 = pts[0][0], t1 = pts[pts.length - 1][0];
  let lo = Infinity, hi = -Infinity;
  for (const [, v] of pts) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
  if (zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
  if (hi - lo < 1e-12) { hi += 1; lo -= 1; }
  const x = (t: number) => ((t - t0) / (t1 - t0 || 1)) * W;
  const y = (v: number) => h - 2 - ((v - lo) / (hi - lo)) * (h - 4);
  const d = pts.map(([t, v], i) => `${i ? "L" : "M"}${x(t).toFixed(1)},${y(v).toFixed(1)}`).join("");
  return (
    <svg className="spark" viewBox={`0 0 ${W} ${h}`} preserveAspectRatio="none" role="img" aria-label="график за период">
      {zero && <line x1={0} x2={W} y1={y(0)} y2={y(0)} stroke="var(--line2)" strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />}
      <path d={d} fill="none" stroke={color} strokeWidth={1.4} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function Status({ name, st }: { name: string; st?: SourceStatus }) {
  if (!st) return null;
  const err = st.last_error || (st.errors.length ? st.errors[st.errors.length - 1][1] : "");
  return (
    <span className="src" title={`${st.note}${err ? ` · ошибка: ${err}` : ""}${st.events.length ? ` · ${st.events[st.events.length - 1][1]}` : ""}`}>
      <span className={"dot s-" + st.status} /> {name} <span className="muted">{st.status === "LIVE" || st.status === "DEMO" ? ago(st.last_ok) : st.status}</span>
    </span>
  );
}

const sgnCls = (v: Num | undefined) => (v === null || v === undefined ? "" : v >= 0 ? "up" : "dn");
/** USD amounts: an exact zero is "0", not "0.00". */
const usd = (v: Num | undefined) => (v === 0 ? "0" : fmtCompact(v));

// ---- options ----------------------------------------------------------------------------------
export function OptionsTab({ base, tick }: { base: string; tick?: string }) {
  const [cur, setCur] = useState<string>(base === "ETH" ? "ETH" : "BTC");
  const [exp, setExp] = useState<string>("");
  useEffect(() => { if (base === "BTC" || base === "ETH") { setCur(base); setExp(""); } }, [base]);
  const [d, err] = usePoll<OptionsData>(() => api.options(cur, exp || undefined), 60_000, [cur, exp]);
  const strikes = d?.strikes || [];
  const smax = Math.max(1, ...strikes.map((s) => Math.max(s.c, s.p)));
  const sel = d?.expiries?.find((e) => e.expiry === d.selected);
  const idx = d?.index ?? null;
  // the listed strike closest to the index (strike spacing varies along the chain)
  const atmK = idx === null || !strikes.length ? null
    : strikes.reduce((a, s) => (Math.abs(s.k - idx) < Math.abs(a - idx) ? s.k : a), strikes[0].k);
  return (
    <div className="ev-list">
      <div className="tabhead">
        <div className="seg">{(d?.currencies || ["BTC", "ETH"]).map((c) => (
          <button key={c} aria-pressed={cur === c} onClick={() => { setCur(c); setExp(""); }}>{c}</button>))}</div>
        {d && <Status name={d.demo ? "DEMO" : "Deribit"} st={d.status} />}
      </div>
      {!d ? <div className="empty small">{err ? `Ошибка: ${err}` : "Загрузка…"}</div> : !d.available ? (
        <div className="empty small">{d.reason || "Нет данных"}</div>
      ) : (
        <>
          <div className="kpi">
            <div><span>DVOL</span><b>{fmtNum(d.dvol?.value ?? null, 1)}</b><small className={sgnCls(d.dvol?.change_24h)}>{d.dvol ? `${fmtPct(d.dvol.change_24h, 1).replace("%", "")} за 24 ч` : "нет для " + cur}</small></div>
            <div title="ATM IV при постоянном сроке 30 дней (интерполяция полной дисперсии между экспирациями)"><span>ATM IV 30д</span><b>{fmtNum(d.headline?.atm_iv_30d ?? null, 1)}%</b><small>индекс {fmtPrice(idx, "1")}</small></div>
            <div title="IV 25-дельта колла − IV 25-дельта пута, 30 дней. Минус: путы дороже (спрос на защиту)"><span>RR25 30д</span>
              <b className={sgnCls(d.headline?.rr25_30d)}>{fmtNum(d.headline?.rr25_30d ?? null, 2)}</b><small>{(d.headline?.rr25_30d ?? 0) < 0 ? "путы дороже коллов" : "коллы дороже путов"}</small></div>
            <div title="Среднее IV 25-дельта колла и пута минус ATM IV, 30 дней"><span>BF25 30д</span><b>{fmtNum(d.headline?.bf25_30d ?? null, 2)}</b><small>кривизна улыбки</small></div>
            <div title="Открытый интерес путов / коллов, все экспирации"><span>P/C по OI</span><b>{fmtNum(d.totals?.pc_oi ?? null, 2)}</b>
              <small>C {fmtCompact(d.totals?.calls_oi_usd ?? null)} · P {fmtCompact(d.totals?.puts_oi_usd ?? null)} $</small></div>
            <div title="Объём путов / коллов за 24 ч, USD"><span>P/C объём 24ч</span><b>{fmtNum(d.totals?.pc_vol ?? null, 2)}</b>
              <small>{fmtCompact((d.totals?.calls_vol_usd ?? 0) + (d.totals?.puts_vol_usd ?? 0))} $</small></div>
          </div>
          {d.dvol && d.dvol.series.length > 1 && (<><div className="muted small">DVOL, 7 дней по часам</div><Spark pts={d.dvol.series} /></>)}
          <div className="group">Страйки · экспирация
            <select className="inline-sel" value={d.selected || ""} onChange={(e) => setExp(e.target.value)} aria-label="Экспирация">
              {(d.expiries || []).map((e) => <option key={e.expiry} value={e.expiry}>{e.expiry} · {e.dte < 1 ? `${Math.round(e.dte * 24)} ч` : `${Math.round(e.dte)} д`}{e.friday ? "" : " (daily)"}</option>)}
            </select>
          </div>
          {sel && (
            <div className="small muted">max pain <b className="acc">{fmtPrice(sel.max_pain, "1")}</b>
              {idx && sel.max_pain ? ` (${fmtPct((sel.max_pain / idx - 1) * 100, 1)} от индекса)` : ""} · P/C {fmtNum(sel.pc_oi, 2)} ·
              ATM IV {fmtNum(sel.atm_iv, 1)}% · RR25 <span className={sgnCls(sel.rr25)}>{fmtNum(sel.rr25, 2)}</span></div>
          )}
          <div className="strikes" role="table" aria-label="Открытый интерес по страйкам">
            <div className="srow head" role="row"><span>путы</span><span>страйк</span><span>коллы</span></div>
            {strikes.slice().reverse().map((s) => {
              const atm = s.k === atmK;
              const mp = sel?.max_pain === s.k;
              return (
                <div key={s.k} className={"srow" + (atm ? " atm" : "") + (mp ? " mp" : "")} role="row" title={`страйк ${s.k}: коллы ${fmtNum(s.c, 1)} ${cur}, путы ${fmtNum(s.p, 1)} ${cur}`}>
                  <span className="bar l"><i style={{ width: `${(s.p / smax) * 100}%` }} /></span>
                  <span className="k">{fmtNum(s.k, s.k < 100 ? 2 : 0)}{mp ? " ◆" : ""}</span>
                  <span className="bar r"><i style={{ width: `${(s.c / smax) * 100}%` }} /></span>
                </div>
              );
            })}
          </div>
          <div className="muted small">OI в {cur} (контракты), ◆ — max pain, подсветка — страйк у индекса</div>
          <div className="group">Срочная структура</div>
          <table className="mini">
            <thead><tr><th>эксп.</th><th>дн.</th><th>P/C</th><th>max pain</th><th>IV</th><th>RR25</th></tr></thead>
            <tbody>{(d.expiries || []).map((e) => (
              <tr key={e.expiry} className={e.expiry === d.selected ? "pricerow" : ""} onClick={() => setExp(e.expiry)} style={{ cursor: "pointer" }}>
                <td>{e.expiry}</td><td className="num">{e.dte < 1 ? fmtNum(e.dte, 1) : Math.round(e.dte)}</td>
                <td className="num">{fmtNum(e.pc_oi, 2)}</td><td className="num">{fmtCompact(e.max_pain, 1)}</td>
                <td className="num">{fmtNum(e.atm_iv, 1)}</td><td className={"num " + sgnCls(e.rr25)}>{fmtNum(e.rr25, 1)}</td>
              </tr>))}</tbody>
          </table>
          <p className="hint">Данные Deribit (сводка книги опционов, раз в 5 мин). Max pain — страйк, при котором держатели опционов получают меньше всего;
            дельта по Блэку-76 на форварде без ставки; RR25 и BF25 интерполируются по дельте. Это наша спецификация, не формулы сторонних сайтов.
            Обновлено {d.t ? ago(d.t) : "—"}.</p>
        </>
      )}
    </div>
  );
}

// ---- whales ---------------------------------------------------------------------------------------
const KIND: Record<string, string> = { open: "открыл", close: "закрыл", increase: "нарастил", reduce: "сократил", flip: "перевернул" };

export function WhalesTab({ base }: { base: string }) {
  const [d, err] = usePoll<WhalesData>(() => api.whales(), 10_000, []);
  const [onlyBase, setOnlyBase] = useState(false);
  const [minTrade, setMinTrade] = useState(0);
  const coinOk = (c: string) => !onlyBase || !base || c === base;
  const trades = useMemo(() => (d?.trades || []).filter((t) => coinOk(t.coin) && t.notional >= minTrade).slice(0, 60), [d, onlyBase, minTrade, base]);
  if (!d) return <div className="ev-list"><div className="empty small">{err ? `Ошибка: ${err}` : "Загрузка…"}</div></div>;
  if (!d.available) return <div className="ev-list"><div className="empty small">{d.reason}</div></div>;
  const near = d.near_liq.filter((p) => coinOk(p.coin));
  const buy = d.trade_sums.buy || { notional: 0, count: 0 };
  const sell = d.trade_sums.sell || { notional: 0, count: 0 };
  return (
    <div className="ev-list">
      <div className="feeds">
        <Status name="сделки (WS)" st={d.status.hl_trades} />
        <Status name="позиции" st={d.status.hl_positions} />
        <Status name="leaderboard" st={d.status.hl_leaderboard} />
      </div>
      <div className="muted small">Hyperliquid{d.demo ? " · DEMO" : ""}: кошельков {d.wallets.tracked} (leaderboard {d.wallets.leaderboard}, из крупных сделок {d.wallets.from_trades}),
        опрошено {d.wallets.polled}, исключено маркет-мейкеров {d.wallets.excluded_mm}</div>
      {base && <label className="check small"><input type="checkbox" checked={onlyBase} onChange={(e) => setOnlyBase(e.target.checked)} /> только {base}</label>}

      <div className="group">Нетто-позиции отслеживаемых кошельков</div>
      {d.aggregates.length ? (
        <table className="mini">
          <thead><tr><th>монета</th><th>лонги $</th><th>шорты $</th><th>нетто</th><th>L/S</th></tr></thead>
          <tbody>{d.aggregates.filter((a) => coinOk(a.coin)).slice(0, 12).map((a) => (
            <tr key={a.coin} className={a.coin === base ? "pricerow" : ""}>
              <td><b>{a.coin}</b></td><td className="num up">{usd(a.long_usd)}</td><td className="num dn">{usd(a.short_usd)}</td>
              <td className={"num " + sgnCls(a.net_usd)}>{usd(a.net_usd)}</td><td className="num muted">{a.n_long}/{a.n_short}</td>
            </tr>))}</tbody>
        </table>
      ) : <div className="empty small">Позиции ещё опрашиваются…</div>}

      <div className="group">Близко к ликвидации · ≤ {d.params.near_liq_pct}% до цены ликвидации</div>
      {near.length ? near.slice(0, 12).map((p) => (
        <div key={p.address + p.coin} className="ev-row pos" title={`вход ${fmtPrice(p.entry)}, марк ${fmtPrice(p.mark)}, плечо ${fmtNum(p.lev, 0)}× ${p.lev_type}, кошелёк ${p.address}`}>
          <span><b>{p.coin}</b> <span className={p.side === "long" ? "up" : "dn"}>{p.side === "long" ? "лонг" : "шорт"}</span></span>
          <span className="num">{fmtCompact(p.value)} $</span><span className="num"><b className="warn">{fmtNum(p.liq_dist_pct, 2)}%</b> → {fmtPrice(p.liq_px)}</span>
        </div>
      )) : <div className="empty small">Нет позиций от {fmtCompact(d.params.whale_min_usd)} $ в пределах {d.params.near_liq_pct}%</div>}
      {near.length > 12 && <div className="muted small">и ещё {near.length - 12}</div>}

      <div className="group">Крупные сделки · 24 ч: покупки {usd(buy.notional)} $ ({buy.count}) / продажи {usd(sell.notional)} $ ({sell.count})</div>
      <div className="ind-opts row"><label>от, $<input type="number" min={0} step={100000} value={minTrade || d.min_usd} onChange={(e) => setMinTrade(Math.max(0, Number(e.target.value) || 0))} /></label></div>
      {trades.length ? trades.map((t) => (
        <div key={`${t.t}${t.coin}${t.taker}${t.side}`} className="ev-row wr" title={`${fmtNum(t.qty, 4)} ${t.coin} по ${fmtPrice(t.price)}, ${t.fills} исполн.; тейкер ${t.taker}; крупнейший контрагент ${t.maker ?? "—"} (${t.maker_share !== null ? Math.round(t.maker_share * 100) : "—"}%)`}>
          <span className="muted num">{hhmm(t.t)}</span>
          <span><b>{t.coin}</b> <span className={t.side === "buy" ? "up" : "dn"}>{t.side === "buy" ? "покупка" : "продажа"}</span></span>
          <span className="num"><b>{fmtCompact(t.notional)}</b> $</span>
          <span className="num muted">{fmtPrice(t.price)}</span>
        </div>
      )) : <div className="empty small">{d.status.hl_trades?.status === "ERROR" ? `Поток сделок недоступен: ${d.status.hl_trades.last_error}` : "Пока нет сделок выше порога"}</div>}

      <div className="group">Изменения позиций (обнаружены при опросе)</div>
      {d.events.filter((e) => coinOk(e.coin)).slice(0, 40).map((e) => (
        <div key={`${e.t}${e.address}${e.coin}`} className="ev-row wr" title={`размер ${fmtNum(e.size_before, 4)} → ${fmtNum(e.size_after, 4)} ${e.coin} по ~${fmtPrice(e.price)}, позиция ${fmtCompact(e.position_value)} $, кошелёк ${e.address}`}>
          <span className="muted num">{hhmm(e.t)}</span>
          <span><b>{e.coin}</b> {KIND[e.kind] || e.kind} <span className={e.side === "long" ? "up" : "dn"}>{e.side === "long" ? "лонг" : "шорт"}</span></span>
          <span className="num">{fmtCompact(e.notional)} $</span>
          <span className="num muted">{shortAddr(e.address)}</span>
        </div>
      ))}
      {!d.events.filter((e) => coinOk(e.coin)).length && <div className="empty small">Пока нет изменений от {fmtCompact(d.params.event_usd)} $</div>}

      <div className="group">Крупнейшие позиции</div>
      {d.top_positions.filter((p) => coinOk(p.coin)).slice(0, 15).map((p) => (
        <div key={p.address + p.coin} className="ev-row pos" title={`вход ${fmtPrice(p.entry)}, PnL ${fmtCompact(p.upnl)} $, счёт ${fmtCompact(p.account_value)} $, кошелёк ${p.address}`}>
          <span><b>{p.coin}</b> <span className={p.side === "long" ? "up" : "dn"}>{p.side === "long" ? "лонг" : "шорт"} {fmtNum(p.lev, 0)}×</span></span>
          <span className="num">{fmtCompact(p.value)} $</span>
          <span className="num muted">{p.liq_dist_pct === null ? "без ликв." : p.liq_dist_pct < 0
            ? <span className="warn" title="Марк-цена уже за ценой ликвидации: позиция, вероятно, ликвидирована после последнего опроса">за ценой ликв.</span>
            : `до ликв. ${fmtNum(p.liq_dist_pct, 1)}%`}</span>
        </div>
      ))}
      <p className="hint">{d.notes.join(" ")} Адреса — публичные кошельки Hyperliquid; это не рекомендация следовать за ними.</p>
    </div>
  );
}

// ---- summary --------------------------------------------------------------------------------------
const IMPACT_CLS: Record<string, string> = { High: "imp-h", Medium: "imp-m", Low: "imp-l" };

function fngColor(v: number) {
  return v < 25 ? "var(--dn)" : v < 46 ? "#ff9b4a" : v < 55 ? "var(--muted)" : v < 76 ? "#9fd36a" : "var(--up)";
}

export function SummaryTab({ inst, base }: { inst: string; base: string }) {
  const [o, err] = usePoll<OverviewData>(() => api.overview(), 15_000, []);
  const [dep, depErr] = usePoll<DepthAgg | null>(() => (inst ? api.depthAgg(inst) : Promise.resolve(null)), 3_000, [inst]);
  const [band, setBand] = useState(2);
  const [highOnly, setHighOnly] = useState(true);
  const now = Date.now();
  const p = o?.premiums;
  const cal = o?.calendar;
  const events: CalEvent[] = (cal?.events || []).filter((e) => !highOnly || e.impact === "High");
  return (
    <div className="ev-list">
      {!o ? <div className="empty small">{err ? `Ошибка: ${err}` : "Загрузка…"}</div> : (
        <>
          <div className="group">Премии к COIN-USDT{p?.ref ? ` · опорная цена: ${p.ref}` : ""}</div>
          <div className="feeds"><Status name="Coinbase/Upbit" st={o.status.premiums} /></div>
          {p && p.coins.map((c) => {
            const cur = p.current[c];
            return (
              <div key={c} className="prem">
                <div className="prem-h"><b>{c}</b>
                  <span title={cur ? `Coinbase ${fmtPrice(cur.coinbase_px)} $, опорная ${fmtPrice(cur.ref_px)} USDT; с поправкой на USDT-USD ${fmtNum(cur.usdt_usd, 4)}: ${fmtPct(cur.coinbase_adj, 3)}` : ""}>
                    Coinbase <b className={sgnCls(cur?.coinbase)}>{fmtPct(cur?.coinbase, 3)}</b> <small className="muted">(с USDT {fmtPct(cur?.coinbase_adj, 3)})</small></span>
                  <span title={cur ? `Upbit KRW-${c} ${fmtNum(cur.upbit_krw, 0)}, KRW-USDT ${fmtNum(cur.upbit_krw_usdt, 1)}` : ""}>
                    Корея <b className={sgnCls(cur?.korea)}>{fmtPct(cur?.korea, 2)}</b></span>
                </div>
                <Spark pts={p.series[`cb.${c}`] || []} zero color="var(--accent)" h={26} />
                <Spark pts={p.series[`kr.${c}`] || []} zero color="#7fb0ff" h={26} />
              </div>
            );
          })}
          <div className="muted small">24 ч по 5 мин: <span className="acc">— Coinbase</span>, <span style={{ color: "#7fb0ff" }}>— Корея</span>. Корея считается через KRW-USDT (без банковского курса).</div>

          <div className="group">Индекс страха и жадности</div>
          {o.fng ? (
            <div className="fng">
              <b style={{ color: fngColor(o.fng.value) }}>{o.fng.value}</b>
              <div><div>{o.fng.class}{o.fng.demo ? " · DEMO" : ""}</div>
                <div className="gauge"><i style={{ left: `${o.fng.value}%` }} /></div>
                <small className="muted">вчера {o.fng.d1 ?? "—"} · неделю назад {o.fng.d7 ?? "—"} · месяц назад {o.fng.d30 ?? "—"}</small></div>
            </div>
          ) : <div className="empty small"><Status name="alternative.me" st={o.status.fng} /></div>}
          {o.fng && <Spark pts={o.fng.history} color={fngColor(o.fng.value)} h={26} />}

          <div className="group">Календарь{cal ? ` · ${cal.countries.join(", ") || "все страны"}` : ""}
            <label className="check small right-chk"><input type="checkbox" checked={highOnly} onChange={(e) => setHighOnly(e.target.checked)} /> только важные</label></div>
          <div className="feeds"><Status name="Forex Factory" st={o.status.calendar} />{cal?.cached_at && <span className="muted small">копия от {dayTime(cal.cached_at)}</span>}</div>
          {cal?.next_high && <div className="next-ev">Следующее важное: <b>{cal.next_high.title}</b> {until(cal.next_high.t, now)}</div>}
          {events.length ? events.map((e) => (
            <div key={e.t + e.title} className={"ev-row cal" + (e.t < now ? " past" : "")}>
              <span className="muted num" title={dayTime(e.t)}>{dateTime(e.t)}</span>
              <span><i className={"imp " + (IMPACT_CLS[e.impact] || "")} title={e.impact} />{e.title} <small className="muted">{e.country}</small></span>
              <span className="num muted" title="прогноз / предыдущее">{e.forecast ?? "—"} / {e.previous ?? "—"}</span>
            </div>
          )) : <div className="empty small">{cal ? "Нет событий по фильтру на этой неделе" : "Календарь выключен"}</div>}
        </>
      )}

      <div className="group">Глубина стакана по биржам · {base}
        <select className="inline-sel" value={band} onChange={(e) => setBand(Number(e.target.value))} aria-label="Глубина">
          {(dep?.bands_pct || [0.25, 0.5, 1, 3, 5, 10]).map((b, i) => <option key={b} value={i}>±{b}%</option>)}
        </select></div>
      {dep ? (
        <>
          <table className="mini">
            <thead><tr><th>источник</th><th>биды $</th><th>аски $</th><th>дисб.</th></tr></thead>
            <tbody>
              {dep.rows.map((r) => {
                if (!r.available || !r.bids || !r.asks) return <tr key={r.key}><td>{EXCHANGE_LABEL[r.exchange] || r.exchange} {r.market}</td><td colSpan={3} className="muted">{r.status}</td></tr>;
                const b = r.bids[band], a = r.asks[band];
                const part = Math.min(r.cov_bid![band], r.cov_ask![band]) < 0.9;
                return (
                  <tr key={r.key} title={`${MARKET_LABEL[r.market] || r.market}; mid ${fmtPrice(r.mid ?? null)}; спред ${fmtNum(r.spread_bps ?? null, 2)} б.п.${part ? "; глубина покрыта не полностью — нижняя оценка" : ""}`}>
                    <td>{EXCHANGE_LABEL[r.exchange] || r.exchange} <span className="muted">{r.market}</span></td>
                    <td className="num up">{part ? "≥ " : ""}{fmtCompact(b)}</td><td className="num dn">{part ? "≥ " : ""}{fmtCompact(a)}</td>
                    <td className={"num " + sgnCls(b - a)}>{b + a > 0 ? fmtNum((100 * (b - a)) / (b + a), 0) : "—"}</td>
                  </tr>
                );
              })}
              {Object.entries(dep.totals).map(([k, t]) => (
                <tr key={k} className="pricerow"><td>{{ all: "всего", perp: "фьючерсы", spot: "спот" }[k] || k} <span className="muted">({t.n})</span></td>
                  <td className="num up">{t.partial[band] ? "≥ " : ""}{fmtCompact(t.bids[band])}</td><td className="num dn">{t.partial[band] ? "≥ " : ""}{fmtCompact(t.asks[band])}</td>
                  <td className={"num " + sgnCls(t.imbalance[band])}>{t.imbalance[band] === null ? "—" : fmtNum((t.imbalance[band] as number) * 100, 0)}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="hint">Сумма заявок от середины до ±{dep.bands_pct[band]}% по каждому стакану, который собирает FlowLens; дисбаланс = 100·(B−A)/(B+A). {dep.note}.</p>
        </>
      ) : <div className="empty small">{!inst ? "Нет собираемых инструментов" : depErr ? `Ошибка: ${depErr}` : "Загрузка…"}</div>}
    </div>
  );
}
