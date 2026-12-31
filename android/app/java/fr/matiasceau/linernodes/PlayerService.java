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
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.MediaPlayer;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Plays the radio's own files, the host included, from the machine at home. */
public final class PlayerService extends Service {
    static final String PLAY = "play", TOGGLE = "toggle", NEXT = "next", BACK = "back";
    static final String LIKE = "like", BAN = "ban", SEEK = "seek", STOP = "stop";
    private static final int AHEAD = 3; // fetched before their turn, for a tunnel or a lift

    // What the screen shows.
    static volatile PlayerService running;
    static volatile List<Radio> radios = List.of();
    static volatile Radio radio;
    static volatile int index;
    static volatile String status = "";

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService ahead = Executors.newSingleThreadExecutor();
    private final ExecutorService web = Executors.newSingleThreadExecutor();
    private AudioManager audio;
    private AudioFocusRequest focus;
    private MediaSession session;
    private MediaPlayer player;
    private boolean ready, wanted, resume; // prepared; should play; paused by another sound
    private long beganAt;
    private volatile int turn; // changes with the track: what was asked before is of no use
    private volatile Bitmap cover;

    private final BroadcastReceiver noisy = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent said) {
            pause(); // the headphones are gone: not aloud
        }
    };

    @Override
    public void onCreate() {
        audio = getSystemService(AudioManager.class);
        getSystemService(NotificationManager.class).createNotificationChannel(
                new NotificationChannel("player", "Lecteur", NotificationManager.IMPORTANCE_LOW));
        session = new MediaSession(this, "LinerNodes");
        session.setCallback(new MediaSession.Callback() {
            @Override
            public void onPlay() {
                play();
            }

            @Override
            public void onPause() {
                pause();
            }

            @Override
            public void onSkipToNext() {
                go(index + 1);
            }

            @Override
            public void onSkipToPrevious() {
                back();
            }

            @Override
            public void onSeekTo(long place) {
                seek((int) place);
            }

            @Override
            public void onStop() {
                stopSelf();
            }

            @Override
            public void onCustomAction(String action, Bundle more) {
                say(action);
            }
        });
        session.setActive(true);
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                .setAudioAttributes(kind(false)).setOnAudioFocusChangeListener(this::others, main)
                .build();
        startForeground(2, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        registerReceiver(noisy, new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
        running = this;
        web.execute(this::send);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int id) {
        String action = intent == null || intent.getAction() == null ? "" : intent.getAction();
        switch (action) {
            case PLAY -> {
                String asked = intent.getStringExtra("radio");
                for (Radio one : radios) {
                    if (one.id.equals(asked)) begin(one, intent.getIntExtra("index", 0));
                }
            }
            case TOGGLE -> {
                if (wanted) pause();
                else play();
            }
            case NEXT -> go(index + 1);
            case BACK -> back();
            case SEEK -> seek(intent.getIntExtra("place", 0));
            case LIKE, BAN -> say(action);
            default -> { }
        }
        if (STOP.equals(action) || radio == null) stopSelf();
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        leave(false);
        running = null;
        radio = null;
        unregisterReceiver(noisy);
        audio.abandonAudioFocusRequest(focus);
        session.release();
        main.removeCallbacksAndMessages(null);
        ahead.shutdownNow();
        web.shutdown(); // what was heard still goes home
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // --- What plays

    static Radio.Item current() {
        Radio known = radio;
        int at = index;
        return known == null || at >= known.items.size() ? null : known.items.get(at);
    }

    boolean playing() {
        return wanted;
    }

    boolean loading() {
        return wanted && !ready;
    }

    int position() {
        return ready ? player.getCurrentPosition() : 0;
    }

    int duration() {
        Radio.Item item = current();
        int known = ready ? player.getDuration() : 0;
        return known > 0 ? known : item == null ? 0 : item.seconds * 1000;
    }

    private void begin(Radio asked, int at) {
        leave(false);
        radio = asked;
        wanted = true;
        open(at);
    }

    /** The owner goes elsewhere in the playlist. */
    private void go(int at) {
        leave(player != null && ready && position() < duration() / 2);
        wanted = true;
        open(at);
    }

    private void back() {
        if (position() > 4000 || index == 0) seek(0);
        else go(index - 1);
    }

    private void open(int at) {
        if (radio == null) return;
        Set<String> banned = kept().getStringSet("banned", Set.of());
        while (at < radio.items.size() && banned.contains(radio.items.get(at).id)) at++;
        if (at >= radio.items.size()) {
            kept().edit().remove("at:" + radio.id).apply();
            stopSelf(); // the end of the radio
            return;
        }
        index = at;
        cover = null;
        int now = ++turn;
        Radio.Item item = radio.items.get(at);
        kept().edit().putString("at:" + radio.id, radio.madeAt + ":" + at).apply();
        status = "";
        load(item, true);
        show();
        Radio playing = radio;
        int from = at;
        ahead.execute(() -> prepare(playing, from, now));
        web.execute(this::send); // what waited for the network
    }

    private void load(Radio.Item item, boolean mayKeep) {
        File here = sound(item);
        boolean local = mayKeep && here.exists();
        MediaPlayer made = new MediaPlayer();
        player = made;
        ready = false;
        made.setAudioAttributes(kind(item.host));
        made.setWakeMode(this, PowerManager.PARTIAL_WAKE_LOCK);
        made.setOnPreparedListener(p -> {
            if (p != player) return;
            ready = true;
            if (wanted) play();
            else show();
        });
        made.setOnCompletionListener(p -> {
            if (p != player) return;
            leave(false);
            open(index + 1);
        });
        made.setOnErrorListener((p, what, extra) -> {
            if (p != player) return true;
            Log.i(HostService.TAG, "cannot play " + item.title + ": " + what + ", " + extra);
            if (local && here.delete()) {
                leave(false);
                load(item, false);
            } else {
                failed();
            }
            return true;
        });
        try {
            made.setDataSource(local ? here.getPath() : Home.address(this, "/sounds/" + item.id));
            made.prepareAsync();
        } catch (IOException | IllegalStateException error) {
            Log.i(HostService.TAG, "cannot open " + item.title + ": " + error);
            failed();
        }
    }

    /** Wait for the owner, and do not run through a playlist that nobody gives. */
    private void failed() {
        leave(false);
        wanted = false;
        status = "Ce titre n'arrive pas. Tailscale est-il activé ? Lecture pour réessayer, "
                + "ou titre suivant.";
        show();
    }

    private void play() {
        wanted = true;
        resume = false;
        if (player == null) {
            open(index); // after a failure
            return;
        }
        if (ready) {
            if (audio.requestAudioFocus(focus) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
                wanted = false;
            } else {
                if (beganAt == 0) beganAt = System.currentTimeMillis() / 1000;
                player.start();
            }
        }
        show();
    }

    private void pause() {
        wanted = false;
        resume = false;
        if (ready && player.isPlaying()) player.pause();
        show();
    }

    private void seek(int place) {
        if (ready) player.seekTo(place);
        show();
        main.postDelayed(this::show, 300); // once it is there
    }

    /** A call, another music, or the voice of the host between two tracks of Spotify. */
    private void others(int change) {
        if (change == AudioManager.AUDIOFOCUS_GAIN) {
            if (resume) play();
        } else if (change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) {
            boolean was = wanted;
            pause();
            resume = was;
        } else if (change == AudioManager.AUDIOFOCUS_LOSS) {
            pause();
        }
    }

    /** Close the current sound, and remember how it went. */
    private void leave(boolean skipped) {
        Radio.Item item = current();
        if (item != null && !item.host && beganAt > 0) {
            int seconds = position() / 1000;
            try {
                keep("/heard", new JSONObject().put("id", item.id).put("at", beganAt)
                        .put("seconds", seconds).put("skipped", skipped));
            } catch (JSONException impossible) {
                throw new IllegalStateException(impossible);
            }
        }
        beganAt = 0;
        ready = false;
        if (player != null) player.release();
        player = null;
    }

    private void say(String says) {
        Radio.Item item = current();
        if (item == null || item.host) return;
        try {
            keep("/say", new JSONObject().put("id", item.id).put("says", says));
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
        if (BAN.equals(says)) {
            // The playlist still names it: this phone passes over it from now on.
            Set<String> banned = new HashSet<>(kept().getStringSet("banned", Set.of()));
            banned.add(item.id);
            kept().edit().putStringSet("banned", banned).apply();
            go(index + 1);
            status = "Plus jamais : " + item.title;
        } else {
            status = "Aimé : " + item.title;
        }
        show();
    }

    // --- The radio at home

    private SharedPreferences kept() {
        return HostService.kept(this);
    }

    private File sound(Radio.Item item) {
        return new File(new File(getCacheDir(), "originals"), item.id);
    }

    /** The cover, then the next sounds, one after the other, until the track changes. */
    private void prepare(Radio playing, int from, int asked) {
        Radio.Item item = playing.items.get(from);
        Set<String> wantedHere = new HashSet<>();
        List<Radio.Item> next = playing.items.subList(Math.max(0, from - 1),
                Math.min(playing.items.size(), from + AHEAD + 1));
        for (Radio.Item one : next) wantedHere.add(one.id);
        File[] here = new File(getCacheDir(), "originals").listFiles();
        for (File old : here == null ? new File[0] : here) {
            if (!wantedHere.contains(old.getName())) old.delete();
        }
        if (!item.host) {
            File picture = new File(new File(getCacheDir(), "covers"), item.id);
            try {
                Home.fetch(this, "/covers/" + item.id, picture, () -> true);
            } catch (IOException none) {
                Log.i(HostService.TAG, "no cover: " + none.getMessage());
            }
            Bitmap found = BitmapFactory.decodeFile(picture.getPath());
            main.post(() -> {
                if (turn != asked) return;
                cover = found;
                show();
            });
        }
        for (int i = from + 1; i <= from + AHEAD && i < playing.items.size(); i++) {
            if (turn != asked) return;
            Radio.Item one = playing.items.get(i);
            int place = i;
            try {
                // A whole FLAC is heavy: what the owner went past leaves the network to the rest.
                Home.fetch(this, "/sounds/" + one.id, sound(one), () -> radio == playing
                        && place > index && place <= index + AHEAD);
            } catch (IOException later) {
                Log.i(HostService.TAG, "not ahead: " + later.getMessage());
            }
        }
    }

    /** Without network it waits on the phone, and goes with what comes next. */
    private void keep(String path, JSONObject what) {
        web.execute(() -> {
            try {
                JSONArray waiting = new JSONArray(kept().getString("waiting", "[]"));
                waiting.put(new JSONObject().put("path", path).put("body", what));
                kept().edit().putString("waiting", waiting.toString()).commit();
            } catch (JSONException impossible) {
                throw new IllegalStateException(impossible);
            }
            send();
        });
    }

    private void send() {
        try {
            JSONArray waiting = new JSONArray(kept().getString("waiting", "[]"));
            while (waiting.length() > 0) {
                JSONObject one = waiting.getJSONObject(0);
                try {
                    Home.ask(this, one.getString("path"),
                            one.getString("body").getBytes(StandardCharsets.UTF_8));
                } catch (Home.Refused never) {
                    // The track left the playlists since.
                    Log.i(HostService.TAG, "refused: " + one + ": " + never.getMessage());
                }
                waiting.remove(0);
                kept().edit().putString("waiting", waiting.toString()).commit();
            }
        } catch (IOException | JSONException later) {
            Log.i(HostService.TAG, "it waits: " + later);
        }
    }

    /** The radios there are, asked at home, else the last ones known. Not on the main thread. */
    static void refresh(Context context) {
        File place = new File(context.getFilesDir(), "radios.json");
        try {
            byte[] text = Home.ask(context, "/radios.json", null);
            String said = new String(text, StandardCharsets.UTF_8);
            radios = Radio.all(said);
            HostService.named(context, new org.json.JSONObject(said).optString("host"));
            Home.write(place, text);
        } catch (IOException | JSONException | IllegalArgumentException error) {
            Log.i(HostService.TAG, "the radios are not known: " + error);
            if (!radios.isEmpty() || !place.exists()) return;
            try {
                radios = Radio.all(new String(Files.readAllBytes(place.toPath()),
                        StandardCharsets.UTF_8));
            } catch (IOException | JSONException broken) {
                Log.i(HostService.TAG, "nothing kept: " + broken);
            }
        }
    }

    /** Where the owner was in this playlist. */
    static int last(Context context, Radio radio) {
        String[] known = HostService.kept(context).getString("at:" + radio.id, "").split(":");
        return known.length == 2 && known[0].equals("" + radio.madeAt)
                ? Integer.parseInt(known[1]) : 0;
    }

    // --- What the phone shows

    private static AudioAttributes kind(boolean host) {
        return new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(host ? AudioAttributes.CONTENT_TYPE_SPEECH
                        : AudioAttributes.CONTENT_TYPE_MUSIC).build();
    }

    private void show() {
        if (running == null) return;
        Radio.Item item = current();
        if (item == null) return;
        MediaMetadata.Builder said = new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, item.title)
                .putString(MediaMetadata.METADATA_KEY_ARTIST,
                        item.host ? HostService.name(this) : item.artist)
                .putLong(MediaMetadata.METADATA_KEY_DURATION, duration());
        if (cover != null) said.putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, cover);
        session.setMetadata(said.build());
        PlaybackState.Builder state = new PlaybackState.Builder()
                .setActions(PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE
                        | PlaybackState.ACTION_PLAY_PAUSE | PlaybackState.ACTION_SKIP_TO_NEXT
                        | PlaybackState.ACTION_SKIP_TO_PREVIOUS | PlaybackState.ACTION_SEEK_TO
                        | PlaybackState.ACTION_STOP)
                .setState(!wanted ? PlaybackState.STATE_PAUSED
                        : ready ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_BUFFERING,
                        position(), 1);
        if (!item.host) {
            state.addCustomAction(LIKE, "J'aime", R.drawable.like);
            state.addCustomAction(BAN, "Plus jamais", R.drawable.ban);
        }
        session.setPlaybackState(state.build());
        getSystemService(NotificationManager.class).notify(2, notification());
    }

    private Notification notification() {
        Radio.Item item = current();
        return new Notification.Builder(this, "player").setSmallIcon(R.drawable.logo)
                .setColor(getColor(R.color.petrol))
                .setContentTitle(item == null ? "LinerNodes" : item.title)
                .setContentText(item == null ? "" : item.host ? HostService.name(this) : item.artist)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setStyle(new Notification.MediaStyle().setMediaSession(session.getSessionToken()))
                .setContentIntent(PendingIntent.getActivity(this, 0,
                        new Intent(this, PlayerActivity.class), PendingIntent.FLAG_IMMUTABLE))
                .build();
    }

    Bitmap cover() {
        return cover;
    }
}
