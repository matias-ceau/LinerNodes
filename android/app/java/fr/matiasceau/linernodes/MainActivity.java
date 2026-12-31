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
import android.util.Log;
import android.view.View;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.Switch;
import android.widget.TextView;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.json.JSONException;
import org.json.JSONObject;

/** The host, and all the playlists. */
public final class MainActivity extends Sized {
    private final Handler main = new Handler(Looper.getMainLooper());
    private LinearLayout all, live, host, choice, lists, step, grey, controls;
    private TextView title, voice, state;
    private final Map<String, TextView> onAir = new HashMap<>();
    private TextView backAlbum, nextAlbum;
    private Switch there; // the host, or nobody
    private Program listed;
    private List<Radio> shown;
    private final Set<String> unfolded = new HashSet<>(); // the playlists whose words are shown
    private Boolean awake; // what the card of the host shows

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        all = Look.screen(this);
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
        host = Look.add(all, host(), Look.EDGE);
        live = Look.add(all, Look.column(this), 0);
        for (String station : Radio.AIR) Look.add(live, live(station), Look.GAP);
        choice = Look.add(all, Look.column(this), 0);
        lists = Look.add(all, Look.column(this), 0);
        Look.tabs(this, 0, R.color.card, R.color.ink, R.color.ink_soft);
        requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, 1);
        if (before == null) opened(getIntent());
    }

    /** What the host does now, and the little there is to set. */
    private LinearLayout host() {
        LinearLayout card = Look.card(this);
        LinearLayout head = Look.add(card, Look.row(this), 0);
        title = Look.section(this, "");
        head.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        there = Look.toggle(this, "L'animateur", v -> {
            if (HostService.running) stopService(new Intent(this, HostService.class));
            else start("");
            main.removeCallbacksAndMessages(null);
            main.postDelayed(this::refresh, 300); // not before it is done, or it would jump back
        });
        head.addView(there);
        voice = Look.add(card, Look.voice(this, ""), 6);
        state = Look.add(card, Look.body(this, ""), 6);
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
        controls = Look.add(card, Look.row(this), 0);
        controls.addView(Look.link(this, "Lui parler",
                v -> startActivity(new Intent(this, TalkActivity.class))));
        backAlbum = Look.link(this, "◂ Album", v -> start(HostService.BACK_ALBUM));
        backAlbum.setContentDescription("Album précédent");
        nextAlbum = Look.link(this, "Album ▸", v -> start(HostService.NEXT_ALBUM));
        nextAlbum.setContentDescription("Album suivant");
        for (TextView one : new TextView[] {backAlbum, nextAlbum}) {
            one.setPadding(Look.dp(this, 24), 0, 0, 0);
            controls.addView(one);
        }
        return card;
    }

    /** The radio that never stops: what is on now, and one press to join it. */
    private LinearLayout live(String station) {
        LinearLayout card = Look.pressed(this, v -> Shelf.tune(this, station));
        LinearLayout words = Look.column(this);
        words.setPadding(Look.dp(this, 6), 0, 0, 0);
        Look.add(words, Look.name(this, Radio.name(station)), 0);
        onAir.put(station, Look.add(words, Look.small(this, Radio.about(station)), 2));
        card.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        card.addView(Look.disc(this, 48, R.drawable.play, "Écouter : " + Radio.name(station), false,
                v -> Shelf.tune(this, station)));
        return card;
    }

    /** Asked only when the app is opened: the radio has nothing to compute meanwhile. */
    private void onAir() {
        new Thread(() -> {
            for (String station : Radio.AIR) {
                try {
                    Radio now = Radio.live(new JSONObject(new String(Home.ask(this,
                            "/" + station + ".json", null, 60_000), StandardCharsets.UTF_8)));
                    if (now.items.isEmpty()) continue;
                    Radio.Item one = now.items.get(now.track(0));
                    String said = "En ce moment : " + (station.equals(Radio.VINYL) ? one.album
                            : one.title) + " – " + one.artist;
                    runOnUiThread(() -> Look.say(onAir.get(station), said));
                } catch (IOException | JSONException | IllegalArgumentException away) {
                    Log.i(HostService.TAG, "nothing on the air: " + away);
                }
            }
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
        refresh();
    }

    /** What to show of the list, and in which order. */
    private void choice(boolean some) {
        choice.removeAllViews();
        if (!some) return;
        LinearLayout filters = Look.add(choice, Look.row(this), 24);
        for (int i = 0; i < Shelf.FILTERS.length; i++) {
            int wanted = i;
            Look.chip(filters, Shelf.FILTERS[i], i == Shelf.filter(this),
                    v -> choose("filter", wanted));
        }
        TextView order = Look.add(choice, Look.link(this, Shelf.SORTS[Shelf.sort(this)] + "  ▾",
                v -> new AlertDialog.Builder(this).setTitle("Ordre de la liste")
                        .setSingleChoiceItems(Shelf.SORTS, Shelf.sort(this), (dialog, which) -> {
                            choose("sort", which);
                            dialog.dismiss();
                        }).show()), 0);
        order.setContentDescription("Ordre : " + Shelf.SORTS[Shelf.sort(this)]);
    }

    private void choose(String what, int which) {
        HostService.kept(this).edit().putInt(what, which).apply();
        list();
    }

    private void list() {
        listed = HostService.program;
        shown = PlayerService.radios;
        lists.removeAllViews();
        choice(!Shelf.all().isEmpty());
        List<Shelf.One> found = Shelf.shown(this);
        for (Shelf.One one : found) Look.add(lists, playlist(one), 10);
        if (found.isEmpty() && choice.getChildCount() > 0) {
            Look.add(lists, Look.body(this, "Aucune playlist ici."), Look.GAP);
        }
    }

    /** The row opens its page, the arrow its summary, and the last button plays it. */
    private View playlist(Shelf.One one) {
        LinearLayout card = Look.pressed(this, v -> startActivity(new Intent(this,
                PlaylistActivity.class).putExtra(PlaylistActivity.KEY, one.key)));
        card.setOrientation(LinearLayout.VERTICAL);
        LinearLayout row = Look.row(this);
        int side = Look.dp(this, 64);
        row.addView(new Sleeve(this, one.name, one.cover, one.spotify()),
                new LinearLayout.LayoutParams(side, side));
        LinearLayout words = Look.column(this);
        words.setPadding(Look.dp(this, 14), 0, 0, 0);
        Look.add(words, Look.name(this, one.name), 0);
        Look.add(words, Look.small(this, one.source()), 2);
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        Look.add(card, row, 0);
        LinearLayout more = Look.add(card, Look.column(this), 0);
        if (!one.cover.summary.isEmpty()) {
            Look.add(more, Look.voice(this, one.cover.summary), 10);
        }
        String dates = Shelf.dates(one.cover);
        String spoken = one.voices > 1 ? one.voices + " interventions de " + HostService.name(this)
                : one.voices == 1 ? "1 intervention de " + HostService.name(this) : "";
        String small = dates + (dates.isEmpty() || spoken.isEmpty() ? "" : "\n") + spoken;
        String awaited = one.cover.awaited(HostService.name(this));
        if (!awaited.isEmpty()) small += (small.isEmpty() ? "" : "\n") + awaited;
        if (!small.isEmpty()) Look.add(more, Look.small(this, small), 6);
        more.setPadding(Look.dp(this, 2), 0, Look.dp(this, 2), Look.dp(this, 4));
        if (more.getChildCount() > 0) row.addView(arrow(one, more));
        row.addView(Look.disc(this, 48, R.drawable.play, "Écouter " + one.name, false,
                v -> Shelf.play(this, one)));
        return card;
    }

    private View arrow(Shelf.One one, View more) {
        ImageButton arrow = Look.disc(this, 48, R.drawable.unfold, "", false, null);
        Runnable turn = () -> {
            boolean open = unfolded.contains(one.key);
            more.setVisibility(open ? View.VISIBLE : View.GONE);
            arrow.setRotation(open ? 180 : 0);
            arrow.setContentDescription((open ? "Replier " : "En quelques mots : ") + one.name);
        };
        arrow.setOnClickListener(v -> {
            if (!unfolded.remove(one.key)) unfolded.add(one.key);
            turn.run();
        });
        turn.run();
        return arrow;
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
        boolean speaks = HostService.speaking;
        String line = "", more = "";
        if (!linked) {
            Look.say(title, "Relier ce téléphone");
            more = "Ouvrez la page de votre radio sur ce téléphone, puis « Ouvrir l'app ».";
        } else if (!runs) {
            Look.say(title, HostService.name(this) + " est arrêté");
        } else if (asks) {
            Look.say(title, "Une étape pour " + HostService.name(this));
            line = HostService.spotifyAt == 0 || HostService.next.isEmpty() ? "" : before();
            more = HostService.status;
        } else {
            Look.say(title, HostService.name(this) + (speaks ? " parle" : " est prêt"));
            line = !HostService.next.isEmpty() ? before()
                    : "Lancez une playlist : je parlerai entre les morceaux.";
            more = HostService.spotifyAt == 0 ? "En attente de Spotify : lancez un titre."
                    : speaks ? "" : HostService.status;
        }
        Look.say(voice, line);
        Look.say(state, more);
        step.setVisibility(asks ? View.VISIBLE : View.GONE);
        controls.setVisibility(linked ? View.VISIBLE : View.GONE);
        live.setVisibility(linked ? View.VISIBLE : View.GONE);
        Program program = HostService.program;
        Program.Track playing = HostService.playing;
        boolean albums = runs && program != null && playing != null
                && program.beside(playing, false) != null;
        backAlbum.setVisibility(albums ? View.VISIBLE : View.GONE);
        nextAlbum.setVisibility(albums ? View.VISIBLE : View.GONE);
        there.setVisibility(linked ? View.VISIBLE : View.GONE);
        there.setChecked(HostService.running);
        colour(runs && !asks);
        main.postDelayed(this::refresh, 1000);
    }

    private static String before() {
        return "Je parlerai avant « " + HostService.next + " ».";
    }

    /** The host has their own colour, when they are there. */
    private void colour(boolean awakes) {
        if (awake != null && awake == awakes) return;
        awake = awakes;
        Look.ground(host, awakes ? R.color.voice : R.color.card);
        Look.tint(there, awakes ? R.color.on_voice : R.color.ink,
                awakes ? R.color.voice : R.color.card);
        for (View one : new View[] {title, voice, state, controls}) {
            Look.on(one, awakes ? R.color.on_voice : R.color.ink);
        }
    }
}
