package fr.matiasceau.linernodes;

import android.app.AlertDialog;
import android.content.ComponentName;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputFilter;
import android.text.InputType;
import android.util.Log;
import android.view.View;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.text.NumberFormat;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** What may be set of the host, which the radio keeps, and of this phone. */
public final class SettingsActivity extends Sized {
    private static final String[] LENGTHS = {"short", "normal", "long"};
    private static final String[] LONG = {"Courtes", "Normales", "Longues"};
    private static final int[] MONTHS = {0, 1, 2, 5, 10, 20}; // dollars

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService web = Executors.newSingleThreadExecutor();
    private LinearLayout host, phone;
    private TextView state;
    private JSONObject held; // the settings as the radio has them
    private MediaPlayer player;
    private AudioFocusRequest focus;
    private String wanted = ""; // the voice to hear: one pressed since takes over

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        LinearLayout all = Look.screen(this);
        Look.add(all, Look.title(this, "Réglages"), 4);
        int now = java.util.Arrays.binarySearch(SIZES, size(this));
        String[] sizes = new String[SIZES.length];
        for (int i = 0; i < sizes.length; i++) sizes[i] = SIZES[i] + "\u00a0%";
        row(all, "Taille de l'app", sizes[Math.max(0, now)], v ->
                choose("Taille de l'app", sizes, now, which -> size(SIZES[which])));
        state = Look.add(all, Look.body(this, "Lecture des réglages…"), 12);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        host = Look.add(all, Look.column(this), 0);
        phone = Look.add(all, Look.column(this), 0);
        if (before != null && before.getString("held") != null) {
            try {
                show(new JSONObject(before.getString("held")));
                return;
            } catch (JSONException broken) {
                Log.i(HostService.TAG, "settings not kept: " + broken);
            }
        }
        read(null, "La radio ne répond pas. Tailscale est-il activé ?");
    }

    @Override
    protected void onResume() {
        super.onResume();
        phone();
    }

    @Override
    protected void onPause() {
        super.onPause();
        hush();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        web.shutdownNow();
        main.removeCallbacksAndMessages(null);
    }

    @Override
    protected void onSaveInstanceState(Bundle kept) {
        super.onSaveInstanceState(kept);
        if (held != null) kept.putString("held", held.toString());
    }

    // --- What the radio keeps

    /** Get the settings, or change some: the radio answers with all of them. */
    private void read(JSONObject change, String failed) {
        web.execute(() -> {
            JSONObject got = null;
            String why = failed;
            try {
                byte[] body = change == null ? null
                        : change.toString().getBytes(StandardCharsets.UTF_8);
                got = new JSONObject(new String(Home.ask(this, "/settings", body),
                        StandardCharsets.UTF_8));
            } catch (Home.Refused refused) {
                why = change == null ? "La radio est trop ancienne pour être réglée d'ici."
                        : "La radio refuse cette valeur.";
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "settings: " + error);
            }
            JSONObject said = got;
            String told = why;
            main.post(() -> {
                if (said == null && change == null) Look.say(state, told);
                else if (said == null) Toast.makeText(this, told, Toast.LENGTH_LONG).show();
                else show(said);
            });
        });
    }

    private void set(String key, Object value) {
        try {
            read(new JSONObject().put(key, value), "Pas enregistré : la radio ne répond pas.");
        } catch (JSONException never) {
            throw new IllegalStateException(never);
        }
    }

    private void show(JSONObject said) {
        held = said;
        HostService.named(this, said.optString("name"));
        Look.say(state, "Pour les prochaines interventions de "
                + said.optString("name") + " : rien de ce qui est enregistré "
                + "n'est refait.");
        host.removeAllViews();
        String name = said.optString("name"), tone = said.optString("tone");
        Look.add(host, Look.section(this, "L'animateur"), 24);
        row(host, "Nom", name, v -> write("Nom de l'animateur", name, 30, 1,
                text -> set("name", text)));
        int every = said.optInt("every", 4);
        String[] often = new String[6];
        for (int i = 0; i < often.length; i++) often[i] = "Tous les " + (i + 3) + " titres environ";
        row(host, "Fréquence", "Tous les " + every + " titres environ", v ->
                choose("Fréquence", often, every - 3, which -> set("every", which + 3)));
        int length = Math.max(0, List.of(LENGTHS).indexOf(said.optString("length")));
        row(host, "Longueur des interventions", LONG[length], v ->
                choose("Longueur des interventions", LONG, length,
                        which -> set("length", LENGTHS[which])));
        row(host, "Ton", tone.isEmpty() ? "Comme il vient" : tone, v ->
                write("Ton", tone, 300, 5, text -> set("tone", text)));
        JSONArray languages = said.optJSONArray("languages");
        List<String> ids = new ArrayList<>(), names = new ArrayList<>();
        for (int i = 0; languages != null && i < languages.length(); i++) {
            ids.add(languages.optJSONObject(i).optString("id"));
            names.add(languages.optJSONObject(i).optString("name"));
        }
        int spoken = ids.indexOf(said.optString("language"));
        row(host, "Langue", spoken < 0 ? said.optString("language") : names.get(spoken), v ->
                choose("Langue", names.toArray(new String[0]), spoken,
                        which -> set("language", ids.get(which))));
        budget(said);
        voices(said);
    }

    private void budget(JSONObject said) {
        double month = said.optDouble("month", 2), spent = said.optDouble("spent", 0);
        List<Double> sums = new ArrayList<>();
        for (int one : MONTHS) sums.add((double) one);
        if (!sums.contains(month)) sums.add(month);
        sums.sort(null);
        String[] names = new String[sums.size()];
        for (int i = 0; i < names.length; i++) {
            names[i] = sums.get(i) == 0 ? "Rien : plus de nouvelles interventions"
                    : dollars(sums.get(i));
        }
        row(host, "Budget du mois", dollars(spent) + " dépensés sur " + dollars(month), v ->
                choose("Budget du mois", names, sums.indexOf(month),
                        which -> set("month", sums.get(which))));
    }

    private static String dollars(double sum) {
        NumberFormat form = NumberFormat.getNumberInstance(Locale.FRENCH);
        form.setMinimumFractionDigits(sum == Math.rint(sum) ? 0 : 2);
        form.setMaximumFractionDigits(2);
        return form.format(sum) + "\u00a0$";
    }

    private void voices(JSONObject said) {
        JSONArray voices = said.optJSONArray("voices");
        if (voices == null) return;
        Look.add(host, Look.section(this, "Voix"), 28);
        for (int i = 0; i < voices.length(); i++) {
            String id = voices.optJSONObject(i).optString("id");
            String name = voices.optJSONObject(i).optString("name");
            boolean holds = id.equals(said.optString("voice"));
            LinearLayout row = Look.pressed(this, v -> {
                if (!holds) set("voice", id);
            });
            LinearLayout words = Look.column(this);
            words.setPadding(Look.dp(this, 6), 0, 0, 0);
            Look.add(words, Look.name(this, name), 0);
            TextView tells = Look.add(words, Look.small(this, ""), 0);
            tells.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            Look.say(tells, holds ? "Choisie" : "");
            row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
            row.setSelected(holds);
            row.setContentDescription(name + (holds ? ", choisie" : ", choisir cette voix"));
            row.addView(Look.disc(this, 48, R.drawable.play, "Écouter la voix " + name, holds,
                    v -> sample(id, tells)));
            Look.add(host, row, 8);
        }
    }

    // --- A voice to hear

    private void sample(String id, TextView tells) {
        hush();
        wanted = id;
        Look.say(tells, "Un instant…");
        web.execute(() -> {
            String failed = null;
            File place = null;
            try {
                byte[] body = new JSONObject().put("voice", id).toString()
                        .getBytes(StandardCharsets.UTF_8);
                String file = new JSONObject(new String(Home.ask(this, "/sample", body, 60_000),
                        StandardCharsets.UTF_8)).getString("file");
                if (!file.matches("[0-9a-f]{16}\\.mp3")) throw new JSONException("not a voice");
                place = new File(new File(getCacheDir(), "samples"), file);
                Home.fetch(this, "/samples/" + file, place, () -> true);
            } catch (Home.Refused refused) {
                failed = "Pas d'extrait : le budget du mois est atteint, ou la voix ne répond pas.";
            } catch (IOException | JSONException | IllegalArgumentException error) {
                failed = "Pas d'extrait : la radio ne répond pas.";
            }
            String told = failed;
            File sound = place;
            main.post(() -> {
                if (!id.equals(wanted)) return;
                Look.say(tells, told == null ? "Parle" : told);
                if (told == null) play(sound);
            });
        });
    }

    private void play(File sound) {
        AudioAttributes kind = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(kind).setOnAudioFocusChangeListener(change -> {
                    if (change < 0) hush();
                }, main).build();
        AudioManager audio = getSystemService(AudioManager.class);
        if (audio.requestAudioFocus(focus) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) return;
        player = new MediaPlayer();
        try {
            player.setAudioAttributes(kind);
            player.setDataSource(sound.getPath());
            player.setOnCompletionListener(done -> {
                hush();
                if (held != null) show(held);
            });
            player.prepare();
            player.start();
        } catch (IOException | IllegalStateException error) {
            Log.i(HostService.TAG, "no sample: " + error);
            hush();
        }
    }

    private void hush() {
        wanted = "";
        if (player != null) player.release();
        player = null;
        if (focus != null) getSystemService(AudioManager.class).abandonAudioFocusRequest(focus);
        focus = null;
    }

    // --- This phone

    private void notes(android.net.Uri folder) {
        if (folder == null) {
            Vault.choose(this);
            return;
        }
        new AlertDialog.Builder(this).setTitle("Notes du graphe")
                .setItems(new String[] {"Choisir un autre dossier", "Prendre celles de la radio"},
                        (dialog, which) -> {
                            if (which == 0) {
                                Vault.choose(this);
                            } else {
                                Vault.forget(this);
                                phone();
                            }
                        }).show();
    }

    @Override
    protected void onActivityResult(int asked, int result, Intent data) {
        super.onActivityResult(asked, result, data);
        if (asked == Vault.PICK && result == RESULT_OK) Vault.chosen(this, data);
    }

    private void phone() {
        phone.removeAllViews();
        Look.add(phone, Look.section(this, "Ce téléphone"), 28);
        String server = HostService.kept(this).getString("server", "");
        row(phone, "Radio", server.isEmpty() ? "Ouvrez la page de votre radio sur ce téléphone, "
                + "puis « Ouvrir l'app »." : server.replaceFirst("https?://", ""), null);
        boolean allowed = getSystemService(android.app.NotificationManager.class)
                .isNotificationListenerAccessGranted(new ComponentName(this, Ears.class));
        row(phone, "Accès au lecteur", allowed ? "Autorisé" : "À autoriser, pour savoir quel "
                + "titre joue", v -> startActivity(new Intent(
                Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS).putExtra(
                Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
                new ComponentName(this, Ears.class).flattenToString())));
        android.net.Uri notes = Vault.folder(this);
        row(phone, "Notes du graphe", notes == null ? "Celles de la radio. Choisissez le dossier "
                + "« music » de brain-dump pour les lire sur ce téléphone"
                : "Lues sur ce téléphone, dans « " + Vault.name(notes) + " »", v -> notes(notes));
        if (server.isEmpty()) return;
        row(phone, "Essayer la voix", "Une intervention, comme entre deux titres", v ->
                startForegroundService(new Intent(this, HostService.class)
                        .setAction(HostService.TRY)));
    }

    // --- How a setting looks

    private void row(LinearLayout to, String what, String value, View.OnClickListener then) {
        LinearLayout row = Look.pressed(this, then);
        row.setClickable(then != null);
        LinearLayout words = Look.column(this);
        words.setPadding(Look.dp(this, 6), 0, Look.dp(this, 6), 0);
        Look.add(words, Look.name(this, what), 0);
        Look.add(words, Look.small(this, value), 2);
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        Look.add(to, row, 8);
    }

    private interface Chosen {
        void at(int which);
    }

    private interface Written {
        void as(String text);
    }

    private void choose(String title, String[] names, int now, Chosen then) {
        new AlertDialog.Builder(this).setTitle(title)
                .setSingleChoiceItems(names, now, (dialog, which) -> {
                    if (which != now) then.at(which);
                    dialog.dismiss();
                }).setNegativeButton("Annuler", null).show();
    }

    private void write(String title, String now, int longest, int lines, Written then) {
        EditText field = new EditText(this);
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
                | (lines > 1 ? InputType.TYPE_TEXT_FLAG_MULTI_LINE : 0));
        field.setMaxLines(lines);
        field.setFilters(new InputFilter[] {new InputFilter.LengthFilter(longest)});
        field.setTextColor(getColor(R.color.ink));
        field.setHintTextColor(getColor(R.color.ink_soft));
        if (lines > 1) field.setHint("Par exemple : plus sec, ou des histoires de studio");
        field.setText(now);
        field.setSelection(field.length());
        FrameLayout room = new FrameLayout(this);
        int side = Look.dp(this, 20);
        room.setPadding(side, Look.dp(this, 8), side, 0);
        room.addView(field);
        AlertDialog made = new AlertDialog.Builder(this).setTitle(title).setView(room)
                .setPositiveButton("Enregistrer", (d, w) -> {
                    String text = field.getText().toString().trim();
                    if (!text.equals(now) && (lines > 1 || !text.isEmpty())) then.as(text);
                }).setNegativeButton("Annuler", null).show();
        made.getWindow().setSoftInputMode(
                android.view.WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE);
        field.requestFocus();
    }
}
