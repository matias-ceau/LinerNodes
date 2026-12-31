package fr.matiasceau.linernodes;

import android.content.Intent;
import android.os.Bundle;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The page of a playlist: what it is, its tracks on their thread, and what is said of it. */
public final class PlaylistActivity extends Asking {
    static final String KEY = "playlist";
    private static final int HELD = 5; // talks shown at once

    private String key, unfolded = ""; // the track whose reason is shown
    private final Set<String> unfoldedAlbums = new HashSet<>(); // by their first track
    private final Set<String> unfoldedWords = new HashSet<>(); // those of the host, too
    private LinearLayout page, talk, bar;
    private TextView subject, head;
    private ScrollView pageView, talkView;
    private Program listed;
    private List<Radio> shown;
    private String about = "", aboutTitle = ""; // the track they want to speak of
    private boolean open, asking, waited; // the talk is unfolded; it is sent; an answer comes
    private String seen = "";
    private int count;

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        key = getIntent().getStringExtra(KEY);
        LinearLayout all = Look.still(this, R.color.paper);
        page = Look.column(this);
        pageView = new ScrollView(this);
        pageView.setClipToPadding(false);
        pageView.setScrollBarStyle(View.SCROLLBARS_OUTSIDE_OVERLAY);
        pageView.addView(page);
        all.addView(pageView, new LinearLayout.LayoutParams(-1, 0, 1));
        bar = Look.column(this);
        bar.setBackgroundColor(getColor(R.color.card));
        int edge = Look.dp(this, Look.EDGE), gap = Look.dp(this, 8);
        all.addView(bar);
        head = Look.add(bar, Look.link(this, "", v -> {
            open = !open;
            list();
        }), 0);
        talk = Look.column(this);
        talkView = new ScrollView(this);
        talkView.addView(talk);
        bar.addView(talkView, new LinearLayout.LayoutParams(-1, 0));
        state(bar);
        subject = Look.add(bar, Look.link(this, "", v -> about("", "")), 0);
        writing(bar, "En parler à " + HostService.name(this) + "…", this::send);
        words.setOnFocusChangeListener((v, there) -> {
            if (there && count > 0 && !open) {
                open = true;
                list();
            }
        });
        all.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> v.post(() -> {
            // On a wide screen the lines stay short enough to be read.
            int side = Math.max(edge, (v.getWidth() - v.getPaddingLeft() - v.getPaddingRight()
                    - Look.dp(this, Look.WIDEST)) / 2);
            if (pageView.getPaddingLeft() != side) pageView.setPadding(side, edge, side, edge);
            if (bar.getPaddingLeft() != side) bar.setPadding(side, gap, side, gap);
            fit();
        }));
        talk.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> v.post(this::fit));
        talkView.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) ->
                v.post(() -> v.scrollTo(0, talk.getHeight())));
        if (before != null) {
            words.setText(before.getCharSequence("words"));
            unfolded = before.getString("unfolded", "");
            open = before.getBoolean("open");
            about(before.getString("about", ""), before.getString("title", ""));
        } else {
            about("", "");
        }
        files();
        list();
    }

    @Override
    protected void onSaveInstanceState(Bundle kept) {
        super.onSaveInstanceState(kept);
        kept.putCharSequence("words", words.getText());
        kept.putString("unfolded", unfolded);
        kept.putBoolean("open", open);
        kept.putString("about", about);
        kept.putString("title", aboutTitle);
    }

    @Override
    protected void onResume() {
        super.onResume();
        listed = null;
        shown = null;
        refresh();
        read();
    }

    @Override
    protected void onPause() {
        super.onPause();
        main.removeCallbacksAndMessages(null);
        asking = false;
    }

    /** It is shown again when the radio has another version of it. */
    private void refresh() {
        main.postDelayed(this::refresh, 1000);
        if (listed == HostService.program && shown == PlayerService.radios) return;
        listed = HostService.program;
        shown = PlayerService.radios;
        Shelf.One one = Shelf.find(key);
        if (one == null) finish(); // it is gone since
        else fill(one);
    }

    private void fit() {
        int room = ((View) bar.getParent()).getHeight();
        int other = bar.getHeight() - talkView.getHeight();
        high(talkView, open ? Math.min(talk.getHeight(),
                Math.max(0, writes() ? room - other - Look.dp(this, 48) : (room - other) / 2)) : 0);
    }

    // --- What it is

    private void fill(Shelf.One one) {
        setTitle(one.name);
        int place = pageView.getScrollY();
        page.removeAllViews();
        pageView.post(() -> pageView.scrollTo(0, place));
        LinearLayout top = Look.row(this);
        top.setGravity(Gravity.TOP);
        int side = Look.dp(this, 112);
        top.addView(new Sleeve(this, one.name, one.cover, one.spotify()),
                new LinearLayout.LayoutParams(side, side));
        LinearLayout about = Look.column(this);
        about.setPadding(Look.dp(this, 16), 0, 0, 0);
        Look.add(about, Look.title(this, one.name), 0);
        Look.add(about, Look.small(this, one.source()
                + (one.seconds > 0 ? ", " + length(one.seconds) : "")), 6);
        String dates = Shelf.dates(one.cover);
        if (!dates.isEmpty()) Look.add(about, Look.small(this, dates), 0);
        String awaited = one.cover.awaited(HostService.name(this));
        if (!awaited.isEmpty()) Look.add(about, Look.small(this, awaited), 6);
        top.addView(about, new LinearLayout.LayoutParams(0, -2, 1));
        Look.add(page, top, 0);
        LinearLayout controls = Look.row(this);
        Look.share(controls, Look.primary(this, one.spotify() ? "Écouter dans Spotify"
                : "Écouter", v -> Shelf.play(this, one)));
        Look.share(controls, Look.secondary(this, "Modifier", v -> startActivity(
                new Intent(this, EditActivity.class).putExtra(KEY, key))));
        Look.add(page, controls, 20);
        String told = one.cover.description.isEmpty() ? one.cover.summary
                : one.cover.description;
        if (!told.isEmpty()) Look.add(page, Look.voice(this, told), 20);
        LinearLayout thread = Look.add(page, Look.column(this), 20);
        tracks(thread, rows(one));
        Look.add(page, Look.link(this, "Annuler le dernier changement",
                v -> act("Annuler le dernier changement", "", "undo", null)), 8);
    }

    /** A track of the playlist, wherever it plays. */
    private static final class Row {
        String id, known; // its name in the playlist, and the one of its opinion
        String title, artist, album, why, text;
        final List<String> voices = new ArrayList<>(); // where the host is heard
        int seconds;
        Marks marks;
        Runnable play;
    }

    private List<Row> rows(Shelf.One one) {
        List<Row> found = new ArrayList<>();
        if (one.spotify()) {
            for (Program.Track track : HostService.program.around(key)) {
                Row row = new Row();
                row.id = track.uri;
                row.known = track.id;
                row.title = track.title;
                row.artist = track.artist;
                row.album = track.album;
                row.why = track.why;
                row.text = track.text;
                if (track.link != null) row.voices.add("/voices/" + track.link);
                if (track.voice != null) row.voices.add("/voices/" + track.voice);
                row.marks = track.marks;
                row.play = () -> inSpotify(track.uri);
                found.add(row);
            }
            return found;
        }
        Radio radio = one.radio;
        for (int i = 0; i < radio.items.size(); i++) {
            Radio.Item item = radio.items.get(i);
            if (item.host) continue;
            Row row = new Row();
            row.id = row.known = item.id;
            row.title = item.title;
            row.artist = item.artist;
            row.album = item.album;
            row.why = item.why;
            row.text = radio.said(i);
            int from = radio.opening(i);
            for (int n = from; n < i; n++) row.voices.add("/sounds/" + radio.items.get(n).id);
            row.seconds = item.seconds;
            row.marks = item.marks;
            row.play = () -> Shelf.play(this, radio, from);
            found.add(row);
        }
        return found;
    }

    /** Whole albums are one object each, else there is one thread of tracks. */
    private void tracks(LinearLayout thread, List<Row> rows) {
        List<String> albums = new ArrayList<>();
        for (Row one : rows) albums.add(one.album);
        List<Albums.Block> blocks = Albums.blocks(albums);
        boolean some = Albums.some(albums);
        for (int i = 0; i < blocks.size(); i++) {
            Albums.Block block = blocks.get(i);
            if (some && block.whole()) {
                album(thread, rows, blocks, i);
                continue;
            }
            for (int n = block.from(); n < block.to(); n++) {
                track(thread, rows.get(n), n == 0, n == rows.size() - 1, true);
            }
        }
    }

    private void album(LinearLayout thread, List<Row> rows, List<Albums.Block> blocks, int at) {
        Albums.Block block = blocks.get(at);
        List<Row> mine = rows.subList(block.from(), block.to());
        Row first = mine.get(0);
        int seconds = 0;
        List<String> artists = new ArrayList<>();
        for (Row one : mine) {
            seconds += one.seconds;
            artists.add(one.artist);
        }
        LinearLayout card = Look.add(thread, Look.card(this), at == 0 ? 0 : Look.GAP);
        LinearLayout head = Look.add(card, Look.row(this), 0);
        LinearLayout names = Look.column(this);
        Look.add(names, Look.name(this, block.album()), 0);
        Look.add(names, Look.small(this, Albums.who(artists) + "\n" + mine.size() + " titres"
                + (seconds > 0 ? ", " + length(seconds) : "")), 2);
        head.addView(names, new LinearLayout.LayoutParams(0, -2, 1));
        head.addView(Look.disc(this, 48, R.drawable.play, "Écouter " + block.album(), false,
                v -> first.play.run()));
        ImageButton arrow = Look.disc(this, 48, R.drawable.unfold, "", false, null);
        head.addView(arrow);
        if (first.text != null && !first.text.isEmpty()) Look.add(card, bubble(first), 10);
        LinearLayout more = Look.add(card, Look.column(this), 8);
        for (int n = 0; n < mine.size(); n++) {
            track(more, mine.get(n), n == 0, n == mine.size() - 1, n > 0);
        }
        LinearLayout ways = Look.add(more, Look.row(this), 0);
        if (at > 0) way(ways, "Monter", v -> move(rows, blocks, at, at - 1));
        if (at < blocks.size() - 1) way(ways, "Descendre", v -> move(rows, blocks, at, at + 1));
        if (blocks.size() > 1) way(ways, "Retirer l'album", v -> {
            JSONArray gone = new JSONArray();
            for (Row one : mine) gone.put(action("remove", one.id));
            say("Retirer l'album « " + block.album() + " »", "", gone, new JSONArray());
        });
        Runnable turn = () -> {
            boolean open = unfoldedAlbums.contains(first.id);
            more.setVisibility(open ? View.VISIBLE : View.GONE);
            arrow.setRotation(open ? 180 : 0);
            arrow.setContentDescription((open ? "Replier " : "Les titres de ") + block.album());
        };
        View.OnClickListener press = v -> {
            if (!unfoldedAlbums.remove(first.id)) unfoldedAlbums.add(first.id);
            turn.run();
        };
        arrow.setOnClickListener(press);
        head.setOnClickListener(press);
        turn.run();
    }

    private void way(LinearLayout row, String text, View.OnClickListener then) {
        TextView made = Look.link(this, text, then);
        made.setPadding(0, 0, Look.dp(this, 24), 0);
        row.addView(made);
    }

    /** An album takes the place of its neighbour, and all its tracks go with it. */
    private void move(List<Row> rows, List<Albums.Block> blocks, int from, int to) {
        List<Albums.Block> now = new ArrayList<>(blocks);
        now.add(to, now.remove(from));
        JSONArray order = new JSONArray();
        for (Albums.Block one : now) {
            for (Row row : rows.subList(one.from(), one.to())) order.put(row.id);
        }
        try {
            say((to < from ? "Monter" : "Descendre") + " l'album « " + blocks.get(from).album()
                    + " »", "", new JSONArray().put(new JSONObject().put("do", "order")
                    .put("tracks", order)), new JSONArray());
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private static JSONObject action(String what, String track) {
        try {
            return new JSONObject().put("do", what).put("track", track);
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    /** Spotify goes there by itself when it is open, else the owner has to press play. */
    private void inSpotify(String uri) {
        Shelf.One one = Shelf.find(key);
        web.execute(() -> {
            boolean plays = false;
            try {
                Home.ask(this, "/play", new JSONObject().put("playlist", key).put("uri", uri)
                        .toString().getBytes(StandardCharsets.UTF_8), 20_000);
                plays = true;
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "Spotify does not go there: " + error);
            }
            boolean done = plays;
            back(() -> {
                if (one == null) return;
                if (done) {
                    Shelf.awake(this);
                    Shelf.played(this, key);
                } else {
                    Toast.makeText(this, "Lancez un titre dans Spotify, puis réessayez ici.",
                            Toast.LENGTH_LONG).show();
                    Shelf.play(this, one);
                }
            });
        });
    }

    private Bubble bubble(Row row) {
        Bubble made = new Bubble(this, unfoldedWords, row.id);
        made.say(HostService.name(this), row.text);
        made.way("Écouter", () -> Voice.play(this, row.voices));
        made.way("Renouveler", () -> act("Renouveler le commentaire de « " + row.title + " »",
                row.id, "retell", null));
        return made;
    }

    /** A press shows why it is there, and what can be done with it. */
    private void track(LinearLayout thread, Row row, boolean first, boolean last,
            boolean speaks) {
        String id = row.id, title = row.title;
        boolean spoken = row.text != null && !row.text.isEmpty();
        TextView name = Look.body(this, "");
        LinearLayout column = Look.column(this);
        LinearLayout more = piece(thread, id, name, column, spoken && speaks, first, last);
        Runnable named = () -> name.setText((row.marks.liked() ? "♥\uFE0E " : row.marks.banned()
                ? "⊘ " : "") + title + " – " + row.artist
                + (row.marks.notes.isEmpty() ? "" : "  ✎\uFE0E"));
        named.run();
        if (spoken && speaks) Look.add(column, bubble(row), 6);
        column.addView(more);
        if (row.why != null && !row.why.isEmpty()) {
            Look.add(more, Look.small(this, row.why), 6);
            if (!first) {
                LinearLayout verdict = Look.add(more, Look.row(this), 0);
                way(verdict, "Ça tient", v -> act("Ça tient", id, "judge", "good"));
                way(verdict, "Ça ne tient pas", v -> act("Ça ne tient pas", id, "judge", "bad"));
            }
        }
        Marking marking = Look.add(more, new Marking(this, row.known, title, row.marks, null), 8);
        marking.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> v.post(named));
        if (!spoken) {
            Look.add(more, Look.link(this, "Demander à " + HostService.name(this) + " d'en parler",
                    v -> act("Un mot sur « " + title + " »", id, "retell", null)), 0);
        }
        Look.add(more, Look.link(this, "Écouter à partir d'ici", v -> row.play.run()), 0);
        LinearLayout links = Look.add(more, Look.row(this), 0);
        way(links, "En discuter", v -> {
            about(id, title);
            words.requestFocus();
            getSystemService(android.view.inputmethod.InputMethodManager.class)
                    .showSoftInput(words, 0);
        });
        way(links, "Retirer", v -> act("Retirer « " + title + " »", id, "remove", null));
    }

    /** One place of the thread. Returns the column that a press unfolds. */
    private LinearLayout piece(LinearLayout thread, String id, TextView name, LinearLayout column,
            boolean host, boolean first, boolean last) {
        LinearLayout one = Look.row(this);
        Node node = new Node(this, host, first, last);
        node.beside(name);
        one.addView(node, new LinearLayout.LayoutParams(Look.dp(this, 32), -1));
        int inside = Look.dp(this, 10);
        column.setPadding(inside, inside, 0, inside);
        Look.add(column, name, 0);
        LinearLayout more = Look.column(this);
        more.setVisibility(id.equals(unfolded) ? View.VISIBLE : View.GONE);
        one.addView(column, new LinearLayout.LayoutParams(0, -2, 1));
        one.setMinimumHeight(Look.dp(this, 48));
        one.setOnClickListener(v -> {
            boolean opens = more.getVisibility() == View.GONE;
            more.setVisibility(opens ? View.VISIBLE : View.GONE);
            unfolded = opens ? id : "";
        });
        thread.addView(one);
        return more;
    }

    static String length(int seconds) {
        int minutes = Math.round(seconds / 60f);
        return minutes < 60 ? minutes + " min"
                : minutes / 60 + " h " + (minutes % 60 < 10 ? "0" : "") + minutes % 60;
    }

    // --- What is said of it

    private void about(String track, String title) {
        about = track;
        aboutTitle = title;
        subject.setText("À propos de « " + title + " »  ×");
        subject.setContentDescription("Ne plus parler de " + title);
        shown(subject, !track.isEmpty());
    }

    private void act(String text, String track, String what, String verdict) {
        try {
            JSONObject action = new JSONObject().put("do", what);
            if (!track.isEmpty()) action.put("track", Talk.THIS);
            if (verdict != null) action.put("verdict", verdict);
            say(text, track, new JSONArray().put(action), new JSONArray());
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private void send() {
        String text = words.getText().toString().trim();
        if (text.isEmpty() && joined.isEmpty()) return;
        try {
            say(text, about, null, written());
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private void say(String text, String track, JSONArray actions, JSONArray sent) {
        if (asking) return; // pressed twice
        asking = true;
        Look.say(state, "Envoi…");
        web.execute(() -> {
            long number = 0;
            try {
                number = Talk.say(this, text, key, track, actions, sent);
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not said: " + error);
            }
            long got = number;
            back(() -> {
                asking = false;
                Look.say(state, got == 0 ? AWAY : "");
                if (got == 0) return;
                open = waited = true;
                if (actions == null) {
                    if (text.equals(words.getText().toString().trim())) words.setText("");
                    joined = new ArrayList<>();
                    files();
                    about("", "");
                    hideKeyboard();
                }
                read();
            });
        });
    }

    private final Runnable reads = this::read;

    /** Read the answers: often while one is waited for. */
    private void read() {
        main.removeCallbacks(reads);
        web.execute(() -> {
            Talk.Last last = null;
            try {
                last = Talk.last(this);
                long known = 0;
                for (Radio one : PlayerService.radios) known = Math.max(known, one.madeAt);
                if (last.radiosAt > known) PlayerService.refresh(this);
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "no talks: " + error);
            }
            Talk.Last found = last;
            back(() -> {
                if (found != null) {
                    // The playlist changed, or the host has new things to say.
                    if (HostService.program == null
                            || found.madeAt != HostService.program.madeAt) {
                        startForegroundService(new Intent(this, HostService.class));
                    }
                    talks = found.talks;
                    list();
                }
                main.removeCallbacks(reads);
                main.postDelayed(reads, waited ? 1500 : 6000);
            });
        });
    }

    private List<Talk> talks = List.of();

    private void list() {
        List<Talk> mine = new ArrayList<>();
        for (Talk one : talks) if (one.playlist.equals(key)) mine.add(one);
        count = mine.size();
        waited = false;
        StringBuilder now = new StringBuilder().append(open).append(count);
        for (Talk one : mine) {
            waited |= one.waited();
            now.append(one.number).append(one.state).append(one.all()).append('\n');
        }
        if (now.toString().equals(seen)) return;
        seen = now.toString();
        shown(head, count > 0);
        head.setText((open ? "Replier la discussion" : "Discussion avec " + HostService.name(this))
                + (open ? "  ▾" : "  ▴"));
        talk.removeAllViews();
        for (Talk one : mine.subList(Math.max(0, count - HELD), count)) {
            said(talk, one, R.color.paper);
        }
    }
}
