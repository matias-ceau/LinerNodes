package fr.matiasceau.linernodes;

import android.Manifest;
import android.app.AlertDialog;
import android.content.ComponentName;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.TextUtils;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.Switch;
import android.widget.TextView;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONException;
import org.json.JSONObject;

/** What is on now, and what to go on with. */
public final class MainActivity extends Sized {
    private static final int LAST = 4, FEW = 6; // playlists on each shelf

    private final Handler main = new Handler(Looper.getMainLooper());
    private LinearLayout host, live, shelves, step, grey, albums;
    private TextView title, state;
    private ImageButton talk;
    private final Map<String, Tile> tiles = new HashMap<>();
    private long until; // when what is on the air ends, by the clock of this phone
    private boolean asking;
    private Switch there; // the host, or nobody
    private Program listed;
    private List<Radio> shown;

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        LinearLayout all = Look.screen(this);
        all.setClipChildren(false); // the shelves go to the edges
        ((ViewGroup) all.getParent()).setClipChildren(false);
        LinearLayout head = Look.row(this);
        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.logo);
        logo.setImageTintList(getColorStateList(R.color.ink));
        head.addView(logo, new LinearLayout.LayoutParams(Look.dp(this, 32), Look.dp(this, 32)));
        TextView name = Look.title(this, "LinerNodes");
        name.setPadding(Look.dp(this, 10), 0, 0, 0);
        head.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
        head.addView(Look.disc(this, 48, R.drawable.settings, "Réglages", false,
                v -> startActivity(new Intent(this, SettingsActivity.class))));
        Look.add(all, head, 0);
        host = Look.add(all, host(), 16);
        live = Look.add(all, Look.row(this), Look.GAP);
        for (String station : Radio.AIR) {
            Tile made = new Tile(this, station);
            tiles.put(station, made);
            Look.share(live, made);
        }
        shelves = Look.add(all, Look.column(this), 0);
        shelves.setClipChildren(false);
        Look.tabs(this, 0, R.color.card, R.color.ink, R.color.ink_soft);
        requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, 1);
        if (before == null) opened(getIntent());
    }

    /** One line for the host: their name, what they do, a word to say to them, on or off. */
    private LinearLayout host() {
        LinearLayout card = Look.column(this);
        Look.ground(card, R.color.card);
        card.setPadding(Look.dp(this, 14), Look.dp(this, 4), Look.dp(this, 10), Look.dp(this, 4));
        LinearLayout line = Look.add(card, Look.row(this), 0);
        LinearLayout words = Look.column(this);
        words.setPadding(0, Look.dp(this, 6), 0, Look.dp(this, 6));
        title = Look.add(words, Look.name(this, ""), 0);
        state = Look.add(words, Look.small(this, ""), 0);
        line.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        talk = Look.disc(this, 48, R.drawable.talk, "", false,
                v -> startActivity(new Intent(this, TalkActivity.class)));
        line.addView(talk);
        there = Look.toggle(this, "", v -> {
            if (HostService.running) stopService(new Intent(this, HostService.class));
            else start("");
            main.removeCallbacksAndMessages(null);
            main.postDelayed(this::refresh, 300); // not before it is done, or it would jump back
        });
        line.addView(there);
        step = Look.add(card, Look.column(this), 0);
        Look.add(step, Look.body(this, "L'app doit voir quel titre joue le "
                + "téléphone, et Android range ce droit dans l'accès aux notifications. "
                + "Elle n'en lit aucune."), 6);
        Look.add(step, Look.primary(this, "Autoriser l'accès", v -> startActivity(new Intent(
                Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS).putExtra(
                Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
                new ComponentName(this, Ears.class).flattenToString()))), 16);
        Look.add(step, Look.secondary(this, "L'interrupteur est grisé ?",
                v -> grey.setVisibility(grey.getVisibility() == View.GONE
                        ? View.VISIBLE : View.GONE)), Look.GAP);
        grey = Look.add(step, Look.column(this), 0);
        grey.setVisibility(View.GONE);
        Look.add(grey, Look.body(this, "Dans les infos de l'appli, ouvrez le menu ⋮ en haut à "
                + "droite et choisissez « Autoriser les paramètres restreints ». Puis revenez "
                + "autoriser l'accès."), Look.GAP);
        Look.add(grey, Look.secondary(this, "Ouvrir les infos de l'appli", v -> startActivity(
                new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.fromParts("package", getPackageName(), null)))), Look.GAP);
        albums = Look.add(card, Look.row(this), 0);
        TextView back = Look.link(this, "◂ Album", v -> start(HostService.BACK_ALBUM));
        back.setContentDescription("Album précédent");
        TextView next = Look.link(this, "Album ▸", v -> start(HostService.NEXT_ALBUM));
        next.setContentDescription("Album suivant");
        next.setPadding(Look.dp(this, 24), 0, 0, 0);
        albums.addView(back);
        albums.addView(next);
        return card;
    }

    /** What is on the air. Asked only while this screen is shown, and once for each track. */
    private void onAir() {
        if (asking || HostService.kept(this).getString("server", "").isEmpty()) return;
        asking = true;
        new Thread(() -> {
            long ends = System.currentTimeMillis() + 10 * 60_000;
            for (String station : Radio.AIR) {
                try {
                    JSONObject said = new JSONObject(new String(Home.ask(this,
                            "/" + station + ".json", null, 60_000), StandardCharsets.UTF_8));
                    Radio now = Radio.live(said);
                    if (now.items.isEmpty()) continue;
                    Radio.Item one = now.items.get(now.track(0));
                    long left = one.startsAt + one.seconds - now.items.get(0).startsAt
                            - said.getInt("position");
                    ends = Math.min(ends, System.currentTimeMillis() + 1000 * Math.max(5, left + 1));
                    runOnUiThread(() -> tiles.get(station).plays(one));
                } catch (IOException | JSONException | IllegalArgumentException away) {
                    Log.i(HostService.TAG, "nothing on the air: " + away);
                    ends = Math.min(ends, System.currentTimeMillis() + 60_000);
                }
            }
            long then = ends;
            runOnUiThread(() -> {
                until = then;
                asking = false;
            });
        }).start();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        opened(intent);
    }

    /** From the page of the radio, which gives its address. */
    private void opened(Intent intent) {
        Uri link = intent.getData();
        String asked = link == null ? null : link.getQueryParameter("server");
        String known = HostService.kept(this).getString("server", "");
        if (asked == null || asked.equals(known) || !asked.matches("https?://[\\w.:-]+")) {
            if (!known.isEmpty()) start("");
        } else if (known.isEmpty()) {
            use(asked);
        } else {
            new AlertDialog.Builder(this).setMessage("Changer de radio pour " + asked + " ?")
                    .setPositiveButton("Changer", (d, w) -> use(asked))
                    .setNegativeButton("Annuler", null).show();
        }
    }

    private void use(String server) {
        HostService.kept(this).edit().putString("server", server).apply();
        start("");
        new Thread(() -> PlayerService.refresh(this)).start();
    }

    private void start(String action) {
        startForegroundService(new Intent(this, HostService.class).setAction(action));
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (HostService.running) start(""); // back from the settings, or something is new
        new Thread(() -> PlayerService.refresh(this)).start();
        onAir();
        list(); // what was played since comes first
        refresh();
    }

    /** The playlists to go on with, then those that were left aside. All are in their own tab. */
    private void list() {
        listed = HostService.program;
        shown = PlayerService.radios;
        shelves.removeAllViews();
        List<Shelf.One> recent = Shelf.recent(this);
        int some = Math.min(LAST, recent.size());
        shelf("Récentes", recent.subList(0, some));
        List<Shelf.One> others = new ArrayList<>(recent.subList(some, recent.size()));
        Collections.reverse(others);
        shelf("À ressortir", others.subList(0, Math.min(FEW, others.size())));
    }

    private void shelf(String name, List<Shelf.One> some) {
        if (some.isEmpty()) return;
        Look.add(shelves, Look.section(this, name), 24);
        LinearLayout row = new LinearLayout(this);
        int edge = Look.dp(this, Look.EDGE);
        row.setPadding(edge, 0, edge, 0);
        for (Shelf.One one : some) {
            LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(
                    Look.dp(this, 132), -2);
            if (row.getChildCount() > 0) place.leftMargin = Look.dp(this, 14);
            row.addView(playlist(one), place);
        }
        HorizontalScrollView slides = new HorizontalScrollView(this);
        slides.setHorizontalScrollBarEnabled(false);
        slides.addView(row);
        LinearLayout.LayoutParams wide = (LinearLayout.LayoutParams)
                Look.add(shelves, slides, 10).getLayoutParams();
        wide.leftMargin = wide.rightMargin = -edge;
    }

    /** The picture opens the page of the playlist, the disc on it plays it. */
    private View playlist(Shelf.One one) {
        LinearLayout made = Look.column(this);
        View.OnClickListener open = v -> startActivity(new Intent(this, PlaylistActivity.class)
                .putExtra(PlaylistActivity.KEY, one.key));
        made.setOnClickListener(open);
        int side = Look.dp(this, 132);
        FrameLayout picture = new FrameLayout(this);
        picture.addView(new Sleeve(this, one.name, one.cover, one.spotify()),
                new FrameLayout.LayoutParams(side, side));
        picture.addView(Look.disc(this, 48, R.drawable.play, "Écouter " + one.name, true,
                        v -> Shelf.play(this, one)),
                new FrameLayout.LayoutParams(Look.dp(this, 48), Look.dp(this, 48),
                        Gravity.BOTTOM | Gravity.END));
        made.addView(picture);
        TextView name = Look.add(made, Look.name(this, one.name), 8);
        name.setTextSize(16);
        name.setMaxLines(2);
        name.setEllipsize(TextUtils.TruncateAt.END);
        return made;
    }

    @Override
    protected void onPause() {
        super.onPause();
        main.removeCallbacksAndMessages(null);
    }

    private void refresh() {
        boolean linked = !HostService.kept(this).getString("server", "").isEmpty();
        boolean runs = linked && HostService.running;
        boolean asks = runs && !HostService.allowed;
        if (listed != HostService.program || shown != PlayerService.radios) list();
        String name = HostService.name(this), more;
        if (!linked) {
            more = "Ouvrez la page de votre radio sur ce téléphone, puis « Ouvrir l'app ».";
        } else if (!runs) {
            more = "Ne parle pas entre les morceaux";
        } else if (HostService.speaking) {
            more = "Parle en ce moment";
        } else if (asks) {
            more = "Une étape avant de parler entre les morceaux";
        } else if (!HostService.status.isEmpty()) {
            more = HostService.status;
        } else {
            more = HostService.next.isEmpty() ? "Parle entre les morceaux"
                    : "Parlera avant « " + HostService.next + " »";
        }
        Look.say(title, linked ? name : "Relier ce téléphone");
        Look.say(state, more);
        step.setVisibility(asks ? View.VISIBLE : View.GONE);
        talk.setVisibility(linked ? View.VISIBLE : View.GONE);
        talk.setContentDescription("Parler à " + name);
        live.setVisibility(linked ? View.VISIBLE : View.GONE);
        Program program = HostService.program;
        Program.Track playing = HostService.playing;
        albums.setVisibility(runs && program != null && playing != null
                && program.beside(playing, false) != null ? View.VISIBLE : View.GONE);
        there.setVisibility(linked ? View.VISIBLE : View.GONE);
        there.setContentDescription(name + " entre les morceaux");
        there.setChecked(HostService.running);
        if (until > 0 && System.currentTimeMillis() > until) onAir();
        main.postDelayed(this::refresh, 1000);
    }
}
