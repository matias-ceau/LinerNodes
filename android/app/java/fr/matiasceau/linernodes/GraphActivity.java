package fr.matiasceau.linernodes;

import android.app.Activity;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RotateDrawable;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsetsController;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.TextView;

/** The library as a graph, where albums and artists come first. For now it holds an example. */
public final class GraphActivity extends Activity {
    private GraphView view;
    private LinearLayout card;

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        LinearLayout all = Look.still(this, R.color.graph_paper);
        // It is always night here: the colours of the notes are made for it.
        getWindow().getInsetsController().setSystemBarsAppearance(0,
                WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS);
        TextView title = Look.title(this, "Graphe");
        LinearLayout head = Look.column(this);
        int edge = Look.dp(this, Look.EDGE);
        head.setPadding(edge, edge, edge, 0);
        Look.add(head, title, 0);
        Look.add(head, Look.small(this, "Un exemple, en attendant votre bibliothèque."), 2);
        Look.on(head, R.color.graph_ink);
        all.addView(head);
        LinearLayout kinds = Look.row(this);
        kinds.setPadding(edge, 0, edge, 0);
        HorizontalScrollView slide = new HorizontalScrollView(this);
        slide.setHorizontalScrollBarEnabled(false);
        slide.addView(kinds);
        Look.add(all, slide, 8);
        view = new GraphView(this, Graph.example(), this::show);
        all.addView(view, new LinearLayout.LayoutParams(-1, 0, 1));
        for (Graph.Kind kind : Graph.Kind.values()) kinds.addView(kind(kind));
        card = Look.card(this);
        Look.ground(card, R.color.graph_card);
        LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(-1, -2);
        place.setMargins(edge, 0, edge, Look.dp(this, Look.GAP));
        all.addView(card, place);
        show(null);
        Look.tabs(this, 1, R.color.graph_card, R.color.graph_ink, R.color.graph_soft);
    }

    /** The legend is what shows and hides, too. */
    private View kind(Graph.Kind kind) {
        TextView one = Look.link(this, kind.name, null);
        one.setTextColor(getColor(R.color.graph_ink));
        one.setPadding(0, 0, Look.dp(this, 18), 0);
        GradientDrawable mark = new GradientDrawable();
        mark.setColor(getColor(kind.color));
        if (kind != Graph.Kind.ALBUM && kind != Graph.Kind.GENRE) {
            mark.setCornerRadius(Look.dp(this, 7));
        }
        RotateDrawable turned = new RotateDrawable();
        turned.setDrawable(mark);
        turned.setFromDegrees(kind == Graph.Kind.GENRE ? 45 : 0);
        turned.setToDegrees(turned.getFromDegrees());
        turned.setLevel(1);
        turned.setBounds(0, 0, Look.dp(this, 14), Look.dp(this, 14));
        one.setCompoundDrawables(turned, null, null, null);
        one.setCompoundDrawablePadding(Look.dp(this, 7));
        one.setSelected(true);
        one.setOnClickListener(v -> {
            boolean there = view.hidden.remove(kind);
            if (!there) view.hidden.add(kind);
            one.setSelected(there);
            one.setAlpha(there ? 1 : 0.45f);
            view.choose(null);
        });
        return one;
    }

    private void show(Graph.Note note) {
        card.removeAllViews();
        card.setVisibility(note == null ? View.GONE : View.VISIBLE);
        if (note == null) return;
        Look.add(card, Look.section(this, note.name), 0);
        Look.add(card, Look.small(this, note.says), 2);
        LinearLayout links = Look.row(this);
        for (Graph.Kind kind : Graph.Kind.values()) {
            for (Graph.Note one : note.links) {
                if (one.kind == kind && !view.hidden.contains(kind)) {
                    Look.chip(links, one.name, false, v -> view.choose(one));
                }
            }
        }
        HorizontalScrollView slide = new HorizontalScrollView(this);
        slide.setHorizontalScrollBarEnabled(false);
        slide.addView(links);
        Look.add(card, slide, 10);
        Look.on(card, R.color.graph_ink);
    }
}
