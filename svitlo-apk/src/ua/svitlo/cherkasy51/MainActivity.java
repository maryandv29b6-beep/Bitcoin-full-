package ua.svitlo.cherkasy51;

import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.List;

/** The app screen: the state of queue 5.1 now, today and tomorrow as bars with the times under them, the outages to come, a button for the widget, and Refresh. */
public class MainActivity extends Activity {
    private FrameLayout frame;
    private ImageView deco, todayBar, tomorrowBar;
    private TextView label, hero, sub, title, list, note, todayLabel, tomorrowLabel;
    private Button pin, refresh;
    private float dp;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        dp = getResources().getDisplayMetrics().density;
        int pad = Math.round(24 * dp);

        frame = new FrameLayout(this);
        deco = new ImageView(this);
        deco.setScaleType(ImageView.ScaleType.CENTER_CROP);
        frame.addView(deco, new FrameLayout.LayoutParams(-1, -1));
        ScrollView scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        frame.addView(scroll, new FrameLayout.LayoutParams(-1, -1));
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, pad, pad, pad);
        scroll.addView(box);

        label = text(15, true);
        label.setText("⚡ Группа " + Schedule.QUEUE + " · Черкасская область");
        box.addView(label);
        hero = text(44, true);
        hero.setTypeface(Typeface.create("sans-serif-black", Typeface.NORMAL));
        hero.setPadding(0, Math.round(10 * dp), 0, 0);
        box.addView(hero);
        sub = text(18, true);
        box.addView(sub);

        todayLabel = text(15, true);
        todayLabel.setText("Сегодня");
        todayLabel.setPadding(0, Math.round(24 * dp), 0, Math.round(6 * dp));
        box.addView(todayLabel);
        todayBar = new ImageView(this);
        box.addView(todayBar, new LinearLayout.LayoutParams(-1, Math.round(44 * dp)));
        tomorrowLabel = text(15, true);
        tomorrowLabel.setPadding(0, Math.round(16 * dp), 0, Math.round(6 * dp));
        box.addView(tomorrowLabel);
        tomorrowBar = new ImageView(this);
        box.addView(tomorrowBar, new LinearLayout.LayoutParams(-1, Math.round(44 * dp)));

        title = text(15, true);
        title.setText("Ближайшие отключения");
        title.setPadding(0, Math.round(24 * dp), 0, Math.round(8 * dp));
        box.addView(title);
        list = text(18, false);
        list.setLineSpacing(12 * dp, 1);
        list.setPadding(Math.round(18 * dp), Math.round(14 * dp), Math.round(18 * dp), Math.round(14 * dp));
        box.addView(list, new LinearLayout.LayoutParams(-1, -2));

        pin = button("Добавить виджет на экран");
        pin.setOnClickListener(x -> {
            AppWidgetManager m = getSystemService(AppWidgetManager.class);
            if (m != null && m.isRequestPinAppWidgetSupported())
                m.requestPinAppWidget(new ComponentName(this, OutageWidget.class), null, null);
            else note.setText("Удерживайте палец на главном экране → Виджеты → «Свет 5.1».");
        });
        LinearLayout.LayoutParams pp = new LinearLayout.LayoutParams(-1, Math.round(52 * dp));
        pp.topMargin = Math.round(24 * dp);
        box.addView(pin, pp);
        refresh = button("Обновить график");
        refresh.setOnClickListener(x -> load());
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(-1, Math.round(52 * dp));
        rp.topMargin = Math.round(12 * dp);
        box.addView(refresh, rp);
        note = text(13, false);
        note.setText("Источник: новости «Графік погодинних відключень» на cherkasyoblenergo.com");
        note.setPadding(0, Math.round(16 * dp), 0, 0);
        box.addView(note);

        setContentView(frame);
        show();
        load();
    }

    private TextView text(int sp, boolean medium) {
        TextView t = new TextView(this);
        t.setTextSize(sp);
        if (medium) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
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
        sub.setText("Обновляю…");
        new Thread(() -> {
            String err = null;
            try {
                Schedule s = Schedule.load(this);
                s.refresh(System.currentTimeMillis());
                s.save(this);
            } catch (Exception e) {
                err = "Не удалось обновить: " + e.getMessage();
            }
            final String e = err;
            runOnUiThread(() -> {
                show();
                if (e != null) note.setText(e);
                OutageWidget.renderAll(this);
            });
        }).start();
    }

    private void show() {
        Schedule s = Schedule.load(this);
        long now = System.currentTimeMillis();
        Status st = new Status(s, now);
        Art.Theme t = new Art.Theme(this, st.off);

        frame.setBackgroundResource(st.off ? R.drawable.bg_off : R.drawable.bg_on);
        int w = getResources().getDisplayMetrics().widthPixels, h = getResources().getDisplayMetrics().heightPixels;
        deco.setImageBitmap(Art.deco(w / 2, h / 2, dp / 2, t));
        getWindow().setStatusBarColor(0);
        getWindow().setNavigationBarColor(0);

        label.setTextColor(t.ink);
        hero.setTextColor(t.ink);
        sub.setTextColor(t.soft);
        title.setTextColor(t.soft);
        list.setTextColor(t.ink);
        note.setTextColor(t.soft);
        hero.setText(st.hero);
        sub.setText(st.sub);

        List<int[]> today = s.days.get(st.today);
        int barW = w - Math.round(48 * dp), barH = Math.round(44 * dp);
        todayBar.setImageBitmap(Art.strip(today, st.minute, barW, barH, dp, t));
        todayBar.setContentDescription(OutageWidget.says("Сегодня", today));
        java.time.LocalDate tm = st.today.plusDays(1);
        tomorrowLabel.setText(s.days.containsKey(tm) ? "Завтра" : "Завтра · графика ещё нет");
        tomorrowBar.setImageBitmap(Art.strip(s.days.get(tm), -1, barW, barH, dp, t));
        tomorrowBar.setContentDescription(OutageWidget.says("Завтра", s.days.get(tm)));
        todayLabel.setTextColor(t.soft);
        tomorrowLabel.setTextColor(t.soft);

        StringBuilder b = new StringBuilder();
        for (String[] r : OutageWidget.rows(s, st)) b.append(b.length() > 0 ? "\n" : "").append(r[0]).append("    ").append(r[1]);
        list.setText(b.length() > 0 ? b : (st.known ? "Больше отключений сегодня нет" : "Ждём график"));
        GradientDrawable card = new GradientDrawable();
        card.setCornerRadius(18 * dp);
        card.setColor(st.off ? 0x1AFFFFFF : 0x47FFFFFF);
        list.setBackground(card);

        GradientDrawable main = new GradientDrawable();
        main.setCornerRadius(100 * dp);
        main.setColor(t.ink);
        pin.setBackground(main);
        pin.setTextColor(st.off ? 0xFF141D40 : 0xFFFFE07A);
        GradientDrawable line = new GradientDrawable();
        line.setCornerRadius(100 * dp);
        line.setStroke(Math.round(1.5f * dp), t.ink);
        refresh.setBackground(line);
        refresh.setTextColor(t.ink);
    }
}
