package fr.matiasceau.linernodes;

import android.content.Intent;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;
import java.io.IOException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** What plays, why, and what comes next. */
public final class PlayerActivity extends Sized {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final List<TextView> lines = new ArrayList<>();
    private final List<Node> nodes = new ArrayList<>();
    private final List<Integer> places = new ArrayList<>(); // of each line in the radio
    private ImageView cover;
    private TextView from, title, artist, why, state, time, end, wish;
    private ImageButton toggle;
    private Bubble bubble;
    private Marking marking;
    private Radio.Item marked; // the track that both are about
    private String said = ""; // by the host, of it
    private View backAlbum, nextAlbum, back, next;
    private Boolean onAir; // whether the controls are those of a radio
    private LinearLayout opinions, list;
    private SeekBar place;
    private Radio shown;
    private View[] played; // there only when something plays
    private boolean held; // a finger is on the bar

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        LinearLayout all = Look.screen(this);
        from = Look.add(all, Look.small(this, ""), 0);
        cover = new ImageView(this);
        cover.setAdjustViewBounds(true);
        Look.ground(cover, R.color.card);
        cover.setClipToOutline(true);
        Look.add(all, cover, Look.GAP);
        title = Look.add(all, Look.title(this, ""), 20);
        artist = Look.add(all, Look.body(this, ""), 2);
        why = Look.add(all, Look.small(this, ""), 10);
        bubble = Look.add(all, new Bubble(this, new HashSet<>(), ""), Look.GAP);
        wish = Look.add(all, Look.link(this, "", v -> retell()), 0);
        state = Look.add(all, Look.body(this, ""), 10);
        time = Look.small(this, "");
        end = Look.small(this, "");
        end.setGravity(Gravity.END);
        place = new SeekBar(this);
        place.setContentDescription("Position dans le titre");
        place.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar bar, int to, boolean byHand) {
                if (byHand) time.setText(clock(to));
            }

            @Override
            public void onStartTrackingTouch(SeekBar bar) {
                held = true;
            }

            @Override
            public void onStopTrackingTouch(SeekBar bar) {
                held = false;
                startService(asked(PlayerService.SEEK).putExtra("place", bar.getProgress()));
            }
        });
        place.setMinimumHeight(Look.dp(this, 48));
        place.setPadding(Look.dp(this, 8), 0, Look.dp(this, 8), 0);
        LinearLayout times = Look.row(this);
        Look.share(times, time);
        Look.share(times, end);
        LinearLayout controls = Look.row(this);
        controls.setGravity(Gravity.CENTER);
        backAlbum = Look.disc(this, 48, R.drawable.previous_album, "Album précédent", false,
                v -> ask(PlayerService.BACK_ALBUM));
        nextAlbum = Look.disc(this, 48, R.drawable.next_album, "Album suivant", false,
                v -> ask(PlayerService.NEXT_ALBUM));
        controls.addView(backAlbum);
        back = Look.disc(this, 60, R.drawable.previous, "Titre précédent", false,
                v -> ask(PlayerService.BACK));
        controls.addView(back);
        toggle = Look.disc(this, 80, R.drawable.pause, "Pause", true,
                v -> ask(PlayerService.TOGGLE));
        LinearLayout.LayoutParams middle = (LinearLayout.LayoutParams) toggle.getLayoutParams();
        middle.setMargins(Look.dp(this, 8), 0, Look.dp(this, 8), 0);
        controls.addView(toggle);
        next = Look.disc(this, 60, R.drawable.next, "Titre suivant", false,
                v -> ask(PlayerService.NEXT));
        controls.addView(next);
        controls.addView(nextAlbum);
        opinions = Look.column(this);
        Look.add(all, place, 8);
        Look.add(all, times, 0);
        Look.add(all, controls, 4);
        Look.add(all, opinions, 20);
        list = Look.add(all, Look.column(this), 24);
        played = new View[] {cover, place, times, controls, opinions, bubble, wish};
    }

    @Override
    protected void onResume() {
        super.onResume();
        refresh();
    }

    @Override
    protected void onPause() {
        super.onPause();
        main.removeCallbacksAndMessages(null);
    }

    private void refresh() {
        PlayerService service = PlayerService.running;
        Radio radio = PlayerService.radio;
        Radio.Item item = PlayerService.current();
        main.postDelayed(this::refresh, 500);
        boolean plays = service != null && item != null;
        for (View one : played) one.setVisibility(plays ? View.VISIBLE : View.GONE);
        if (!plays) {
            boolean waits = service != null && !PlayerService.status.isEmpty();
            Look.say(title, waits ? service.tuned() : "Rien ne joue");
            for (TextView one : new TextView[] {from, artist, why}) Look.say(one, "");
            Look.say(state, waits ? PlayerService.status : "");
            return;
        }
        if (radio != shown) fill(radio);
        setTitle(radio.name);
        Look.say(from, radio.name);
        int at = radio.track(PlayerService.index);
        Radio.Item track = radio.items.get(at);
        Look.say(title, track.title);
        Look.say(artist, track.artist + (track.album.isEmpty() ? "" : "\n" + track.album));
        Look.say(why, track.why);
        // Who joins a record in the middle of it still reads what was said of it.
        boolean late = radio.presented != null && radio.said(at).isEmpty();
        about(radio, track, late ? radio.presented.text : radio.said(at), item.host);
        Look.say(state, !PlayerService.status.isEmpty() ? PlayerService.status
                : service.loading() ? "Chargement…" : "");
        cover.setImageBitmap(service.cover());
        cover.setVisibility(service.cover() == null ? View.GONE : View.VISIBLE);
        boolean live = radio.live();
        if (onAir == null || onAir != live) {
            onAir = live;
            // It only shows where the air is.
            place.setOnTouchListener(live ? (v, touch) -> true : null);
            place.setFocusable(!live);
            place.setSplitTrack(!live);
            place.getThumb().mutate().setAlpha(live ? 0 : 255);
            back.setVisibility(live ? View.GONE : View.VISIBLE);
            next.setVisibility(live ? View.GONE : View.VISIBLE);
        }
        boolean albums = !live && Albums.some(radio.albums());
        backAlbum.setVisibility(albums ? View.VISIBLE : View.GONE);
        nextAlbum.setVisibility(albums ? View.VISIBLE : View.GONE);
        toggle.setImageResource(!service.playing() ? R.drawable.play
                : live ? R.drawable.stop : R.drawable.pause);
        toggle.setContentDescription(!service.playing() ? live ? "Écouter" : "Lecture"
                : live ? "Éteindre" : "Pause");
        if (!held) {
            place.setMax(service.duration());
            place.setProgress(service.position());
            Look.say(time, clock(service.position()));
            Look.say(end, clock(service.duration()));
        }
        for (int i = 0; i < lines.size(); i++) {
            boolean now = places.get(i) == at;
            nodes.get(i).now(now);
            lines.get(i).setTypeface(Typeface.DEFAULT, now ? Typeface.BOLD : Typeface.NORMAL);
            ((View) lines.get(i).getParent()).setSelected(now);
        }
    }

    /** The thread that links the tracks, and the host between them. */
    private void fill(Radio radio) {
        shown = radio;
        list.removeAllViews();
        lines.clear();
        nodes.clear();
        places.clear();
        boolean albums = Albums.some(radio.albums());
        List<Albums.Block> blocks = Albums.blocks(radio.albums());
        for (int i = 0; i < radio.items.size(); i++) {
            Radio.Item item = radio.items.get(i);
            for (Albums.Block block : blocks) {
                if (!albums || block.from() != i || !block.whole()) continue;
                Look.add(list, Look.name(this, block.album()), i == 0 ? 0 : 20);
            }
            if (item.host) continue; // told by the colour of the track
            int from = radio.opening(i);
            LinearLayout one = Look.row(this);
            Node node = new Node(this, from < i, lines.isEmpty(), i == radio.items.size() - 1);
            one.addView(node, new LinearLayout.LayoutParams(Look.dp(this, 32), -1));
            TextView line = Look.body(this, item.title + " – " + item.artist);
            line.setPadding(Look.dp(this, 10), Look.dp(this, 10), 0, Look.dp(this, 10));
            one.addView(line, new LinearLayout.LayoutParams(0, -2, 1));
            one.setMinimumHeight(Look.dp(this, 48));
            one.setOnClickListener(v -> startForegroundService(asked(PlayerService.PLAY)
                    .putExtra("radio", radio.id).putExtra("index", from)));
            if (radio.live()) one.setOnClickListener(null); // it is not chosen, it passes
            places.add(i);
            nodes.add(node);
            lines.add(line);
            list.addView(one);
        }
    }

    /** What is said and thought of the track that plays. */
    private void about(Radio radio, Radio.Item track, String text, boolean speaks) {
        if (track != marked) {
            opinions.removeAllViews();
            marking = Look.add(opinions, new Marking(this, track.id, track.title, track.marks,
                    this::ask), 0);
        }
        if (track != marked || !text.equals(said)) {
            bubble.noWay();
            int at = radio.items.indexOf(track);
            List<String> voices = new ArrayList<>();
            for (int i = radio.opening(at); i < at; i++) {
                voices.add("/sounds/" + radio.items.get(i).id);
            }
            if (voices.isEmpty() && radio.presented != null) {
                voices.add("/sounds/" + radio.presented.id);
            }
            bubble.way("Réécouter", () -> Voice.play(this, voices));
            if (!radio.live()) bubble.way("Renouveler", this::retell);
            marked = track;
            said = text;
        }
        marking.show();
        bubble.say(HostService.name(this) + (speaks ? " parle" : ""), text);
        bubble.setVisibility(text.isEmpty() ? View.GONE : View.VISIBLE);
        Look.say(wish, "Demander à " + HostService.name(this) + " d'en parler");
        wish.setVisibility(text.isEmpty() && !radio.live() ? View.VISIBLE : View.GONE);
    }

    /** The host records something else about this track, or a first word. */
    private void retell() {
        Radio radio = shown;
        Radio.Item track = marked;
        android.content.Context app = getApplicationContext();
        String name = HostService.name(this);
        new Thread(() -> {
            String told = name + " s'y met : c'est prêt dans une minute ou deux.";
            try {
                Talk.say(app, "Un mot sur « " + track.title + " »", radio.id, track.id,
                        new JSONArray().put(new JSONObject().put("do", "retell")
                                .put("track", Talk.THIS)), new JSONArray());
            } catch (IOException | JSONException | IllegalArgumentException error) {
                told = Asking.AWAY;
            }
            String line = told;
            main.post(() -> Toast.makeText(app, line, Toast.LENGTH_LONG).show());
        }).start();
    }

    private static String clock(int now) {
        return String.format(Locale.ROOT, "%d:%02d", now / 60000, now / 1000 % 60);
    }

    private void ask(String action) {
        if (PlayerService.running != null) startService(asked(action));
    }

    private Intent asked(String action) {
        return new Intent(this, PlayerService.class).setAction(action);
    }
}
