package fr.matiasceau.linernodes;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.RemoteInput;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.MediaPlayer;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;
import android.view.KeyEvent;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONException;
import org.json.JSONObject;

/** Hears from Spotify which track begins, takes the sound for a moment, and gives it back. */
public final class HostService extends Service {
    static final String TAG = "LinerNodes";
    static final String STOP = "stop", LIKE = "like", BAN = "ban", PASS = "pass", TRY = "try",
            TALK = "talk", NEXT_ALBUM = "next album", BACK_ALBUM = "back album";
    private static final String METADATA = "com.spotify.music.metadatachanged";
    private static final String STATE = "com.spotify.music.playbackstatechanged";
    private static final long AGAIN_AFTER = 1800_000L; // the same piece, on the same phone
    private static final long FRESH = 60_000L;
    private static final long BEGINNING = 10_000L; // later in a track, it is no introduction
    static final String SPOTIFY = "com.spotify.music";

    // What the screen shows.
    static volatile boolean speaking;
    static volatile boolean running;
    static volatile String status = "";
    static volatile long spotifyAt;
    static volatile boolean allowed; // to see the player of the phone
    static volatile Program program;
    static volatile Program.Track playing; // as the program knows it
    static volatile String next = ""; // the track before which the host speaks

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService web = Executors.newSingleThreadExecutor();
    private AudioManager audio;
    private AudioFocusRequest focus;
    private MediaPlayer player;
    private String uri, title, artist, uriBefore, titleBefore;
    private long askedAt;
    private MediaSessionManager sessions;
    private MediaController remote; // the player of Spotify, when it may be seen
    private final StringBuilder journal = new StringBuilder(); // not sent yet

    private final MediaSessionManager.OnActiveSessionsChangedListener players = this::follow;

    private final MediaController.Callback ears = new MediaController.Callback() {
        @Override
        public void onMetadataChanged(MediaMetadata said) {
            heard(said);
        }

        @Override
        public void onSessionDestroyed() {
            note("the player of Spotify is gone");
            remote = null;
        }
    };

    private final BroadcastReceiver spotify = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent said) {
            if (AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(said.getAction())) {
                finish(false); // the headphones are gone: not aloud
                return;
            }
            spotifyAt = System.currentTimeMillis();
            if (remote != null) return; // the player says it better
            if (METADATA.equals(said.getAction())) {
                begins(said.getStringExtra("id"), said.getStringExtra("track"),
                        said.getStringExtra("artist"));
            }
        }
    };

    /** The one of the host, as the radio gave it last. */
    static String name(Context context) {
        return kept(context).getString("host", "Verso");
    }

    static void named(Context context, String name) {
        if (!name.isEmpty()) kept(context).edit().putString("host", name).apply();
    }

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
        sessions = getSystemService(MediaSessionManager.class);
        running = true;
        listen();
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
            case NEXT_ALBUM, BACK_ALBUM -> album(NEXT_ALBUM.equals(action));
            case PASS -> finish(true);
            case TALK -> {
                Bundle said = RemoteInput.getResultsFromIntent(intent);
                CharSequence words = said == null ? null : said.getCharSequence(TALK);
                if (words != null && !words.toString().isBlank()) talk(words.toString().trim());
                else show("");
            }
            case TRY -> web.execute(this::tryVoice);
            default -> {
                listen();
                web.execute(() -> refresh(null));
            }
        }
        // Started again by the system, it would not be allowed any sound.
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        playing = null;
        unregisterReceiver(spotify);
        finish(true);
        sessions.removeOnActiveSessionsChangedListener(players);
        if (remote != null) remote.unregisterCallback(ears);
        remote = null;
        web.shutdownNow();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // --- What plays

    /** Follow the player of Spotify, if the owner allowed it. */
    private void listen() {
        ComponentName us = new ComponentName(this, Ears.class);
        try {
            sessions.removeOnActiveSessionsChangedListener(players);
            sessions.addOnActiveSessionsChangedListener(players, us, main);
            allowed = true;
            follow(sessions.getActiveSessions(us));
        } catch (SecurityException refused) {
            allowed = false;
            note("the player may not be seen: waiting for what Spotify announces");
        }
    }

    private void follow(List<MediaController> found) {
        for (MediaController one : found == null ? List.<MediaController>of() : found) {
            if (!SPOTIFY.equals(one.getPackageName())) continue;
            if (remote != null && remote.getSessionToken().equals(one.getSessionToken())) return;
            if (remote != null) remote.unregisterCallback(ears);
            remote = one;
            remote.registerCallback(ears, main);
            note("following the player of Spotify");
            heard(one.getMetadata());
            return;
        }
    }

    private void heard(MediaMetadata said) {
        if (said == null) return;
        String name = said.getString(MediaMetadata.METADATA_KEY_TITLE);
        String who = said.getString(MediaMetadata.METADATA_KEY_ARTIST);
        String id = said.getString(MediaMetadata.METADATA_KEY_MEDIA_ID);
        if (name == null || name.isEmpty()) return;
        spotifyAt = System.currentTimeMillis();
        // The same track is said several times, as its picture comes: one name for all.
        boolean real = id != null && id.startsWith("spotify:");
        begins(real ? id : "name:" + name + "|" + who, name, who);
    }

    private long position() {
        PlaybackState state = remote == null ? null : remote.getPlaybackState();
        if (state == null) return 0;
        long since = state.getState() == PlaybackState.STATE_PLAYING
                ? android.os.SystemClock.elapsedRealtime() - state.getLastPositionUpdateTime() : 0;
        return state.getPosition() + since;
    }

    private boolean elsewhere() {
        return remote != null && remote.getPlaybackInfo().getPlaybackType()
                == MediaController.PlaybackInfo.PLAYBACK_TYPE_REMOTE;
    }

    private void begins(String nowUri, String nowTitle, String nowArtist) {
        // The same track is said again after each pause, ours included. An ad is no track.
        if (nowUri == null || nowUri.equals(uri) || nowUri.startsWith("spotify:ad")) return;
        // Told by its name first and by its ID next, it is still the same track.
        if (nowTitle != null && nowTitle.equals(title) && Objects.equals(nowArtist, artist)) {
            uri = nowUri;
            return;
        }
        if (player != null) finish(false); // the owner went on
        uriBefore = uri;
        titleBefore = title;
        uri = nowUri;
        title = nowTitle;
        artist = nowArtist;
        note("begins: " + nowTitle + " / " + nowArtist + " / " + nowUri);
        show("");
        // What is on the phone does not wait for the radio, which may be far or asleep.
        Program.Track track = current();
        boolean ready = track != null && here(track.voices());
        if (ready) present();
        web.execute(() -> {
            if (System.currentTimeMillis() - askedAt > FRESH) refresh(nowUri);
            if (ready) return;
            main.post(() -> {
                if (Objects.equals(nowTitle, title)) present();
            });
        });
    }

    private Program.Track current() {
        Program known = program;
        return known == null || uri == null ? null : known.find(uri, title, artist, uriBefore, titleBefore);
    }

    private boolean here(List<String> voices) {
        for (String one : voices) if (!voice(one).exists()) return false;
        return true;
    }

    private long saidAt(String voice) {
        return kept(this).getLong("said:" + voice, 0);
    }

    private void present() {
        Program known = program;
        Program.Track track = current();
        show("");
        if (track == null) note("not in the program");
        if (track == null || track.voice == null) return;
        boolean inOrder = known.inOrder(track, uriBefore, titleBefore);
        List<String> some = track.comments;
        if (some.isEmpty()) {
            if (!inOrder) {
                note("another order: silent before " + track.title + ", after " + titleBefore);
                return;
            }
            some = List.of(track.voice);
        }
        // The one of the playlist first, then those that were not heard for the longest.
        String chosen = null;
        for (String one : some) {
            if (voice(one).exists() && (chosen == null || saidAt(one) < saidAt(chosen))) {
                chosen = one;
            }
        }
        if (chosen == null) {
            note("no voice yet for " + track.title);
            return;
        }
        String key = "said:" + chosen;
        if (System.currentTimeMillis() - saidAt(chosen) < AGAIN_AFTER) {
            note("said not long ago");
            return;
        }
        List<File> voices = new ArrayList<>();
        boolean linked = inOrder && track.link != null && voice(track.link).exists();
        if (linked) voices.add(voice(track.link));
        voices.add(voice(chosen));
        String expected = title;
        whenHeard(15, () -> {
            if (Objects.equals(expected, title) && player == null && speak(voices)) {
                kept(this).edit().putLong(key, System.currentTimeMillis()).apply();
            }
        });
    }

    /** Spotify may play on another device: then this phone stays silent. */
    private void whenHeard(int tries, Runnable then) {
        // The position may still be the one of the track before, for a moment.
        boolean heard = audio.isMusicActive() && !elsewhere();
        if (heard && position() < BEGINNING) then.run();
        else if (tries == 0) {
            note(heard ? "too late in the track: " + position() : "nothing is heard on this phone");
        }
        else main.postDelayed(() -> whenHeard(tries - 1, then), 200);
    }

    // --- The voice

    /** Say these one after the other. */
    private boolean speak(List<File> voices) {
        AudioAttributes kind = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
        AudioFocusRequest asked = new AudioFocusRequest.Builder(
                AudioManager.AUDIOFOCUS_GAIN_TRANSIENT).setAudioAttributes(kind)
                .setOnAudioFocusChangeListener(change -> {
                    if (change < 0) finish(false); // a call, or the owner pressed play
                }, main).build();
        if (audio.requestAudioFocus(asked) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
            note("the sound was refused");
            return false;
        }
        focus = asked;
        List<File> left = new ArrayList<>(voices.subList(1, voices.size()));
        player = new MediaPlayer();
        try {
            player.setAudioAttributes(kind);
            player.setWakeMode(this, PowerManager.PARTIAL_WAKE_LOCK);
            player.setDataSource(voices.get(0).getPath());
            player.setOnCompletionListener(done -> {
                if (left.isEmpty()) finish(true);
                else goOn(done, left.remove(0));
            });
            player.setOnErrorListener((failed, what, extra) -> {
                finish(true);
                return true;
            });
            player.prepare();
            player.start();
        } catch (IOException | IllegalStateException error) {
            note("the voice cannot be played: " + error);
            finish(true);
            return false;
        }
        note("speaking");
        // The track then begins again from its first note.
        if (remote != null && position() < BEGINNING) remote.getTransportControls().seekTo(0);
        speaking = true;
        show(name(this) + " parle");
        return true;
    }

    private void goOn(MediaPlayer now, File voice) {
        try {
            now.reset();
            now.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
            now.setDataSource(voice.getPath());
            now.prepare();
            now.start();
        } catch (IOException | IllegalStateException error) {
            note("the voice cannot be played: " + error);
            finish(true);
        }
    }

    private void finish(boolean goOn) {
        if (player == null) return;
        player.release();
        player = null;
        speaking = false;
        audio.abandonAudioFocusRequest(focus);
        note("spoke");
        show("");
        // Spotify goes on by itself when it gets the sound back. If not, press play for it.
        if (goOn) {
            main.postDelayed(() -> {
                if (player != null || audio.isMusicActive()) return;
                note("Spotify did not go on: pressing play");
                if (remote != null) remote.getTransportControls().play();
                else press(KeyEvent.KEYCODE_MEDIA_PLAY);
            }, 2000);
        }
    }

    private void press(int key) {
        note("pressing " + KeyEvent.keyCodeToString(key));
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
                    if (player == null) speak(List.of(voice(track.voice)));
                });
                return;
            }
        }
        tell(name(this) + " n'a encore rien enregistré");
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
            note("no program yet");
        }
    }

    /** Get the program and its voices, the one of the current track first. */
    private void refresh(String now) {
        askedAt = System.currentTimeMillis();
        try {
            byte[] text = Home.ask(this, "/program.json", null);
            Program found = new Program(new String(text, StandardCharsets.UTF_8));
            Home.write(new File(getFilesDir(), "program.json"), text);
            program = found;
            named(this, found.host);
            Set<String> wanted = new HashSet<>();
            if (now != null) {
                for (Program.Track track : found.tracks) {
                    if (!now.equals(track.uri)) continue;
                    for (String one : track.voices()) fetch(one);
                }
            }
            for (Program.Track track : found.tracks) {
                wanted.addAll(track.voices());
            }
            // Later, so that the current track does not wait for the others.
            web.execute(() -> fetchAll(wanted));
            tell("");
        } catch (IOException | JSONException | IllegalArgumentException error) {
            note("the radio does not answer: " + error);
            tell(program == null ? "La radio ne répond pas. Tailscale est-il activé ?"
                    : "Radio injoignable, dernier programme gardé");
        }
    }

    private void fetchAll(Set<String> wanted) {
        try {
            for (String name : wanted) fetch(name);
        } catch (IOException error) {
            note("a voice is missing: " + error);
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
        Home.fetch(this, "/voices/" + name, voice(name), () -> true);
    }

    /** From sleeve to sleeve, in a playlist of whole albums. */
    private void album(boolean next) {
        Program.Track now = current();
        Program.Track to = now == null ? null : program.beside(now, next);
        if (to == null) return;
        show(to.album.isEmpty() ? to.title : to.album);
        web.execute(() -> {
            try {
                String body = new JSONObject().put("playlist", to.playlist).put("uri", to.uri)
                        .toString();
                Home.ask(this, "/play", body.getBytes(StandardCharsets.UTF_8), 20_000);
            } catch (IOException | JSONException | IllegalArgumentException error) {
                note("no other album: " + error);
                tell("Spotify n'a pas changé d'album");
            }
        });
    }

    /** One press gives an opinion, the same again takes it back. */
    private void say(String pressed) {
        Program.Track track = current();
        if (track == null) return;
        String says = track.marks.pressed(pressed), before = track.marks.opinion;
        track.marks.said(says);
        if (BAN.equals(says)) {
            if (remote != null) remote.getTransportControls().skipToNext();
            else press(KeyEvent.KEYCODE_MEDIA_NEXT);
        }
        web.execute(() -> {
            try {
                String body = new JSONObject().put("id", track.id).put("says", says).toString();
                byte[] back = Home.ask(this, "/say", body.getBytes(StandardCharsets.UTF_8));
                tell(new JSONObject(new String(back, StandardCharsets.UTF_8)).optString("told"));
            } catch (IOException | JSONException error) {
                note("not said: " + error);
                track.marks.opinion = before;
                tell("Non transmis, la radio ne répond pas : " + track.title);
            }
        });
    }

    /** From the notification: say it, wait for the answer, and show it there. */
    private void talk(String words) {
        Program.Track track = current();
        show("La radio réfléchit…");
        new Thread(() -> {
            String answer = "La radio n'a pas encore répondu";
            try {
                long number = Talk.say(this, words, track, null);
                for (int tries = 0; tries < 90 && running; tries++) {
                    Thread.sleep(2000);
                    Talk one = Talk.last(this).get(number);
                    if (one == null || one.state.equals("waiting")) continue;
                    answer = one.all().isEmpty() ? "C'est noté" : one.all();
                    break;
                }
            } catch (IOException | JSONException | IllegalArgumentException error) {
                note("not said: " + error);
                answer = "Non transmis, la radio ne répond pas";
            } catch (InterruptedException ended) {
                return;
            }
            String said = answer;
            if (running) web.execute(() -> {
                refresh(null); // the playlist may be another one now
                tell(said);
            });
        }).start();
    }

    /** Kept for the log of the phone, and for the radio at home, to find what went wrong. */
    private void note(String what) {
        Log.i(TAG, what);
        String at = new SimpleDateFormat("HH:mm:ss", Locale.ROOT).format(new Date());
        synchronized (journal) {
            journal.append(at).append(' ').append(what.replace('\n', ' ')).append('\n');
            if (journal.length() > 6000) journal.delete(0, journal.length() - 6000);
        }
        main.removeCallbacks(sendJournal);
        main.postDelayed(sendJournal, 5000);
    }

    /** What went wrong in the player of the files, which works without this service. */
    static void report(Context context, String what) {
        Log.i(TAG, what);
        String line = new SimpleDateFormat("HH:mm:ss", Locale.ROOT).format(new Date()) + " "
                + what.replace('\n', ' ') + "\n";
        Context app = context.getApplicationContext();
        new Thread(() -> {
            try {
                Home.ask(app, "/log", line.getBytes(StandardCharsets.UTF_8));
            } catch (IOException | IllegalArgumentException lost) {
                Log.i(TAG, "not reported: " + lost);
            }
        }).start();
    }

    private final Runnable sendJournal = () -> {
        if (!running) return;
        this.web.execute(() -> {
            String text;
            synchronized (journal) {
                text = journal.toString();
            }
            if (text.isEmpty()) return;
            try {
                Home.ask(this, "/log", text.getBytes(StandardCharsets.UTF_8));
                synchronized (journal) {
                    if (journal.indexOf(text) == 0) journal.delete(0, text.length());
                }
            } catch (IOException | IllegalArgumentException later) {
                Log.i(TAG, "the journal waits: " + later);
            }
        });
    };

    // --- The notification

    private void tell(String what) {
        main.post(() -> show(what));
    }

    private void show(String what) {
        status = what;
        Program known = program;
        Program.Track before = playing;
        playing = current();
        if (playing != null && playing.playlist != null
                && (before == null || !playing.playlist.equals(before.playlist))) {
            Shelf.played(this, playing.playlist);
        }
        next = known == null ? "" : known.next(playing);
        if (running) getSystemService(NotificationManager.class).notify(1, notification());
    }

    private Notification notification() {
        Program known = program;
        Program.Track track = current();
        String line = !status.isEmpty() ? status
                : track != null ? track.title + " – " + track.artist
                : "Prêt à parler entre les morceaux";
        Notification.Builder made = new Notification.Builder(this, "host")
                .setSmallIcon(R.drawable.logo).setColor(getColor(R.color.petrol))
                .setContentTitle(name(this)).setContentText(line)
                .setOngoing(true).setVisibility(Notification.VISIBILITY_PUBLIC)
                .setContentIntent(PendingIntent.getActivity(this, 0,
                        new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE));
        made.setStyle(new Notification.BigTextStyle().bigText(line));
        // Android shows three of them.
        if (player != null) made.addAction(button("Passer", PASS));
        if (track != null) {
            made.addAction(button(track.marks.liked() ? "Aimé ♥\uFE0E" : "J'aime", LIKE));
            if (player == null) {
                boolean albums = known.beside(track, true) != null;
                made.addAction(albums ? button("Album suivant", NEXT_ALBUM)
                        : button("Plus jamais", BAN));
            }
        }
        made.addAction(answered());
        if (player == null && track == null) made.addAction(button("Arrêter", STOP));
        return made.build();
    }

    private Notification.Action answered() {
        // What is written goes into the intent: this one may be changed, by the system only.
        PendingIntent said = PendingIntent.getService(this, 1,
                new Intent(this, HostService.class).setAction(TALK), PendingIntent.FLAG_MUTABLE);
        return new Notification.Action.Builder(null, "Dire…", said).addRemoteInput(
                new RemoteInput.Builder(TALK).setLabel("Dire à la radio…").build()).build();
    }

    private Notification.Action button(String text, String action) {
        PendingIntent pressed = PendingIntent.getService(this, 0,
                new Intent(this, HostService.class).setAction(action), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Action.Builder(null, text, pressed).build();
    }
}
