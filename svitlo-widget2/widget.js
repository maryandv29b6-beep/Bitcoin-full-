// Outage schedule (ГПВ) of Cherkasyoblenergo for queue 5.1. The whole widget takes the color of the moment: warm yellow while there is power, night blue while there is none. The day is 24 hour tiles, the hours without power dark.
const M = Modifier, P = ColorProvider, { Normal, SemiBold, Bold } = FontWeight, middle = Alignment.CenterVertically;
const ON = { ground: P("#FFD84D", "#2E2600"), ink: P("#2B2100", "#FFF4CC"), soft: P("#5A4600", "#E3D49A"), box: P("#F5C518", "#40360A"), lit: P("#FFF3B8", "#FFD84D"), dark: P("#2B2100", "#0E1220"), bulb: P("#FFF6CC", "#FFD84D"), base: P("#2B2100", "#FFF4CC") };
const OFF = { ground: P("#1F2A4D", "#121A33"), ink: P("#FFFFFF", "#EEF1FA"), soft: P("#C4CBE0", "#AEB6CE"), box: P("#2A3660", "#1D2647"), lit: P("#FFD84D", "#FFD84D"), dark: P("#3E4B7A", "#34406A"), bulb: P("#3E4B7A", "#34406A"), base: P("#C4CBE0", "#AEB6CE") };
const ZONE = "Europe/Kyiv", QUEUE = "5.1", SITE = "https://www.cherkasyoblenergo.com";
const MONTH = { sic: 1, lyu: 2, liu: 2, ber: 3, kvi: 4, tra: 5, che: 6, lyp: 7, lip: 7, ser: 8, ver: 9, zho: 10, lys: 11, lis: 11, hru: 12 };

// from start.js and parts.js, as they are
const DAY = 86400000;
const dayAt = (year, month, day) => Date.UTC(year, month - 1, day) / DAY;
const FORMATS = new Map(), formatOf = (locale, options) => { const key = locale + JSON.stringify(options); if (!FORMATS.has(key)) FORMATS.set(key, new Intl.DateTimeFormat(locale, options)); return FORMATS.get(key); };
const dayOf = (when, zone) => {
  if (typeof when === "string" && /^\d{4}-\d{2}-\d{2}([T ][\d:.]+)?$/.test(when)) return dayAt(+when.slice(0, 4), +when.slice(5, 7), +when.slice(8, 10));
  if (typeof when === "number" && Math.abs(when) < 1e7) return when;
  const date = new Date(typeof when === "number" && when >= 1e9 && when < 4e9 ? when * 1000 : when ?? NaN), p = {};
  if (isNaN(date)) return NaN;
  for (const { type, value } of formatOf("en-US", { timeZone: zone, year: "numeric", month: "numeric", day: "numeric" }).formatToParts(date)) p[type] = +value;
  return dayAt(p.year, p.month, p.day);
};
const partsOf = day => { const d = new Date(day * DAY); return { year: d.getUTCFullYear(), month: d.getUTCMonth() + 1, n: d.getUTCDate(), weekday: d.getUTCDay() }; };
const edge = ctx => (ctx.width < 150 || ctx.height < 130 ? 16 : 20);
const say = (text, size, weight, color, m = M, more) => Text(String(text), m, { fontSize: size, fontWeight: weight, color, letterSpacing: 0, maxLines: 1, overflow: TextOverflow.Ellipsis, ...(more?.maxLines > 1 && size < 20 ? { lineHeight: size * 1.3 } : {}), ...more });
const heroSize = (value, room, most = 34) => [48, 34, 28].find(s => s <= most && String(value).split(" ").every(word => [...word].reduce((w, c) => w + (/[a-z .,:]/.test(c) ? 0.52 : c > '\u2E7F' ? 1 : 0.6), 0) * s <= room * 0.92)) ?? 20;
const fits = (room, pitch, ctx) => Math.max(1, Math.floor(room / (pitch * Math.min(ctx.fontScale, 1.2)) + (ctx.fontScale > 1 ? 0.15 : 0)));
const paint = (d, parts) => parts.flat(20).forEach(part => part && part(d));
const rect = (x, y, w, h, color, r = 0, more) => d => d.drawRoundRect({ color, topLeft: Offset(x, y), size: Size(w, h), cornerRadius: CornerRadius(Math.min(r, w / 2, h / 2)), ...more });

// Time in Kyiv
const offset = ms => { const p = {}; for (const { type, value } of formatOf("en-US", { timeZone: ZONE, year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", hourCycle: "h23" }).formatToParts(new Date(ms))) p[type] = +value; return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute) - Math.floor(ms / 60000) * 60000; };
const minuteOf = ms => Math.floor((((ms + offset(ms)) % DAY) + DAY) % DAY / 60000);
const msAt = (day, min) => { const g = day * DAY + min * 60000; return g - offset(g); };
const hm = min => String(Math.floor(min / 60)).padStart(2, "0") + ":" + String(min % 60).padStart(2, "0");
const dur = min => (min >= 60 ? Math.floor(min / 60) + " ч" : "") + (min % 60 ? (min >= 60 ? " " : "") + (min % 60) + " мин" : "");
const dayNear = (n, month, today) => { const y = partsOf(today).year; let d = dayAt(y, month, n); if (d - today > 180) d = dayAt(y - 1, month, n); if (today - d > 180) d = dayAt(y + 1, month, n); return d; };

// The text of 1 post, all tags out: the line of the queue ("5.1 14:00 - 18:00, 21:00 - 24:00"), its spans in minutes.
// The site splits a time over tags ("08</span><span>:00"): inline tags go with no space, only the ends of blocks become a space.
// [] when the post lists queues but 5.1 has no hours; null when the post holds no schedule.
const TIME = "\\d{1,2}:\\d{2}\\s*[-–—]\\s*\\d{1,2}:\\d{2}";
const slotsOf = html => {
  const text = html.replace(/<(script|style)[^>]*>[\s\S]*?<\/\1>/gi, " ").replace(/<\/(?:p|div|li|h\d|td|tr)>|<br\s*\/?>/gi, " ").replace(/<[^>]*>/g, "").replace(/&nbsp;|&#160;/g, " ").replace(/&ndash;|&#8211;/g, "–").replace(/&mdash;|&#8212;/g, "—").replace(/\s+/g, " ");
  const line = text.match(new RegExp("(?:^|[^\\d.])" + QUEUE.replace(".", "\\.") + "\\.?\\s*[:\\-–]?\\s+((?:" + TIME + "[\\s,;]*)+)"));
  if (!line) return new RegExp("(?:^|[^\\d.])\\d\\.\\d\\.?\\s*[:\\-–]?\\s+" + TIME).test(text) ? [] : null;
  return [...line[1].matchAll(/(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})/g)].map(m => [+m[1] * 60 + +m[2], +m[3] * 60 + +m[4]]).filter(([s, e]) => e > s && e <= 1440);
};

// All known spans as moments, joined where one ends when the next begins (21:00–24:00 and 00:00–02:00).
const spansOf = days => { const all = days.flatMap(d => d.slots.map(([s, e]) => [msAt(d.day, s), msAt(d.day, e)])).sort((a, b) => a[0] - b[0]), out = [];
  for (const s of all) { const last = out[out.length - 1]; if (last && s[0] <= last[1]) last[1] = Math.max(last[1], s[1]); else out.push([...s]); } return out; };

// A flat bulb: the glass, the base, and rays while it is lit.
const BULB = "M24 5C15.2 5 9 11.6 9 19.6C9 25 11.6 28.6 15 31.6L15 35L33 35L33 31.6C36.4 28.6 39 25 39 19.6C39 11.6 32.8 5 24 5Z", BASE = "M16.5 37.5L31.5 37.5L31.5 40.5Q31.5 43.5 28.5 43.5L19.5 43.5Q16.5 43.5 16.5 40.5Z";
const RAYS = "M3 19L6.5 19L6.5 21L3 21ZM41.5 19L45 19L45 21L41.5 21ZM6.6 5.2L9.1 2.7L11.6 5.2L9.1 7.7ZM36.4 5.2L38.9 2.7L41.4 5.2L38.9 7.7Z";
const bulb = (K, lit, s, says) => Canvas(M.size(s).semantics({ contentDescription: says }), { viewport: [48, 48] }, d => { d.drawPath({ path: Path(BULB), color: K.bulb }); d.drawPath({ path: Path(BASE), color: K.base }); if (lit) d.drawPath({ path: Path(RAYS), color: K.base }); });

widget = {
  initialState: { days: [], at: null },
  refreshMinutes: 30,
  actions: { async refresh(ctx) { await widget.load(ctx); } },
  leftOut: { small: ["refresh"], tall: ["refresh"] },
  async load(ctx) {
    const r = await fetch(SITE + "/media?lang=uk");
    if (!r.ok) throw new Error("HTTP " + r.status);
    const html = await r.text(), today = dayOf(ctx.now, ZONE), found = new Map();
    if (!html.includes("/media/")) throw new Error("no list");
    for (const m of html.matchAll(/href=["']((?:https:\/\/www\.cherkasyoblenergo\.com)?\/media\/[^"'?#]*hpv-na-(\d{1,2})-([a-z]+)[^"']*)["']/gi)) {   // the newest post of a day comes first
      const month = MONTH[m[3].slice(0, 3).toLowerCase()];
      if (!month) continue;
      const day = dayNear(+m[2], month, today), path = m[1].replace(/&amp;/g, "&");
      if ((day === today || day === today + 1) && !found.has(day)) found.set(day, path.startsWith("/") ? SITE + path : path);
    }
    const days = ctx.state.days.filter(d => d.day >= today && !found.has(d.day));
    for (const [day, url] of found) {
      const p = await fetch(url);
      if (!p.ok) throw new Error("HTTP " + p.status);
      const slots = slotsOf(await p.text());
      if (slots) days.push({ day, slots });
    }
    ctx.state.days = days.sort((a, b) => a.day - b.day);
    ctx.state.at = ctx.now;
  },
  timeline(ctx) {
    const now = ctx.now, hour = Math.ceil((now + 1000) / 3600000) * 3600000;
    const ats = [...spansOf(ctx.state.days).flat(), ...Array.from({ length: 12 }, (_, i) => hour + i * 3600000)].filter(t => t > now);
    return [...new Set(ats)].sort((a, b) => a - b).slice(0, 40).map(at => ({ at: at + 1000, state: {} }));
  },
  render(ctx) {
    const W = ctx.width, H = ctx.height, f = ctx.size, E = edge(ctx), now = ctx.now, s = ctx.state, fs = ctx.fontScale;
    const today = dayOf(now, ZONE), min = minuteOf(now), days = s.days.filter(d => d.day >= today);
    const of = day => days.find(d => d.day === day), known = !!of(today), spans = spansOf(days);
    const off = spans.find(x => x[0] <= now && now < x[1]), next = off ? off[1] : spans.find(x => x[0] > now)?.[0];
    const K = off ? OFF : ON, room = W - 2 * E, narrow = room < 200;
    const when = ms => { const d = dayOf(ms, ZONE), m = minuteOf(ms); return m === 0 && d === today + 1 ? "в 24:00" : (d > today ? "завтра в " : "в ") + hm(m); };
    const heroText = off ? "Света нет" : !s.at ? "Загрузка" : known ? "Свет есть" : "Нет графика";
    const sub = off ? "Включат " + when(next) : next ? "Отключат " + when(next) : !s.at ? "Читаю график" : known ? "Сегодня больше не отключат" : "Ждём график";
    const stale = s.at && now - s.at > 2 * 60 * 60000 ? " · " + Math.round((now - s.at) / 3600000) + " ч назад" : "";

    // The day as 24 hour tiles: hours with power light, without power dark, a pin at now.
    const lane = (day, w, h) => { const d = of(day), here = day === today, g = w < 160 ? 1.5 : 2.5, tw = (w - 23 * g) / 24;
      const says = (here ? "Сегодня" : "Завтра") + (d ? (d.slots.length ? ", без света: " + d.slots.map(([a, b]) => hm(a) + "–" + hm(b)).join(", ") : ", без отключений") : ", графика нет");
      const tiles = Array.from({ length: 24 }, (_, i) => { const x = i * (tw + g), a0 = i * 60, b0 = a0 + 60;
        return [rect(x, 4, tw, h - 8, d ? K.lit : K.box, 3), (d?.slots ?? []).filter(([a, b]) => a < b0 && b > a0).map(([a, b]) => { const p = Math.max(a, a0), q = Math.min(b, b0); return rect(x + tw * (p - a0) / 60, 4, tw * (q - p) / 60, h - 8, K.dark, 3); })]; });
      return Canvas(M.size(w, h).semantics({ contentDescription: says }), dd => paint(dd, [tiles, here ? rect(Math.min(w - 3, Math.max(0, w * min / 1440 - 1.5)), 0, 3, h, K.ink, 2) : null])); };
    const hours = w => Row(M.width(w).padding({ top: 4 }), { horizontalArrangement: Arrangement.SpaceBetween }, ["00", "06", "12", "18", "24"].map(t => say(t, 13, Normal, K.soft, M, { fontFeatureSettings: "tnum" })));
    const lamp = sz => bulb(K, !off && known, sz, off ? "Света нет" : known ? "Свет есть" : "Нет графика");
    const count = size => next && next - now < DAY ? Row({ verticalAlignment: Alignment.Bottom, horizontalArrangement: Arrangement.spacedBy(6) }, say("через", size, Normal, K.soft), Chronometer({ base: next, countDown: true, fontSize: size, fontWeight: SemiBold, color: K.ink })) : null;
    const key = f === "wide" || f === "large" ? IconButton(M.align(Alignment.TopEnd).padding({ top: Math.max(8, E - 12), end: Math.max(8, E - 12) }).size(44), { onClick: action("refresh") },
      Icon("arrowClockwise", M.size(20), { bold: true, tint: K.ink, contentDescription: "Обновить" })) : null;
    const top = Row(M.padding({ end: key ? 32 : 0 }), { verticalAlignment: middle, horizontalArrangement: Arrangement.spacedBy(6) }, room >= 160 ? Icon("lightning", M.size(20), { tint: K.ink }) : null, say("Группа " + QUEUE + (room - (key ? 32 : 0) >= 200 ? stale : ""), 15, Normal, K.soft));
    const root = kids => Surface({ color: K.ground, contentColor: K.ink }, Box(M.fillMaxSize(), Column(M.fillMaxSize().padding(E), kids), key));
    const heroOne = (w, most = 34) => say(heroText, [34, 28].find(z => z <= most && [...heroText].length * 0.6 * z <= w * 0.92) ?? 20, Bold, K.ink);

    if (f === "small") { const low = H < 190;
      return root([top, Spacer(M.height(low ? 2 : 6)), say(heroText, heroSize(heroText, room, low ? 20 : 28), Bold, K.ink, M, { maxLines: 2 }), Spacer(M.height(4)), say(sub, 13, Normal, K.soft, M, { maxLines: 2 }), low ? null : Spacer(M.height(4)), low ? null : count(13), Spacer(M.weight(1)), lane(today, room, low ? 16 : 22)]); }
    if (f === "wide" && H < 160) return root([Row(M.fillMaxSize(), { verticalAlignment: middle, horizontalArrangement: Arrangement.spacedBy(12) },
      H >= 110 ? lamp(48) : null, Column(M.weight(1), { verticalArrangement: Arrangement.spacedBy(2) }, heroOne(room - 60 - (key ? 32 : 0), 28), say(sub, 13, Normal, K.soft)))]);

    // The head: the state large, when it turns and the countdown, the bulb at the end.
    const lampS = room >= 300 ? 64 : 0;
    const head = Row(M.fillMaxWidth(), { verticalAlignment: middle, horizontalArrangement: Arrangement.spacedBy(12) },
      Column(M.weight(1), { verticalArrangement: Arrangement.spacedBy(4) }, f === "tall" ? say(heroText, heroSize(heroText, room, 34), Bold, K.ink, M, { maxLines: 2 }) : heroOne(room - lampS - 12),
        say(sub, 15, Normal, K.soft, M, { maxLines: f === "tall" ? 2 : 1 })), lampS ? lamp(lampS) : null);
    if (f === "wide") return root([top, Spacer(M.height(6)), head, Spacer(M.weight(1)), H >= 175 && room >= 260 ? count(15) : null, H >= 175 && room >= 260 ? Spacer(M.height(8)) : null, lane(today, room, 24), H >= 190 ? hours(room) : null]);

    // The outages to come, in 1 box: the hours, how long, and a bar of that length.
    const rows = days.flatMap(d => d.slots.map(([a, b]) => ({ id: d.day + "-" + a, a, b, day: d.day, now: d.day === today && a <= min && min < b }))).filter(x => x.day > today || x.b > min);
    const meta = x => narrow ? (x.now ? "сейчас" : x.day > today ? "завтра" : dur(x.b - x.a)) : [x.day > today ? "завтра" : null, dur(x.b - x.a), x.now ? "сейчас" : null].filter(Boolean).join(" · ");
    let k = 1;
    const row = x => Row(M.fillMaxWidth().fillParentMaxHeight(1 / k), { verticalAlignment: middle, horizontalArrangement: Arrangement.spacedBy(12) },
      Column(M.weight(1), { verticalArrangement: Arrangement.spacedBy(4) },
        say(hm(x.a) + "–" + hm(x.b), narrow ? 13 : 15, x.now ? Bold : SemiBold, K.ink, M, { fontFeatureSettings: "tnum" }), say(meta(x), 13, Normal, K.soft)),
      narrow ? null : Box(M.size(Math.round(Math.min(room * 0.35, 140) * (x.b - x.a) / 360) + 8, 10).background(x.now ? K.lit : K.dark, CircleShape)));
    const list = (roomH) => { k = Math.max(1, Math.min(rows.length || 1, fits(roomH - (narrow ? 0 : 24), 48, ctx)));
      return Column(narrow ? M.weight(1).fillMaxWidth() : M.weight(1).fillMaxWidth().background(K.box, RoundedCornerShape(16)).padding({ horizontal: 14, vertical: 12 }), rows.length ? LazyColumn(M.fillMaxSize(), items(rows, { key: x => x.id }, row))
        : Column(M.fillMaxSize(), { verticalArrangement: Arrangement.Center }, say(known ? "Больше нет отключений" : "Ждём график", 15, SemiBold, K.ink, M, { maxLines: 2 }))); };
    if (f === "tall") { const roomy = H >= 340;
      return root([top, Spacer(M.height(6)), head, roomy ? Spacer(M.height(4)) : null, roomy ? count(15) : null, Spacer(M.height(12)), lane(today, room, 22), roomy ? hours(room) : null, Spacer(M.height(12)), list(H - 2 * E - fs * (roomy ? 190 : 150) - 34)]); }
    const two = H >= 470;
    const dayLane = day => Column({ verticalArrangement: Arrangement.spacedBy(4) }, say(day === today ? "Сегодня" : "Завтра" + (of(day) ? "" : " · графика ещё нет"), 13, SemiBold, K.soft), lane(day, room, 22));
    return root([top, Spacer(M.height(6)), head, Spacer(M.height(4)), count(15), Spacer(M.height(12)), two ? dayLane(today) : lane(today, room, 22), two ? Spacer(M.height(8)) : null, two ? dayLane(today + 1) : null, hours(room), Spacer(M.height(12)), list(H - 2 * E - fs * 140 - (two ? 120 : 60))]);
  },
};
