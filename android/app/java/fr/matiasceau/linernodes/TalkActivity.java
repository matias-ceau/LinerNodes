package fr.matiasceau.linernodes;

import android.content.Intent;
import android.content.res.Configuration;
import android.os.Bundle;
import android.text.TextUtils;
import android.util.Log;
import android.view.View;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Why each track is there, what one thinks of it, and anything else to say to the radio. */
public final class TalkActivity extends Asking {
    private TextView place, title, why;
    private LinearLayout passage, talks;
    private Program shown;
    private Program.Track track; // the one spoken of
    private boolean chosen; // by hand: it no longer follows what plays
    private String seen = ""; // of the talks on the screen
    private boolean waited, asking;

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        LinearLayout all = Look.still(this, R.color.paper);
        int edge = Look.dp(this, Look.EDGE);
        passage = Look.row(this);
        passage.setPadding(edge, Look.dp(this, 12), edge - Look.dp(this, 14), Look.dp(this, 10));
        passage.setBackgroundColor(getColor(R.color.card));
        LinearLayout about = Look.column(this);
        title = Look.add(about, Look.name(this, ""), 0);
        place = Look.add(about, Look.small(this, ""), 2);
        why = Look.add(about, Look.small(this, ""), 4);
        why.setMaxLines(2);
        why.setEllipsize(TextUtils.TruncateAt.END);
        about.setMinimumHeight(Look.dp(this, 48));
        about.setOnClickListener(v -> // all of it, or its beginning
                why.setMaxLines(why.getMaxLines() == 2 ? Integer.MAX_VALUE : 2));
        passage.addView(about, new LinearLayout.LayoutParams(0, -2, 1));
        passage.addView(Look.disc(this, 48, R.drawable.before, "Titre d'avant dans la playlist",
                false, v -> go(-1)));
        passage.addView(Look.disc(this, 48, R.drawable.after, "Titre d'après dans la playlist",
                false, v -> go(1)));
        all.addView(passage, new LinearLayout.LayoutParams(-1, -2));

        talks = Look.column(this);
        talks.setPadding(edge, 0, edge, Look.dp(this, Look.GAP));
        ScrollView view = new ScrollView(this);
        view.addView(talks);
        all.addView(view, new LinearLayout.LayoutParams(-1, 0, 1));
        // The last thing said stays in sight, with the keyboard too.
        View.OnLayoutChangeListener last = (v, l, t, r, b, ol, ot, or, ob) -> {
            if (b - t != ob - ot) view.post(() -> view.scrollTo(0, talks.getHeight()));
        };
        view.addOnLayoutChangeListener(last);
        talks.addOnLayoutChangeListener(last);

        LinearLayout low = Look.column(this);
        low.setBackgroundColor(getColor(R.color.card));
        low.setPadding(edge, 0, edge, Look.dp(this, 10));
        LinearLayout ways = Look.row(this);
        way(ways, "Ça tient", () -> judge("good"));
        way(ways, "Ça ne tient pas", () -> judge("bad"));
        way(ways, "Retirer", () -> act("Retirer", "remove"));
        way(ways, "Annuler le dernier changement",
                () -> act("Annuler le dernier changement", "undo"));
        way(ways, "Tout expliquer", () -> say("Explique-moi comment cette playlist est "
                + "construite, et ses points faibles.", null));
        HorizontalScrollView slide = new HorizontalScrollView(this);
        slide.setHorizontalScrollBarEnabled(false);
        slide.addView(ways);
        Look.add(low, slide, 0);
        state(low);
        writing(low, "Moins de rock, pourquoi celui-là…", () -> {
            String text = words.getText().toString().trim();
            if (!text.isEmpty() || !joined.isEmpty()) say(text, null);
        });
        files();
        if (before != null) words.setText(before.getCharSequence("words"));
        all.addView(low, new LinearLayout.LayoutParams(-1, -2));
        boolean lying = getResources().getConfiguration().orientation
                == Configuration.ORIENTATION_LANDSCAPE;
        all.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> v.post(() -> {
            shown(slide, !lying || !writes()); // the keyboard leaves no room for all
            shown(passage, track != null && (!lying || !writes()));
        }));
    }

    private void way(LinearLayout ways, String words, Runnable then) {
        TextView one = Look.link(this, words, v -> then.run());
        one.setTextSize(14);
        one.setPadding(0, 0, Look.dp(this, 20), 0);
        ways.addView(one);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
    }

    @Override
    protected void onSaveInstanceState(Bundle kept) {
        super.onSaveInstanceState(kept);
        kept.putCharSequence("words", words.getText());
    }

    @Override
    protected void onResume() {
        super.onResume();
        refresh();
        ask();
    }

    @Override
    protected void onPause() {
        super.onPause();
        main.removeCallbacksAndMessages(null);
        asking = false;
    }

    // --- The track spoken of

    private List<Program.Track> around() {
        List<Program.Track> same = new ArrayList<>();
        for (Program.Track one : shown == null ? List.<Program.Track>of() : shown.tracks) {
            if (track != null && Objects.equals(one.playlist, track.playlist)) same.add(one);
        }
        return same;
    }

    private void go(int by) {
        List<Program.Track> same = around();
        int to = same.indexOf(track) + by;
        if (to < 0 || to >= same.size()) return;
        track = same.get(to);
        chosen = true;
        why.setMaxLines(2);
        show();
    }

    private void refresh() {
        main.postDelayed(this::refresh, 1000);
        Program program = HostService.program;
        Program.Track playing = HostService.playing;
        Program.Track before = track;
        if (program != shown) {
            shown = program;
            // The same one in the new program, or where it was.
            track = program == null || before == null ? null
                    : program.same(before);
            if (track == null) chosen = false;
        }
        if (!chosen && playing != null) track = playing;
        if (track == null && program != null && !program.tracks.isEmpty()) {
            track = program.tracks.get(0);
        }
        String asked = getIntent().getStringExtra(PlaylistActivity.KEY);
        if (asked != null && program != null) { // from the page of a playlist
            getIntent().removeExtra(PlaylistActivity.KEY);
            if (track == null || !asked.equals(track.playlist)) {
                for (Program.Track one : program.tracks) {
                    if (!asked.equals(one.playlist)) continue;
                    track = one;
                    chosen = true;
                    break;
                }
            }
        }
        if (track != before || place.length() == 0) show();
    }

    private void show() {
        passage.setVisibility(track == null ? View.GONE : View.VISIBLE);
        if (track == null) return;
        List<Program.Track> same = around();
        int number = same.indexOf(track) + 1;
        Program.Playlist home = shown.home(track);
        Look.say(title, (track.title == null ? "" : track.title)
                + (track.artist == null ? "" : " – " + track.artist));
        Look.say(place, (track == HostService.playing ? "En ce moment, titre " : "Titre ")
                + number + " sur " + same.size()
                + (home == null ? "" : ", " + home.name));
        boolean known = track.why != null && !track.why.isEmpty();
        Look.say(why, (known ? track.why : number <= 1 ? "C'est le premier titre."
                : "Aucun lien connu avec le titre d'avant.")
                + (track.text == null || track.text.isEmpty() ? ""
                : "\n" + HostService.name(this) + " en dit : " + track.text));
    }

    // --- What is said

    private void judge(String verdict) {
        try {
            say("good".equals(verdict) ? "Ça tient" : "Ça ne tient pas", new JSONObject()
                    .put("do", "judge").put("track", Talk.THIS).put("verdict", verdict));
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private void act(String text, String what) {
        try {
            say(text, new JSONObject().put("do", what).put("track", Talk.THIS));
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private void say(String text, JSONObject action) {
        if (asking) return; // pressed twice
        JSONArray sent = new JSONArray();
        try {
            if (action == null) sent = written();
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
        asking = true;
        Program.Track about = track;
        JSONArray files = sent;
        Look.say(state, "Envoi…");
        web.execute(() -> {
            boolean said = false;
            try {
                Talk.say(this, text, about == null ? "" : about.playlist,
                        about == null ? "" : about.uri,
                        action == null ? null : new JSONArray().put(action), files);
                said = true;
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not said: " + error);
            }
            boolean gone = said;
            back(() -> {
                asking = false;
                Look.say(state, gone ? "" : AWAY);
                if (gone && action == null) {
                    if (text.equals(words.getText().toString().trim())) words.setText("");
                    joined = new ArrayList<>();
                    files();
                    hideKeyboard();
                }
                main.removeCallbacks(asked);
                ask();
            });
        });
    }

    private final Runnable asked = this::ask;

    /** Read the answers: often while one is waited for, for they come one by one. */
    private void ask() {
        web.execute(() -> {
            Talk.Last last = null;
            try {
                last = Talk.last(this);
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "no talks: " + error);
            }
            Talk.Last found = last;
            back(() -> {
                if (found != null) list(found);
                main.removeCallbacks(asked);
                main.postDelayed(asked, waited ? 1500 : 6000);
            });
        });
    }

    private void list(Talk.Last last) {
        waited = false;
        StringBuilder now = new StringBuilder();
        for (Talk one : last.talks) {
            waited |= one.waited();
            now.append(one.number).append(one.state).append(one.all()).append('\n');
        }
        // The playlist changed, or the host has new things to say.
        if (HostService.program == null || last.madeAt != HostService.program.madeAt) {
            startForegroundService(new Intent(this, HostService.class));
        }
        if (now.toString().equals(seen)) return;
        seen = now.toString();
        talks.removeAllViews();
        for (Talk one : last.talks) said(talks, one, R.color.card);
    }
}
