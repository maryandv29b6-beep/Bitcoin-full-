package ua.svitlo.cherkasy51;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.SystemClock;
import android.text.SpannableStringBuilder;
import android.text.style.ForegroundColorSpan;
import android.text.style.StyleSpan;
import android.view.View;
import android.widget.RemoteViews;

import java.time.LocalDate;
import java.util.List;

/** Home screen widget: warm yellow while there is power, night blue while there is none; the day as 24 hour tiles. */
public class OutageWidget extends AppWidgetProvider {
    static final String REFRESH = "ua.svitlo.cherkasy51.REFRESH";
    static final String TICK = "ua.svitlo.cherkasy51.TICK";

    /** The colors of the moment. */
    static final class Pal {
        final int ground, ink, soft, box, lit, dark, bulb, base;
        Pal(Context c, boolean off) {
            ground = c.getColor(off ? R.color.off_ground : R.color.on_ground);
            ink = c.getColor(off ? R.color.off_ink : R.color.on_ink);
            soft = c.getColor(off ? R.color.off_soft : R.color.on_soft);
            box = c.getColor(off ? R.color.off_box : R.color.on_box);
            lit = c.getColor(off ? R.color.off_lit : R.color.on_lit);
            dark = c.getColor(off ? R.color.off_dark : R.color.on_dark);
            bulb = c.getColor(off ? R.color.off_bulb : R.color.on_bulb);
            base = c.getColor(off ? R.color.off_base : R.color.on_base);
        }
    }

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
        for (int id : ids) m.updateAppWidget(id, render(c, s, st, now, m.getAppWidgetOptions(id)));
        scheduleTick(c, s, now);
    }

    static RemoteViews render(Context c, Schedule s, Status st, long now, Bundle opt) {
        float dp = c.getResources().getDisplayMetrics().density;
        int wDp = opt.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_WIDTH, 300);
        int hDp = opt.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT, 140);
        if (wDp <= 0) wDp = 300;
        if (hDp <= 0) hDp = 140;
        Pal k = new Pal(c, st.off);

        RemoteViews v = new RemoteViews(c.getPackageName(), R.layout.widget);
        v.setInt(R.id.root, "setBackgroundResource", st.off ? R.drawable.bg_off : R.drawable.bg);
        v.setInt(R.id.list, "setBackgroundResource", st.off ? R.drawable.box_off : R.drawable.box_on);
        v.setTextViewText(R.id.label, "Группа " + Schedule.QUEUE + stale(s, now));
        v.setTextViewText(R.id.hero, st.hero);
        v.setTextViewText(R.id.sub, st.sub);
        for (int id : new int[] { R.id.hero, R.id.countdown, R.id.list }) v.setTextColor(id, k.ink);
        for (int id : new int[] { R.id.label, R.id.sub, R.id.count_label, R.id.today_label, R.id.lane2_label, R.id.h0, R.id.h6, R.id.h12, R.id.h18, R.id.h24 }) v.setTextColor(id, k.soft);
        v.setInt(R.id.refresh, "setColorFilter", k.ink);
        v.setTextViewTextSize(R.id.hero, android.util.TypedValue.COMPLEX_UNIT_SP, wDp < 220 ? 26 : 32);

        // The bulb: lit with rays while there is power.
        boolean lit = !st.off && st.known;
        v.setInt(R.id.bulb_glass, "setColorFilter", k.bulb);
        v.setInt(R.id.bulb_base, "setColorFilter", k.base);
        v.setInt(R.id.bulb_rays, "setColorFilter", k.base);
        v.setViewVisibility(R.id.bulb_rays, lit ? View.VISIBLE : View.INVISIBLE);
        v.setContentDescription(R.id.bulb_box, st.hero);
        v.setViewVisibility(R.id.bulb_box, wDp >= 230 ? View.VISIBLE : View.GONE);

        if (st.next > 0 && st.next - now < 86400000L && hDp >= 130) {
            v.setViewVisibility(R.id.count_box, View.VISIBLE);
            v.setChronometer(R.id.countdown, SystemClock.elapsedRealtime() + (st.next - now), null, true);
            v.setChronometerCountDown(R.id.countdown, true);
        } else {
            v.setViewVisibility(R.id.count_box, View.GONE);
        }

        int laneW = Math.max(100, Math.round((wDp - 40) * dp)), laneH = Math.round(24 * dp);
        boolean two = hDp >= 280;
        LocalDate tomorrow = st.today.plusDays(1);
        v.setImageViewBitmap(R.id.lane, lane(s.days.get(st.today), st.minute, laneW, laneH, dp, k));
        v.setContentDescription(R.id.lane, says("Сегодня", s.days.get(st.today)));
        v.setViewVisibility(R.id.today_label, two ? View.VISIBLE : View.GONE);
        v.setViewVisibility(R.id.lane2_label, two ? View.VISIBLE : View.GONE);
        v.setViewVisibility(R.id.lane2, two ? View.VISIBLE : View.GONE);
        if (two) {
            v.setTextViewText(R.id.lane2_label, s.days.containsKey(tomorrow) ? "Завтра" : "Завтра · графика ещё нет");
            v.setImageViewBitmap(R.id.lane2, lane(s.days.get(tomorrow), -1, laneW, laneH, dp, k));
            v.setContentDescription(R.id.lane2, says("Завтра", s.days.get(tomorrow)));
        }
        v.setViewVisibility(R.id.hours, hDp >= 150 ? View.VISIBLE : View.GONE);

        boolean showList = hDp >= 220;
        v.setViewVisibility(R.id.list, showList ? View.VISIBLE : View.GONE);
        if (showList) {
            List<String> rows = st.rows(s);
            int max = Math.max(1, (hDp - (two ? 290 : 220)) / 26 + 2);
            SpannableStringBuilder b = new SpannableStringBuilder();
            if (rows.isEmpty()) b.append(st.known ? "Больше отключений нет" : "Ждём график");
            for (int i = 0; i < rows.size() && i < max; i++) {
                if (i > 0) b.append('\n');
                int start = b.length();
                b.append(rows.get(i));
                if (rows.get(i).endsWith("сейчас")) b.setSpan(new StyleSpan(Typeface.BOLD), start, b.length(), 0);
                else b.setSpan(new ForegroundColorSpan(k.ink), start, b.length(), 0);
            }
            v.setTextViewText(R.id.list, b);
        }

        Intent r = new Intent(c, OutageWidget.class).setAction(REFRESH);
        v.setOnClickPendingIntent(R.id.refresh, PendingIntent.getBroadcast(c, 1, r, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
        Intent open = new Intent(c, MainActivity.class);
        v.setOnClickPendingIntent(R.id.root, PendingIntent.getActivity(c, 2, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
        return v;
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

    /** The day as 24 hour tiles: hours with power light, without power dark, a pin at now. */
    static Bitmap lane(List<int[]> slots, int minute, int w, int h, float dp, Pal k) {
        Bitmap b = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
        Canvas cv = new Canvas(b);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        float g = (w < 160 * dp ? 1.5f : 2.5f) * dp, tw = (w - 23 * g) / 24f, top = 4 * dp, bottom = h - 4 * dp, r = 3 * dp;
        for (int i = 0; i < 24; i++) {
            float x = i * (tw + g);
            int a0 = i * 60, b0 = a0 + 60;
            p.setColor(slots != null ? k.lit : k.box);
            cv.drawRoundRect(new RectF(x, top, x + tw, bottom), r, r, p);
            if (slots == null) continue;
            p.setColor(k.dark);
            for (int[] s : slots) {
                if (s[0] >= b0 || s[1] <= a0) continue;
                float from = x + tw * (Math.max(s[0], a0) - a0) / 60f, to = x + tw * (Math.min(s[1], b0) - a0) / 60f;
                cv.drawRoundRect(new RectF(from, top, to, bottom), r, r, p);
            }
        }
        if (minute >= 0) {
            float x = Math.min(w - 3 * dp, Math.max(0, w * minute / 1440f - 1.5f * dp));
            p.setColor(k.ink);
            cv.drawRoundRect(new RectF(x, 0, x + 3 * dp, h), 2 * dp, 2 * dp, p);
        }
        return b;
    }

    /** Draws again at the next change, or in 15 minutes, so the pin and the words move on. */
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
