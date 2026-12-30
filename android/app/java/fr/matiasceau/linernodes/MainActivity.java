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
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.List;

/** The two ways to listen: Spotify with its host, or the radio's own files. */
public final class MainActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private TextView state;
    private Button onOff, tryIt, allow, app;
    private LinearLayout spotify, radios;
    private Program listed;
    private List<Radio> shown;

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        int edge = Math.round(24 * getResources().getDisplayMetrics().density);
        LinearLayout all = new LinearLayout(this);
        all.setOrientation(LinearLayout.VERTICAL);
        all.setPadding(edge, edge, edge, edge);
        state = new TextView(this);
        state.setTextSize(18);
        state.setPadding(0, 0, 0, edge);
        onOff = new Button(this);
        onOff.setOnClickListener(v -> {
            if (HostService.running) stopService(new Intent(this, HostService.class));
            else start("");
        });
        tryIt = new Button(this);
        tryIt.setText("Essayer la voix");
        tryIt.setOnClickListener(v -> start(HostService.TRY));
        allow = new Button(this);
        allow.setText("1. Autoriser l'accès");
        allow.setOnClickListener(v -> startActivity(new Intent(
                Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS).putExtra(
                Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
                new ComponentName(this, Ears.class).flattenToString())));
        app = new Button(this);
        app.setText("2. Si Android refuse : infos de l'appli");
        app.setOnClickListener(v -> startActivity(new Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.fromParts("package", getPackageName(), null))));
        spotify = new LinearLayout(this);
        spotify.setOrientation(LinearLayout.VERTICAL);
        radios = new LinearLayout(this);
        radios.setOrientation(LinearLayout.VERTICAL);
        all.addView(spotify);
        all.addView(radios);
        all.addView(state);
        all.addView(allow);
        all.addView(app);
        all.addView(onOff);
        all.addView(tryIt);
        ScrollView screen = new ScrollView(this);
        screen.addView(all);
        setContentView(screen);
        requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, 1);
        if (before == null) opened(getIntent());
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
        TextView head = new TextView(this);
        head.setTextSize(18);
        head.setText("Dans Spotify, avec l'animateur :");
        spotify.addView(head);
        for (Program.Playlist playlist : program.playlists) {
            int tracks = 0, voices = 0;
            for (Program.Track track : program.tracks) {
                if (!playlist.address.equals(track.playlist)) continue;
                tracks++;
                if (track.voice != null) voices++;
            }
            Button one = new Button(this);
            one.setText("▶ " + playlist.name + "\n" + tracks + " titres"
                    + (voices > 0 ? ", " + voices + " interventions" : ""));
            one.setAllCaps(false);
            one.setOnClickListener(v -> open(playlist));
            spotify.addView(one);
        }
        spotify.setPadding(0, 0, 0, state.getPaddingBottom());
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
        TextView head = new TextView(this);
        head.setTextSize(18);
        head.setText("Vos fichiers, joués ici :");
        radios.addView(head);
        for (Radio radio : found) {
            Button one = new Button(this);
            int tracks = radio.tracks(), voices = radio.items.size() - tracks;
            one.setText("▶ " + radio.name + "\n" + tracks + " titres"
                    + (voices > 0 ? ", " + voices + " interventions" : ""));
            one.setAllCaps(false);
            one.setOnClickListener(v -> play(radio));
            radios.addView(one);
        }
        radios.setPadding(0, state.getPaddingBottom(), 0, state.getPaddingBottom());
    }

    @Override
    protected void onPause() {
        super.onPause();
        main.removeCallbacksAndMessages(null);
    }

    private void refresh() {
        boolean linked = !HostService.kept(this).getString("server", "").isEmpty();
        Program program = HostService.program;
        StringBuilder text = new StringBuilder();
        if (!linked) {
            text.append("Ouvrez la page de votre radio sur ce téléphone, puis « Ouvrir l'app ».");
        } else if (!HostService.running) {
            text.append("L'animateur est arrêté.");
        } else {
            text.append("L'animateur est prêt. Lancez une de ces playlists dans Spotify, "
                    + "sans lecture aléatoire : il parlera entre les morceaux.");
            if (!HostService.next.isEmpty()) {
                text.append("\n\nIl parlera avant « ").append(HostService.next).append(" ».");
            }
            text.append(HostService.spotifyAt > 0 ? "\n\nSpotify : relié."
                    : HostService.allowed ? "\n\nEn attente de Spotify : lancez un titre."
                    : "\n\nSpotify : pas relié. L'app doit voir quel titre joue le téléphone, et "
                    + "Android range ce droit dans l'accès aux notifications. Elle n'en lit "
                    + "aucune.\n\nSi l'interrupteur est grisé : infos de l'appli, menu ⋮ en haut à "
                    + "droite, « Autoriser les paramètres restreints », puis recommencez.");
            if (!HostService.status.isEmpty()) text.append("\n\n").append(HostService.status);
        }
        state.setText(text);
        if (program != listed) list(program);
        if (PlayerService.radios != shown) list(PlayerService.radios);
        onOff.setText(HostService.running ? "Arrêter" : "Démarrer");
        onOff.setEnabled(linked);
        int ask = linked && HostService.running && !HostService.allowed ? View.VISIBLE : View.GONE;
        allow.setVisibility(ask);
        app.setVisibility(ask);
        tryIt.setEnabled(linked);
        main.postDelayed(this::refresh, 1000);
    }
}
