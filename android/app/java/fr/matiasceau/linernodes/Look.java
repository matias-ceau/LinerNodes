package fr.matiasceau.linernodes;

import android.app.Activity;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.StateListDrawable;
import android.text.SpannableString;
import android.text.style.ImageSpan;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;

/** The look of every screen, as docs/identity.md tells it. */
final class Look {
    static final int EDGE = 20, GAP = 12, WIDEST = 600; // dp

    private Look() {}

    static int dp(Context context, float size) {
        return Math.round(size * context.getResources().getDisplayMetrics().density);
    }

    static float within(float value, float least, float most) {
        return Math.max(least, Math.min(most, value));
    }

    static int within(int value, int least, int most) {
        return Math.max(least, Math.min(most, value));
    }

    /** Make a column that scrolls the content of the screen, clear of the bars and the camera. */
    @SuppressWarnings("deprecation") // the way that Android 13 and 14 know
    static LinearLayout screen(Activity activity) {
        LinearLayout all = column(activity);
        ScrollView screen = new ScrollView(activity);
        screen.setClipToPadding(false);
        screen.setScrollBarStyle(View.SCROLLBARS_OUTSIDE_OVERLAY);
        screen.addView(all);
        FrameLayout frame = new FrameLayout(activity);
        frame.addView(screen);
        activity.getWindow().setDecorFitsSystemWindows(false);
        screen.setOnApplyWindowInsetsListener((view, insets) -> {
            android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
            int edge = dp(activity, EDGE);
            // On a wide screen the lines stay short enough to be read.
            int room = view.getResources().getDisplayMetrics().widthPixels - bars.left - bars.right;
            int side = Math.max(edge, (room - dp(activity, WIDEST)) / 2);
            frame.setPadding(0, bars.top, 0, 0); // what scrolls does not go under the clock
            boolean tabs = frame.getChildCount() > 1; // which lie between it and the edge
            if (tabs) frame.getChildAt(1).setPadding(bars.left, 0, bars.right, bars.bottom);
            view.setPadding(bars.left + side, edge, bars.right + side,
                    (tabs ? 0 : bars.bottom) + edge);
            return WindowInsets.CONSUMED;
        });
        activity.setContentView(frame);
        return all;
    }

    /** Make a column that fills the screen and does not scroll, on a ground of this colour. */
    @SuppressWarnings("deprecation") // the way that Android 13 and 14 know
    static LinearLayout still(Activity activity, int ground) {
        LinearLayout all = column(activity);
        FrameLayout frame = new FrameLayout(activity);
        frame.setBackgroundColor(activity.getColor(ground));
        frame.addView(all);
        activity.getWindow().setDecorFitsSystemWindows(false);
        frame.setOnApplyWindowInsetsListener((view, insets) -> {
            android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
            boolean writes = insets.isVisible(WindowInsets.Type.ime());
            boolean tabs = frame.getChildCount() > 1 && !writes; // between it and the edge
            if (frame.getChildCount() > 1) {
                View low = frame.getChildAt(1);
                low.setVisibility(writes ? View.GONE : View.VISIBLE); // the keyboard needs room
                if (tabs) low.setPadding(bars.left, 0, bars.right, bars.bottom);
                FrameLayout.LayoutParams room = (FrameLayout.LayoutParams) all.getLayoutParams();
                room.bottomMargin = tabs ? low.getHeight() : 0;
                all.setLayoutParams(room);
            }
            all.setPadding(bars.left, bars.top, bars.right, tabs ? 0 : bars.bottom);
            return WindowInsets.CONSUMED;
        });
        activity.setContentView(frame);
        return all;
    }

    static LinearLayout column(Context context) {
        LinearLayout made = new LinearLayout(context);
        made.setOrientation(LinearLayout.VERTICAL);
        return made;
    }

    static LinearLayout row(Context context) {
        LinearLayout made = new LinearLayout(context);
        made.setGravity(Gravity.CENTER_VERTICAL);
        return made;
    }

    /** Add it to a column, as wide as it, this far under what comes before. */
    static <V extends View> V add(LinearLayout column, V view, int above) {
        LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(-1, -2);
        place.topMargin = dp(column.getContext(), above);
        column.addView(view, place);
        return view;
    }

    /** Add it to a row, which it shares equally with the others. */
    static <V extends View> V share(LinearLayout row, V view) {
        LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(0, -1, 1);
        if (row.getChildCount() > 0) place.leftMargin = dp(row.getContext(), GAP);
        row.addView(view, place);
        return view;
    }

    /** The largest title: one for each screen. */
    static TextView title(Context context, String text) {
        TextView made = text(context, R.style.Title, text);
        made.setAccessibilityHeading(true);
        return made;
    }

    static TextView section(Context context, String text) {
        TextView made = text(context, R.style.Section, text);
        made.setAccessibilityHeading(true);
        return made;
    }

    static TextView name(Context context, String text) {
        return text(context, R.style.Name, text);
    }

    static TextView body(Context context, String text) {
        return text(context, R.style.Text, text);
    }

    static TextView small(Context context, String text) {
        return text(context, R.style.Small, text);
    }

    /** What is told about the music: by the host, or in a line under a title. */
    static TextView voice(Context context, String text) {
        return text(context, R.style.Voice, text);
    }

    private static TextView text(Context context, int style, String text) {
        TextView made = new TextView(context, null, 0, style);
        made.setText(text);
        return made;
    }

    static LinearLayout card(Context context) {
        LinearLayout made = column(context);
        int inside = dp(context, 16);
        made.setPadding(inside, inside, inside, inside);
        ground(made, R.color.card);
        return made;
    }

    static void ground(View view, int color) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(view.getContext().getColor(color));
        shape.setCornerRadius(dp(view.getContext(), 4));
        view.setBackground(shape);
    }

    /** A card that is pressed as a whole. */
    static LinearLayout pressed(Context context, View.OnClickListener then) {
        LinearLayout made = row(context);
        int inside = dp(context, 10);
        made.setPadding(inside, inside, inside, inside);
        made.setMinimumHeight(dp(context, 56));
        ground(made, R.color.card);
        made.setBackground(new RippleDrawable(ripple(context), made.getBackground(), null));
        made.setOnClickListener(then);
        return made;
    }

    /** The one thing to do here. */
    static Button primary(Context context, String text, View.OnClickListener then) {
        return button(context, R.style.Press_Primary, text, then);
    }

    static Button secondary(Context context, String text, View.OnClickListener then) {
        Button made = button(context, R.style.Press_Secondary, text, then);
        on(made, R.color.ink);
        return made;
    }

    private static Button button(Context context, int style, String text,
            View.OnClickListener then) {
        Button made = new Button(context, null, 0, style);
        made.setText(text);
        made.setOnClickListener(then);
        return made;
    }

    /** Something small to press, that is only words. */
    static TextView link(Context context, String text, View.OnClickListener then) {
        TextView made = body(context, text);
        made.setTypeface(null, android.graphics.Typeface.BOLD);
        made.setMinHeight(dp(context, 48));
        made.setGravity(Gravity.CENTER_VERTICAL);
        made.setBackground(new RippleDrawable(ripple(context), null, null));
        made.setOnClickListener(then);
        return made;
    }

    /** One choice among those of a row: the one that holds is full. */
    static void chip(LinearLayout row, String text, boolean holds, View.OnClickListener then) {
        Button made = holds ? primary(row.getContext(), text, then)
                : secondary(row.getContext(), text, then);
        made.setSelected(holds);
        made.setMinHeight(dp(row.getContext(), 48));
        made.setPadding(dp(row.getContext(), 14), 0, dp(row.getContext(), 14), 0);
        LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(-2, -2);
        if (row.getChildCount() > 0) place.leftMargin = dp(row.getContext(), 8);
        row.addView(made, place);
    }

    /** The places of the app, at the bottom of the screens that are one. */
    @SuppressWarnings("deprecation") // the way that Android 13 knows
    static void tabs(Activity activity, int here, int ground, int on, int off) {
        LinearLayout bar = row(activity);
        bar.setBackgroundColor(activity.getColor(ground));
        String[] names = {"Accueil", "Playlists", "Créer", "Graphe"};
        int[] pictures = {R.drawable.home, R.drawable.list, R.drawable.add,
            R.drawable.graph};
        Class<?>[] places = {MainActivity.class, ShelfActivity.class, CreateActivity.class,
            GraphActivity.class};
        for (int i = 0; i < names.length; i++) {
            Class<?> place = places[i];
            TextView one = text(activity, R.style.Name, names[i]);
            one.setTextSize(15);
            one.setGravity(Gravity.CENTER);
            int ink = activity.getColor(i == here ? on : off);
            one.setTextColor(ink);
            Drawable picture = activity.getDrawable(pictures[i]);
            picture.setBounds(0, 0, dp(activity, 24), dp(activity, 24));
            picture.setTint(ink);
            one.setCompoundDrawables(null, picture, null, null);
            one.setCompoundDrawablePadding(dp(activity, 2));
            one.setPadding(0, dp(activity, 8), 0, dp(activity, 8));
            one.setSelected(i == here);
            one.setBackground(new RippleDrawable(ripple(activity), null,
                    new android.graphics.drawable.ColorDrawable(-1)));
            if (i != here) {
                one.setOnClickListener(v -> {
                    activity.startActivity(new android.content.Intent(activity, place)
                            .addFlags(android.content.Intent.FLAG_ACTIVITY_REORDER_TO_FRONT));
                    activity.overridePendingTransition(0, 0);
                });
            }
            bar.addView(one, new LinearLayout.LayoutParams(0, -2, 1));
        }
        ViewGroup frame = activity.findViewById(android.R.id.content);
        frame = (ViewGroup) frame.getChildAt(0);
        FrameLayout.LayoutParams low = new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM);
        frame.addView(bar, low);
        View above = frame.getChildAt(0);
        bar.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            FrameLayout.LayoutParams room = (FrameLayout.LayoutParams) above.getLayoutParams();
            if (room.bottomMargin == b - t) return;
            room.bottomMargin = b - t;
            above.post(() -> above.setLayoutParams(room));
        });
    }

    /** A picture before the text of a button, in its colour. */
    static void picture(Button button, int drawable) {
        Drawable picture = button.getContext().getDrawable(drawable);
        int side = dp(button.getContext(), 20);
        picture.setBounds(0, 0, side, side);
        picture.setTint(button.getCurrentTextColor());
        SpannableString words = new SpannableString("\u00a0 " + button.getText());
        words.setSpan(new ImageSpan(picture, ImageSpan.ALIGN_CENTER), 0, 1, 0);
        button.setContentDescription(button.getText());
        button.setText(words);
    }

    /** A round button without words: what it does must be told to those who do not see it. */
    static ImageButton disc(Context context, int size, int drawable, String spoken,
            boolean first, View.OnClickListener then) {
        ImageButton made = new ImageButton(context, null, 0, 0);
        GradientDrawable shape = new GradientDrawable();
        shape.setShape(GradientDrawable.OVAL);
        shape.setColor(first ? context.getColor(R.color.strong) : 0);
        GradientDrawable mask = new GradientDrawable();
        mask.setShape(GradientDrawable.OVAL);
        mask.setColor(-1);
        made.setBackground(new RippleDrawable(ripple(context), shape, mask));
        made.setImageResource(drawable);
        made.setImageTintList(ColorStateList.valueOf(
                context.getColor(first ? R.color.on_strong : R.color.ink)));
        made.setScaleType(ImageView.ScaleType.FIT_CENTER);
        int inside = dp(context, size * 0.29f);
        made.setPadding(inside, inside, inside, inside);
        made.setContentDescription(spoken);
        made.setOnClickListener(then);
        made.setLayoutParams(new LinearLayout.LayoutParams(dp(context, size), dp(context, size)));
        return made;
    }

    /** For what is on or off. The words beside it must say which, so it has none. */
    static Switch toggle(Context context, String spoken, View.OnClickListener then) {
        Switch made = new Switch(context);
        made.setContentDescription(spoken);
        made.setMinimumHeight(dp(context, 48));
        made.setMinimumWidth(dp(context, 48));
        made.setPadding(dp(context, GAP), 0, 0, 0);
        made.setOnClickListener(then);
        tint(made, R.color.ink, R.color.card);
        return made;
    }

    /**
     * The colour of a switch that is on, and the one of the ground that it lies on. The one of
     * Android is too pale on them: this one is full when on, and an outline when off.
     */
    static void tint(Switch view, int on, int ground) {
        Context context = view.getContext();
        int line = context.getColor(R.color.ink_soft), full = context.getColor(on);
        StateListDrawable track = new StateListDrawable(), thumb = new StateListDrawable();
        int[] checked = {android.R.attr.state_checked};
        track.addState(checked, pill(context, 52, full, full));
        track.addState(new int[0], pill(context, 52, 0, line));
        int round = context.getColor(ground);
        thumb.addState(checked, knob(context, round));
        thumb.addState(new int[0], knob(context, line));
        view.setTrackDrawable(track);
        view.setThumbDrawable(thumb);
        view.setTrackTintList(null);
        view.setThumbTintList(null);
        view.setSwitchMinWidth(dp(context, 52));
    }

    private static GradientDrawable pill(Context context, int width, int inside, int edge) {
        GradientDrawable made = new GradientDrawable();
        made.setSize(dp(context, width), dp(context, 32));
        made.setCornerRadius(dp(context, 16));
        made.setColor(inside);
        made.setStroke(dp(context, 2), edge);
        return made;
    }

    /** Its clear edge keeps it off the track. A Switch would take an inset for its own. */
    private static GradientDrawable knob(Context context, int color) {
        GradientDrawable made = pill(context, 32, color, 0);
        made.setStroke(dp(context, 12), 0);
        return made;
    }

    /** Give this colour to all the words in it. Its buttons, if any, must be secondary ones. */
    static void on(View view, int color) {
        int ink = view.getContext().getColor(color);
        if (view instanceof ViewGroup group) {
            for (int i = 0; i < group.getChildCount(); i++) on(group.getChildAt(i), color);
        } else if (view instanceof TextView text) {
            text.setTextColor(ink);
            if (view instanceof Button) edge(view, ink);
        }
    }

    private static void edge(View button, int ink) {
        Context context = button.getContext();
        GradientDrawable line = new GradientDrawable(), mask = new GradientDrawable();
        line.setStroke(dp(context, 1.5f), ink);
        mask.setColor(-1);
        for (GradientDrawable one : new GradientDrawable[] {line, mask}) {
            one.setCornerRadius(dp(context, 4));
        }
        button.setBackground(new RippleDrawable(ripple(context), line, mask));
    }

    /** Written again each second, a text would be measured again each second. */
    static void say(TextView view, String text) {
        if (!text.contentEquals(view.getText())) view.setText(text);
        view.setVisibility(text.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private static ColorStateList ripple(Context context) {
        return context.getColorStateList(R.color.ripple);
    }
}
