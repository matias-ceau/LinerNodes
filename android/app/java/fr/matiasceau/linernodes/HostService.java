package fr.matiasceau.linernodes;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;
import android.view.KeyEvent;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONException;
import org.json.JSONObject;

/** Hears from Spotify which track begins, takes the sound for a moment, and gives it back. */
public final class HostService extends Service {
    static final String TAG = "LinerNodes";
    static final String STOP = "stop", LIKE = "like", BAN = "ban", PASS = "pass", TRY = "try";
    private static final String METADATA = "com.spotify.music.metadatachanged";
    private static final String STATE = "com.spotify.music.playbackstatechanged";
    private static final long AGAIN_AFTER = 6 * 3600_000L; // the same piece, on the same phone
    private static final long FRESH = 60_000L;

    // What the screen shows.
    static volatile boolean running;
    static volatile String status = "";
    static volatile long spotifyAt;
    static volatile Program program;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService web = Executors.newSingleThreadExecutor();
    private AudioManager audio;
    private AudioFocusRequest focus;
    private MediaPlayer player;
    private String uri, title, artist, uriBefore, titleBefore;
    private long askedAt;

    private final BroadcastReceiver spotify = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent said) {
            if (AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(said.getAction())) {
                finish(false); // the headphones are gone: not aloud
                return;
            }
            spotifyAt = System.currentTimeMillis();
            if (METADATA.equals(said.getAction())) {
                begins(said.getStringExtra("id"), said.getStringExtra("track"),
                        said.getStringExtra("artist"));
            }
        }
    };

    static SharedPreferences kept(Context context) {
        return context.getSharedPreferences("linernodes", MODE_PRIVATE);
    }

    @Override
    public void onCreate() {
        audio = getSystemService(AudioManager.class);
        getSystemService(NotificationManager.class).createNotificationChannel(
                new NotificationChannel("host", "Animateur", NotificationManager.IMPORTANCE_LOW));
        startForeground(1, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        IntentFilter wanted = new IntentFilter(METADATA);
        wanted.addAction(STATE);
        wanted.addAction(AudioManager.ACTION_AUDIO_BECOMING_NOISY);
        registerReceiver(spotify, wanted, Context.RECEIVER_EXPORTED);
        running = true;
        web.execute(() -> {
            readKept();
            refresh(null);
        });
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int id) {
        String action = intent == null || intent.getAction() == null ? "" : intent.getAction();
        switch (action) {
            case STOP -> stopSelf();
            case LIKE, BAN -> say(action);
            case PASS -> finish(true);
            case TRY -> web.execute(this::tryVoice);
            default -> web.execute(() -> refresh(null));
        }
        // Started again by the system, it would not be allowed any sound.
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        unregisterReceiver(spotify);
        finish(true);
        web.shutdownNow();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // --- What plays

    private void begins(String nowUri, String nowTitle, String nowArtist) {
        // The same track is said again after each pause, ours included. An ad is no track.
        if (nowUri == null || nowUri.equals(uri) || nowUri.startsWith("spotify:ad")) return;
        if (player != null) finish(false); // the owner went on
        uriBefore = uri;
        titleBefore = title;
        uri = nowUri;
        title = nowTitle;
        artist = nowArtist;
        show("");
        web.execute(() -> {
            if (System.currentTimeMillis() - askedAt > FRESH) refresh(nowUri);
            main.post(() -> {
                if (nowUri.equals(uri)) present();
            });
        });
    }

    private Program.Track current() {
        Program known = program;
        return known == null || uri == null ? null : known.find(uri, title, artist);
    }

    private void present() {
        Program.Track track = current();
        show("");
        if (track == null || track.voice == null) return;
        if (!Program.holds(track, uriBefore, titleBefore)) {
            Log.i(TAG, "another order: silent before " + track.title);
            return;
        }
        String key = "said:" + track.voice;
        if (System.currentTimeMillis() - kept(this).getLong(key, 0) < AGAIN_AFTER) return;
        File voice = voice(track.voice);
        if (!voice.exists()) {
            Log.w(TAG, "no voice yet for " + track.title);
            return;
        }
        String expected = uri;
        whenHeard(15, () -> {
            if (expected.equals(uri) && player == null && speak(voice)) {
                kept(this).edit().putLong(key, System.currentTimeMillis()).apply();
            }
        });
    }

    /** Spotify may play on another device: then this phone stays silent. */
    private void whenHeard(int tries, Runnable then) {
        if (audio.isMusicActive()) then.run();
        else if (tries > 0) main.postDelayed(() -> whenHeard(tries - 1, then), 200);
    }

    // --- The voice

    private boolean speak(File voice) {
        AudioAttributes kind = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
        AudioFocusRequest asked = new AudioFocusRequest.Builder(
                AudioManager.AUDIOFOCUS_GAIN_TRANSIENT).setAudioAttributes(kind)
                .setOnAudioFocusChangeListener(change -> {
                    if (change < 0) finish(false); // a call, or the owner pressed play
                }, main).build();
        if (audio.requestAudioFocus(asked) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
            Log.w(TAG, "the sound was refused");
            return false;
        }
        focus = asked;
        player = new MediaPlayer();
        try {
            player.setAudioAttributes(kind);
            player.setWakeMode(this, PowerManager.PARTIAL_WAKE_LOCK);
            player.setDataSource(voice.getPath());
            player.setOnCompletionListener(done -> finish(true));
            player.setOnErrorListener((failed, what, extra) -> {
                finish(true);
                return true;
            });
            player.prepare();
            player.start();
        } catch (IOException | IllegalStateException error) {
            Log.w(TAG, "the voice cannot be played", error);
            finish(true);
            return false;
        }
        Log.i(TAG, "speaking");
        show("L'animateur parle");
        return true;
    }

    private void finish(boolean goOn) {
        if (player == null) return;
        player.release();
        player = null;
        audio.abandonAudioFocusRequest(focus);
        Log.i(TAG, "spoke");
        show("");
        // Spotify goes on by itself when it gets the sound back. If not, press play for it.
        if (goOn) {
            main.postDelayed(() -> {
                if (player == null && !audio.isMusicActive()) press(KeyEvent.KEYCODE_MEDIA_PLAY);
            }, 2000);
        }
    }

    private void press(int key) {
        Log.i(TAG, "pressing " + KeyEvent.keyCodeToString(key));
        audio.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, key));
        audio.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, key));
    }

    private void tryVoice() {
        refresh(null);
        Program known = program;
        if (known == null) return;
        for (Program.Track track : known.tracks) {
            if (track.voice != null && voice(track.voice).exists()) {
                main.post(() -> {
                    if (player == null) speak(voice(track.voice));
                });
                return;
            }
        }
        tell("Cette playlist n'a pas d'animateur");
    }

    // --- The radio at home

    private File voice(String name) {
        return new File(new File(getFilesDir(), "voices"), name);
    }

    private void readKept() {
        try {
            byte[] text = Files.readAllBytes(new File(getFilesDir(), "program.json").toPath());
            program = new Program(new String(text, StandardCharsets.UTF_8));
        } catch (IOException | JSONException nothing) {
            Log.i(TAG, "no program yet");
        }
    }

    /** Get the program and its voices, the one of the current track first. */
    private void refresh(String now) {
        askedAt = System.currentTimeMillis();
        try {
            byte[] text = ask("/program.json", null);
            Program found = new Program(new String(text, StandardCharsets.UTF_8));
            write(new File(getFilesDir(), "program.json"), text);
            program = found;
            Set<String> wanted = new HashSet<>();
            if (now != null) {
                for (Program.Track track : found.tracks) {
                    if (now.equals(track.uri) && track.voice != null) fetch(track.voice);
                }
            }
            for (Program.Track track : found.tracks) {
                if (track.voice != null) wanted.add(track.voice);
            }
            // Later, so that the current track does not wait for the others.
            web.execute(() -> fetchAll(wanted));
            tell("");
        } catch (IOException | JSONException | IllegalArgumentException error) {
            Log.w(TAG, "the radio does not answer: " + error);
            tell(program == null ? "La radio ne répond pas. Tailscale est-il activé ?"
                    : "Radio injoignable, dernier programme gardé");
        }
    }

    private void fetchAll(Set<String> wanted) {
        try {
            for (String name : wanted) fetch(name);
        } catch (IOException error) {
            Log.w(TAG, "a voice is missing: " + error);
            askedAt = 0; // ask again with the next track
        }
        File[] here = new File(getFilesDir(), "voices").listFiles();
        if (here == null) return;
        for (File old : here) {
            if (!wanted.contains(old.getName()) && old.delete()) {
                kept(this).edit().remove("said:" + old.getName()).apply();
            }
        }
    }

    private void fetch(String name) throws IOException {
        File place = voice(name);
        if (!place.exists()) write(place, ask("/voices/" + name, null));
    }

    private static void write(File place, byte[] what) throws IOException {
        File folder = place.getParentFile();
        if (folder != null) folder.mkdirs();
        File part = new File(folder, place.getName() + ".part");
        try (FileOutputStream out = new FileOutputStream(part)) {
            out.write(what);
        }
        if (!part.renameTo(place)) throw new IOException("cannot write " + place);
    }

    private byte[] ask(String path, byte[] body) throws IOException {
        String server = kept(this).getString("server", "");
        if (server.isEmpty()) throw new IOException("no server");
        HttpURLConnection link = (HttpURLConnection) new URL(server + path).openConnection();
        try {
            link.setConnectTimeout(4000);
            link.setReadTimeout(8000);
            if (body != null) {
                link.setDoOutput(true);
                link.setRequestProperty("X-LinerNodes", "1");
                link.getOutputStream().write(body);
            }
            if (link.getResponseCode() != 200) {
                throw new IOException("HTTP " + link.getResponseCode());
            }
            ByteArrayOutputStream got = new ByteArrayOutputStream();
            try (InputStream in = link.getInputStream()) {
                byte[] some = new byte[16384];
                for (int n = in.read(some); n >= 0; n = in.read(some)) got.write(some, 0, n);
            }
            return got.toByteArray();
        } finally {
            link.disconnect();
        }
    }

    private void say(String says) {
        Program.Track track = current();
        if (track == null) return;
        if (BAN.equals(says)) press(KeyEvent.KEYCODE_MEDIA_NEXT);
        web.execute(() -> {
            try {
                String body = new JSONObject().put("id", track.id).put("says", says).toString();
                ask("/say", body.getBytes(StandardCharsets.UTF_8));
                tell((BAN.equals(says) ? "Plus jamais : " : "Aimé : ") + track.title);
            } catch (IOException | JSONException error) {
                Log.w(TAG, "not said: " + error);
                tell("Non transmis, la radio ne répond pas : " + track.title);
            }
        });
    }

    // --- The notification

    private void tell(String what) {
        main.post(() -> show(what));
    }

    private void show(String what) {
        status = what;
        if (running) getSystemService(NotificationManager.class).notify(1, notification());
    }

    private Notification notification() {
        Program.Track track = current();
        String line = !status.isEmpty() ? status
                : track != null ? track.title + " – " + track.artist
                : "Prêt à parler entre les morceaux";
        Notification.Builder made = new Notification.Builder(this, "host")
                .setSmallIcon(R.drawable.mic).setContentTitle("Animateur").setContentText(line)
                .setOngoing(true).setVisibility(Notification.VISIBILITY_PUBLIC)
                .setContentIntent(PendingIntent.getActivity(this, 0,
                        new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE));
        if (player != null) made.addAction(button("Passer", PASS));
        if (track != null) {
            made.addAction(button("J'aime", LIKE));
            made.addAction(button("Plus jamais", BAN));
        }
        if (player == null) made.addAction(button("Arrêter", STOP));
        return made.build();
    }

    private Notification.Action button(String text, String action) {
        PendingIntent pressed = PendingIntent.getService(this, 0,
                new Intent(this, HostService.class).setAction(action), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Action.Builder(null, text, pressed).build();
    }
}
