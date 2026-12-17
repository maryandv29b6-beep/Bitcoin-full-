package ua.svitlo.cherkasy51;

import android.content.Context;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.Typeface;

import java.util.List;
import java.util.Random;

/** The drawings of the widget and the app: a 24-hour dial, a strip of hours, the bulb, and stars or sunlight behind. */
public final class Art {

    /** The colors of the moment: with power a sunny day, without power a night. */
    public static final class Theme {
        public final boolean off, night;
        public final int ink, soft, lit, cut, glass, base, glow, knob, ground;
        public Theme(Context c, boolean off) {
            this.off = off;
            night = (c.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
            if (off) {
                ink = 0xFFFFFFFF; soft = 0xFFB9C3E3; lit = 0xFFFFD84D; cut = 0xFF46538A;
                glass = 0xFF56638F; base = 0xFFB9C3E3; glow = 0x557F95FF; knob = 0xFFFFFFFF; ground = night ? 0xFF0A0F24 : 0xFF141D40;
            } else if (night) {
                ink = 0xFFFFF4CC; soft = 0xFFE3D49A; lit = 0xFFFFD84D; cut = 0xFF1C1500;
                glass = 0xFFFFD84D; base = 0xFFFFF4CC; glow = 0x55FFD84D; knob = 0xFFFFF4CC; ground = 0xFF2E2400;
            } else {
                ink = 0xFF2B2100; soft = 0xFF6B5300; lit = 0xFFFFF8DC; cut = 0xFF3A2C00;
                glass = 0xFFFFF3B0; base = 0xFF2B2100; glow = 0x99FFFFFF; knob = 0xFF2B2100; ground = 0xFFFFD45A;
            }
        }
    }

    private static Paint paint() { return new Paint(Paint.ANTI_ALIAS_FLAG); }

    /** The day as a ring of 24 hours, midnight at the top: hours with power bright, without power dim, a knob at now, the bulb in the middle. */
    public static Bitmap dial(List<int[]> slots, int minute, boolean lit, int size, float dp, Theme t) {
        Bitmap b = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        Canvas cv = new Canvas(b);
        float c = size / 2f, stroke = size * 0.115f, r = c - stroke / 2 - 3 * dp;

        Paint glow = paint();
        glow.setShader(new RadialGradient(c, c, c, t.glow, t.glow & 0x00FFFFFF, Shader.TileMode.CLAMP));
        cv.drawCircle(c, c, c, glow);

        Paint arc = paint();
        arc.setStyle(Paint.Style.STROKE);
        arc.setStrokeWidth(stroke);
        arc.setStrokeCap(Paint.Cap.BUTT);
        RectF box = new RectF(c - r, c - r, c + r, c + r);
        float gap = 2.4f;
        for (int i = 0; i < 24; i++) {
            float start = -90 + i * 15 + gap / 2, sweep = 15 - gap;
            arc.setColor(slots != null ? t.lit : (t.cut & 0x00FFFFFF) | 0x80000000);
            cv.drawArc(box, start, sweep, false, arc);
            if (slots == null) continue;
            int a0 = i * 60, b0 = a0 + 60;
            arc.setColor(t.cut);
            for (int[] s : slots) {
                if (s[0] >= b0 || s[1] <= a0) continue;
                float from = start + sweep * (Math.max(s[0], a0) - a0) / 60f, to = start + sweep * (Math.min(s[1], b0) - a0) / 60f;
                cv.drawArc(box, from, to - from, false, arc);
            }
        }

        Paint num = paint();
        num.setColor(t.soft);
        num.setTextSize(size * 0.075f);
        num.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        num.setTextAlign(Paint.Align.CENTER);
        float rn = r - stroke * 1.15f, dy = -(num.ascent() + num.descent()) / 2;
        String[] marks = { "0", "6", "12", "18" };
        for (int i = 0; i < 4; i++) {
            double a = Math.toRadians(-90 + i * 90);
            cv.drawText(marks[i], c + (float) Math.cos(a) * rn, c + (float) Math.sin(a) * rn + dy, num);
        }

        bulb(cv, c, c + size * 0.01f, size * 0.36f, lit, t);

        if (minute >= 0) {
            double a = Math.toRadians(-90 + minute / 1440.0 * 360);
            float x = c + (float) Math.cos(a) * r, y = c + (float) Math.sin(a) * r;
            Paint k = paint();
            k.setColor(t.ground);
            cv.drawCircle(x, y, stroke * 0.78f, k);
            k.setColor(t.knob);
            cv.drawCircle(x, y, stroke * 0.55f, k);
        }
        return b;
    }

    /** A flat bulb: round glass, a neck, 2 rings of the base; rays and light while lit. s is its height. */
    public static void bulb(Canvas cv, float cx, float cy, float s, boolean lit, Theme t) {
        float gr = s * 0.30f, gy = cy - s * 0.12f;
        Paint p = paint();
        if (lit) {
            p.setShader(new RadialGradient(cx, gy, gr * 2.2f, 0xAAFFE873, 0x00FFE873, Shader.TileMode.CLAMP));
            cv.drawCircle(cx, gy, gr * 2.2f, p);
            p.setShader(null);
            Paint ray = paint();
            ray.setColor(t.base);
            ray.setAlpha(170);
            ray.setStrokeWidth(s * 0.045f);
            ray.setStrokeCap(Paint.Cap.ROUND);
            for (int i = 0; i < 7; i++) {
                double a = Math.toRadians(-180 + i * 30);
                float r1 = gr * 1.35f, r2 = gr * 1.7f;
                cv.drawLine(cx + (float) Math.cos(a) * r1, gy + (float) Math.sin(a) * r1, cx + (float) Math.cos(a) * r2, gy + (float) Math.sin(a) * r2, ray);
            }
        }
        p.setColor(t.glass);
        Path glass = new Path();
        glass.addCircle(cx, gy, gr, Path.Direction.CW);
        Path neck = new Path();
        neck.moveTo(cx - gr * 0.72f, gy + gr * 0.55f);
        neck.lineTo(cx + gr * 0.72f, gy + gr * 0.55f);
        neck.lineTo(cx + gr * 0.48f, cy + s * 0.25f);
        neck.lineTo(cx - gr * 0.48f, cy + s * 0.25f);
        neck.close();
        glass.op(neck, Path.Op.UNION);
        cv.drawPath(glass, p);
        if (lit) {
            Paint shine = paint();
            shine.setColor(0xCCFFFFFF);
            cv.drawCircle(cx - gr * 0.38f, gy - gr * 0.38f, gr * 0.18f, shine);
        }
        p.setColor(t.base);
        float bw = gr * 1.0f, bh = s * 0.065f, r = bh / 2;
        cv.drawRoundRect(new RectF(cx - bw / 2, cy + s * 0.28f, cx + bw / 2, cy + s * 0.28f + bh), r, r, p);
        cv.drawRoundRect(new RectF(cx - bw * 0.4f, cy + s * 0.37f, cx + bw * 0.4f, cy + s * 0.37f + bh), r, r, p);
    }

    /** The day as a strip of 24 hour tiles, with a pin at now. */
    public static Bitmap strip(List<int[]> slots, int minute, int w, int h, float dp, Theme t) {
        Bitmap b = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
        Canvas cv = new Canvas(b);
        Paint p = paint();
        float g = 2.5f * dp, tw = (w - 23 * g) / 24f, top = 3 * dp, bottom = h - 3 * dp, r = 4 * dp;
        for (int i = 0; i < 24; i++) {
            float x = i * (tw + g);
            int a0 = i * 60, b0 = a0 + 60;
            p.setColor(slots != null ? t.lit : (t.cut & 0x00FFFFFF) | 0x80000000);
            cv.drawRoundRect(new RectF(x, top, x + tw, bottom), r, r, p);
            if (slots == null) continue;
            p.setColor(t.cut);
            for (int[] s : slots) {
                if (s[0] >= b0 || s[1] <= a0) continue;
                cv.drawRoundRect(new RectF(x + tw * (Math.max(s[0], a0) - a0) / 60f, top, x + tw * (Math.min(s[1], b0) - a0) / 60f, bottom), r, r, p);
            }
        }
        if (minute >= 0) {
            float x = Math.min(w - 4 * dp, Math.max(0, w * minute / 1440f - 2 * dp));
            p.setColor(t.ground);
            cv.drawRoundRect(new RectF(x - 1.5f * dp, 0, x + 5.5f * dp, h), 3 * dp, 3 * dp, p);
            p.setColor(t.knob);
            cv.drawRoundRect(new RectF(x, 0, x + 4 * dp, h), 2 * dp, 2 * dp, p);
        }
        return b;
    }

    /** Behind the content: stars at night, soft sunlight by day. Kept inside the rounded corners. */
    public static Bitmap deco(int w, int h, float dp, Theme t) {
        Bitmap b = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
        Canvas cv = new Canvas(b);
        Path clip = new Path();
        clip.addRoundRect(new RectF(0, 0, w, h), 28 * dp, 28 * dp, Path.Direction.CW);
        cv.clipPath(clip);
        Paint p = paint();
        if (t.off) {
            Random rnd = new Random(51);
            int n = Math.max(14, (int) (w * h / (dp * dp * 900)));
            for (int i = 0; i < n; i++) {
                float x = 14 * dp + rnd.nextFloat() * (w - 28 * dp), y = 10 * dp + rnd.nextFloat() * (h - 20 * dp);
                p.setColor(Color.argb(60 + rnd.nextInt(120), 255, 255, 255));
                cv.drawCircle(x, y, (0.6f + rnd.nextFloat() * 1.1f) * dp, p);
            }
            Paint s = paint();
            s.setColor(0xCCFFFFFF);
            for (int i = 0; i < 3; i++) sparkle(cv, 24 * dp + rnd.nextFloat() * (w - 48 * dp), 14 * dp + rnd.nextFloat() * (h * 0.5f), (3 + rnd.nextFloat() * 2) * dp, s);
        } else {
            p.setShader(new RadialGradient(w * 0.95f, -h * 0.1f, h * 0.9f, t.night ? 0x40FFD84D : 0x80FFFFFF, 0x00FFFFFF, Shader.TileMode.CLAMP));
            cv.drawRect(0, 0, w, h, p);
            p.setShader(new RadialGradient(-w * 0.05f, h * 1.1f, h * 0.8f, t.night ? 0x30FFB300 : 0x40FF9F00, 0x00FF9F00, Shader.TileMode.CLAMP));
            cv.drawRect(0, 0, w, h, p);
        }
        return b;
    }

    private static void sparkle(Canvas cv, float x, float y, float r, Paint p) {
        Path s = new Path();
        s.moveTo(x, y - r);
        s.quadTo(x, y, x + r, y);
        s.quadTo(x, y, x, y + r);
        s.quadTo(x, y, x - r, y);
        s.quadTo(x, y, x, y - r);
        s.close();
        cv.drawPath(s, p);
    }
}
