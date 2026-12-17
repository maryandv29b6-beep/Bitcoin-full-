package ua.svitlo.cherkasy51;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.TypedValue;
import android.view.View;
import android.widget.RemoteViews;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** Home screen widget: a sunny gradient while there is power, a starry night while there is none; the hours without power written out, and the day as a bar with the times under it. */
public class OutageWidget extends AppWidgetProvider {
    static final String REFRESH = "ua.svitlo.cherkasy51.REFRESH";
    static final String TICK = "ua.svitlo.cherkasy51.TICK";
    private static final int[] CHIPS = { R.id.chip0, R.id.chip1, R.id.chip2 };

    @Override
    public void onUpdate(Context c, AppWidgetManager m, int[] ids) {
        renderAll(c);
        fetch(c, goAsync());
    }

    @Override
    public void onAppWidgetOptionsChanged(Context c, AppWidgetManager m, int id, Bundle options) {
        renderAll(c);
    }

    @Override
    public void onReceive(Context c, Intent i) {
        super.onReceive(c, i);
        if (REFRESH.equals(i.getAction())) {
            renderAll(c);
            fetch(c, goAsync());
        } else if (TICK.equals(i.getAction())) {
            renderAll(c);
        }
    }

    @Override
    public void onDisabled(Context c) {
        c.getSystemService(AlarmManager.class).cancel(tickIntent(c));
    }

    /** Reads the site in the background, then draws again. */
    static void fetch(Context c, PendingResult pending) {
        final Context app = c.getApplicationContext();
        new Thread(() -> {
            try {
                Schedule s = Schedule.load(app);
                s.refresh(System.currentTimeMillis());
                s.save(app);
            } catch (Exception ignored) {
                // the last schedule stays
            } finally {
                renderAll(app);
                if (pending != null) pending.finish();
            }
        }).start();
    }

    static void renderAll(Context c) {
        AppWidgetManager m = AppWidgetManager.getInstance(c);
        int[] ids = m.getAppWidgetIds(new ComponentName(c, OutageWidget.class));
        if (ids.length == 0) return;
        Schedule s = Schedule.load(c);
        long now = System.currentTimeMillis();
        Status st = new Status(s, now);
        for (int id : ids) {
            try {
                m.updateAppWidget(id, render(c, s, st, now, m.getAppWidgetOptions(id)));
            } catch (Exception ignored) {
                // never leave the widget without a picture because of 1 bad draw
            }
        }
        scheduleTick(c, s, now);
    }

    static RemoteViews render(Context c, Schedule s, Status st, long now, Bundle opt) {
        float dp = c.getResources().getDisplayMetrics().density;
        int wDp = opt.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 0), hDp = opt.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 0);
        if (wDp <= 0) wDp = 320;
        if (hDp <= 0) hDp = 150;
        Art.Theme t = new Art.Theme(c, st.off);
        boolean lit = !st.off && st.known;
        RemoteViews v = new RemoteViews(c.getPackageName(), R.layout.widget);

        // the ground and what is behind the words
        v.setInt(R.id.root, "setBackgroundResource", st.off ? R.drawable.bg_off : R.drawable.bg_on);
        float ds = Math.min(dp, 2f);   // the backdrop is soft: 2x is enough
        v.setImageViewBitmap(R.id.deco, Art.deco(Math.round(wDp * ds), Math.round(hDp * ds), ds, t));
        int pill = st.off ? R.drawable.pill_off : R.drawable.pill_on;
        v.setInt(R.id.pill, "setBackgroundResource", pill);
        v.setInt(R.id.countdown, "setBackgroundResource", pill);

        // words; on a short widget the group moves to the title of the list, to leave room for the countdown
        boolean roomy = wDp >= 260, short_ = hDp < 150;
        v.setViewVisibility(R.id.pill, short_ ? View.GONE : View.VISIBLE);
        v.setTextViewText(R.id.label, "Группа " + Schedule.QUEUE + stale(s, now));
        v.setTextViewText(R.id.hero, st.hero);
        v.setTextViewText(R.id.sub, st.sub);
        v.setTextViewTextSize(R.id.hero, TypedValue.COMPLEX_UNIT_SP, roomy ? 28 : 25);
        v.setInt(R.id.sub, "setMaxLines", short_ ? 1 : 2);
        for (int id : new int[] { R.id.hero, R.id.label, R.id.countdown }) v.setTextColor(id, t.ink);
        for (int id : new int[] { R.id.sub, R.id.chips_title, R.id.today_label, R.id.tomorrow_label }) v.setTextColor(id, t.soft);
        v.setInt(R.id.bolt, "setColorFilter", t.ink);
        v.setInt(R.id.refresh, "setColorFilter", t.soft);

        // the countdown to the next change
        boolean count = st.next > 0 && st.next - now < 86400000L && (roomy || hDp >= 150);
        v.setViewVisibility(R.id.countdown, count ? View.VISIBLE : View.GONE);
        if (count) {
            v.setChronometer(R.id.countdown, SystemClock.elapsedRealtime() + (st.next - now), (roomy ? (st.off ? "свет через " : "отключат через ") : "через ") + "%s", true);
            v.setChronometerCountDown(R.id.countdown, true);
        }

        // the hours without power, as words: the one going on now is marked
        v.setViewVisibility(R.id.chips, roomy ? View.VISIBLE : View.GONE);
        if (roomy) {
            List<String[]> rows = chips(s, st);
            int fit = Math.max(1, Math.min(CHIPS.length, (hDp - 28 - 16) / 30));
            v.setTextViewText(R.id.chips_title, short_ ? "Без света · " + Schedule.QUEUE + stale(s, now) : "Без света");
            for (int i = 0; i < CHIPS.length; i++) {
                boolean show = i < fit && (i < rows.size() || (i == 0 && rows.isEmpty()));
                v.setViewVisibility(CHIPS[i], show ? View.VISIBLE : View.GONE);
                if (!show) continue;
                String[] r = rows.isEmpty() ? new String[] { st.known ? "больше нет" : "ждём график", "" } : rows.get(i);
                boolean nowChip = "1".equals(r[1]);
                v.setTextViewText(CHIPS[i], r[0]);
                v.setInt(CHIPS[i], "setBackgroundResource", nowChip ? (st.off ? R.drawable.chip_now_off : R.drawable.chip_now_on) : (st.off ? R.drawable.chip_off : R.drawable.chip_on));
                v.setTextColor(CHIPS[i], nowChip ? (st.off ? 0xFF141D40 : 0xFFFFE07A) : (rows.isEmpty() ? t.soft : t.ink));
            }
        }

        // the day as a bar with the times under it: on a small widget in place of the list, on a tall one today and tomorrow
        List<int[]> today = s.days.get(st.today);
        boolean more = hDp >= 230, strip = !more && (!roomy || hDp >= 175);
        int barW = Math.round((wDp - 36) * dp), barH = Math.round(36 * dp);
        v.setViewVisibility(R.id.strip, strip ? View.VISIBLE : View.GONE);
        if (strip) {
            v.setImageViewBitmap(R.id.strip, Art.strip(today, st.minute, barW, barH, dp, t));
            v.setContentDescription(R.id.strip, says("Сегодня", today));
        }
        v.setViewVisibility(R.id.more, more ? View.VISIBLE : View.GONE);
        if (more) {
            v.setImageViewBitmap(R.id.today, Art.strip(today, st.minute, barW, barH, dp, t));
            v.setContentDescription(R.id.today, says("Сегодня", today));
            LocalDate tomorrow = st.today.plusDays(1);
            v.setTextViewText(R.id.tomorrow_label, s.days.containsKey(tomorrow) ? "Завтра" : "Завтра · графика ещё нет");
            v.setImageViewBitmap(R.id.tomorrow, Art.strip(s.days.get(tomorrow), -1, barW, barH, dp, t));
            v.setContentDescription(R.id.tomorrow, says("Завтра", s.days.get(tomorrow)));
        }

        Intent r = new Intent(c, OutageWidget.class).setAction(REFRESH);
        v.setOnClickPendingIntent(R.id.refresh, PendingIntent.getBroadcast(c, 1, r, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
        Intent open = new Intent(c, MainActivity.class);
        v.setOnClickPendingIntent(R.id.root, PendingIntent.getActivity(c, 2, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
        return v;
    }

    /** The outage now and those to come: [time, meta, "1" if now]. */
    static List<String[]> rows(Schedule s, Status st) {
        List<String[]> out = new ArrayList<>();
        for (Map.Entry<LocalDate, List<int[]>> e : s.days.entrySet()) {
            if (e.getKey().isBefore(st.today)) continue;
            boolean isToday = e.getKey().equals(st.today);
            for (int[] x : e.getValue()) {
                if (isToday && x[1] <= st.minute) continue;
                boolean now = isToday && x[0] <= st.minute && st.minute < x[1];
                String meta = (now ? "сейчас · " : isToday ? "" : "завтра · ") + Schedule.dur(x[1] - x[0]);
                out.add(new String[] { Schedule.hm(x[0]) + " – " + Schedule.hm(x[1]), meta, now ? "1" : "" });
            }
        }
        return out;
    }

    /** The outages now and to come, short enough for a chip: [text, "1" if now]. */
    static List<String[]> chips(Schedule s, Status st) {
        List<String[]> out = new ArrayList<>();
        for (Map.Entry<LocalDate, List<int[]>> e : s.days.entrySet()) {
            if (e.getKey().isBefore(st.today)) continue;
            boolean isToday = e.getKey().equals(st.today);
            for (int[] x : e.getValue()) {
                if (isToday && x[1] <= st.minute) continue;
                boolean now = isToday && x[0] <= st.minute && st.minute < x[1];
                String txt = isToday ? Schedule.hm(x[0]) + " – " + Schedule.hm(x[1]) : "завтра " + brief(x[0]) + "–" + brief(x[1]);
                out.add(new String[] { txt, now ? "1" : "" });
            }
        }
        return out;
    }

    /** "06" for 06:00, "06:30" otherwise. */
    static String brief(int min) {
        return min % 60 == 0 ? String.format("%02d", min / 60) : Schedule.hm(min);
    }

    static String stale(Schedule s, long now) {
        if (s.loadedAt <= 0 || now - s.loadedAt < 2 * 3600000L) return "";
        return " · " + Math.round((now - s.loadedAt) / 3600000.0) + " ч назад";
    }

    static String says(String day, List<int[]> slots) {
        if (slots == null) return day + ", графика нет";
        if (slots.isEmpty()) return day + ", без отключений";
        StringBuilder b = new StringBuilder(day + ", без света: ");
        for (int i = 0; i < slots.size(); i++) b.append(i > 0 ? ", " : "").append(Schedule.hm(slots.get(i)[0])).append("–").append(Schedule.hm(slots.get(i)[1]));
        return b.toString();
    }

    /** Draws again at the next change, or in 15 minutes, so the knob and the words move on. */
    static void scheduleTick(Context c, Schedule s, long now) {
        long at = now + 15 * 60000L;
        for (long[] x : s.spans()) {
            if (x[0] > now) { at = Math.min(at, x[0]); break; }
            if (x[1] > now) at = Math.min(at, x[1]);
        }
        c.getSystemService(AlarmManager.class).set(AlarmManager.RTC, at + 1000, tickIntent(c));
    }

    static PendingIntent tickIntent(Context c) {
        Intent t = new Intent(c, OutageWidget.class).setAction(TICK);
        return PendingIntent.getBroadcast(c, 3, t, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }
}
