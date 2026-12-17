package ua.svitlo.cherkasy51;

import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;

/** The app screen: the state of queue 5.1 now, the day as tiles, a button to put the widget on the Home screen, and Refresh. */
public class MainActivity extends Activity {
    private ScrollView scroll;
    private TextView label, hero, sub, list, note;
    private ImageView lane;
    private Button pin, refresh;
    private final List<TextView> softs = new ArrayList<>();

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        float dp = getResources().getDisplayMetrics().density;
        int pad = Math.round(24 * dp);

        scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, pad, pad, pad);
        scroll.addView(box);

        label = soft("Группа " + Schedule.QUEUE + " · Черкасская область", 15);
        box.addView(label);
        hero = new TextView(this);
        hero.setTextSize(44);
        hero.setTypeface(Typeface.DEFAULT_BOLD);
        hero.setPadding(0, Math.round(8 * dp), 0, 0);
        box.addView(hero);
        sub = soft("", 18);
        box.addView(sub);

        lane = new ImageView(this);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, Math.round(32 * dp));
        lp.topMargin = Math.round(28 * dp);
        box.addView(lane, lp);
        LinearLayout hours = new LinearLayout(this);
        for (String h : new String[] { "00", "06", "12", "18", "24" }) {
            TextView t = soft(h, 13);
            t.setGravity(h.equals("00") ? Gravity.START : h.equals("24") ? Gravity.END : Gravity.CENTER);
            hours.addView(t, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        }
        box.addView(hours);

        list = new TextView(this);
        list.setTextSize(17);
        list.setLineSpacing(10 * dp, 1);
        list.setPadding(Math.round(16 * dp), Math.round(14 * dp), Math.round(16 * dp), Math.round(14 * dp));
        LinearLayout.LayoutParams listP = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        listP.topMargin = Math.round(20 * dp);
        listP.bottomMargin = Math.round(20 * dp);
        box.addView(list, listP);

        pin = new Button(this);
        pin.setText("Добавить виджет на экран");
        pin.setAllCaps(false);
        pin.setTextSize(16);
        pin.setOnClickListener(x -> {
            AppWidgetManager m = getSystemService(AppWidgetManager.class);
            if (m != null && m.isRequestPinAppWidgetSupported())
                m.requestPinAppWidget(new ComponentName(this, OutageWidget.class), null, null);
            else note.setText("Удерживайте палец на главном экране → Виджеты → «Свет 5.1».");
        });
        box.addView(pin);
        refresh = new Button(this);
        refresh.setText("Обновить график");
        refresh.setAllCaps(false);
        refresh.setTextSize(16);
        refresh.setOnClickListener(x -> load());
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        rp.topMargin = Math.round(12 * dp);
        box.addView(refresh, rp);
        note = soft("Источник: новости «Графік погодинних відключень» на cherkasyoblenergo.com", 13);
        note.setPadding(0, Math.round(16 * dp), 0, 0);
        box.addView(note);

        setContentView(scroll);
        show();
        load();
    }

    private TextView soft(String s, int sp) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(sp);
        softs.add(t);
        return t;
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
        OutageWidget.Pal k = new OutageWidget.Pal(this, st.off);
        float dp = getResources().getDisplayMetrics().density;

        scroll.setBackgroundColor(k.ground);
        getWindow().setStatusBarColor(k.ground);
        getWindow().setNavigationBarColor(k.ground);
        for (TextView t : softs) t.setTextColor(k.soft);
        hero.setTextColor(k.ink);
        list.setTextColor(k.ink);
        hero.setText(st.hero);
        sub.setText(st.sub);

        int w = Math.max(200, getResources().getDisplayMetrics().widthPixels - Math.round(48 * dp));
        lane.setImageBitmap(OutageWidget.lane(s.days.get(st.today), st.minute, w, Math.round(32 * dp), dp, k));
        lane.setContentDescription(OutageWidget.says("Сегодня", s.days.get(st.today)));
        List<String> rows = st.rows(s);
        list.setText(rows.isEmpty() ? (st.known ? "Больше отключений сегодня нет" : "Ждём график") : String.join("\n", rows));
        GradientDrawable boxBg = new GradientDrawable();
        boxBg.setCornerRadius(16 * dp);
        boxBg.setColor(k.box);
        list.setBackground(boxBg);

        GradientDrawable main = new GradientDrawable();
        main.setCornerRadius(100 * dp);
        main.setColor(k.ink);
        pin.setBackground(main);
        pin.setTextColor(k.ground);
        GradientDrawable line = new GradientDrawable();
        line.setCornerRadius(100 * dp);
        line.setStroke(Math.round(1.5f * dp), k.ink);
        refresh.setBackground(line);
        refresh.setTextColor(k.ink);
    }
}
