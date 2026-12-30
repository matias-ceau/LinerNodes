package fr.matiasceau.linernodes;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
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
import java.text.DateFormat;
import java.util.Date;

/** One screen: is the host ready, and a voice to try. */
public final class MainActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private TextView state;
    private Button onOff, tryIt, allow, app;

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
    }

    private void start(String action) {
        startForegroundService(new Intent(this, HostService.class).setAction(action));
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (HostService.running && !HostService.allowed) start(""); // back from the settings
        refresh();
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
            text.append("L'animateur est prêt. Lancez la playlist « LinerNodes radio » dans "
                    + "Spotify, dans l'ordre : il parlera entre les morceaux.");
            if (program != null) {
                int voices = 0;
                for (Program.Track track : program.tracks) if (track.voice != null) voices++;
                text.append("\n\nProgramme du ").append(DateFormat.getDateTimeInstance(
                        DateFormat.MEDIUM, DateFormat.SHORT).format(new Date(program.madeAt * 1000)))
                        .append(" : ").append(program.tracks.size()).append(" titres, ")
                        .append(voices).append(" interventions.");
            }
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
        onOff.setText(HostService.running ? "Arrêter" : "Démarrer");
        onOff.setEnabled(linked);
        int ask = linked && HostService.running && !HostService.allowed ? View.VISIBLE : View.GONE;
        allow.setVisibility(ask);
        app.setVisibility(ask);
        tryIt.setEnabled(linked);
        main.postDelayed(this::refresh, 1000);
    }
}
