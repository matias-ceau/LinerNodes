package fr.matiasceau.linernodes;

import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RotateDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.Log;
import android.view.View;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The library as a graph, where albums and artists come first: a part of it at a time. */
public final class GraphActivity extends Sized {
    private static final String KEPT = "graph.json"; // the last part seen
    private static final String EXAMPLE = "Un exemple, en attendant votre bibliothèque.";

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService web = Executors.newSingleThreadExecutor();
    private final Deque<String> path = new ArrayDeque<>(); // the notes that were in the middle
    private GraphView view;
    private Graph graph = new Graph();
    private LinearLayout card, kinds, found;
    private ScrollView results;
    private EditText typed;
    private TextView state, choice; // the choice of a folder, when there is none
    private int search; // the last one: what comes back for another is late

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
        state = Look.add(head, Look.small(this, ""), 2);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        choice = Look.add(head, Look.link(this, "", v -> Vault.choose(this)), 0);
        typed = new EditText(this);
        typed.setHint("Album, artiste, label ou genre");
        typed.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        typed.setImeOptions(EditorInfo.IME_FLAG_NO_EXTRACT_UI | EditorInfo.IME_ACTION_SEARCH);
        typed.setMinHeight(Look.dp(this, 48));
        typed.setHintTextColor(getColor(R.color.graph_soft));
        typed.setBackgroundTintList(getColorStateList(R.color.graph_soft));
        typed.addTextChangedListener(Asking.after(this::typed));
        typed.setOnEditorActionListener((v, action, key) -> {
            if (found.getChildCount() > 0) found.getChildAt(0).performClick();
            return true;
        });
        Look.add(head, typed, 4);
        Look.on(head, R.color.graph_ink);
        state.setTextColor(getColor(R.color.graph_soft));
        // On its side the phone is too low for all: the graph is on the left, the words on the right.
        boolean lying = getResources().getConfiguration().orientation
                == Configuration.ORIENTATION_LANDSCAPE;
        LinearLayout words = lying ? Look.column(this) : all;
        words.addView(head);
        kinds = Look.row(this);
        kinds.setPadding(edge, 0, edge, 0);
        HorizontalScrollView slide = new HorizontalScrollView(this);
        slide.setHorizontalScrollBarEnabled(false);
        slide.addView(kinds);
        Look.add(words, slide, 4);
        view = new GraphView(this, graph, this::show);
        found = Look.column(this);
        found.setPadding(edge, 0, edge, edge);
        results = new ScrollView(this);
        results.addView(found);
        results.setBackgroundColor(getColor(R.color.graph_paper));
        results.setVisibility(View.GONE);
        FrameLayout middle = new FrameLayout(this);
        middle.addView(view);
        middle.addView(results);
        if (lying) {
            LinearLayout both = new LinearLayout(this);
            both.addView(middle, new LinearLayout.LayoutParams(0, -1, 1));
            ScrollView side = new ScrollView(this);
            side.addView(words);
            both.addView(side, new LinearLayout.LayoutParams(0, -1, 1));
            all.addView(both, new LinearLayout.LayoutParams(-1, 0, 1));
        } else {
            all.addView(middle, new LinearLayout.LayoutParams(-1, 0, 1));
        }
        card = Look.card(this);
        Look.ground(card, R.color.graph_card);
        LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(-1, -2);
        place.setMargins(edge, 0, edge, Look.dp(this, Look.GAP));
        words.addView(card, place);
        show(null);
        Look.tabs(this, 2, R.color.graph_card, R.color.graph_ink, R.color.graph_soft);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_HIDDEN);
        String[] been = before == null ? null : before.getStringArray("path");
        if (been != null) for (String one : been) path.addLast(one);
        around(path.isEmpty() ? "" : path.peekLast());
    }

    @Override
    protected void onSaveInstanceState(Bundle kept) {
        super.onSaveInstanceState(kept);
        kept.putStringArray("path", path.toArray(new String[0]));
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        web.shutdown(); // what is read of the notes is kept, even when one leaves
        main.removeCallbacksAndMessages(null);
    }

    /** Back to the part seen before, then out. */
    @Override
    @SuppressWarnings("deprecation") // the way that Android 13 knows
    public void onBackPressed() {
        if (typed.length() > 0) {
            typed.setText("");
        } else if (path.size() > 1) {
            path.removeLast();
            around(path.peekLast());
        } else {
            super.onBackPressed();
        }
    }

    // --- Which part of the library

    /** Go to the part of the library around this note. */
    private void go(String id) {
        if (id.equals(path.peekLast())) return;
        path.addLast(id);
        around(id);
    }

    @Override
    protected void onActivityResult(int asked, int result, Intent data) {
        super.onActivityResult(asked, result, data);
        if (asked != Vault.PICK || result != RESULT_OK || !Vault.chosen(this, data)) return;
        path.clear();
        around("");
    }

    /** The notes of this phone come first, then the radio, then what was seen last. */
    private void around(String id) {
        boolean notes = Vault.folder(this) != null;
        Asking.shown(choice, false);
        if (!notes && HostService.kept(this).getString("server", "").isEmpty()) {
            show(Graph.example(), EXAMPLE);
            offer("Lire les notes de ce téléphone");
            return;
        }
        if (graph.notes.isEmpty()) Look.say(state, "Lecture de votre bibliothèque…");
        web.execute(() -> {
            if (isDestroyed()) return;
            File kept = new File(getFilesDir(), KEPT);
            Graph got = notes ? noted(id) : null;
            boolean mine = got != null;
            String said = "";
            if (!mine) {
                try {
                    String there = id.startsWith(Library.MARK) ? "" : id; // the radio has others
                    byte[] text = Home.ask(this, "/graph.json?around=" + Asking.coded(there),
                            null);
                    got = Graph.of(new JSONObject(new String(text, StandardCharsets.UTF_8)));
                    Home.write(kept, text);
                } catch (IOException | JSONException | RuntimeException error) {
                    Log.i(HostService.TAG, "no graph: " + error);
                    said = Asking.AWAY;
                }
            }
            if (got == null && graph.notes.isEmpty()) {
                try { // what was seen last is better than nothing
                    got = Graph.of(new JSONObject(new String(Files.readAllBytes(kept.toPath()),
                            StandardCharsets.UTF_8)));
                } catch (IOException | JSONException | RuntimeException nothing) {
                    got = Graph.example();
                    said += "\n" + EXAMPLE;
                }
            }
            Graph shown = got;
            String told = said;
            main.post(() -> {
                if (shown == null) Look.say(state, told);
                else show(shown, told);
                if (!mine) {
                    offer(notes ? "Aucune note d'album dans « " + Vault.name(Vault.folder(this))
                            + " » : choisir un autre dossier" : "Lire les notes de ce téléphone");
                }
            });
        });
    }

    /** The part of the library that the notes of this phone tell, or nothing. */
    private Graph noted(String id) {
        try {
            Library library = Vault.library(this, part -> main.post(() ->
                    Look.say(state, "Première lecture de vos notes… " + part + " %")));
            return Graph.of(library.around(id, Vault.playing(), Vault.playlists()));
        } catch (IOException | JSONException | RuntimeException error) {
            Log.i(HostService.TAG, "no notes here: " + error);
            return null;
        }
    }

    private void offer(String words) {
        choice.setText(words);
        Asking.shown(choice, true);
    }

    private void show(Graph other, String said) {
        graph = other;
        kinds.removeAllViews();
        view.hidden.clear();
        for (Graph.Kind kind : Graph.Kind.values()) {
            if (graph.has(kind)) kinds.addView(kind(kind));
        }
        view.show(graph);
        Graph.Note middle = graph.notes.isEmpty() ? null : graph.notes.get(0);
        boolean real = middle != null && !middle.id.isEmpty();
        if (real && !middle.id.equals(path.peekLast())) { // it is where one begins
            path.clear();
            path.addLast(middle.id);
        }
        Look.say(state, !said.isEmpty() ? said : real ? "Autour de " + middle.name
                : "Votre bibliothèque est encore vide.");
        if (real) view.choose(middle);
    }

    // --- To look for a note

    private void typed() {
        int now = ++search;
        String asked = typed.getText().toString().trim();
        if (asked.isEmpty()) {
            found.removeAllViews();
            looks(false);
            return;
        }
        main.postDelayed(() -> {
            if (now == search) look(asked, now);
        }, 250);
    }

    private void look(String asked, int now) {
        web.execute(() -> {
            if (now != search) return;
            JSONArray got = null;
            if (Vault.folder(this) != null) {
                try {
                    got = Vault.library(this, part -> {}).find(asked);
                } catch (IOException | JSONException | RuntimeException error) {
                    Log.i(HostService.TAG, "no notes here: " + error);
                }
            }
            if (got == null) try {
                got = new JSONObject(new String(Home.ask(this, "/graph.json?q="
                        + Asking.coded(asked), null), StandardCharsets.UTF_8))
                        .getJSONArray("found");
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not looked for: " + error);
            }
            JSONArray some = got;
            main.post(() -> {
                if (now == search) results(some);
            });
        });
    }

    /** What is found takes the place of the rest. */
    private void looks(boolean finds) {
        Asking.shown(results, finds);
        Asking.shown((View) kinds.getParent(), !finds);
        Asking.shown(card, !finds && card.getChildCount() > 0);
    }

    private void results(JSONArray some) {
        found.removeAllViews();
        looks(true);
        results.scrollTo(0, 0);
        if (some == null || some.length() == 0) {
            Look.add(found, Look.body(this, some == null ? Asking.AWAY
                    : "Rien de ce nom dans votre bibliothèque."), Look.GAP);
        }
        for (int i = 0; some != null && i < some.length(); i++) {
            JSONObject one = some.optJSONObject(i);
            LinearLayout row = Look.pressed(this, v -> {
                getSystemService(InputMethodManager.class)
                        .hideSoftInputFromWindow(typed.getWindowToken(), 0);
                typed.setText("");
                go(one.optString("id"));
            });
            Look.ground(row, R.color.graph_card);
            LinearLayout words = Look.column(this);
            Look.add(words, Look.name(this, one.optString("name")), 0);
            Look.add(words, Look.small(this, one.optString("says")), 0);
            row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
            Look.add(found, row, 8);
        }
        Look.on(found, R.color.graph_ink);
    }

    // --- What is on the screen

    /** The legend is what shows and hides, too. */
    private View kind(Graph.Kind kind) {
        TextView one = Look.link(this, kind.name, null);
        one.setTextColor(getColor(R.color.graph_ink));
        one.setPadding(0, 0, Look.dp(this, 18), 0);
        GradientDrawable mark = new GradientDrawable();
        if (kind == Graph.Kind.FRIEND) mark.setStroke(Look.dp(this, 4), getColor(kind.color));
        else mark.setColor(getColor(kind.color));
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
        if (!note.id.isEmpty()) more(note);
        Look.on(card, R.color.graph_ink);
    }

    /** Where to go from a note of the library. */
    private void more(Graph.Note note) {
        LinearLayout ways = Look.row(this);
        if (note != graph.notes.get(0)) way(ways, "Centrer ici", () -> go(note.id));
        way(ways, "En faire une playlist", () -> startActivity(new Intent(this,
                CreateActivity.class).putExtra(CreateActivity.WISH, wish(note))
                .addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT)));
        for (String[] list : note.playlists) {
            if (Shelf.find(list[0]) == null) continue; // the app does not know it yet
            way(ways, "Dans « " + list[1] + " »", () -> startActivity(new Intent(this,
                    PlaylistActivity.class).putExtra(PlaylistActivity.KEY, list[0])));
        }
        HorizontalScrollView slide = new HorizontalScrollView(this);
        slide.setHorizontalScrollBarEnabled(false);
        slide.addView(ways);
        Look.add(card, slide, 4);
    }

    private void way(LinearLayout ways, String words, Runnable then) {
        TextView one = Look.link(this, words, v -> then.run());
        one.setPadding(0, 0, Look.dp(this, 22), 0);
        ways.addView(one);
    }

    /** " de Wayne Shorter", from « Album de Wayne Shorter, 1966 ». */
    private static String by(Graph.Note note) {
        return note.says.startsWith("Album d")
                ? note.says.split("\n")[0].substring(5).replaceFirst(", \\d{4}$", "") : "";
    }

    private static String wish(Graph.Note note) {
        return switch (note.kind) {
            case ALBUM -> "Une playlist autour de l'album « " + note.name + " »" + by(note);
            case GENRE -> "Une playlist de " + note.name;
            case LABEL -> "Une playlist du label " + note.name;
            // The host does not know them, and need not: the albums say enough.
            case FRIEND -> "Une playlist à partir de ces albums :\n" + String.join("\n",
                    note.links.stream().filter(one -> one.kind == Graph.Kind.ALBUM).limit(12)
                            .map(one -> "« " + one.name + " »" + by(one)).toList());
            default -> "Une playlist autour de " + note.name;
        };
    }
}
