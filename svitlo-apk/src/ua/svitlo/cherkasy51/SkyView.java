package ua.svitlo.cherkasy51;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.view.View;

import java.util.Random;

/** The living backdrop of the app: twinkling stars and a falling star at night, a slowly turning sun with drifting motes by day. */
public final class SkyView extends View {
    private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float dp;
    private final float[][] stars = new float[140][];
    private final float[][] motes = new float[26][];
    private boolean off = true;
    private final long t0 = System.nanoTime();

    public SkyView(Context c) {
        super(c);
        dp = c.getResources().getDisplayMetrics().density;
        Random r = new Random(51);
        for (int i = 0; i < stars.length; i++)   // x, y, radius, phase, speed
            stars[i] = new float[] { r.nextFloat(), r.nextFloat(), (0.6f + r.nextFloat() * (r.nextFloat() < 0.12f ? 1.6f : 0.8f)), r.nextFloat() * 6.3f, 0.6f + r.nextFloat() * 2.2f };
        for (int i = 0; i < motes.length; i++)   // x, y, radius, phase, speed
            motes[i] = new float[] { r.nextFloat(), r.nextFloat(), 1.5f + r.nextFloat() * 3.5f, r.nextFloat() * 6.3f, 0.01f + r.nextFloat() * 0.025f };
    }

    public void setOff(boolean off) {
        this.off = off;
        invalidate();
    }

    @Override
    protected void onDraw(Canvas cv) {
        float w = getWidth(), h = getHeight(), s = (System.nanoTime() - t0) / 1e9f;
        if (w <= 0 || h <= 0) return;
        if (off) night(cv, w, h, s); else day(cv, w, h, s);
        postInvalidateOnAnimation();
    }

    private void night(Canvas cv, float w, float h, float s) {
        p.setShader(null);
        p.setStyle(Paint.Style.FILL);
        for (float[] st : stars) {
            float a = 0.25f + 0.75f * (0.5f + 0.5f * (float) Math.sin(s * st[4] + st[3]));
            p.setColor(0xFFFFFFFF);
            p.setAlpha(Math.round(a * 230));
            float x = st[0] * w, y = st[1] * h, r = st[2] * dp;
            cv.drawCircle(x, y, r, p);
            if (st[2] > 1.5f && a > 0.8f) {   // the brightest ones sparkle
                p.setAlpha(Math.round((a - 0.8f) * 5 * 160));
                cv.drawRect(x - r * 3.5f, y - 0.4f * dp, x + r * 3.5f, y + 0.4f * dp, p);
                cv.drawRect(x - 0.4f * dp, y - r * 3.5f, x + 0.4f * dp, y + r * 3.5f, p);
            }
        }
        // a falling star every 9 seconds
        float k = (s % 9f) / 0.9f;
        if (k < 1) {
            int n = (int) (s / 9f);
            Random r = new Random(n * 7919L);
            float x0 = w * (0.3f + r.nextFloat() * 0.7f), y0 = h * r.nextFloat() * 0.35f, len = 140 * dp;
            float x = x0 - len * 1.6f * k, y = y0 + len * 0.8f * k;
            float tx = x + len * 0.9f, ty = y - len * 0.45f;
            p.setShader(new LinearGradient(x, y, tx, ty, 0xFFFFFFFF, 0x00FFFFFF, Shader.TileMode.CLAMP));
            p.setAlpha(Math.round(255 * (float) Math.sin(Math.PI * k)));
            p.setStrokeWidth(2 * dp);
            p.setStrokeCap(Paint.Cap.ROUND);
            cv.drawLine(x, y, tx, ty, p);
            p.setShader(null);
        }
    }

    private void day(Canvas cv, float w, float h, float s) {
        float cx = w * 0.88f, cy = h * 0.05f, R = Math.max(w, h) * 0.9f;
        // the turning rays
        p.setShader(new RadialGradient(cx, cy, R, 0x66FFFFFF, 0x00FFFFFF, Shader.TileMode.CLAMP));
        p.setStyle(Paint.Style.FILL);
        cv.save();
        cv.rotate(s * 4f, cx, cy);
        Path ray = new Path();
        for (int i = 0; i < 14; i++) {
            double a = i * Math.PI * 2 / 14, d = 0.07;
            ray.moveTo(cx, cy);
            ray.lineTo(cx + (float) Math.cos(a - d) * R, cy + (float) Math.sin(a - d) * R);
            ray.lineTo(cx + (float) Math.cos(a + d) * R, cy + (float) Math.sin(a + d) * R);
            ray.close();
        }
        cv.drawPath(ray, p);
        cv.restore();
        // the breathing sun
        float pulse = 1 + 0.06f * (float) Math.sin(s * 1.3f);
        p.setShader(new RadialGradient(cx, cy, 170 * dp * pulse, new int[] { 0xFFFFFFFF, 0x99FFF6C8, 0x00FFF6C8 }, new float[] { 0, 0.35f, 1 }, Shader.TileMode.CLAMP));
        cv.drawCircle(cx, cy, 170 * dp * pulse, p);
        p.setShader(null);
        // motes of light drifting up
        for (float[] m : motes) {
            float y = ((m[1] - s * m[4]) % 1f + 1f) % 1f;
            float x = m[0] + 0.02f * (float) Math.sin(s * 0.7f + m[3]);
            p.setColor(0xFFFFFFFF);
            p.setAlpha(Math.round(110 * (float) Math.sin(Math.PI * y)));
            cv.drawCircle(x * w, y * h, m[2] * dp, p);
        }
    }
}
