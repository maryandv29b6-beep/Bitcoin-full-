package ua.svitlo.cherkasy51;

import java.time.LocalDate;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.List;

/** What the widget says at a moment: power on or off, and when that changes. */
public final class Status {
    public final boolean off, known, loaded;
    public final long next;          // the next change, ms, or 0
    public final String hero, sub;
    public final LocalDate today;
    public final int minute;         // minutes since midnight in Kyiv

    public Status(Schedule s, long now) {
        ZonedDateTime z = java.time.Instant.ofEpochMilli(now).atZone(Schedule.ZONE);
        today = z.toLocalDate();
        minute = z.getHour() * 60 + z.getMinute();
        loaded = s.loadedAt > 0;
        known = s.days.containsKey(today);
        long[] cur = null;
        long upcoming = 0;
        for (long[] x : s.spans()) {
            if (x[0] <= now && now < x[1]) cur = x;
            else if (x[0] > now && upcoming == 0) upcoming = x[0];
        }
        off = cur != null;
        next = off ? cur[1] : upcoming;
        hero = off ? "Света нет" : !loaded ? "Загрузка" : known ? "Свет есть" : "Нет графика";
        sub = off ? "Включат " + when(next) : next > 0 ? "Отключат " + when(next)
            : !loaded ? "Читаю график" : known ? "Сегодня больше не отключат" : "График на сегодня ещё не вышел";
    }

    String when(long ms) {
        ZonedDateTime z = java.time.Instant.ofEpochMilli(ms).atZone(Schedule.ZONE);
        LocalDate d = z.toLocalDate();
        int m = z.getHour() * 60 + z.getMinute();
        if (m == 0 && d.equals(today.plusDays(1))) return "в 24:00";
        return (d.isAfter(today) ? "завтра в " : "в ") + Schedule.hm(m);
    }

    /** The outage now and those to come, as lines of text. */
    public List<String> rows(Schedule s) {
        List<String> out = new ArrayList<>();
        for (java.util.Map.Entry<LocalDate, List<int[]>> e : s.days.entrySet()) {
            if (e.getKey().isBefore(today)) continue;
            boolean isToday = e.getKey().equals(today);
            for (int[] x : e.getValue()) {
                if (isToday && x[1] <= minute) continue;
                boolean now = isToday && x[0] <= minute && minute < x[1];
                out.add((isToday ? "" : "Завтра  ") + Schedule.hm(x[0]) + "–" + Schedule.hm(x[1]) + "   " + Schedule.dur(x[1] - x[0]) + (now ? " · сейчас" : ""));
            }
        }
        return out;
    }
}
