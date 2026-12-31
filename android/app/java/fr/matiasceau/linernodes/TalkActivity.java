package fr.matiasceau.linernodes;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.text.TextUtils;
import android.util.Log;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONException;
import org.json.JSONObject;

/** Why each track is there, what one thinks of it, and anything else to say to the radio. */
public final class TalkActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private ExecutorService web;
    private TextView place, title, artist, why, host, state;
    private LinearLayout passage, talks;
    private EditText words;
    private Program shown;
    private Program.Track track; // the one spoken of
    private boolean chosen; // by hand: it no longer follows what plays
    private String seen = ""; // of the talks on the screen
    private boolean waited, asking;

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        web = Executors.newSingleThreadExecutor();
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_HIDDEN);
        LinearLayout all = Look.screen(this);
        Look.add(all, Look.title(this, "Parler à la radio"), 0);

        passage = Look.add(all, Look.card(this), Look.EDGE);
        LinearLayout head = Look.row(this);
        place = Look.small(this, "");
        head.addView(place, new LinearLayout.LayoutParams(0, -2, 1));
        head.addView(Look.disc(this, 48, R.drawable.before, "Titre d'avant dans la playlist",
                false, v -> go(-1)));
        head.addView(Look.disc(this, 48, R.drawable.after, "Titre d'après dans la playlist",
                false, v -> go(1)));
        Look.add(passage, head, 0);
        title = Look.add(passage, Look.name(this, ""), 0);
        artist = Look.add(passage, Look.body(this, ""), 0);
        why = Look.add(passage, Look.voice(this, ""), Look.GAP);
        host = Look.add(passage, Look.small(this, ""), Look.GAP);
        host.setMaxLines(3);
        host.setEllipsize(TextUtils.TruncateAt.END);
        host.setMinHeight(Look.dp(this, 48));
        host.setOnClickListener(v ->
                host.setMaxLines(host.getMaxLines() == 3 ? Integer.MAX_VALUE : 3));
        LinearLayout verdict = Look.row(this);
        Look.share(verdict, Look.secondary(this, "Ça tient", v -> judge("good")));
        Look.share(verdict, Look.secondary(this, "Ça ne tient pas", v -> judge("bad")));
        Look.add(passage, verdict, Look.GAP);
        LinearLayout change = Look.row(this);
        Look.share(change, Look.secondary(this, "Retirer", v -> act("Retirer", "remove")));
        Look.share(change, Look.secondary(this, "Tout expliquer", v -> say(
                "Explique-moi comment cette playlist est construite, et ses points faibles.",
                null)));
        Look.add(passage, change, Look.GAP);

        words = new EditText(this);
        words.setHint("Moins de rock, un titre précis, pourquoi celui-là, une autre playlist…");
        words.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE
                | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        words.setMinLines(2);
        words.setMaxLines(6);
        words.setTextColor(getColor(R.color.ink));
        words.setHintTextColor(getColor(R.color.ink_soft));
        Look.add(all, words, Look.EDGE);
        if (before != null) words.setText(before.getCharSequence("words"));
        LinearLayout send = Look.row(this);
        Look.share(send, Look.secondary(this, "Annuler le dernier changement",
                v -> act("Annuler le dernier changement", "undo")));
        Button tell = Look.primary(this, "Dire", v -> {
            String text = words.getText().toString().trim();
            if (!text.isEmpty()) say(text, null);
        });
        Look.share(send, tell);
        Look.add(all, send, Look.GAP);
        // The keyboard takes half of the screen: what is written stays above it, with its button.
        ((View) all.getParent()).addOnLayoutChangeListener((view, l, t, r, b, ol, ot, or, ob) ->
                view.post(() -> {
                    WindowInsets now = view.getRootWindowInsets();
                    if (!words.hasFocus() || now == null
                            || !now.isVisible(WindowInsets.Type.ime())) return;
                    int[] at = new int[2], from = new int[2];
                    send.getLocationInWindow(at);
                    view.getLocationInWindow(from);
                    // The way of the system does not count the room left for the keyboard.
                    int under = at[1] + send.getHeight() + Look.dp(this, Look.GAP)
                            - from[1] - view.getHeight() + now.getInsets(
                            WindowInsets.Type.ime()).bottom;
                    if (under > 0) view.scrollBy(0, under);
                }));
        state = Look.add(all, Look.body(this, ""), Look.GAP);
        talks = Look.add(all, Look.column(this), Look.GAP);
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
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        web.shutdownNow();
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
        host.setMaxLines(3);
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
        Look.say(place, (track == HostService.playing ? "En ce moment, " : "")
                + "titre " + number + " sur " + same.size()
                + (home == null ? "" : "\n" + home.name));
        Look.say(title, track.title == null ? "" : track.title);
        Look.say(artist, track.artist == null ? "" : track.artist);
        boolean known = track.why != null && !track.why.isEmpty();
        Look.say(why, known ? "Pourquoi ici : " + track.why : number <= 1
                ? "C'est le premier titre."
                : "Aucun lien connu avec le titre d'avant.");
        Look.say(host, track.text == null || track.text.isEmpty() ? ""
                : HostService.name(this) + " en dit : " + track.text);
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
        asking = true;
        Program.Track about = track;
        Look.say(state, "Envoi…");
        web.execute(() -> {
            String said;
            try {
                Talk.say(this, text, about, action);
                said = "";
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not said: " + error);
                said = "Non transmis : la radio ne répond pas. Tailscale est-il activé ?";
            }
            String result = said;
            main.post(() -> {
                asking = false;
                Look.say(state, result);
                if (result.isEmpty() && action == null
                        && text.equals(words.getText().toString().trim())) {
                    words.setText("");
                    getSystemService(InputMethodManager.class)
                            .hideSoftInputFromWindow(words.getWindowToken(), 0);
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
            main.post(() -> {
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
        for (int i = last.talks.size() - 1; i >= 0; i--) {
            Talk one = last.talks.get(i);
            LinearLayout card = Look.add(talks, Look.card(this), Look.GAP);
            if (!one.about.isEmpty()) {
                Look.add(card, Look.small(this, "À propos de « " + one.about + " »"), 0);
            }
            Look.add(card, Look.name(this, one.asked), 0);
            if (!one.answer.isEmpty()) Look.add(card, Look.voice(this, one.answer), Look.GAP);
            for (String line : one.done) {
                TextView made = Look.add(card, Look.body(this, line), 6);
                android.text.util.Linkify.addLinks(made, android.text.util.Linkify.WEB_URLS);
            }
            if (one.waited()) {
                TextView wait = Look.add(card, Look.small(this, one.state.equals("working")
                        ? "En cours, quelques minutes…" : "La radio réfléchit…"), Look.GAP);
                wait.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            }
        }
    }
}
