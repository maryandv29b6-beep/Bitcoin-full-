package ua.svitlo.cherkasy51;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.view.View;

/** The bulb of the app: glowing and breathing while there is power, dark and gently swaying while there is none. */
public final class BulbView extends View {
    private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
    private boolean lit;
    private Art.Theme t;
    private final long t0 = System.nanoTime();
    private long switchedAt = System.nanoTime();

    public BulbView(Context c) { super(c); }

    public void set(boolean lit, Art.Theme t) {
        if (this.t != null && lit != this.lit) switchedAt = System.nanoTime();
        this.lit = lit;
        this.t = t;
        invalidate();
    }

    @Override
    protected void onDraw(Canvas cv) {
        if (t == null) return;
        float w = getWidth(), h = getHeight(), s = (System.nanoTime() - t0) / 1e9f, since = (System.nanoTime() - switchedAt) / 1e9f;
        float size = Math.min(w, h) * 0.86f, cx = w / 2, cy = h / 2;
        if (lit) {
            float pulse = 0.5f + 0.5f * (float) Math.sin(s * 2.2f);
            float r = size * (0.62f + 0.12f * pulse);
            p.setShader(new RadialGradient(cx, cy - size * 0.12f, r, 0x99FFF3A0, 0x00FFF3A0, Shader.TileMode.CLAMP));
            cv.drawCircle(cx, cy - size * 0.12f, r, p);
            p.setShader(null);
            // a quick flicker when the light has just come on
            if (since < 0.9f && ((int) (since * 14)) % 3 == 1) { postInvalidateOnAnimation(); return; }
            Art.bulb(cv, cx, cy, size * (1 + 0.02f * pulse), true, t);
        } else {
            cv.save();
            cv.rotate(5f * (float) Math.sin(s * 1.4f), cx, 0);
            Art.bulb(cv, cx, cy, size, false, t);
            cv.restore();
        }
        postInvalidateOnAnimation();
    }
}
