import { useEffect, useRef } from "react";
import { BigOrder, ChartData, Footprint, Heatmap, LiqMapData, LiveMsg, OptionsData, Profile, Wall, decodeF32, fmtCompact, fmtPrice, fmtSigned } from "../lib";
import { Settings } from "../state";
import { AXIS_W, C, FONT, FONT_B, FONT_UI, HoverBus, TimeScale, drawCrosshairX, drawTimeGrid, drawYAxis, rgba, setupCanvas, visibleIdx } from "./engine";

export interface HeatState {
  meta: Heatmap;
  bid: Float32Array;
  ask: Float32Array;
  canvas: HTMLCanvasElement;   // one pixel per cell: x = column, y = row (top = highest price)
  vmax: number;
  vmin: number;
  key: string;
}

interface Props {
  scale: TimeScale;
  hover: HoverBus;
  data: ChartData | null;
  version: number;
  heat: HeatState | null;
  fp: Footprint | null;
  profile: Profile | null;
  live: LiveMsg | null;
  big: BigOrder[];
  walls: Wall[];
  liqmap: LiqMapData | null;
  opt: OptionsData | null;
  settings: Settings;
  tick: string;
  onHover: (clientX: number, clientY: number, idx: number | null) => void;
  yManual: { lo: number; hi: number } | null;
  setYManual: (v: { lo: number; hi: number } | null) => void;
}

export function buildHeatCanvas(meta: Heatmap, settings: Settings, prev?: HeatState | null): HeatState | null {
  if (!meta || meta.empty || !meta.bid || !meta.ask) return null;
  const bid = decodeF32(meta.bid);
  const ask = decodeF32(meta.ask);
  return paintHeat({ meta, bid, ask, canvas: prev?.canvas || document.createElement("canvas"), vmax: 0, vmin: 0, key: "" }, settings);
}

export function paintHeat(hs: HeatState, settings: Settings): HeatState {
  const { meta, bid, ask } = hs;
  const rows = meta.rows, cols = meta.cols;
  const quote = settings.heatUnits === "quote";
  const val = (i: number, v: number) => (quote ? v * (meta.lo_price + ((i % rows) + 0.5) * meta.step_value) : v);
  // auto contrast: typical liquidity (median of non-empty cells) is dim, the top 0.5 % saturates,
  // so resting walls stand out; manual mode uses the user's min/max
  let vmax = settings.heatMax;
  let vmin = settings.heatMin;
  if (settings.heatScale === "auto" || !(vmax > 0)) {
    const sample: number[] = [];
    const stride = Math.max(1, Math.floor((rows * cols) / 40000));
    for (let i = 0; i < rows * cols; i += stride) {
      const b = bid[i], a = ask[i];
      const v = Math.max(b === b ? b : 0, a === a ? a : 0);
      if (v > 0) sample.push(val(i, v));
    }
    sample.sort((x, y) => x - y);
    vmax = sample.length ? sample[Math.floor(sample.length * 0.995)] : 1;
    vmin = sample.length ? sample[Math.floor(sample.length * 0.5)] : 0;
  }
  const cv = hs.canvas;
  cv.width = Math.max(1, cols);
  cv.height = Math.max(1, rows);
  const g = cv.getContext("2d")!;
  const img = g.createImageData(cols, rows);
  // log-linear contrast between vmin (typical liquidity, dim) and vmax (walls, saturated)
  const llo = Math.log(Math.max(1e-12, vmin > 0 ? vmin : vmax * 1e-3));
  const lhi = Math.log(Math.max(1e-12, vmax));
  const gb = [31, 191, 117], ga = [229, 72, 77];
  for (let c = 0; c < cols; c++) {
    for (let r = 0; r < rows; r++) {
      const i = c * rows + r;
      const b = bid[i], a = ask[i];
      if (b !== b && a !== a) continue; // NaN: not covered -> transparent
      const vb = b === b ? val(i, b) : 0;
      const va = a === a ? val(i, a) : 0;
      const isBid = vb >= va;
      const v = Math.max(vb, va);
      if (v <= 0) continue;
      const k = Math.max(0, Math.min(1, (Math.log(v) - llo) / (lhi - llo || 1)));
      const p = ((rows - 1 - r) * cols + c) * 4;
      const col = isBid ? gb : ga;
      img.data[p] = col[0]; img.data[p + 1] = col[1]; img.data[p + 2] = col[2];
      img.data[p + 3] = Math.round(255 * (0.06 + 0.9 * Math.pow(k, 1.4)));
    }
  }
  g.putImageData(img, 0, 0);
  return { ...hs, vmax, vmin, key: `${meta.t[0]}-${cols}-${rows}` };
}

function beltColor(side: "bid" | "ask", z: number | null, st: string, thr: number, palette: string): string | null {
  if (st === "nodata") return null;
  if (z === null) return rgba(C.neutral, 0.08);           // warm-up / zero variance: neutral fill
  const base = side === "bid" ? C.bid : C.ask;
  const low = palette === "mono" ? C.neutral : side === "bid" ? C.bidLow : C.askLow;
  if (z <= -thr) return rgba(low, 0.5);                    // statistically low ("ниже базы")
  if (z >= thr) return rgba(base, 0.62);                   // statistically high ("выше базы")
  const k = (z + thr) / (2 * thr);                         // 0..1 inside the normal range
  return rgba(base, 0.06 + 0.3 * k);
}

export function MainChart(p: Props) {
  const ref = useRef<HTMLCanvasElement>(null);
  const propsRef = useRef(p);
  propsRef.current = p;
  const raf = useRef(0);
  const drag = useRef<{ x: number; y: number; axis: boolean; lo: number; hi: number; moved: boolean } | null>(null);
  const yr = useRef<{ lo: number; hi: number; top: number; bot: number }>({ lo: 0, hi: 1, top: 0, bot: 1 });

  const schedule = () => {
    cancelAnimationFrame(raf.current);
    raf.current = requestAnimationFrame(draw);
  };

  useEffect(() => {
    const offs = [p.scale.on(schedule), p.hover.on(schedule)];
    const ro = new ResizeObserver(() => { if (ref.current) { p.scale.width = ref.current.getBoundingClientRect().width; } schedule(); });
    if (ref.current) ro.observe(ref.current);
    return () => { offs.forEach((f) => f()); ro.disconnect(); cancelAnimationFrame(raf.current); };
  }, []);
  useEffect(schedule);

  function draw() {
    const cv = ref.current;
    const P = propsRef.current;
    if (!cv) return;
    const { g, w, h } = setupCanvas(cv);
    const s = P.scale;
    s.width = w;
    const d = P.data;
    g.fillStyle = C.bg;
    g.fillRect(0, 0, w, h);
    const top = 8, bot = h - 20;
    drawTimeGrid(g, s, bot, bot + 4);
    if (!d || !d.t.length) {
      g.fillStyle = C.muted; g.font = FONT_UI; g.textAlign = "center";
      g.fillText(d ? "Нет данных за выбранный период" : "Загрузка…", (w - AXIS_W) / 2, h / 2);
      return;
    }
    const t = d.t, cd = d.candles;
    const [i0, i1] = visibleIdx(t, s);
    let lo = Infinity, hi = -Infinity;
    for (let i = i0; i <= i1; i++) {
      const hh = cd.h[i], ll = cd.l[i];
      if (hh !== null && ll !== null) { if (hh > hi) hi = hh; if (ll < lo) lo = ll; }
    }
    if (!isFinite(lo)) { const last = cd.c.filter((x) => x !== null).pop() as number | undefined; lo = (last || 1) * 0.99; hi = (last || 1) * 1.01; }
    const pad = (hi - lo) * 0.08 || hi * 0.002;
    lo -= pad; hi += pad;
    if (P.yManual) { lo = P.yManual.lo; hi = P.yManual.hi; }
    yr.current = { lo, hi, top, bot };
    const y = (v: number) => bot - ((v - lo) / (hi - lo)) * (bot - top);
    const plotW = w - AXIS_W;
    g.save();
    g.beginPath(); g.rect(0, 0, plotW, bot); g.clip();

    // ---- book layer (under candles)
    if (P.settings.bookLayer === "heatmap" && P.heat) {
      const hm = P.heat.meta;
      if (hm.t.length) {
        g.imageSmoothingEnabled = false;
        const x0 = s.x(hm.t[0]) - s.barW / 2;
        const yTop = y(hm.lo_price + hm.rows * hm.step_value);
        const yBot = y(hm.lo_price);
        g.drawImage(P.heat.canvas, x0, yTop, hm.cols * s.barW * ((hm.t[1] ?? hm.t[0] + s.tf) - hm.t[0]) / s.tf, yBot - yTop);
      }
    } else if (P.settings.bookLayer === "bands") {
      const belts = d.indicators.belts;
      const mid = d.depth.mid;
      const thr = belts.threshold;
      const bw = Math.max(1, s.barW);
      for (let i = i0; i <= i1; i++) {
        const m = mid[i];
        if (m === null) continue;
        const x = s.x(t[i]) - bw / 2;
        for (const b of belts.items) {
          const cb = beltColor("bid", b.bid.z[i], b.bid.status[i], thr, P.settings.bandPalette);
          if (cb) {
            const ya = y(m * (1 - b.lo)), yb = y(m * (1 - b.hi));
            g.fillStyle = cb; g.fillRect(x, ya, bw + 0.5, yb - ya);
          }
          const ca = beltColor("ask", b.ask.z[i], b.ask.status[i], thr, P.settings.bandPalette);
          if (ca) {
            const ya = y(m * (1 + b.hi)), yb = y(m * (1 + b.lo));
            g.fillStyle = ca; g.fillRect(x, ya, bw + 0.5, yb - ya);
          }
        }
      }
    }

    // ---- estimated liquidation levels (model from open interest; not observed positions)
    const lm = P.liqmap;
    if (P.settings.showLiqMap && lm && lm.available && lm.streaks && lm.streaks.length) {
      const nowT = Date.now();
      const [ta, tb] = s.visible();
      let mx = 0;
      for (const st of lm.streaks) mx = Math.max(mx, st.notional);
      const bw = lm.bucket_width || 0;
      for (const st of lm.streaks) {
        const te = st.t_end ?? nowT;
        if (te < ta || st.t_open > tb) continue;
        const yc = y(st.price);
        if (yc < top || yc > bot) continue;
        const x0 = Math.max(0, s.x(st.t_open)), x1 = Math.min(plotW, s.x(te));
        if (x1 <= x0) continue;
        const k = Math.sqrt(st.notional / (mx || 1));
        // thin streaks: open levels brighter, liquidated/closed ones faded
        const a = (0.05 + 0.45 * k) * (st.t_end === null ? 1 : 0.45);
        const hgt = Math.max(1.2, Math.min(3, Math.abs(y(st.price - bw / 2) - y(st.price + bw / 2))));
        g.fillStyle = `rgba(226,163,54,${a.toFixed(3)})`;
        g.fillRect(x0, yc - hgt / 2, x1 - x0, hgt);
      }
    }

    // ---- option levels (Deribit): strikes with the largest call / put open interest and max pain.
    // They are current levels, not history, so they span the whole plot; labels sit at the right edge.
    const ol = P.settings.showOptLevels && P.opt && P.opt.available ? P.opt.levels : undefined;
    if (ol) {
      let omax = 0;
      for (const l of [...ol.calls, ...ol.puts]) omax = Math.max(omax, l.oi);
      const used: number[] = [];
      const label = (py: number, txt: string, col: string) => {
        if (used.some((u) => Math.abs(u - py) < 12)) return;    // avoid overlapping labels
        used.push(py);
        g.font = FONT_UI; g.textAlign = "right"; g.textBaseline = "middle";
        const w = g.measureText(txt).width + 8;
        g.fillStyle = "rgba(7,9,12,0.75)"; g.fillRect(plotW - w - 4, py - 7, w, 14);
        g.fillStyle = col; g.fillText(txt, plotW - 8, py);
      };
      const line = (k: number, col: string, a: number, wdt: number, dash: number[], txt: string) => {
        const py = Math.round(y(k)) + 0.5;
        if (py < top + 2 || py > bot - 2) return;
        g.save(); g.strokeStyle = rgba(col, a); g.lineWidth = wdt; g.setLineDash(dash);
        g.beginPath(); g.moveTo(0, py); g.lineTo(plotW, py); g.stroke(); g.restore();
        label(py, txt, rgba(col, Math.max(0.75, a)));
      };
      const cur = P.opt!.currency;
      if (ol.max_pain !== null) line(ol.max_pain, C.accent, 0.9, 1.2, [6, 4], `max pain ${fmtPrice(ol.max_pain, "1")} · ${ol.max_pain_expiry ?? ""}`);
      for (const l of ol.calls) { const k = Math.sqrt(l.oi / (omax || 1)); line(l.k, C.up, 0.25 + 0.55 * k, 1, [2, 3], `C ${fmtPrice(l.k, "1")} · ${fmtCompact(l.oi)} ${cur}`); }
      for (const l of ol.puts) { const k = Math.sqrt(l.oi / (omax || 1)); line(l.k, C.down, 0.25 + 0.55 * k, 1, [2, 3], `P ${fmtPrice(l.k, "1")} · ${fmtCompact(l.oi)} ${cur}`); }
    }

    // ---- walls: large resting orders drawn from appearance to end
    if (P.settings.showWalls && P.walls.length) {
      const nowT = Date.now();
      const [ta, tb] = s.visible();
      let wmax = 0;
      for (const w of P.walls) if (w.max_notional >= P.settings.wallMin) wmax = Math.max(wmax, w.max_notional);
      for (const w of P.walls) {
        const te = w.t_end ?? nowT;
        if (te < ta || w.t_start > tb || w.max_notional < P.settings.wallMin) continue;
        if ((te - w.t_start) / 1000 < P.settings.wallMinDur) continue;
        const py = Math.round(y((w.price_lo + w.price_hi) / 2)) + 0.5;
        if (py < top || py > bot) continue;
        const x0 = Math.max(0, s.x(w.t_start)), x1 = Math.min(plotW, s.x(te));
        if (x1 <= x0) continue;
        const k = Math.min(1, Math.sqrt(w.max_notional / (wmax || 1)));
        const col = w.side === "bid" ? C.bid : C.ask;
        g.strokeStyle = rgba(col, 0.35 + 0.55 * k);
        g.lineWidth = 1 + 3 * k;
        g.beginPath(); g.moveTo(x0, py); g.lineTo(x1, py); g.stroke();
        g.lineWidth = 1;
        if (w.t_end !== null && x1 < plotW) {
          g.strokeStyle = rgba(col, 0.95);
          if (w.end_reason === "pulled") {
            g.beginPath(); g.moveTo(x1 - 3, py - 3); g.lineTo(x1 + 3, py + 3); g.moveTo(x1 + 3, py - 3); g.lineTo(x1 - 3, py + 3); g.stroke();
          } else if (w.end_reason === "filled") {
            g.fillStyle = col; g.beginPath(); g.arc(x1, py, 2.5, 0, Math.PI * 2); g.fill();
          }
        } else if (w.t_end === null) {
          g.fillStyle = rgba(col, 0.95); g.font = FONT; g.textAlign = "right"; g.textBaseline = "bottom";
          g.fillText(fmtCompact(w.last_notional ?? w.max_notional), x1 - 4, py - 2);
        }
      }
    }

    // ---- volume profile (left)
    if (P.settings.profile && P.profile && P.profile.buckets.length) {
      const pr = P.profile;
      const maxW = Math.min(170, plotW * 0.18);
      let vmax = 0;
      for (const b of pr.buckets) vmax = Math.max(vmax, b[1] + b[2]);
      const step = pr.step_value;
      if (pr.val !== null && pr.vah !== null) {
        g.fillStyle = "rgba(226,163,54,0.05)";
        g.fillRect(0, y(pr.vah), maxW, y(pr.val) - y(pr.vah));
      }
      for (const [price, buy, sell] of pr.buckets) {
        const ya = y(price + step), yb = y(price);
        const hgt = Math.max(1, yb - ya - (yb - ya > 3 ? 1 : 0));
        const wb = (buy / vmax) * maxW, ws = (sell / vmax) * maxW;
        g.fillStyle = rgba(C.bid, 0.38); g.fillRect(0, ya, wb, hgt);
        g.fillStyle = rgba(C.ask, 0.38); g.fillRect(wb, ya, ws, hgt);
      }
      if (pr.poc !== null) {
        const yp = Math.round(y(pr.poc + step / 2)) + 0.5;
        g.strokeStyle = rgba(C.accent, 0.8); g.setLineDash([4, 3]);
        g.beginPath(); g.moveTo(0, yp); g.lineTo(maxW + 30, yp); g.stroke(); g.setLineDash([]);
        g.fillStyle = C.accent; g.font = FONT; g.textAlign = "left"; g.textBaseline = "bottom";
        g.fillText("POC", 2, yp - 2);
      }
    }

    // ---- price: candles / line / footprint
    const mode = P.settings.chartMode;
    const bw = s.barW;
    const body = Math.max(1, bw * 0.7);
    if (mode === "line" || bw < 1.6) {
      g.strokeStyle = C.text; g.lineWidth = 1.3; g.beginPath();
      let started = false;
      for (let i = i0; i <= i1; i++) {
        const c = cd.c[i];
        if (c === null) { started = false; continue; }
        const X = s.x(t[i]), Y = y(c);
        if (!started) { g.moveTo(X, Y); started = true; } else g.lineTo(X, Y);
      }
      g.stroke(); g.lineWidth = 1;
    } else {
      const fpMap = new Map<number, number[][]>();
      if (mode === "footprint" && P.fp) for (const fc of P.fp.candles) fpMap.set(fc.t, fc.rows);
      const fstep = P.fp?.step_value || 0;
      let fmax = 0;
      if (mode === "footprint") {
        for (let i = i0; i <= i1; i++) {
          const rows = fpMap.get(t[i]); if (!rows) continue;
          for (const r of rows) fmax = Math.max(fmax, fpVal(P.settings.fpMetric, r, true));
        }
      }
      for (let i = i0; i <= i1; i++) {
        const o = cd.o[i], c = cd.c[i], hh = cd.h[i], ll = cd.l[i];
        if (o === null || c === null || hh === null || ll === null) continue;
        const X = s.x(t[i]);
        const upc = c >= o;
        const partial = !cd.complete[i] && i !== d.live_index;
        const col = upc ? C.up : C.down;
        const rows = mode === "footprint" ? fpMap.get(t[i]) : undefined;
        if (rows && fstep > 0) {
          const cw = bw * 0.92;
          const showText = cw >= 34 && Math.abs(y(0) - y(fstep)) >= 10;
          for (const r of rows) {
            const ya = y(r[0] + fstep), yb = y(r[0]);
            const v = fpVal(P.settings.fpMetric, r, false);
            const mag = Math.min(1, Math.abs(fpVal(P.settings.fpMetric, r, true)) / (fmax || 1));
            const isDelta = P.settings.fpMetric === "delta" || P.settings.fpMetric === "tdelta" || P.settings.fpMetric === "buysell";
            const base = isDelta ? ((r[1] - r[2]) >= 0 ? C.bid : C.ask) : C.delta;
            g.fillStyle = rgba(base, 0.12 + 0.6 * mag);
            g.fillRect(X - cw / 2, ya, cw, Math.max(1, yb - ya - 0.5));
            if (showText) {
              g.fillStyle = C.text; g.font = FONT; g.textAlign = "center"; g.textBaseline = "middle";
              const txt = P.settings.fpMetric === "buysell" ? `${fmtCompact(r[2], 1)}×${fmtCompact(r[1], 1)}`
                : P.settings.fpMetric === "trades" || P.settings.fpMetric === "tdelta" ? String(Math.round(v)) : fmtCompact(v, 1);
              g.fillText(txt, X, (ya + yb) / 2, cw - 2);
            }
          }
          g.strokeStyle = rgba(col, 0.9);
          g.beginPath(); g.moveTo(X - cw / 2 - 1.5, y(o)); g.lineTo(X - cw / 2 - 1.5, y(c)); g.stroke();
          continue;
        }
        g.globalAlpha = partial ? 0.45 : 1;
        g.strokeStyle = col; g.fillStyle = col;
        const xx = Math.round(X) + 0.5;
        g.beginPath(); g.moveTo(xx, y(hh)); g.lineTo(xx, y(ll)); g.stroke();
        const yo = y(o), yc = y(c);
        g.fillRect(X - body / 2, Math.min(yo, yc), body, Math.max(1, Math.abs(yc - yo)));
        g.globalAlpha = 1;
      }
    }

    // ---- large market orders: circles sized by notional at their volume-weighted price
    if (P.settings.showBig && P.big.length) {
      const [ta, tb] = s.visible();
      let bmax = 0;
      for (const b of P.big) if (b.t >= ta && b.t <= tb && b.notional >= P.settings.bigMin) bmax = Math.max(bmax, b.notional);
      for (const b of P.big) {
        if (b.t < ta || b.t > tb || b.notional < P.settings.bigMin) continue;
        const X = s.x(b.t), Y = y(b.price);
        if (Y < top || Y > bot) continue;
        const r = 2.5 + 13 * Math.sqrt(b.notional / (bmax || b.notional));
        const col = b.side === "buy" ? C.bid : C.ask;
        g.fillStyle = rgba(col, 0.28); g.strokeStyle = rgba(col, 0.95);
        g.beginPath(); g.arc(X, Y, r, 0, Math.PI * 2); g.fill(); g.stroke();
      }
    }

    // ---- current book at the price scale (live only)
    const lh = P.live?.heat;
    if (P.settings.showBookNow && lh && lh.bid.length) {
      const st = lh.step;
      const notional = (i: number, q: number) => q * (lh.origin + i + 0.5) * st;
      let mx = 0;
      for (let i = 0; i < lh.bid.length; i++) mx = Math.max(mx, notional(i, lh.bid[i]), notional(i, lh.ask[i]));
      const W = Math.max(40, Math.min(110, s.rightPad * s.barW - 12));
      for (let i = 0; i < lh.bid.length && mx > 0; i++) {
        const plo = (lh.origin + i) * st;
        const ya = y(plo + st), yb = y(plo);
        if (yb < top || ya > bot) continue;
        const h = Math.max(1, yb - ya - (yb - ya > 3 ? 0.5 : 0));
        const nb = notional(i, lh.bid[i]), na = notional(i, lh.ask[i]);
        if (nb > 0) { const w = (nb / mx) * W; g.fillStyle = rgba(C.bid, 0.55); g.fillRect(plotW - w, ya, w, h); }
        if (na > 0) { const w = (na / mx) * W; g.fillStyle = rgba(C.ask, 0.55); g.fillRect(plotW - w, ya, w, h); }
      }
      if (mx > 0) {
        g.fillStyle = C.muted; g.font = FONT_UI; g.textAlign = "right"; g.textBaseline = "bottom";
        g.fillText(`стакан сейчас · макс ${fmtCompact(mx)} на ${st}`, plotW - 4, bot - 2);
      }
    }

    // ---- quality markers: start of a new valid book sequence
    g.fillStyle = rgba(C.accent, 0.85);
    for (let i = i0; i <= i1; i++) {
      if (d.depth.epoch_start[i]) {
        const X = s.x(t[i]);
        g.beginPath(); g.moveTo(X - 4, top); g.lineTo(X + 4, top); g.lineTo(X, top + 6); g.fill();
      }
    }
    g.restore();

    // ---- axes, last price, crosshair
    drawYAxis(g, w, top, bot, lo, hi, (v) => fmtPrice(v, P.tick), 6);
    let last: number | null = null;
    for (let i = t.length - 1; i >= 0; i--) if (cd.c[i] !== null) { last = cd.c[i]; break; }
    if (last !== null) {
      const ly = Math.round(y(last)) + 0.5;
      const up = d.live_index !== null && cd.o[d.live_index] !== null ? last >= (cd.o[d.live_index] as number) : true;
      g.strokeStyle = rgba(up ? C.up : C.down, 0.6); g.setLineDash([2, 3]);
      g.beginPath(); g.moveTo(0, ly); g.lineTo(plotW, ly); g.stroke(); g.setLineDash([]);
      g.fillStyle = up ? "#13734b" : "#8e2a2e";
      g.fillRect(plotW + 1, ly - 9, AXIS_W - 1, 18);
      g.fillStyle = "#fff"; g.font = FONT_B; g.textAlign = "left"; g.textBaseline = "middle";
      g.fillText(fmtPrice(last, P.tick), plotW + 6, ly);
    }
    const hv = P.hover.h;
    drawCrosshairX(g, s, hv, bot);
    if (hv.src === "main" && hv.y > top && hv.y < bot) {
      const py = Math.round(hv.y) + 0.5;
      g.save(); g.strokeStyle = "rgba(197,204,214,0.35)"; g.setLineDash([3, 3]);
      g.beginPath(); g.moveTo(0, py); g.lineTo(plotW, py); g.stroke(); g.restore();
      const price = lo + ((bot - hv.y) / (bot - top)) * (hi - lo);
      g.fillStyle = "#2a3140"; g.fillRect(plotW + 1, py - 9, AXIS_W - 1, 18);
      g.fillStyle = C.text; g.font = FONT; g.textAlign = "left"; g.textBaseline = "middle";
      g.fillText(fmtPrice(price, P.tick), plotW + 6, py);
    }
    // legend for option levels (bottom left; above the liquidation map legend when both are shown)
    const liqLegend = P.settings.showLiqMap && P.liqmap && P.liqmap.available && P.liqmap.streaks && P.liqmap.streaks.length;
    if (ol && P.opt) {
      const ly = liqLegend ? bot - 22 : bot - 4;
      g.font = FONT_UI; g.textAlign = "left"; g.textBaseline = "bottom";
      g.fillStyle = "rgba(7,9,12,0.7)"; g.fillRect(4, ly - 14, 470, 16);
      g.setLineDash([2, 3]); g.lineWidth = 1.5;
      g.strokeStyle = C.up; g.beginPath(); g.moveTo(8, ly - 6); g.lineTo(22, ly - 6); g.stroke();
      g.strokeStyle = C.down; g.beginPath(); g.moveTo(26, ly - 6); g.lineTo(40, ly - 6); g.stroke();
      g.setLineDash([6, 4]); g.strokeStyle = C.accent; g.beginPath(); g.moveTo(44, ly - 6); g.lineTo(62, ly - 6); g.stroke(); g.setLineDash([]);
      g.fillStyle = C.muted;
      g.fillText(`Опционы ${P.opt.demo ? "DEMO" : "Deribit"} ${P.opt.currency}: топ OI коллов / путов до ${ol.days} дн., max pain; цены в USD`, 68, ly);
    }
    // legend for the liquidation map estimate (bottom left, above the time axis)
    if (liqLegend && P.liqmap && P.liqmap.streaks) {
      g.font = FONT_UI; g.textAlign = "left"; g.textBaseline = "bottom";
      const grd = g.createLinearGradient(8, 0, 88, 0);
      grd.addColorStop(0, "rgba(226,163,54,0.08)"); grd.addColorStop(1, "rgba(226,163,54,0.6)");
      g.fillStyle = "rgba(7,9,12,0.7)"; g.fillRect(4, bot - 18, 360, 16);
      g.fillStyle = grd; g.fillRect(8, bot - 13, 80, 7);
      g.fillStyle = C.muted;
      g.fillText(`Ликвидации (оценка по OI, ${P.liqmap.source}), до ${fmtCompact(P.liqmap.streaks[0].notional)}`, 94, bot - 4);
    }
    // legend for the book layer
    g.font = FONT_UI; g.textAlign = "left"; g.textBaseline = "top";
    if (P.settings.bookLayer === "bands") {
      const items: [string, string][] = [[rgba(C.ask, 0.6), "аски выше базы"], [rgba(C.askLow, 0.6), "аски ниже базы"],
        [rgba(C.bid, 0.6), "биды выше базы"], [rgba(C.bidLow, 0.6), "биды ниже базы"]];
      let lx = 8;
      const ly = 6;
      g.fillStyle = "rgba(7,9,12,0.7)"; g.fillRect(4, 2, 470, 16);
      for (const [c, lbl] of items) { g.fillStyle = c; g.fillRect(lx, ly + 2, 9, 9); g.fillStyle = C.muted; g.fillText(lbl, lx + 13, ly); lx += g.measureText(lbl).width + 26; }
      g.fillStyle = C.faint;
      g.fillText(`|z| ≥ ${d.indicators.belts.threshold}, база ${d.indicators.belts.base}`, lx, ly);
    } else if (P.settings.bookLayer === "heatmap" && P.heat) {
      const u = P.settings.heatUnits === "quote" ? d.units.quote : d.units.base;
      g.fillStyle = "rgba(7,9,12,0.7)"; g.fillRect(4, 2, 330, 16);
      const grd = g.createLinearGradient(8, 0, 108, 0);
      grd.addColorStop(0, "rgba(31,191,117,0.05)"); grd.addColorStop(1, "rgba(31,191,117,0.95)");
      g.fillStyle = grd; g.fillRect(8, 7, 100, 8);
      g.fillStyle = C.muted;
      g.fillText(`${fmtCompact(P.heat.vmin)} … ${fmtCompact(P.heat.vmax)} ${u} на бакет ${P.heat.meta.step} (log)`, 114, 5);
    }
  }

  function onMove(e: React.PointerEvent) {
    const cv = ref.current!;
    const r = cv.getBoundingClientRect();
    const x = e.clientX - r.left, yy = e.clientY - r.top;
    const P = propsRef.current;
    const dd = drag.current;
    if (dd) {
      if (Math.abs(e.clientX - dd.x) + Math.abs(e.clientY - dd.y) > 2) dd.moved = true;
      if (dd.axis) {
        const k = Math.exp((e.clientY - dd.y) / 150);
        const c = (dd.lo + dd.hi) / 2, half = ((dd.hi - dd.lo) / 2) * k;
        P.setYManual({ lo: c - half, hi: c + half });
      } else {
        P.scale.pan(e.clientX - dd.x);
        dd.x = e.clientX;
        if (P.yManual) {
          const yv = yr.current;
          const dv = ((e.clientY - dd.y) / (yv.bot - yv.top)) * (yv.hi - yv.lo);
          dd.y = e.clientY;
          P.setYManual({ lo: yv.lo + dv, hi: yv.hi + dv });
        }
      }
    }
    const slot = P.scale.slotAt(x);
    const d = P.data;
    let idx: number | null = null;
    if (d && d.t.length) {
      const i = Math.round((slot - d.t[0]) / (d.t[1] - d.t[0] || P.scale.tf));
      idx = i >= 0 && i < d.t.length ? i : null;
    }
    P.hover.set({ t: x < P.scale.plotW ? slot : null, x, y: yy, src: "main" });
    P.onHover(e.clientX, e.clientY, x < P.scale.plotW ? idx : null);
  }

  return (
    <canvas
      ref={ref}
      className="chart-canvas"
      onPointerDown={(e) => {
        const r = ref.current!.getBoundingClientRect();
        const axis = e.clientX - r.left > p.scale.plotW;
        drag.current = { x: e.clientX, y: e.clientY, axis, lo: yr.current.lo, hi: yr.current.hi, moved: false };
        (e.target as Element).setPointerCapture(e.pointerId);
      }}
      onPointerUp={() => { drag.current = null; }}
      onPointerMove={onMove}
      onPointerLeave={() => { p.hover.set({ t: null, src: null }); p.onHover(0, 0, null); }}
      onDoubleClick={(e) => {
        const r = ref.current!.getBoundingClientRect();
        if (e.clientX - r.left > p.scale.plotW) p.setYManual(null);
      }}
      onWheel={(e) => {
        const r = ref.current!.getBoundingClientRect();
        p.scale.zoom(e.deltaY > 0 ? 1 / 1.12 : 1.12, e.clientX - r.left);
      }}
    />
  );
}

export function fpVal(metric: string, r: number[], magnitude: boolean): number {
  // r = [price_lo, buy_qty, sell_qty, buy_trades, sell_trades]
  let v = 0;
  switch (metric) {
    case "volume": v = r[1] + r[2]; break;
    case "delta": v = r[1] - r[2]; break;
    case "buysell": v = r[1] + r[2]; break;
    case "trades": v = r[3] + r[4]; break;
    case "tdelta": v = r[3] - r[4]; break;
  }
  return magnitude ? Math.abs(v) : v;
}

export function fpLabel(metric: string): string {
  return { volume: "объём", delta: "дельта объёма", buysell: "продажи×покупки", trades: "сделки", tdelta: "дельта сделок" }[metric] || metric;
}

export { fmtSigned };
