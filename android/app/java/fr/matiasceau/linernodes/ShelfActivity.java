package fr.matiasceau.linernodes;

import android.app.AlertDialog;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** All the playlists, in the order that the owner wants. */
public final class ShelfActivity extends Sized {
    private final Handler main = new Handler(Looper.getMainLooper());
    private LinearLayout choice, lists;
    private Program listed;
    private List<Radio> shown;
    private final Set<String> unfolded = new HashSet<>(); // the playlists whose words are shown

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        LinearLayout all = Look.screen(this);
        Look.add(all, Look.title(this, "Playlists"), 0);
        choice = Look.add(all, Look.column(this), 0);
        lists = Look.add(all, Look.column(this), 0);
        Look.tabs(this, 1, R.color.card, R.color.ink, R.color.ink_soft);
        list();
    }

    @Override
    protected void onResume() {
        super.onResume();
        new Thread(() -> PlayerService.refresh(this)).start();
        list(); // the order may depend on what was played since
        refresh();
    }

    @Override
    protected void onPause() {
        super.onPause();
        main.removeCallbacksAndMessages(null);
    }

    private void refresh() {
        if (listed != HostService.program || shown != PlayerService.radios) list();
        main.postDelayed(this::refresh, 1000);
    }

    /** What to show of the list, and in which order. */
    private void choice(boolean some) {
        choice.removeAllViews();
        if (!some) return;
        LinearLayout filters = Look.add(choice, Look.row(this), 16);
        for (int i = 0; i < Shelf.FILTERS.length; i++) {
            int wanted = i;
            Look.chip(filters, Shelf.FILTERS[i], i == Shelf.filter(this),
                    v -> choose("filter", wanted));
        }
        TextView order = Look.add(choice, Look.link(this, Shelf.SORTS[Shelf.sort(this)] + "  ▾",
                v -> new AlertDialog.Builder(this).setTitle("Ordre de la liste")
                        .setSingleChoiceItems(Shelf.SORTS, Shelf.sort(this), (dialog, which) -> {
                            choose("sort", which);
                            dialog.dismiss();
                        }).show()), 0);
        order.setContentDescription("Ordre : " + Shelf.SORTS[Shelf.sort(this)]);
    }

    private void choose(String what, int which) {
        HostService.kept(this).edit().putInt(what, which).apply();
        list();
    }

    private void list() {
        listed = HostService.program;
        shown = PlayerService.radios;
        lists.removeAllViews();
        choice(!Shelf.all().isEmpty());
        List<Shelf.One> found = Shelf.shown(this);
        for (Shelf.One one : found) Look.add(lists, playlist(one), 10);
        if (found.isEmpty() && choice.getChildCount() > 0) {
            Look.add(lists, Look.body(this, "Aucune playlist ici."), Look.GAP);
        }
    }

    /** The row opens its page, the arrow its summary, and the last button plays it. */
    private View playlist(Shelf.One one) {
        LinearLayout card = Look.pressed(this, v -> startActivity(new Intent(this,
                PlaylistActivity.class).putExtra(PlaylistActivity.KEY, one.key)));
        card.setOrientation(LinearLayout.VERTICAL);
        LinearLayout row = Look.row(this);
        int side = Look.dp(this, 64);
        row.addView(new Sleeve(this, one.name, one.cover, one.spotify()),
                new LinearLayout.LayoutParams(side, side));
        LinearLayout words = Look.column(this);
        words.setPadding(Look.dp(this, 14), 0, 0, 0);
        Look.add(words, Look.name(this, one.name), 0);
        Look.add(words, Look.small(this, one.source()), 2);
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        Look.add(card, row, 0);
        LinearLayout more = Look.add(card, Look.column(this), 0);
        if (!one.cover.summary.isEmpty()) {
            Look.add(more, Look.voice(this, one.cover.summary), 10);
        }
        String dates = Shelf.dates(one.cover);
        String spoken = one.voices > 1 ? one.voices + " interventions de " + HostService.name(this)
                : one.voices == 1 ? "1 intervention de " + HostService.name(this) : "";
        String small = dates + (dates.isEmpty() || spoken.isEmpty() ? "" : "\n") + spoken;
        String awaited = one.cover.awaited(HostService.name(this));
        if (!awaited.isEmpty()) small += (small.isEmpty() ? "" : "\n") + awaited;
        if (!small.isEmpty()) Look.add(more, Look.small(this, small), 6);
        more.setPadding(Look.dp(this, 2), 0, Look.dp(this, 2), Look.dp(this, 4));
        if (more.getChildCount() > 0) row.addView(arrow(one, more));
        row.addView(Look.disc(this, 48, R.drawable.play, "Écouter " + one.name, false,
                v -> Shelf.play(this, one)));
        return card;
    }

    private View arrow(Shelf.One one, View more) {
        ImageButton arrow = Look.disc(this, 48, R.drawable.unfold, "", false, null);
        Runnable turn = () -> {
            boolean open = unfolded.contains(one.key);
            more.setVisibility(open ? View.VISIBLE : View.GONE);
            arrow.setRotation(open ? 180 : 0);
            arrow.setContentDescription((open ? "Replier " : "En quelques mots : ") + one.name);
        };
        arrow.setOnClickListener(v -> {
            if (!unfolded.remove(one.key)) unfolded.add(one.key);
            turn.run();
        });
        turn.run();
        return arrow;
    }
}
