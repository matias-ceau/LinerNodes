package fr.matiasceau.linernodes;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

/** The page of a playlist: what it is, and its tracks on their thread. */
public final class PlaylistActivity extends Activity {
    static final String KEY = "playlist";
    private String unfolded = ""; // the track whose reason is shown

    @Override
    protected void onResume() {
        super.onResume();
        Shelf.One one = Shelf.find(getIntent().getStringExtra(KEY));
        if (one == null) finish(); // it is gone since
        else fill(one);
    }

    private void fill(Shelf.One one) {
        setTitle(one.name);
        LinearLayout all = Look.screen(this);
        LinearLayout head = Look.row(this);
        head.setGravity(Gravity.TOP);
        int side = Look.dp(this, 112);
        head.addView(new Sleeve(this, one.name, one.cover, one.spotify()),
                new LinearLayout.LayoutParams(side, side));
        LinearLayout words = Look.column(this);
        words.setPadding(Look.dp(this, 16), 0, 0, 0);
        Look.add(words, Look.title(this, one.name), 0);
        Look.add(words, Look.small(this, one.source()
                + (one.seconds > 0 ? ", " + length(one.seconds) : "")), 6);
        String dates = Shelf.dates(one.cover);
        if (!dates.isEmpty()) Look.add(words, Look.small(this, dates), 0);
        head.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        Look.add(all, head, 0);
        LinearLayout controls = Look.row(this);
        Look.share(controls, Look.primary(this, one.spotify() ? "Écouter dans Spotify"
                : "Écouter", v -> Shelf.play(this, one)));
        if (one.spotify()) {
            Look.share(controls, Look.secondary(this, "En parler", v -> startActivity(
                    new Intent(this, TalkActivity.class).putExtra(KEY, one.key))));
        }
        Look.add(all, controls, 20);
        String told = one.cover.description.isEmpty() ? one.cover.summary
                : one.cover.description;
        if (!told.isEmpty()) Look.add(all, Look.voice(this, told), 20);
        LinearLayout thread = Look.add(all, Look.column(this), 20);
        if (one.spotify()) spotify(thread, one);
        else files(thread, one.radio);
    }

    private void spotify(LinearLayout thread, Shelf.One one) {
        int number = 0;
        for (Program.Track track : HostService.program.tracks) {
            if (!one.key.equals(track.playlist)) continue;
            boolean first = number++ == 0;
            if (track.voice != null) {
                track(thread, "h" + number, HostService.NAME, track.text, true, first, false, null);
            }
            track(thread, "t" + number, track.title + " – " + track.artist, track.why, false,
                    first && track.voice == null, number == one.tracks, null);
        }
    }

    private void files(LinearLayout thread, Radio radio) {
        int last = radio.items.size() - 1;
        for (int i = 0; i <= last; i++) {
            Radio.Item item = radio.items.get(i);
            int at = i;
            track(thread, "" + i, item.host ? HostService.NAME : item.title + " – " + item.artist,
                    item.host ? item.title : item.why, item.host, i == 0, i == last,
                    v -> Shelf.play(this, radio, at));
        }
    }

    /** A press shows why it is there. */
    private void track(LinearLayout thread, String key, String name, String why, boolean host,
            boolean first, boolean last, View.OnClickListener play) {
        LinearLayout one = Look.row(this);
        one.addView(new Node(this, host, first, last),
                new LinearLayout.LayoutParams(Look.dp(this, 32), -1));
        LinearLayout words = Look.column(this);
        int inside = Look.dp(this, 10);
        words.setPadding(inside, inside, 0, inside);
        Look.add(words, host ? Look.voice(this, name) : Look.body(this, name), 0);
        LinearLayout more = Look.add(words, Look.column(this), 0);
        if (why != null && !why.isEmpty()) {
            TextView said = host ? Look.voice(this, why) : Look.small(this, why);
            Look.add(more, said, 4);
        }
        if (play != null) {
            Look.add(more, Look.secondary(this, "Écouter à partir d'ici", play), 10);
        }
        more.setVisibility(key.equals(unfolded) ? View.VISIBLE : View.GONE);
        one.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        one.setMinimumHeight(Look.dp(this, 48));
        if (more.getChildCount() > 0) {
            one.setOnClickListener(v -> {
                boolean opens = more.getVisibility() == View.GONE;
                more.setVisibility(opens ? View.VISIBLE : View.GONE);
                if (opens) unfolded = key;
            });
        }
        thread.addView(one);
    }

    private static String length(int seconds) {
        int minutes = Math.round(seconds / 60f);
        return minutes < 60 ? minutes + " min"
                : minutes / 60 + " h " + (minutes % 60 < 10 ? "0" : "") + minutes % 60;
    }
}
