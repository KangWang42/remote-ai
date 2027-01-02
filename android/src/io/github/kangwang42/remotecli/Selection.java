package io.github.kangwang42.remotecli;

import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 多选 on 任务: it lasts until 取消 or until the list is left. While it lasts a press on a row chooses it (`toggle`),
 * each row wears a mark in the place of its dot (`dress`), and a bar takes the tabs' place at the foot (`bar`) with what
 * is done to all that are chosen. What those do is the list's; this keeps only the choice.
 */
final class Selection {
    private final Kit kit;
    private final Map<String, AggregateSessions.Thing> chosen = new LinkedHashMap<>();
    private boolean active;
    private TextView count;
    private final List<View> acts = new ArrayList<>();

    Selection(Kit kit) { this.kit = kit; }

    boolean active() { return active; }
    boolean has(String key) { return chosen.containsKey(key); }
    List<AggregateSessions.Thing> chosen() { return new ArrayList<>(chosen.values()); }

    void start(String key, AggregateSessions.Thing task) {
        active = true;
        chosen.clear();
        if (key != null) chosen.put(key, task);
        said();
    }
    void toggle(String key, AggregateSessions.Thing task) {
        if (chosen.remove(key) == null) chosen.put(key, task);
        said();
    }
    void stop() { active = false; chosen.clear(); count = null; acts.clear(); }

    /** A row while choosing: a ring over its dot, filled and ticked when it is chosen; nothing otherwise. */
    void dress(View view, String key) {
        if (!active) { view.setForeground(null); view.setSelected(false); return; }
        boolean on = chosen.containsKey(key);
        List<Drawable> layers = new ArrayList<>();
        layers.add(new ColorDrawable(on ? Kit.tint(kit.ACCENT, 20) : 0));
        GradientDrawable ring = new GradientDrawable();
        ring.setShape(GradientDrawable.OVAL);
        ring.setColor(on ? kit.ACCENT : kit.PANEL);
        ring.setStroke(kit.dp(1.5f), on ? kit.ACCENT : kit.MUTED);
        layers.add(ring);
        Drawable tick = on ? view.getContext().getDrawable(R.drawable.ic_check) : null;
        if (tick != null) { tick = tick.mutate(); tick.setTint(kit.ON_ACCENT); layers.add(tick); }
        LayerDrawable dressed = new LayerDrawable(layers.toArray(new Drawable[0]));
        place(dressed, 1, 20, 6);
        if (tick != null) place(dressed, 2, 14, 9);
        view.setForeground(dressed);
        view.setSelected(on);       // (said so to a screen reader)
    }
    private void place(LayerDrawable into, int layer, int size, int start) {
        into.setLayerGravity(layer, Gravity.CENTER_VERTICAL | Gravity.START);
        into.setLayerSize(layer, kit.dp(size), kit.dp(size));
        into.setLayerInsetStart(layer, kit.dp(start));
    }

    /** The bar at the foot: 取消, how many are chosen, 归档, 删除 and the rest. */
    View bar(Runnable cancel, Runnable archive, Runnable remove, Runnable more) {
        LinearLayout bar = kit.row();
        bar.setPadding(kit.dp(8), kit.dp(6), kit.dp(6), kit.dp(6));
        bar.setBackgroundColor(kit.PANEL);
        kit.elevate(bar, 8);
        TextView quit = kit.medium("取消", 15, kit.MUTED);
        quit.setGravity(Gravity.CENTER); quit.setMinHeight(kit.dp(48)); quit.setPadding(kit.dp(10), 0, kit.dp(10), 0);
        kit.press(quit, cancel);
        bar.addView(quit);
        count = kit.semibold("", 15, kit.INK);
        count.setSingleLine(true);
        bar.addView(count, new LinearLayout.LayoutParams(0, -2, 1));
        acts.clear();
        act(bar, button("归档", kit.RAISED, kit.INK), archive);
        act(bar, button("删除", kit.badSoft(), kit.BAD), remove);
        act(bar, kit.iconButton(R.drawable.ic_more, "更多操作", () -> {}), more);
        said();
        return bar;
    }
    private TextView button(String label, int fill, int ink) {
        TextView button = kit.semibold(label, 15, ink);
        button.setGravity(Gravity.CENTER); button.setMinHeight(kit.dp(48)); button.setPadding(kit.dp(18), 0, kit.dp(18), 0);
        button.setBackground(kit.shape(fill, 0, 8));
        LinearLayout.LayoutParams gap = new LinearLayout.LayoutParams(-2, -2);
        gap.leftMargin = kit.dp(8);
        button.setLayoutParams(gap);
        return button;
    }
    private void act(LinearLayout bar, View button, Runnable action) {
        kit.press(button, () -> { if (!chosen.isEmpty()) action.run(); });
        bar.addView(button); acts.add(button);
    }
    private void said() {
        if (count == null) return;
        count.setText(chosen.isEmpty() ? "选择任务" : "已选 " + chosen.size() + " 项");
        for (View button : acts) { button.setEnabled(!chosen.isEmpty()); button.setAlpha(chosen.isEmpty() ? .4f : 1f); }
    }
}
