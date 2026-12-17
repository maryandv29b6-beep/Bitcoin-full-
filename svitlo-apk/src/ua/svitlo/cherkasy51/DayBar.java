package ua.svitlo.cherkasy51;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.view.View;

import java.util.List;
import java.util.TreeSet;

/**
 * A day as an animated bar: it fills from left to right when shown, the hours already gone are dimmed,
 * the outage going on now has moving stripes, the pin at now breathes, and the times are written under it.
 */
public final class DayBar extends View {
    private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG), tp = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float dp;
    private List<int[]> slots;
    private int minute = -1;
    private Art.Theme t;
    private long shownAt;
    private final Path clip = new Path();

    public DayBar(Context c) {
        super(c);
        dp = c.getResources().getDisplayMetrics().density;
        tp.setTextSize(13 * dp);
        tp.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
    }

    /** New hours: drawn again from the left. */
    public void set(List<int[]> slots, int minute, Art.Theme t, long delay) {
        this.slots = slots;
        this.minute = minute;
        this.t = t;
        shownAt = System.nanoTime() + delay * 1000000L;
        invalidate();
    }

    /** Only the time moved on. */
    public void setMinute(int minute) {
        this.minute = minute;
        invalidate();
    }

    private static float ease(float x) {
        x = Math.max(0, Math.min(1, x));
        return 1 - (1 - x) * (1 - x) * (1 - x);
    }

    @Override
    protected void onDraw(Canvas cv) {
        if (t == null) return;
        int w = getWidth();
        float s = (System.nanoTime() - shownAt) / 1e9f, reveal = ease(s / 1.1f), words = ease((s - 0.7f) / 0.5f);
        float top = 6 * dp, bar = 24 * dp, bottom = top + bar, r = 9 * dp, in = 3 * dp, span = w - 2 * in;
        boolean known = slots != null;

        // the track, then the day sweeping in over it
        p.setStyle(Paint.Style.FILL);
        p.setColor((t.cut & 0x00FFFFFF) | 0x55000000);
        cv.drawRoundRect(new RectF(in, top, w - in, bottom), r, r, p);
        cv.save();
        cv.clipRect(0, 0, in + span * reveal, getHeight());
        if (known) {
            p.setColor(t.lit);
            cv.drawRoundRect(new RectF(in, top, w - in, bottom), r, r, p);
            for (int[] x : slots) {
                float x0 = in + span * x[0] / 1440f, x1 = Math.max(in + span * x[1] / 1440f, x0 + 3 * dp);
                RectF seg = new RectF(x0, top, x1, bottom);
                p.setColor(t.cut);
                cv.drawRoundRect(seg, r, r, p);
                if (minute >= x[0] && minute < x[1]) {   // going on now: stripes running along it
                    cv.save();
                    clip.reset();
                    clip.addRoundRect(seg, r, r, Path.Direction.CW);
                    cv.clipPath(clip);
                    p.setColor(0x30FFFFFF);
                    p.setStrokeWidth(5 * dp);
                    float step = 14 * dp, off = (s * 22 * dp) % step;
                    for (float sx = x0 - bar - step + off; sx < x1 + bar; sx += step) cv.drawLine(sx, bottom, sx + bar, top, p);
                    cv.restore();
                }
            }
            if (minute >= 0) {   // the hours gone by, dimmed
                p.setColor((t.ground & 0x00FFFFFF) | 0x59000000);
                cv.save();
                clip.reset();
                clip.addRoundRect(new RectF(in, top, w - in, bottom), r, r, Path.Direction.CW);
                cv.clipPath(clip);
                cv.drawRect(in, top, in + span * minute / 1440f, bottom, p);
                cv.restore();
            }
        }
        cv.restore();

        // quiet marks every 6 hours
        p.setColor((t.ground & 0x00FFFFFF) | 0x55000000);
        for (int hr = 6; hr < 24; hr += 6) {
            float x = in + span * hr / 24f;
            if (x < in + span * reveal) cv.drawRect(x - 0.6f * dp, bottom - 6 * dp, x + 0.6f * dp, bottom - 2 * dp, p);
        }

        // the pin at now, breathing
        if (minute >= 0 && reveal > minute / 1440f) {
            float x = in + span * minute / 1440f, halo = 6 * dp + 4 * dp * (0.5f + 0.5f * (float) Math.sin(s * 3));
            p.setColor((t.knob & 0x00FFFFFF) | 0x40000000);
            cv.drawRoundRect(new RectF(x - halo / 2 - 2 * dp, 0, x + halo / 2 + 2 * dp, bottom + 6 * dp), halo, halo, p);
            p.setColor(t.ground);
            cv.drawRoundRect(new RectF(x - 4 * dp, 0, x + 4 * dp, bottom + 6 * dp), 4 * dp, 4 * dp, p);
            p.setColor(t.knob);
            cv.drawRoundRect(new RectF(x - 2.5f * dp, 1 * dp, x + 2.5f * dp, bottom + 5 * dp), 2.5f * dp, 2.5f * dp, p);
        }

        // the times, fading in once the bar is drawn
        if (words > 0) {
            TreeSet<Integer> at = Art.times(slots, true);
            boolean quiet = slots == null || slots.isEmpty(), brief = false;
            if (!Art.fits(at, false, tp, in, span, w, 5 * dp)) {
                TreeSet<Integer> inner = Art.times(slots, false);
                if (Art.fits(inner, false, tp, in, span, w, 5 * dp)) at = inner;
                else { brief = true; if (!Art.fits(at, true, tp, in, span, w, 5 * dp)) at = inner; }
            }
            tp.setColor(quiet ? t.soft : t.ink);
            tp.setAlpha(Math.round(255 * words));
            float last = -1e9f, base = bottom + 24 * dp - (1 - words) * 6 * dp;
            for (int m : at) {
                String txt = Art.label(m, brief);
                float tw = tp.measureText(txt), x = Math.max(0, Math.min(w - tw, in + span * m / 1440f - tw / 2));
                if (x < last + 2 * dp) continue;
                cv.drawText(txt, x, base, tp);
                last = x + tw;
            }
        }
        postInvalidateOnAnimation();
    }

    @Override
    protected void onMeasure(int ws, int hs) {
        setMeasuredDimension(MeasureSpec.getSize(ws), Math.round(60 * dp));
    }
}
