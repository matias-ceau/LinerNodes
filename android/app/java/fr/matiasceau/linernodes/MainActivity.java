package fr.matiasceau.linernodes;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ComponentName;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.View;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.Switch;
import android.widget.TextView;
import java.util.List;

/** The two ways to listen: Spotify with its host, or the radio's own files. */
public final class MainActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private LinearLayout all, spotify, host, radios, step, grey, controls;
    private TextView title, voice, state;
    private Switch there; // the host, or nobody
    private Program listed;
    private List<Radio> shown;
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
        head.addView(name);
        Look.add(all, head, 4);
        spotify = Look.add(all, Look.column(this), 0);
        host = Look.add(all, host(), 24);
        radios = Look.add(all, Look.column(this), 0);
        requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, 1);
        if (before == null) opened(getIntent());
    }

    /** What the host does now, and the little there is to set. */
    private LinearLayout host() {
        LinearLayout card = Look.card(this);
        LinearLayout head = Look.add(card, Look.row(this), 0);
        title = Look.section(this, "");
        head.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        there = Look.toggle(this, "Animateur", v -> {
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
        controls = Look.add(card, Look.row(this), 16);
        Look.share(controls, Look.secondary(this, "Lui parler",
                v -> startActivity(new Intent(this, TalkActivity.class))));
        Look.share(controls, Look.secondary(this, "Essayer la voix",
                v -> start(HostService.TRY)));
        return card;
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
        if (HostService.running && !HostService.allowed) start(""); // back from the settings
        new Thread(() -> PlayerService.refresh(this)).start();
        refresh();
    }

    private void open(Program.Playlist playlist) {
        if (!HostService.running) start(""); // or nobody would speak
        Intent open = new Intent(Intent.ACTION_VIEW, Uri.parse(playlist.address));
        try {
            startActivity(new Intent(open).setPackage(HostService.SPOTIFY));
        } catch (ActivityNotFoundException absent) {
            startActivity(open);
        }
    }

    private void list(Program program) {
        listed = program;
        spotify.removeAllViews();
        if (program == null || program.playlists.isEmpty()) return;
        Look.add(spotify, Look.section(this, "Dans Spotify, avec l'animateur"), 24);
        for (Program.Playlist playlist : program.playlists) {
            int tracks = 0, voices = 0;
            for (Program.Track track : program.tracks) {
                if (!playlist.address.equals(track.playlist)) continue;
                tracks++;
                if (track.voice != null) voices++;
            }
            Look.add(spotify, playlist(playlist.name, tracks, voices, v -> open(playlist)), 10);
        }
    }

    /** One press on it plays it. */
    private View playlist(String name, int tracks, int voices, View.OnClickListener then) {
        LinearLayout one = Look.pressed(this, then);
        int side = Look.dp(this, 64);
        one.addView(new Sleeve(this, name), new LinearLayout.LayoutParams(side, side));
        LinearLayout words = Look.column(this);
        words.setPadding(Look.dp(this, 14), 0, Look.dp(this, 8), 0);
        Look.add(words, Look.name(this, name), 0);
        Look.add(words, Look.small(this, tracks + (tracks > 1 ? " titres" : " titre")
                + (voices > 1 ? ", " + voices + " interventions"
                : voices == 1 ? ", 1 intervention" : "")), 2);
        one.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        ImageView play = new ImageView(this);
        play.setImageResource(R.drawable.play);
        play.setImageTintList(getColorStateList(R.color.ink));
        one.addView(play, new LinearLayout.LayoutParams(Look.dp(this, 28), Look.dp(this, 28)));
        return one;
    }

    private void play(Radio radio) {
        Radio now = PlayerService.radio;
        if (now == null || !now.id.equals(radio.id) || now.madeAt != radio.madeAt) {
            startForegroundService(new Intent(this, PlayerService.class)
                    .setAction(PlayerService.PLAY).putExtra("radio", radio.id)
                    .putExtra("index", PlayerService.last(this, radio)));
        }
        startActivity(new Intent(this, PlayerActivity.class));
    }

    private void list(List<Radio> found) {
        shown = found;
        radios.removeAllViews();
        if (found.isEmpty()) return;
        Look.add(radios, Look.section(this, "Vos fichiers, joués ici"), 28);
        for (Radio radio : found) {
            int tracks = radio.tracks();
            Look.add(radios, playlist(radio.name, tracks, radio.items.size() - tracks,
                    v -> play(radio)), 10);
        }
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
        if (listed != HostService.program) list(HostService.program);
        if (shown != PlayerService.radios) list(PlayerService.radios);
        boolean speaks = HostService.SPEAKS.equals(HostService.status);
        String line = "", more = "";
        if (!linked) {
            Look.say(title, "Relier ce téléphone");
            more = "Ouvrez la page de votre radio sur ce téléphone, puis « Ouvrir l'app ».";
        } else if (!runs) {
            Look.say(title, "L'animateur est arrêté");
        } else if (asks) {
            Look.say(title, "Une étape pour l'animateur");
            line = HostService.spotifyAt == 0 || HostService.next.isEmpty() ? "" : before();
            more = HostService.status;
        } else {
            Look.say(title, speaks ? HostService.SPEAKS : "L'animateur est prêt");
            line = !HostService.next.isEmpty() ? before()
                    : "Lancez une de ces playlists, sans lecture aléatoire : je parlerai entre "
                    + "les morceaux.";
            more = HostService.spotifyAt == 0 ? "En attente de Spotify : lancez un titre."
                    : speaks ? "" : HostService.status;
        }
        Look.say(voice, line);
        Look.say(state, more);
        step.setVisibility(asks ? View.VISIBLE : View.GONE);
        controls.setVisibility(linked ? View.VISIBLE : View.GONE);
        there.setVisibility(linked ? View.VISIBLE : View.GONE);
        there.setChecked(HostService.running);
        colour(runs && !asks);
        // A step to do comes first. Then the playlists do.
        int at = all.indexOfChild(host), wanted = asks || !linked ? 1 : 2;
        if (at != wanted) {
            all.removeView(host);
            all.addView(host, wanted);
        }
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
