package fr.matiasceau.linernodes;

import android.content.Intent;
import android.os.Bundle;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The page of a playlist: what it is, its tracks on their thread, and what is said of it. */
public final class PlaylistActivity extends Asking {
    static final String KEY = "playlist";
    private static final int HELD = 5; // talks shown at once

    private String key, unfolded = ""; // the track whose reason is shown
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
        page.removeAllViews();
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
        if (one.spotify()) spotify(thread, one);
        else files(thread, one.radio);
        Look.add(page, Look.link(this, "Annuler le dernier changement",
                v -> act("Annuler le dernier changement", "", "undo", null)), 8);
    }

    private void spotify(LinearLayout thread, Shelf.One one) {
        int number = 0;
        for (Program.Track track : HostService.program.tracks) {
            if (!key.equals(track.playlist)) continue;
            boolean first = number++ == 0;
            if (track.voice != null) {
                host(thread, "h" + track.uri, track.text, first, null);
            }
            track(thread, track.uri, track.title, track.artist, track.why, number,
                    first && track.voice == null, number == one.tracks, null);
        }
    }

    private void files(LinearLayout thread, Radio radio) {
        int last = radio.items.size() - 1, number = 0;
        for (int i = 0; i <= last; i++) {
            Radio.Item item = radio.items.get(i);
            int at = i;
            View.OnClickListener play = v -> Shelf.play(this, radio, at);
            if (item.host) host(thread, item.id, item.title, i == 0, play);
            else {
                track(thread, item.id, item.title, item.artist, item.why, ++number, i == 0,
                        i == last, play);
            }
        }
    }

    private void host(LinearLayout thread, String id, String text, boolean first,
            View.OnClickListener play) {
        LinearLayout more = piece(thread, id, Look.voice(this, HostService.name(this)), true, first,
                false);
        if (text != null && !text.isEmpty()) Look.add(more, Look.voice(this, text), 4);
        if (play != null) Look.add(more, Look.link(this, "Écouter à partir d'ici", play), 0);
    }

    /** A press shows why it is there, and what can be done with it. */
    private void track(LinearLayout thread, String id, String title, String artist, String why,
            int number, boolean first, boolean last, View.OnClickListener play) {
        LinearLayout more = piece(thread, id, Look.body(this, title + " – " + artist), false,
                first, last);
        boolean known = why != null && !why.isEmpty();
        if (known) Look.add(more, Look.small(this, why), 4);
        if (known && number > 1) {
            LinearLayout verdict = Look.add(more, Look.row(this), 10);
            Look.share(verdict, Look.secondary(this, "Ça tient",
                    v -> act("Ça tient", id, "judge", "good")));
            Look.share(verdict, Look.secondary(this, "Ça ne tient pas",
                    v -> act("Ça ne tient pas", id, "judge", "bad")));
        }
        if (play != null) Look.add(more, Look.link(this, "Écouter à partir d'ici", play), 0);
        LinearLayout links = Look.add(more, Look.row(this), 0);
        TextView speak = Look.link(this, "En parler", v -> {
            about(id, title);
            words.requestFocus();
            getSystemService(android.view.inputmethod.InputMethodManager.class)
                    .showSoftInput(words, 0);
        });
        speak.setPadding(0, 0, Look.dp(this, 24), 0);
        links.addView(speak);
        links.addView(Look.link(this, "Retirer",
                v -> act("Retirer « " + title + " »", id, "remove", null)));
    }

    /** One place of the thread. Returns the column that a press unfolds. */
    private LinearLayout piece(LinearLayout thread, String id, TextView name, boolean host,
            boolean first, boolean last) {
        LinearLayout one = Look.row(this);
        Node node = new Node(this, host, first, last);
        node.beside(name);
        one.addView(node, new LinearLayout.LayoutParams(Look.dp(this, 32), -1));
        LinearLayout column = Look.column(this);
        int inside = Look.dp(this, 10);
        column.setPadding(inside, inside, 0, inside);
        Look.add(column, name, 0);
        LinearLayout more = Look.add(column, Look.column(this), 0);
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
            say(text, track, action, new JSONArray());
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

    private void say(String text, String track, JSONObject action, JSONArray sent) {
        if (asking) return; // pressed twice
        asking = true;
        Look.say(state, "Envoi…");
        web.execute(() -> {
            long number = 0;
            try {
                number = Talk.say(this, text, key, track, action, sent);
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not said: " + error);
            }
            long got = number;
            back(() -> {
                asking = false;
                Look.say(state, got == 0 ? AWAY : "");
                if (got == 0) return;
                open = waited = true;
                if (action == null) {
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
            String of = one.about.isEmpty() || one.asked.contains(one.about) ? ""
                    : "\n(« " + one.about + " »)";
            said(talk, false, one.asked + of);
            if (!one.answer.isEmpty()) said(talk, true, one.answer);
            for (String line : one.done) {
                TextView made = Look.add(talk, Look.body(this, line), 6);
                android.text.util.Linkify.addLinks(made, android.text.util.Linkify.WEB_URLS);
            }
            if (one.waited()) waits(talk);
        }
    }
}
