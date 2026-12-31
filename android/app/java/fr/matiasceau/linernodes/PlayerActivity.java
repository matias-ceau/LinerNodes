package fr.matiasceau.linernodes;

import android.app.Activity;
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
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** What plays, why, and what comes next. */
public final class PlayerActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final List<TextView> lines = new ArrayList<>();
    private final List<Node> nodes = new ArrayList<>();
    private ImageView cover;
    private TextView from, title, artist, why, state, time, end;
    private ImageButton toggle;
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
        why = Look.add(all, Look.voice(this, ""), 10);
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
        controls.addView(Look.disc(this, 64, R.drawable.previous, "Titre précédent", false,
                v -> ask(PlayerService.BACK)));
        toggle = Look.disc(this, 80, R.drawable.pause, "Pause", true,
                v -> ask(PlayerService.TOGGLE));
        LinearLayout.LayoutParams middle = (LinearLayout.LayoutParams) toggle.getLayoutParams();
        middle.setMargins(Look.dp(this, 20), 0, Look.dp(this, 20), 0);
        controls.addView(toggle);
        controls.addView(Look.disc(this, 64, R.drawable.next, "Titre suivant", false,
                v -> ask(PlayerService.NEXT)));
        opinions = Look.row(this);
        Look.picture(Look.share(opinions, Look.secondary(this, "J'aime",
                v -> ask(PlayerService.LIKE))), R.drawable.like);
        Look.picture(Look.share(opinions, Look.secondary(this, "Plus jamais",
                v -> ask(PlayerService.BAN))), R.drawable.ban);
        Look.add(all, place, 8);
        Look.add(all, times, 0);
        Look.add(all, controls, 4);
        Look.add(all, opinions, 20);
        list = Look.add(all, Look.column(this), 24);
        played = new View[] {cover, place, times, controls, opinions};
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
            Look.say(title, "Rien ne joue");
            for (TextView one : new TextView[] {from, artist, why, state}) Look.say(one, "");
            return;
        }
        if (radio != shown) fill(radio);
        setTitle(radio.name);
        Look.say(from, radio.name);
        Look.say(title, item.host ? HostService.name(this) : item.title);
        Look.say(artist, item.host ? "" : item.artist);
        Look.say(why, item.host ? item.title : item.why);
        Look.say(state, !PlayerService.status.isEmpty() ? PlayerService.status
                : service.loading() ? "Chargement…" : "");
        cover.setImageBitmap(service.cover());
        cover.setVisibility(service.cover() == null ? View.GONE : View.VISIBLE);
        opinions.setVisibility(item.host ? View.INVISIBLE : View.VISIBLE);
        toggle.setImageResource(service.playing() ? R.drawable.pause : R.drawable.play);
        toggle.setContentDescription(service.playing() ? "Pause" : "Lecture");
        if (!held) {
            place.setMax(service.duration());
            place.setProgress(service.position());
            Look.say(time, clock(service.position()));
            Look.say(end, clock(service.duration()));
        }
        for (int i = 0; i < lines.size(); i++) {
            boolean now = i == PlayerService.index;
            nodes.get(i).now(now);
            lines.get(i).setTypeface(radio.items.get(i).host ? Typeface.SERIF : Typeface.DEFAULT,
                    now ? Typeface.BOLD : Typeface.NORMAL);
            ((View) lines.get(i).getParent()).setSelected(now);
        }
    }

    /** The thread that links the tracks, and the host between them. */
    private void fill(Radio radio) {
        shown = radio;
        list.removeAllViews();
        lines.clear();
        nodes.clear();
        for (int i = 0; i < radio.items.size(); i++) {
            Radio.Item item = radio.items.get(i);
            LinearLayout one = Look.row(this);
            Node node = new Node(this, item.host, i == 0, i == radio.items.size() - 1);
            one.addView(node, new LinearLayout.LayoutParams(Look.dp(this, 32), -1));
            TextView line = item.host ? Look.voice(this, HostService.name(this))
                    : Look.body(this, item.title + " – " + item.artist);
            line.setPadding(Look.dp(this, 10), Look.dp(this, 10), 0, Look.dp(this, 10));
            one.addView(line, new LinearLayout.LayoutParams(0, -2, 1));
            one.setMinimumHeight(Look.dp(this, 48));
            int at = i;
            one.setOnClickListener(v -> startForegroundService(asked(PlayerService.PLAY)
                    .putExtra("radio", radio.id).putExtra("index", at)));
            nodes.add(node);
            lines.add(line);
            list.addView(one);
        }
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
