package ua.svitlo.cherkasy51;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Shader;
import android.view.View;

/** How far along the stretch until the next change: a filling line with a glint running over it. */
public final class Meter extends View {
    private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float dp;
    private float target, shown;
    private int track = 0x33FFFFFF, fill = 0xFFFFD84D;
    private final long t0 = System.nanoTime();

    public Meter(Context c) {
        super(c);
        dp = c.getResources().getDisplayMetrics().density;
    }

    public void set(float fraction, int track, int fill) {
        target = Math.max(0, Math.min(1, fraction));
        this.track = track;
        this.fill = fill;
        invalidate();
    }

    public void restart() {
        shown = 0;
        invalidate();
    }

    @Override
    protected void onDraw(Canvas cv) {
        float w = getWidth(), h = getHeight(), r = h / 2, s = (System.nanoTime() - t0) / 1e9f;
        shown += (target - shown) * 0.08f;
        p.setShader(null);
        p.setColor(track);
        cv.drawRoundRect(new RectF(0, 0, w, h), r, r, p);
        float fw = Math.max(h, w * shown);
        p.setColor(fill);
        cv.drawRoundRect(new RectF(0, 0, fw, h), r, r, p);
        float gx = ((s * 0.45f) % 1.4f - 0.2f) * w;
        if (gx < fw) {
            p.setShader(new LinearGradient(gx - 40 * dp, 0, gx + 40 * dp, 0, new int[] { 0x00FFFFFF, 0x88FFFFFF, 0x00FFFFFF }, null, Shader.TileMode.CLAMP));
            cv.save();
            cv.clipRect(0, 0, fw, h);
            cv.drawRoundRect(new RectF(0, 0, fw, h), r, r, p);
            cv.restore();
        }
        postInvalidateOnAnimation();
    }

    @Override
    protected void onMeasure(int ws, int hs) {
        setMeasuredDimension(MeasureSpec.getSize(ws), Math.round(10 * dp));
    }
}
