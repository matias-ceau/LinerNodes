package fr.matiasceau.linernodes;

import android.content.Context;
import android.graphics.drawable.GradientDrawable;
import android.text.TextUtils;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.Set;

/** What the host says of a track: in their colour, under it, folded until it is pressed. */
final class Bubble extends LinearLayout {
    private static final int FOLDED = 2; // lines

    private final TextView name, said;
    private final LinearLayout ways;
    private boolean open;

    /** It is unfolded when its track is among these, and stays so if the page is made again. */
    Bubble(Context context, Set<String> unfolded, String track) {
        super(context);
        setOrientation(VERTICAL);
        int round = Look.dp(context, 14), point = Look.dp(context, 2);
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(context.getColor(R.color.voice));
        // The sharp corner is on the side of the track.
        shape.setCornerRadii(new float[] {point, point, round, round, round, round, round, round});
        setBackground(shape);
        int side = Look.dp(context, 14), inside = Look.dp(context, 10);
        setPadding(side, inside, side, inside);
        name = Look.add(this, Look.name(context, ""), 0);
        name.setTextSize(15);
        said = Look.add(this, Look.voice(context, ""), 2);
        said.setTextSize(16);
        said.setEllipsize(TextUtils.TruncateAt.END);
        ways = Look.add(this, Look.row(context), 0);
        Look.on(this, R.color.on_voice);
        setOnClickListener(v -> {
            if (open) unfolded.remove(track);
            else unfolded.add(track);
            fold(!open);
        });
        fold(unfolded.contains(track));
    }

    void say(String who, String text) {
        Look.say(name, who);
        Look.say(said, text);
        setContentDescription(who + " : " + text);
    }

    void fold(boolean opens) {
        open = opens;
        said.setMaxLines(open ? Integer.MAX_VALUE : FOLDED);
        ways.setVisibility(open && ways.getChildCount() > 0 ? View.VISIBLE : View.GONE);
    }

    /** Something to do with it, once it is unfolded. */
    void way(String text, Runnable then) {
        TextView made = Look.link(getContext(), text, v -> then.run());
        made.setPadding(0, 0, Look.dp(getContext(), 24), 0);
        made.setTextColor(getContext().getColor(R.color.on_voice));
        ways.addView(made);
        fold(open);
    }

    void noWay() {
        ways.removeAllViews();
        fold(open);
    }
}
