// Outage schedule (ГПВ) of Cherkasyoblenergo for queue 5.1: is there power now, when it changes, the day as a lane of 24 hours.
const M = Modifier, P = ColorProvider, { Normal, SemiBold, Bold } = FontWeight, middle = Alignment.CenterVertically;
const K = { ground: P("#A5DDFE", "#012A3E"), ink: P("#012333", "#E5F4FE"), soft: P("#204E66", "#A5C0CF"), muted: P("#24536C", "#8EADBD"), box: P("#7DCFFE", "#003A54"), accent: P("#024E6E", "#85D2FE"), onAccent: P("#FFFFFF", "#012A3E"), track: P("#83B6D3", "#3A5D6E") };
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
const label = (K, text, icon, m = M) => Row(m, { verticalAlignment: Alignment.CenterVertically, horizontalArrangement: Arrangement.spacedBy(6) }, icon ? Icon(icon, M.size(20), { tint: K.ink }) : null, say(text, 15, FontWeight.Normal, K.soft));
const heroSize = (value, room, most = 34) => [48, 34, 28].find(s => s <= most && String(value).split(" ").every(word => [...word].reduce((w, c) => w + (/[a-z .,:]/.test(c) ? 0.52 : c > '\u2E7F' ? 1 : 0.6), 0) * s <= room * 0.92)) ?? 20;
const hero = (K, value, room, m = M, most = 34) => say(value, heroSize(value, room, most), FontWeight.Bold, K.ink, m, { maxLines: 2 });
const well = (K, m, ...kids) => Column(m.background(K.box, RoundedCornerShape(16)).padding({ horizontal: 14, vertical: 12 }), ...kids);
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

// The text of 1 post: the line of the queue, its spans in minutes. null when the queue is not in it.
const slotsOf = html => {
  const i = html.indexOf("class=\"post-article-body\"");
  if (i < 0) return null;
  const text = html.slice(i, html.indexOf("</div>", i)).replace(/<\/p>|<br\s*\/?>|<\/div>|<\/li>/gi, " ").replace(/<[^>]*>/g, "").replace(/&nbsp;|&#160;/g, " ").replace(/\s+/g, " ");
  const part = text.split(/(?=\b\d\.\d\s)/).find(p => p.startsWith(QUEUE + " "));
  if (part == null) return null;
  return [...part.matchAll(/(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})/g)].map(m => [+m[1] * 60 + +m[2], +m[3] * 60 + +m[4]]).filter(([s, e]) => e > s && e <= 1440);
};

// All known spans as moments, joined where one ends when the next begins (21:00–24:00 and 00:00–02:00).
const spansOf = days => { const all = days.flatMap(d => d.slots.map(([s, e]) => [msAt(d.day, s), msAt(d.day, e)])).sort((a, b) => a[0] - b[0]), out = [];
  for (const s of all) { const last = out[out.length - 1]; if (last && s[0] <= last[1]) last[1] = Math.max(last[1], s[1]); else out.push([...s]); } return out; };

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
    for (const m of html.matchAll(/href="(\/media\/[^"?]*hpv-na-(\d{1,2})-([a-z]+)[^"]*)"/g)) {   // the newest post of a day comes first
      const month = MONTH[m[3].slice(0, 3)];
      if (!month) continue;
      const day = dayNear(+m[2], month, today);
      if ((day === today || day === today + 1) && !found.has(day)) found.set(day, m[1].replace(/&amp;/g, "&"));
    }
    const days = ctx.state.days.filter(d => d.day >= today && !found.has(d.day));
    for (const [day, path] of found) {
      const p = await fetch(SITE + path);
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
    const W = ctx.width, H = ctx.height, f = ctx.size, E = edge(ctx), now = ctx.now, s = ctx.state;
    const today = dayOf(now, ZONE), min = minuteOf(now), days = s.days.filter(d => d.day >= today);
    const of = day => days.find(d => d.day === day), known = !!of(today), spans = spansOf(days);
    const off = spans.find(x => x[0] <= now && now < x[1]), next = off ? off[1] : spans.find(x => x[0] > now)?.[0];
    const when = ms => { const d = dayOf(ms, ZONE), m = minuteOf(ms); return m === 0 && d === today + 1 ? "в 24:00" : (d > today ? "завтра в " : "в ") + hm(m); };
    const heroText = off ? "Света нет" : !s.at ? "Загрузка" : known ? "Свет есть" : "Нет графика";
    const sub = off ? "Включат " + when(next) : next ? "Отключат " + when(next) : !s.at ? "Читаю график" : known ? "Сегодня больше не отключат" : "На сегодня ещё не вышел";
    const stale = s.at && now - s.at > 2 * 60 * 60000 ? " · " + Math.round((now - s.at) / 3600000) + " ч назад" : "";
    const room = W - 2 * E;

    // The bold move: the day as a lane of 24 hours, outages dark, a mark at now.
    const lane = (day, w) => { const d = of(day), here = day === today;
      const says = (here ? "Сегодня" : "Завтра") + (d ? (d.slots.length ? ", без света: " + d.slots.map(([a, b]) => hm(a) + "–" + hm(b)).join(", ") : ", без отключений") : ", графика нет");
      return Canvas(M.size(w, 20).semantics({ contentDescription: says }), dd => paint(dd, [rect(0, 4, w, 12, K.track, 6), (d?.slots ?? []).map(([a, b]) => rect(w * a / 1440, 4, Math.max(4, w * (b - a) / 1440), 12, K.accent, 6)),
        here ? rect(Math.min(w - 4, Math.max(0, w * min / 1440 - 2)), 0, 4, 20, K.ink, 2) : null])); };
    const hours = w => Row(M.width(w).padding({ top: 2 }), { horizontalArrangement: Arrangement.SpaceBetween }, ["0", "6", "12", "18", "24"].map(t => say(t, 13, Normal, K.muted)));
    const bulb = Box(M.size(44).background(off || !known ? K.track : K.accent, CircleShape), { contentAlignment: Alignment.Center },
      Icon("lightbulb", M.size(20), { tint: off || !known ? K.ink : K.onAccent, bold: true, contentDescription: off ? "Света нет" : known ? "Свет есть" : "Нет графика" }));
    const left = next && next - now < DAY ? Column({ horizontalAlignment: Alignment.End, verticalArrangement: Arrangement.spacedBy(4) }, say("через", 15, Normal, K.soft),
      Chronometer({ base: next, countDown: true, fontSize: 17, fontWeight: SemiBold, color: K.ink })) : null;
    const key = f === "wide" || f === "large" ? IconButton(M.align(Alignment.TopEnd).padding({ top: Math.max(8, E - 12), end: Math.max(8, E - 12) }).size(44), { onClick: action("refresh") },
      Icon("arrowClockwise", M.size(20), { bold: true, tint: K.accent, contentDescription: "Обновить" })) : null;
    const wideHead = room - (key ? 32 : 0) >= 190;
    const top = label(K, "Группа " + QUEUE + (wideHead ? stale : ""), wideHead ? "lightning" : null, M.padding({ end: key ? 32 : 0 }));
    const root = (gap, ...kids) => Surface({ color: K.ground, contentColor: K.ink }, Box(M.fillMaxSize(), Column(M.fillMaxSize().padding(E), top, Spacer(M.height(gap)), kids), key));
    const heroOne = (value, w, m) => say(value, [34, 28].find(s => [...value].length * 0.6 * s <= w * 0.92) ?? 20, Bold, K.ink, m);
    const subText = (size, lines = 1) => say(sub, size, Normal, K.soft, M, { maxLines: lines });

    if (f === "small") return root(H < 190 ? 2 : 6, hero(K, heroText, room, M, H < 190 ? 20 : 28), subText(13, 2), Spacer(M.weight(1)), lane(today, room));
    if (f === "wide" && H < 160) return root(4, Row(M.fillMaxWidth(), { verticalAlignment: middle, horizontalArrangement: Arrangement.spacedBy(12) },
      hero(K, heroText, room * 0.4, M, 28), Column(M.weight(1), subText(13, 2))));
    const heroRow = Row(M.fillMaxWidth(), { verticalAlignment: middle, horizontalArrangement: Arrangement.spacedBy(12) }, heroOne(heroText, room - (room > 260 ? 100 : 0) - (room > 300 ? 56 : 0), M.weight(1)), room > 260 ? left : null, room > 300 ? bulb : null);
    if (f === "wide") return root(6, heroRow, subText(15), Spacer(M.weight(1)), lane(today, room), H >= 175 ? hours(room) : null);

    // Rows on the ground: the outage now and those to come. Only tomorrow's rows say their day.
    const rows = days.flatMap(d => d.slots.map(([a, b]) => ({ id: d.day + "-" + a, a, b, day: d.day, now: d.day === today && a <= min && min < b }))).filter(x => x.day > today || x.b > min);
    const narrow = room < 200, z = narrow ? 13 : 15;
    const meta = x => narrow ? (x.now ? "сейчас" : x.day > today ? "завтра" : dur(x.b - x.a)) : [x.day > today ? "Завтра" : null, dur(x.b - x.a), x.now ? "сейчас" : null].filter(Boolean).join(" · ");
    let k = 1;
    const row = x => Row(M.fillMaxWidth().fillParentMaxHeight(1 / k), { verticalAlignment: middle, horizontalArrangement: Arrangement.spacedBy(12) },
      Column(M.weight(1), { verticalArrangement: Arrangement.spacedBy(4) },
        say(hm(x.a) + "–" + hm(x.b), z, SemiBold, x.now ? K.accent : K.ink, M, { fontFeatureSettings: "tnum" }), say(meta(x), 13, Normal, x.now ? K.accent : K.soft)),
      narrow ? null : Box(M.size(Math.round(Math.min(room * 0.4, 160) * (x.b - x.a) / 360) + 8, 12).background(x.now ? K.accent : K.track, CircleShape)));
    const list = roomH => { k = Math.max(1, Math.min(rows.length, fits(roomH, 44, ctx)));
      return rows.length ? LazyColumn(M.weight(1).fillMaxWidth(), items(rows, { key: x => x.id }, row))
        : Column(M.weight(1).fillMaxWidth(), { verticalArrangement: Arrangement.Center },
          say(known ? "Больше нет" : "Ждём график", 15, SemiBold, K.soft, M, { maxLines: 2 })); };
    const fs = ctx.fontScale;
    const roomy = H >= 340;
    if (f === "tall") return root(6, hero(K, heroText, room, M, 34), subText(narrow ? 13 : 15, 3), left && roomy ? Row(M.padding({ top: 4 }), { verticalAlignment: Alignment.Bottom, horizontalArrangement: Arrangement.spacedBy(6) }, say("через", 15, Normal, K.soft), Chronometer({ base: next, countDown: true, fontSize: 15, fontWeight: SemiBold, color: K.ink })) : null,
      Spacer(M.height(12)), lane(today, room), roomy ? hours(room) : null, Spacer(M.height(8)), list(H - 2 * E - fs * (roomy ? 170 : 140) - 60));
    const two = H >= 400;
    const dayLane = day => Column({ verticalArrangement: Arrangement.spacedBy(4) }, say(day === today ? "Сегодня" : "Завтра" + (of(day) ? "" : " · графика ещё нет"), 13, SemiBold, K.soft), lane(day, room));
    return root(6, heroRow, subText(15), Spacer(M.height(12)), two ? dayLane(today) : lane(today, room), two ? Spacer(M.height(8)) : null, two ? dayLane(today + 1) : null, hours(room), Spacer(M.height(8)), list(H - 2 * E - fs * 110 - (two ? 120 : 60)));
  },
};
