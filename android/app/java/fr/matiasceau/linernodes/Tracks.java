package fr.matiasceau.linernodes;

import android.app.AlertDialog;
import android.content.Context;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.List;

/** The tracks of a playlist being made, on their thread. They are moved by their handle. */
final class Tracks extends ScrollView {
    private final LinearLayout rows;
    private final Runnable changed;
    private Draft draft;
    // Of the row that is held: where it was, where it goes, and where the finger is.
    private View held;
    private int from, to;
    private float grabbed, finger;

    Tracks(Context context, Runnable changed) {
        super(context);
        this.changed = changed;
        rows = Look.column(context);
        addView(rows);
        setClipToPadding(false);
        setClipChildren(false); // the one that is held may leave its column
        rows.setClipChildren(false);
    }

    void show(Draft of) {
        draft = of;
        held = null;
        removeCallbacks(slide);
        rows.removeAllViews();
        for (int i = 0; i < of.items.size(); i++) rows.addView(row(of.items.get(i), i));
    }

    void show(int number) {
        postDelayed(() -> { // when the list has its new height
            if (number < rows.getChildCount()) {
                smoothScrollTo(0, rows.getChildAt(number).getBottom() - getHeight() / 2);
            }
        }, 200);
    }

    private View row(Draft.Item item, int at) {
        Context context = getContext();
        LinearLayout row = Look.row(context);
        row.setMinimumHeight(Look.dp(context, 56));
        boolean absent = item.absent.equals(draft.to), news = !item.news.isEmpty();
        Node node = new Node(context, false, at == 0, at == draft.items.size() - 1);
        if (news) node.open();
        row.addView(node, new LinearLayout.LayoutParams(Look.dp(context, 32), -1));
        LinearLayout words = Look.column(context);
        int inside = Look.dp(context, 8);
        words.setPadding(inside, inside, 0, inside);
        TextView title = Look.add(words, Look.body(context, item.title), 0);
        Look.add(words, Look.small(context, item.artist), 0);
        if (absent) {
            title.setTextColor(context.getColor(R.color.ink_soft));
            Look.add(words, Look.small(context, draft.to.equals(Draft.OWN)
                    ? "Pas dans vos fichiers : laissé de côté"
                    : "Introuvable sur Spotify : laissé de côté"), 2);
        } else if (news) {
            Look.add(words, Look.small(context, item.news.equals("read")
                    ? "Lu dans votre fichier" : "Proposé par " + HostService.name(context)), 2);
        }
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        row.setOnClickListener(v -> menu(item));
        ImageButton handle = Look.disc(context, 48, R.drawable.move,
                "Déplacer " + item.title, false, v -> menu(item));
        handle.setImageTintList(context.getColorStateList(R.color.ink_soft));
        handle.setOnTouchListener((view, event) -> moves(view, row, event));
        row.addView(handle);
        return row;
    }

    /** All that a finger can do, for those who cannot drag, or do not want to. */
    private void menu(Draft.Item item) {
        List<String> names = new ArrayList<>();
        List<Runnable> does = new ArrayList<>();
        int at = draft.items.indexOf(item), last = draft.items.size() - 1;
        if (at < 0) return;
        if (!item.news.isEmpty()) {
            names.add("Garder");
            does.add(() -> item.news = "");
        }
        if (at > 0) {
            names.add("Monter");
            does.add(() -> move(at, at - 1));
        }
        if (at < last) {
            names.add("Descendre");
            does.add(() -> move(at, at + 1));
        }
        if (at > 1) {
            names.add("Mettre en premier");
            does.add(() -> move(at, 0));
        }
        if (at < last - 1) {
            names.add("Mettre en dernier");
            does.add(() -> move(at, last));
        }
        names.add("Retirer");
        does.add(() -> draft.items.remove(item));
        new AlertDialog.Builder(getContext()).setTitle(item.title)
                .setItems(names.toArray(new String[0]), (dialog, which) -> {
                    does.get(which).run();
                    changed.run();
                }).show();
    }

    private void move(int before, int after) {
        draft.items.add(after, draft.items.remove(before));
    }

    private boolean moves(View handle, View row, MotionEvent event) {
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN -> {
                held = row;
                from = to = rows.indexOfChild(row);
                finger = event.getRawY();
                grabbed = finger + getScrollY();
                for (ViewGroup over = (ViewGroup) handle.getParent(); over != null;
                        over = over.getParent() instanceof ViewGroup next ? next : null) {
                    over.requestDisallowInterceptTouchEvent(true);
                }
                Look.ground(row, R.color.card);
                row.setElevation(Look.dp(getContext(), 6));
                row.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
                post(slide);
            }
            case MotionEvent.ACTION_MOVE -> {
                finger = event.getRawY();
                place();
            }
            case MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (held == null) return true;
                boolean still = Math.abs(finger + getScrollY() - grabbed)
                        < Look.dp(getContext(), 6);
                boolean drops = event.getActionMasked() == MotionEvent.ACTION_UP;
                if (drops && from != to) move(from, to);
                show(draft);
                if (drops && from != to) changed.run();
                else if (drops && still) handle.performClick();
            }
            default -> { }
        }
        return true;
    }

    /** The others make room for it. */
    private void place() {
        if (held == null) return;
        float by = finger + getScrollY() - grabbed;
        held.setTranslationY(by);
        float middle = held.getTop() + held.getHeight() / 2f + by;
        to = 0;
        for (int i = 0; i < rows.getChildCount(); i++) {
            View one = rows.getChildAt(i);
            if (one != held && one.getTop() + one.getHeight() / 2f < middle) to++;
        }
        for (int i = 0; i < rows.getChildCount(); i++) {
            View one = rows.getChildAt(i);
            if (one == held) continue;
            int room = i > from && i <= to ? -held.getHeight()
                    : i < from && i >= to ? held.getHeight() : 0;
            if (one.getTranslationY() != room) one.setTranslationY(room);
        }
    }

    /** Held near an edge, the list goes on under it. */
    private final Runnable slide = new Runnable() {
        @Override
        public void run() {
            if (held == null) return;
            int[] at = new int[2];
            getLocationOnScreen(at);
            int edge = Look.dp(getContext(), 48), step = Look.dp(getContext(), 7);
            float y = finger - at[1];
            int by = y < edge ? -step : y > getHeight() - edge ? step : 0;
            if (by != 0) {
                scrollBy(0, by);
                place();
            }
            postOnAnimation(this);
        }
    };
}
