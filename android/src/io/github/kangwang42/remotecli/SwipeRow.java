package io.github.kangwang42.remotecli;

import android.content.Context;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.VelocityTracker;
import android.view.View;
import android.view.ViewConfiguration;
import android.widget.FrameLayout;
import android.widget.LinearLayout;

/** A row that is drawn to the left to show what lies behind its end. One row of a list is open at a time. */
final class SwipeRow extends FrameLayout {
    private static SwipeRow opened;
    private static boolean drawing;
    private final View front;
    private final LinearLayout behind;
    private final int slop;
    private float downX, downY, from;
    private boolean dragging;
    private VelocityTracker speed;

    SwipeRow(Context context, LinearLayout behind, View front) {
        super(context);
        this.front = front; this.behind = behind;
        slop = ViewConfiguration.get(context).getScaledTouchSlop();
        addView(behind, new LayoutParams(-2, -1, Gravity.END));
        addView(front, new LayoutParams(-1, -2));
        behind.setVisibility(INVISIBLE);
    }

    void close() { settle(false); }
    /** Whether a row stands open or is being drawn. */
    static boolean busy() { return opened != null || drawing; }
    static void closeAny() { if (opened != null) opened.close(); }
    private void settle(boolean open) {
        if (open) { if (opened != null && opened != this) opened.close(); opened = this; }
        else if (opened == this) opened = null;
        front.animate().translationX(open ? -behind.getWidth() : 0).setDuration(Motion.enabled() ? 160 : 0)
            .withEndAction(open ? null : () -> behind.setVisibility(INVISIBLE)).start();
    }
    private boolean isOpen() { return opened == this; }

    @Override protected void onDetachedFromWindow() { if (opened == this) opened = null; drawing = false; super.onDetachedFromWindow(); }

    @Override public boolean onInterceptTouchEvent(MotionEvent event) {
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                downX = event.getX(); downY = event.getY(); from = front.getTranslationX(); dragging = false;
                if (opened != null && opened != this) { opened.close(); return false; }
                // a press on the row itself while it is open puts it back
                return isOpen() && event.getX() < getWidth() - behind.getWidth();
            case MotionEvent.ACTION_MOVE:
                float dx = event.getX() - downX, dy = event.getY() - downY;
                if (Math.abs(dx) > slop && Math.abs(dx) > 1.5f * Math.abs(dy) && (dx < 0 || from < 0)) { begin(); return true; }
                return false;
            default: return false;
        }
    }
    private void begin() {
        dragging = true; drawing = true;
        behind.setVisibility(VISIBLE);
        speed = VelocityTracker.obtain();
        getParent().requestDisallowInterceptTouchEvent(true);
    }
    @Override public boolean onTouchEvent(MotionEvent event) {
        if (speed != null) speed.addMovement(event);
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN: return isOpen();
            case MotionEvent.ACTION_MOVE:
                if (!dragging) {
                    if (Math.abs(event.getX() - downX) <= slop) return true;
                    begin();
                }
                front.setTranslationX(Math.max(-behind.getWidth() * 1.15f, Math.min(0, from + event.getX() - downX)));
                return true;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                float pace = 0;
                if (speed != null) { speed.computeCurrentVelocity(1000); pace = speed.getXVelocity(); speed.recycle(); speed = null; }
                boolean flung = Math.abs(pace) > 600 * getResources().getDisplayMetrics().density / 2;
                settle(dragging && (flung ? pace < 0 : front.getTranslationX() < -behind.getWidth() / 2f));
                dragging = false; drawing = false;
                return true;
            default: return true;
        }
    }
}
