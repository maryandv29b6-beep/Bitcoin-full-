package ua.svitlo.cherkasy51;

import android.animation.ObjectAnimator;
import android.animation.PropertyValuesHolder;
import android.animation.ValueAnimator;
import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.OvershootInterpolator;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZonedDateTime;
import java.util.List;
import java.util.Map;

/**
 * The app screen: a living sky, the bulb, the state now with a live countdown and how far along it is,
 * today and tomorrow as animated bars with the times under them, every outage of the day (gone, now, to come),
 * a button for the widget, and Refresh.
 */
public class MainActivity extends Activity {
    private FrameLayout frame;
    private SkyView sky;
    private BulbView bulb;
    private LinearLayout box, card, list;
    private TextView label, hero, sub, cdTitle, cdTime, cdFrom, cdTo, todayLabel, tomorrowLabel, listTitle, note;
    private Meter meter;
    private DayBar todayBar, tomorrowBar;
    private Button pin, refresh;
    private float dp;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private Schedule s;
    private Boolean wasOff;
    private int lastMinute = -1;
    private boolean entered;
    private final java.util.List<ObjectAnimator> pulses = new java.util.ArrayList<>();

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        dp = getResources().getDisplayMetrics().density;
        int pad = px(24);

        frame = new FrameLayout(this);
        sky = new SkyView(this);
        frame.addView(sky, new FrameLayout.LayoutParams(-1, -1));
        ScrollView scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.setClipToPadding(false);
        frame.addView(scroll, new FrameLayout.LayoutParams(-1, -1));
        box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, px(12), pad, pad);
        scroll.addView(box);

        label = text(15, true);
        label.setText("⚡ Группа " + Schedule.QUEUE + " · Черкасская область");
        box.addView(label);

        LinearLayout head = new LinearLayout(this);
        head.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout words = new LinearLayout(this);
        words.setOrientation(LinearLayout.VERTICAL);
        hero = text(42, false);
        hero.setTypeface(Typeface.create("sans-serif-black", Typeface.NORMAL));
        hero.setLetterSpacing(-0.02f);
        words.addView(hero);
        sub = text(19, true);
        words.addView(sub);
        head.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        bulb = new BulbView(this);
        head.addView(bulb, new LinearLayout.LayoutParams(px(96), px(110)));
        LinearLayout.LayoutParams hp = new LinearLayout.LayoutParams(-1, -2);
        hp.topMargin = px(8);
        box.addView(head, hp);

        // the live countdown
        card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(px(20), px(16), px(20), px(16));
        cdTitle = text(14, true);
        card.addView(cdTitle);
        cdTime = text(44, false);
        cdTime.setTypeface(Typeface.create("sans-serif-black", Typeface.NORMAL));
        cdTime.setFontFeatureSettings("tnum");
        card.addView(cdTime);
        meter = new Meter(this);
        LinearLayout.LayoutParams mp = new LinearLayout.LayoutParams(-1, -2);
        mp.topMargin = px(8);
        card.addView(meter, mp);
        LinearLayout ends = new LinearLayout(this);
        cdFrom = text(13, true);
        cdTo = text(13, true);
        cdTo.setGravity(Gravity.END);
        ends.addView(cdFrom, new LinearLayout.LayoutParams(0, -2, 1));
        ends.addView(cdTo, new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout.LayoutParams ep = new LinearLayout.LayoutParams(-1, -2);
        ep.topMargin = px(6);
        card.addView(ends, ep);
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(-1, -2);
        cp.topMargin = px(20);
        box.addView(card, cp);

        todayLabel = section("Сегодня", 24);
        todayBar = new DayBar(this);
        box.addView(todayBar, new LinearLayout.LayoutParams(-1, -2));
        tomorrowLabel = section("Завтра", 12);
        tomorrowBar = new DayBar(this);
        box.addView(tomorrowBar, new LinearLayout.LayoutParams(-1, -2));

        listTitle = section("Отключения", 20);
        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        box.addView(list, new LinearLayout.LayoutParams(-1, -2));

        pin = button("Добавить виджет на экран");
        pin.setOnClickListener(x -> {
            AppWidgetManager m = getSystemService(AppWidgetManager.class);
            if (m != null && m.isRequestPinAppWidgetSupported())
                m.requestPinAppWidget(new ComponentName(this, OutageWidget.class), null, null);
            else note.setText("Удерживайте палец на главном экране → Виджеты → «Свет 5.1».");
        });
        LinearLayout.LayoutParams pp = new LinearLayout.LayoutParams(-1, px(54));
        pp.topMargin = px(28);
        box.addView(pin, pp);
        refresh = button("Обновить график");
        refresh.setOnClickListener(x -> load());
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(-1, px(54));
        rp.topMargin = px(12);
        box.addView(refresh, rp);
        note = text(13, false);
        note.setText("Источник: новости «Графік погодинних відключень» на cherkasyoblenergo.com. Все обновления за день сведены вместе.");
        note.setPadding(0, px(16), 0, 0);
        box.addView(note);

        getWindow().setStatusBarColor(0);
        getWindow().setNavigationBarColor(0);
        setContentView(frame);
        show(true);
        load();
    }

    @Override
    protected void onResume() {
        super.onResume();
        ui.removeCallbacks(tick);
        ui.post(tick);
    }

    @Override
    protected void onPause() {
        super.onPause();
        ui.removeCallbacks(tick);
    }

    @Override
    protected void onDestroy() {
        for (ObjectAnimator a : pulses) a.cancel();
        super.onDestroy();
    }

    private final Runnable tick = this::beat;

    private void beat() {
        live();
        ui.postDelayed(tick, 1000 - System.currentTimeMillis() % 1000 + 5);
    }

    private int px(float v) { return Math.round(v * dp); }

    private TextView text(int sp, boolean medium) {
        TextView t = new TextView(this);
        t.setTextSize(sp);
        if (medium) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return t;
    }

    private TextView section(String s, int top) {
        TextView t = text(15, true);
        t.setText(s);
        t.setPadding(0, px(top), 0, px(6));
        box.addView(t);
        return t;
    }

    private Button button(String s) {
        Button b = new Button(this);
        b.setText(s);
        b.setAllCaps(false);
        b.setTextSize(16);
        b.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        b.setStateListAnimator(null);
        return b;
    }

    private void load() {
        refresh.setText("Обновляю…");
        refresh.setEnabled(false);
        ObjectAnimator blink = ObjectAnimator.ofFloat(refresh, View.ALPHA, 1f, 0.45f);
        blink.setDuration(600);
        blink.setRepeatMode(ValueAnimator.REVERSE);
        blink.setRepeatCount(ValueAnimator.INFINITE);
        blink.start();
        new Thread(() -> {
            String err = null;
            try {
                Schedule fresh = Schedule.load(this);
                fresh.refresh(System.currentTimeMillis());
                fresh.save(this);
            } catch (Exception e) {
                err = "Не удалось обновить: " + e.getMessage();
            }
            final String e = err;
            runOnUiThread(() -> {
                blink.cancel();
                refresh.setAlpha(1f);
                refresh.setEnabled(true);
                refresh.setText("Обновить график");
                show(true);
                if (e != null) note.setText(e);
                OutageWidget.renderAll(this);
            });
        }).start();
    }

    /** Everything drawn anew; {@code animate} plays the bars and the list in. */
    private void show(boolean animate) {
        s = Schedule.load(this);
        long now = System.currentTimeMillis();
        Status st = new Status(s, now);
        Art.Theme t = new Art.Theme(this, st.off);
        wasOff = st.off;
        lastMinute = st.minute;

        GradientDrawable bg = new GradientDrawable(GradientDrawable.Orientation.TL_BR, st.off
            ? new int[] { getColor(R.color.off_top), getColor(R.color.off_bottom) }
            : new int[] { getColor(R.color.on_top), getColor(R.color.on_bottom) });
        frame.setBackground(bg);
        sky.setOff(st.off);
        bulb.set(!st.off && st.known, t);
        int flags = View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION;
        if (!st.off) flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        frame.setSystemUiVisibility(flags);

        for (TextView v : new TextView[] { label, hero, cdTime }) v.setTextColor(t.ink);
        for (TextView v : new TextView[] { sub, cdTitle, cdFrom, cdTo, todayLabel, tomorrowLabel, listTitle, note }) v.setTextColor(t.soft);
        hero.setText(st.hero);
        sub.setText(st.sub);
        card.setBackground(round(24, st.off ? 0x1FFFFFFF : 0x4DFFFFFF));

        List<int[]> today = s.days.get(st.today);
        LocalDate tm = st.today.plusDays(1);
        tomorrowLabel.setText(s.days.containsKey(tm) ? "Завтра" : "Завтра · графика ещё нет");
        todayBar.set(today, st.minute, t, animate ? 250 : -100000);
        tomorrowBar.set(s.days.get(tm), -1, t, animate ? 550 : -100000);
        todayBar.setContentDescription(OutageWidget.says("Сегодня", today));
        tomorrowBar.setContentDescription(OutageWidget.says("Завтра", s.days.get(tm)));
        if (animate) meter.restart();

        GradientDrawable main = round(100, t.ink);
        pin.setBackground(main);
        pin.setTextColor(st.off ? 0xFF141D40 : 0xFFFFE07A);
        GradientDrawable line = round(100, 0);
        line.setStroke(px(1.5f), t.ink);
        refresh.setBackground(line);
        refresh.setTextColor(t.ink);

        rows(st, t, animate);
        countdown(st, now, t);
        if (!entered) { enter(); entered = true; }
    }

    /** The screen rising in, piece by piece. */
    private void enter() {
        for (int i = 0; i < box.getChildCount(); i++) {
            View v = box.getChildAt(i);
            v.setAlpha(0f);
            v.setTranslationY(px(28));
            v.animate().alpha(1f).translationY(0).setStartDelay(60L * Math.min(i, 10)).setDuration(520)
                .setInterpolator(new DecelerateInterpolator(2f)).start();
        }
        bulb.setScaleX(0.4f);
        bulb.setScaleY(0.4f);
        bulb.animate().scaleX(1f).scaleY(1f).setStartDelay(150).setDuration(700).setInterpolator(new OvershootInterpolator(2.2f)).start();
    }

    /** Each second: the countdown; each minute: the words, the pin and the list; at a change: everything. */
    private void live() {
        if (s == null) return;
        long now = System.currentTimeMillis();
        Status st = new Status(s, now);
        if (wasOff == null || st.off != wasOff) { show(true); return; }
        Art.Theme t = new Art.Theme(this, st.off);
        if (st.minute != lastMinute) {
            lastMinute = st.minute;
            hero.setText(st.hero);
            sub.setText(st.sub);
            todayBar.setMinute(st.minute);
            rows(st, t, false);
        }
        countdown(st, now, t);
    }

    private void countdown(Status st, long now, Art.Theme t) {
        if (st.next <= 0) { card.setVisibility(View.GONE); return; }
        card.setVisibility(View.VISIBLE);
        long from = Schedule.msAt(st.today, 0);
        for (long[] x : s.spans()) {
            if (x[0] <= now && now < x[1]) { from = x[0]; break; }
            if (x[1] <= now) from = Math.max(from, x[1]);
        }
        long left = Math.max(0, st.next - now) / 1000;
        cdTitle.setText(st.off ? "Свет включат через" : "Свет отключат через");
        cdTime.setText(String.format("%d:%02d:%02d", left / 3600, left / 60 % 60, left % 60));
        cdFrom.setText((st.off ? "погас " : "есть с ") + clock(from, st));
        cdTo.setText(clock(st.next, st));
        float frac = st.next > from ? (now - from) / (float) (st.next - from) : 0;
        meter.set(frac, st.off ? 0x26FFFFFF : 0x332B2100, st.off ? t.lit : t.ink);
    }

    private static String clock(long ms, Status st) {
        ZonedDateTime z = Instant.ofEpochMilli(ms).atZone(Schedule.ZONE);
        int m = z.getHour() * 60 + z.getMinute();
        LocalDate d = z.toLocalDate();
        if (m == 0 && d.equals(st.today.plusDays(1))) return "24:00";
        return (d.isAfter(st.today) ? "завтра " : d.isBefore(st.today) ? "вчера " : "") + Schedule.hm(m);
    }

    /** Every outage of today (gone, now, to come) and of tomorrow. */
    private void rows(Status st, Art.Theme t, boolean animate) {
        for (ObjectAnimator a : pulses) a.cancel();
        pulses.clear();
        list.removeAllViews();
        int n = 0;
        for (Map.Entry<LocalDate, List<int[]>> e : s.days.entrySet()) {
            if (e.getKey().isBefore(st.today)) continue;
            boolean isToday = e.getKey().equals(st.today);
            if (!isToday && !e.getValue().isEmpty()) {
                TextView d = text(13, true);
                d.setText("Завтра");
                d.setTextColor(t.soft);
                d.setPadding(px(4), px(10), 0, px(2));
                list.addView(d);
            }
            for (int[] x : e.getValue()) {
                boolean gone = isToday && x[1] <= st.minute, now = isToday && x[0] <= st.minute && st.minute < x[1];
                String state = !isToday ? Schedule.dur(x[1] - x[0])
                    : gone ? "прошло" : now ? "сейчас · ещё " + Schedule.dur(x[1] - st.minute) : "через " + Schedule.dur(x[0] - st.minute);
                View row = row(Schedule.hm(x[0]) + " – " + Schedule.hm(x[1]), isToday ? Schedule.dur(x[1] - x[0]) : "", state, gone, now, st, t);
                list.addView(row);
                if (animate) {
                    row.setAlpha(0f);
                    row.setTranslationX(px(40));
                    row.animate().alpha(gone ? 0.5f : 1f).translationX(0).setStartDelay(500 + 80L * n).setDuration(450)
                        .setInterpolator(new DecelerateInterpolator(2f)).start();
                }
                n++;
            }
        }
        if (n == 0) {
            TextView none = text(17, true);
            none.setText(st.known ? "Сегодня без отключений" : "Ждём график");
            none.setTextColor(t.ink);
            none.setPadding(px(18), px(14), px(18), px(14));
            none.setBackground(round(18, st.off ? 0x1AFFFFFF : 0x47FFFFFF));
            list.addView(none);
        }
    }

    private View row(String time, String length, String state, boolean gone, boolean now, Status st, Art.Theme t) {
        LinearLayout r = new LinearLayout(this);
        r.setGravity(Gravity.CENTER_VERTICAL);
        r.setPadding(px(16), px(12), px(16), px(12));
        int ink = now ? (st.off ? 0xFF141D40 : t.ink) : t.ink;
        r.setBackground(round(18, now ? t.lit : st.off ? 0x1AFFFFFF : 0x47FFFFFF));
        r.setAlpha(gone ? 0.5f : 1f);

        View dot = new View(this);
        dot.setBackground(round(99, now ? ink : gone ? t.soft : (st.off ? t.lit : t.ink)));
        LinearLayout.LayoutParams dp1 = new LinearLayout.LayoutParams(px(10), px(10));
        dp1.rightMargin = px(14);
        r.addView(dot, dp1);
        if (now) {
            ObjectAnimator a = ObjectAnimator.ofPropertyValuesHolder(dot,
                PropertyValuesHolder.ofFloat(View.SCALE_X, 1f, 1.7f), PropertyValuesHolder.ofFloat(View.SCALE_Y, 1f, 1.7f),
                PropertyValuesHolder.ofFloat(View.ALPHA, 1f, 0.35f));
            a.setDuration(800);
            a.setRepeatMode(ValueAnimator.REVERSE);
            a.setRepeatCount(ValueAnimator.INFINITE);
            a.start();
            pulses.add(a);
        }

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        TextView tt = text(19, true);
        tt.setText(time);
        tt.setTextColor(ink);
        tt.setFontFeatureSettings("tnum");
        col.addView(tt);
        if (!length.isEmpty()) {
            TextView l = text(13, false);
            l.setText(length);
            l.setTextColor(now ? ink : t.soft);
            col.addView(l);
        }
        r.addView(col, new LinearLayout.LayoutParams(0, -2, 1));
        TextView sv = text(14, true);
        sv.setText(state);
        sv.setTextColor(now ? ink : t.soft);
        sv.setGravity(Gravity.END);
        r.addView(sv);
        if (gone) tt.setPaintFlags(tt.getPaintFlags() | android.graphics.Paint.STRIKE_THRU_TEXT_FLAG);

        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = px(8);
        r.setLayoutParams(lp);
        return r;
    }

    private GradientDrawable round(float radius, int color) {
        GradientDrawable g = new GradientDrawable();
        g.setCornerRadius(radius * dp);
        g.setColor(color);
        return g;
    }
}
