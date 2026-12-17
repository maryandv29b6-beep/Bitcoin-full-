package ua.svitlo.cherkasy51;

import android.content.Context;
import android.content.SharedPreferences;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** The outage schedule (ГПВ) of Cherkasyoblenergo for one queue, read from the posts on its site. */
public final class Schedule {
    public static final String QUEUE = "5.1";
    public static final ZoneId ZONE = ZoneId.of("Europe/Kyiv");
    static final String SITE = "https://www.cherkasyoblenergo.com";
    private static final String PREFS = "schedule";

    private static final Map<String, Integer> MONTH = new HashMap<>();
    static {
        String[][] m = { {"sic", "1"}, {"lyu", "2"}, {"liu", "2"}, {"ber", "3"}, {"kvi", "4"}, {"tra", "5"}, {"che", "6"},
            {"lyp", "7"}, {"lip", "7"}, {"ser", "8"}, {"ver", "9"}, {"zho", "10"}, {"lys", "11"}, {"lis", "11"}, {"hru", "12"} };
        for (String[] p : m) MONTH.put(p[0], Integer.parseInt(p[1]));
    }
    private static final Pattern LINK = Pattern.compile("href=[\"']((?:https://www\\.cherkasyoblenergo\\.com)?/media/[^\"'?#]*hpv-na-(\\d{1,2})-([a-z]+)[^\"']*)[\"']", Pattern.CASE_INSENSITIVE);
    private static final Pattern SPAN = Pattern.compile("(\\d{1,2}):(\\d{2})\\s*[-–—]\\s*(\\d{1,2}):(\\d{2})");

    /** Days with their outage spans, in minutes from midnight: [start, end]. */
    public final TreeMap<LocalDate, List<int[]>> days = new TreeMap<>();
    public long loadedAt;

    // ---- storage ----

    public static Schedule load(Context c) {
        SharedPreferences p = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        Schedule s = new Schedule();
        s.loadedAt = p.getLong("at", 0);
        String all = p.getString("days", "");
        for (String d : all.split(";")) {
            if (d.isEmpty() || !d.contains("=")) continue;
            String[] kv = d.split("=", -1);
            List<int[]> slots = new ArrayList<>();
            for (String sp : kv[1].split(",")) {
                if (sp.isEmpty()) continue;
                String[] ab = sp.split("-");
                slots.add(new int[] { Integer.parseInt(ab[0]), Integer.parseInt(ab[1]) });
            }
            try { s.days.put(LocalDate.parse(kv[0]), slots); } catch (Exception ignored) { }
        }
        return s;
    }

    public void save(Context c) {
        StringBuilder b = new StringBuilder();
        for (Map.Entry<LocalDate, List<int[]>> e : days.entrySet()) {
            b.append(e.getKey()).append('=');
            for (int i = 0; i < e.getValue().size(); i++) {
                int[] x = e.getValue().get(i);
                if (i > 0) b.append(',');
                b.append(x[0]).append('-').append(x[1]);
            }
            b.append(';');
        }
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("days", b.toString()).putLong("at", loadedAt).apply();
    }

    // ---- network ----

    static String get(String url) throws Exception {
        HttpURLConnection h = (HttpURLConnection) new URL(url).openConnection();
        h.setConnectTimeout(15000);
        h.setReadTimeout(20000);
        h.setInstanceFollowRedirects(true);
        h.setRequestProperty("User-Agent", "Svitlo51/1.0 (Android)");
        try {
            if (h.getResponseCode() != 200) throw new Exception("HTTP " + h.getResponseCode());
            try (InputStream in = h.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[16384];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
                return new String(out.toByteArray(), StandardCharsets.UTF_8);
            }
        } finally {
            h.disconnect();
        }
    }

    /**
     * Reads every post for today and tomorrow. The site republishes the day several times, and each update
     * lists only the hours still to come, so the posts are laid over one another, oldest first: what had begun
     * before an update was published stays, what was still to come is replaced by the update.
     * Keeps what it had for days it finds no post of.
     */
    public void refresh(long now) throws Exception {
        String html = get(SITE + "/media?lang=uk");
        if (!html.contains("/media/")) throw new Exception("no list");
        LocalDate today = ZonedDateTime.now(ZONE).toLocalDate();
        Map<LocalDate, List<String>> found = new TreeMap<>();
        Matcher m = LINK.matcher(html);
        while (m.find()) {   // newest first
            Integer month = MONTH.get(m.group(3).length() >= 3 ? m.group(3).substring(0, 3).toLowerCase(java.util.Locale.ROOT) : "");
            if (month == null) continue;
            LocalDate day = near(Integer.parseInt(m.group(2)), month, today);
            if (day == null || !(day.equals(today) || day.equals(today.plusDays(1)))) continue;
            List<String> urls = found.computeIfAbsent(day, k -> new ArrayList<>());
            String url = m.group(1).replace("&amp;", "&");
            if (!urls.contains(url) && urls.size() < 10) urls.add(url);
        }
        TreeMap<LocalDate, List<int[]>> next = new TreeMap<>();
        for (Map.Entry<LocalDate, List<int[]>> e : days.entrySet())
            if (!e.getKey().isBefore(today) && !found.containsKey(e.getKey())) next.put(e.getKey(), e.getValue());
        for (Map.Entry<LocalDate, List<String>> e : found.entrySet()) {
            List<int[]> day = null;
            List<String> urls = e.getValue();
            for (int i = urls.size() - 1; i >= 0; i--) {   // oldest first
                String url = urls.get(i).startsWith("/") ? SITE + urls.get(i) : urls.get(i);
                String post;
                try { post = get(url); } catch (Exception x) { if (i == 0) throw x; continue; }
                List<int[]> slots = slotsOf(post);
                if (slots == null) continue;
                day = day == null ? slots : layer(day, slots, publishedMinute(post, e.getKey()));
            }
            if (day != null) next.put(e.getKey(), day);
        }
        days.clear();
        days.putAll(next);
        loadedAt = now;
    }

    private static final Pattern PUBLISHED = Pattern.compile("(\\d{2})\\.(\\d{2})\\.(\\d{4})\\s+(\\d{1,2}):(\\d{2})");

    /** When the post was published, in minutes from the start of {@code day}: below 0 for the day before. */
    static int publishedMinute(String html, LocalDate day) {
        String text = html.replaceAll("(?is)<(script|style)[^>]*>.*?</\\1>", " ").replaceAll("<[^>]*>", " ");
        Matcher m = PUBLISHED.matcher(text);
        if (!m.find()) return -1;   // unknown: the update replaces all
        try {
            LocalDate d = LocalDate.of(Integer.parseInt(m.group(3)), Integer.parseInt(m.group(2)), Integer.parseInt(m.group(1)));
            long days = d.toEpochDay() - day.toEpochDay();
            return (int) Math.max(-1, Math.min(1440 * 2, days * 1440 + Integer.parseInt(m.group(4)) * 60 + Integer.parseInt(m.group(5))));
        } catch (Exception x) {
            return -1;
        }
    }

    /** The older spans that had begun by {@code at}, with the newer post's spans, merged. */
    static List<int[]> layer(List<int[]> older, List<int[]> newer, int at) {
        List<int[]> all = new ArrayList<>();
        for (int[] x : older) if (x[0] < at) all.add(x.clone());
        for (int[] x : newer) all.add(x.clone());
        all.sort((p, q) -> Integer.compare(p[0], q[0]));
        List<int[]> out = new ArrayList<>();
        for (int[] x : all) {
            int[] last = out.isEmpty() ? null : out.get(out.size() - 1);
            if (last != null && x[0] <= last[1]) last[1] = Math.max(last[1], x[1]);
            else out.add(x);
        }
        return out;
    }

    static LocalDate near(int n, int month, LocalDate today) {
        try {
            LocalDate d = LocalDate.of(today.getYear(), month, n);
            if (d.toEpochDay() - today.toEpochDay() > 180) d = d.minusYears(1);
            if (today.toEpochDay() - d.toEpochDay() > 180) d = d.plusYears(1);
            return d;
        } catch (Exception e) {
            return null;
        }
    }

    /** The line of the queue in 1 post: its spans in minutes. null when the queue is not in it. */
    // The site splits a time over tags ("08</span><span>:00"): inline tags go with no space, only the ends of blocks become a space.
    private static final String TIME = "\\d{1,2}:\\d{2}\\s*[-–—]\\s*\\d{1,2}:\\d{2}";
    private static final Pattern LINE = Pattern.compile("(?:^|[^\\d.])" + QUEUE.replace(".", "\\.") + "\\.?\\s*[:\\-–]?\\s+((?:" + TIME + "[\\s,;]*)+)");
    private static final Pattern ANY_LINE = Pattern.compile("(?:^|[^\\d.])\\d\\.\\d\\.?\\s*[:\\-–]?\\s+" + TIME);

    /** [] when the post lists queues but this one has no hours; null when the post holds no schedule. */
    static List<int[]> slotsOf(String html) {
        String text = html.replaceAll("(?is)<(script|style)[^>]*>.*?</\\1>", " ")
            .replaceAll("(?i)</(?:p|div|li|h\\d|td|tr)>|<br\\s*/?>", " ")
            .replaceAll("<[^>]*>", "")
            .replace("&nbsp;", " ").replace("&#160;", " ").replace('\u00A0', ' ')
            .replace("&ndash;", "–").replace("&#8211;", "–").replace("&mdash;", "—").replace("&#8212;", "—")
            .replaceAll("\\s+", " ");
        Matcher line = LINE.matcher(text);
        if (!line.find()) return ANY_LINE.matcher(text).find() ? new ArrayList<>() : null;
        List<int[]> out = new ArrayList<>();
        Matcher m = SPAN.matcher(line.group(1));
        while (m.find()) {
            int a = Integer.parseInt(m.group(1)) * 60 + Integer.parseInt(m.group(2));
            int b = Integer.parseInt(m.group(3)) * 60 + Integer.parseInt(m.group(4));
            if (b > a && b <= 1440) out.add(new int[] { a, b });
        }
        return out;
    }

    // ---- time ----

    public static long msAt(LocalDate day, int minute) {
        return day.atStartOfDay(ZONE).plusMinutes(minute).toInstant().toEpochMilli();
    }

    /** All known spans as moments, joined where one ends when the next begins. */
    public List<long[]> spans() {
        List<long[]> all = new ArrayList<>();
        for (Map.Entry<LocalDate, List<int[]>> e : days.entrySet())
            for (int[] s : e.getValue()) all.add(new long[] { msAt(e.getKey(), s[0]), msAt(e.getKey(), s[1]) });
        Collections.sort(all, (x, y) -> Long.compare(x[0], y[0]));
        List<long[]> out = new ArrayList<>();
        for (long[] s : all) {
            long[] last = out.isEmpty() ? null : out.get(out.size() - 1);
            if (last != null && s[0] <= last[1]) last[1] = Math.max(last[1], s[1]);
            else out.add(s.clone());
        }
        return out;
    }

    public static String hm(int min) {
        return String.format(java.util.Locale.ROOT, "%02d:%02d", min / 60, min % 60);
    }

    public static String dur(int min) {
        String h = min >= 60 ? (min / 60) + " ч" : "";
        String m = min % 60 != 0 ? (min % 60) + " мин" : "";
        return h.isEmpty() ? m : m.isEmpty() ? h : h + " " + m;
    }
}
