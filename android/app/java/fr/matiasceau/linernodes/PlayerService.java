package fr.matiasceau.linernodes;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaDescription;
import android.media.MediaMetadata;
import android.media.MediaPlayer;
import android.media.browse.MediaBrowser;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.ConnectivityManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.Process;
import android.os.SystemClock;
import android.service.media.MediaBrowserService;
import android.util.Log;
import android.view.View;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Plays the radio's own files, the host included, from the machine at home. The car sees it as
 * any music app: it shows the playlists there, and what plays.
 */
public final class PlayerService extends MediaBrowserService {
    static final String PLAY = "play", TOGGLE = "toggle", NEXT = "next", BACK = "back";
    static final String LIKE = Marks.LIKE, BAN = Marks.BAN, SEEK = "seek", STOP = "stop";
    static final String NEXT_ALBUM = "next album", BACK_ALBUM = "back album";
    // Fetched before their turn, for a tunnel or a lift. More at home, before the road.
    private static final int AHEAD = 3, AHEAD_HOME = 10;
    private static final int TRIES = 60; // some twenty minutes without network
    private static final long AWAY = 15_000; // later than this, the live radio went on
    private static final long NEWS = 40_000; // the host may have recorded what comes next
    private static final int DRIFT = 45; // seconds away from the air, before going back to it
    private static final int LOOK = 500, PAST = 1000; // milliseconds: is the track over?
    private static final int STILL = 4000, STUCK = 30_000; // without a step forward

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
    private MediaPlayer after; // opened already, so that no silence comes between two tracks
    private int afterAt;
    private boolean ready, wanted, resume; // prepared; should play; paused by another sound
    private volatile String station = Radio.LIVE; // the last one asked for
    private boolean drifted; // what plays is no longer what is on the air
    private boolean tuning, held; // the live radio is asked for; Android keeps us alive
    private boolean trouble; // nothing plays, and the owner must do something
    private int startAt, reached, tries, passed; // milliseconds, twice; then failures
    private long beganAt, pausedAt, movedAt;
    private int seen; // where the sound was then
    private volatile int turn; // changes with the track: what was asked before is of no use
    private volatile Bitmap cover;
    private Radio queued; // the one whose list the car has
    private int queuedAt;

    private final BroadcastReceiver noisy = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent said) {
            pause(); // the headphones are gone: not aloud
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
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
            public void onSkipToQueueItem(long id) {
                go((int) id);
            }

            @Override
            public void onSeekTo(long place) {
                seek((int) place);
            }

            @Override
            public void onStop() {
                close();
            }

            @Override
            public void onPlayFromMediaId(String id, Bundle more) {
                chosen(id);
            }

            @Override
            public void onPlayFromSearch(String words, Bundle more) {
                spoken(words == null ? "" : words);
            }

            @Override
            public void onCustomAction(String action, Bundle more) {
                switch (action) {
                    case NEXT_ALBUM, BACK_ALBUM -> album(action.equals(NEXT_ALBUM));
                    case LIKE, BAN -> press(action);
                    default -> { }
                }
            }
        });
        session.setSessionActivity(PendingIntent.getActivity(this, 0,
                new Intent(this, PlayerActivity.class), PendingIntent.FLAG_IMMUTABLE));
        session.setPlaybackState(state(PlaybackState.STATE_NONE).build());
        session.setActive(true);
        setSessionToken(session.getSessionToken());
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                .setAudioAttributes(kind(false)).setOnAudioFocusChangeListener(this::others, main)
                .build();
        registerReceiver(noisy, new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
        running = this;
        web.execute(this::send);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int id) {
        startForeground(2, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        held = true;
        String action = intent == null || intent.getAction() == null ? "" : intent.getAction();
        switch (action) {
            case PLAY -> {
                String asked = intent.getStringExtra("radio");
                if (Radio.onAir(asked)) tune(asked);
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
            case NEXT_ALBUM, BACK_ALBUM -> album(action.equals(NEXT_ALBUM));
            case SEEK -> seek(intent.getIntExtra("place", 0));
            case LIKE, BAN, Marks.NONE -> say(action);
            default -> { }
        }
        if (STOP.equals(action) || radio == null && !tuning && !trouble) close();
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        leave(false);
        running = null;
        radio = null;
        status = "";
        unregisterReceiver(noisy);
        audio.abandonAudioFocusRequest(focus);
        session.release();
        main.removeCallbacksAndMessages(null);
        ahead.shutdownNow();
        web.shutdown(); // what was heard still goes home
        super.onDestroy();
    }

    /** From the car nobody started us, and Android would stop the sound with the screen off. */
    private void hold() {
        if (held) return;
        try {
            startForegroundService(new Intent(this, PlayerService.class));
        } catch (IllegalStateException refused) {
            Log.i(HostService.TAG, "played as long as the car listens: " + refused);
        }
    }

    /** Nothing plays any more. The car may still look at the playlists. */
    private void close() {
        leave(false);
        turn++;
        radio = null;
        wanted = resume = tuning = trouble = held = false;
        status = "";
        audio.abandonAudioFocusRequest(focus);
        session.setPlaybackState(state(PlaybackState.STATE_NONE).build());
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    // --- What plays

    static Radio.Item current() {
        Radio known = radio;
        int at = index;
        return known == null || at >= known.items.size() ? null : known.items.get(at);
    }

    /** The track that plays, or the one the host speaks of. */
    static Radio.Item track() {
        Radio known = radio;
        int at = index;
        return known == null || at >= known.items.size() ? null
                : known.items.get(known.track(at));
    }

    boolean playing() {
        return wanted;
    }

    String tuned() {
        return Radio.name(station);
    }

    boolean loading() {
        return wanted && !ready;
    }

    int position() {
        if (!ready) return startAt;
        try {
            return reached = player.getCurrentPosition();
        } catch (IllegalStateException broken) {
            return reached; // it has just failed
        }
    }

    int duration() {
        Radio.Item item = current();
        int known = 0;
        try {
            if (ready) known = player.getDuration();
        } catch (IllegalStateException broken) {
            Log.i(HostService.TAG, "no length: " + broken);
        }
        return known > 0 ? known : item == null ? 0 : item.seconds * 1000;
    }

    private void begin(Radio asked, int at) {
        leave(false);
        tuning = false;
        radio = asked;
        wanted = true;
        drifted = false;
        kept().edit().putString("last", asked.id).apply();
        hold();
        open(at, 0, null);
    }

    /** Join a radio that never stops where it is, in the middle of a track. */
    private void tune(String asked) {
        station = asked;
        drifted = false;
        leave(false);
        radio = null;
        index = 0;
        wanted = tuning = true;
        trouble = false;
        if (tries < 3) status = "Connexion à la radio…";
        kept().edit().putString("last", asked).apply();
        int now = ++turn;
        hold();
        show();
        web.execute(() -> {
            Radio found = null;
            int place = 0;
            try {
                JSONObject said = new JSONObject(new String(Home.ask(this, "/" + asked + ".json",
                        null, 60_000), StandardCharsets.UTF_8));
                found = Radio.live(said);
                place = said.getInt("position");
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "nothing on the air: " + error);
            }
            Radio got = found;
            int since = place;
            main.post(() -> {
                if (turn != now) return;
                tuning = false;
                if (got == null && ++tries <= TRIES) {
                    tuning = true;
                    status = tries < 3 ? "Connexion à la radio…" : "Le réseau manque : la radio "
                            + "reprendra seule. Tailscale est-il activé ?";
                    show();
                    main.postDelayed(() -> {
                        if (turn == now) tune(asked);
                    }, Math.min(20_000, 1500L * tries));
                    return;
                }
                if (got == null || got.items.isEmpty()) {
                    trouble = true;
                    wanted = false;
                    tries = 0;
                    status = got == null ? Asking.AWAY
                            : "Il n'y a pas encore de quoi faire une radio dans vos fichiers.";
                    show();
                    return;
                }
                radio = got;
                // Where the air is, the words of the host included.
                int at = 0, left = since;
                while (at < got.items.size() - 1 && got.items.get(at).host
                        && left >= got.items.get(at).seconds) {
                    left -= got.items.get(at++).seconds;
                }
                open(at, left > 5 ? left * 1000 : 0, null);
            });
        });
    }

    /** What played last, or the radio that never stops: the car starts without a word. */
    private void again() {
        String last = kept().getString("last", Radio.LIVE);
        for (Radio one : radios) {
            if (one.id.equals(last)) {
                begin(one, last(this, one));
                return;
            }
        }
        if (Radio.onAir(last) || !radios.isEmpty()) {
            tune(Radio.onAir(last) ? last : Radio.LIVE);
            return;
        }
        tuning = true; // the car came before the app was opened
        web.execute(() -> {
            refresh(this);
            main.post(() -> {
                if (radios.isEmpty()) kept().edit().putString("last", Radio.LIVE).apply();
                if (radio == null && tuning) again();
            });
        });
    }

    /** The owner goes elsewhere in the playlist. */
    private void go(int at) {
        if (radio == null || radio.live()) return;
        leave(player != null && ready && position() < duration() / 2);
        wanted = true;
        open(at, 0, null);
    }

    private void back() {
        if (radio == null || radio.live()) return;
        if (position() > 4000 || index == 0) seek(0);
        else go(index - 1);
    }

    /** From sleeve to sleeve. After the last one, the playlist is over. */
    private void album(boolean next) {
        if (radio == null || radio.live()) return;
        int at = Albums.beside(radio.albums(), index, next);
        if (at >= 0) go(at);
        else close();
    }

    /** The first place from there that the owner does not refuse. */
    private int follows(int at) {
        if (radio.live()) return at; // what is on the air is on, and the refusal serves later
        Set<String> banned = kept().getStringSet("banned", Set.of());
        while (at < radio.items.size()
                && banned.contains(radio.items.get(radio.track(at)).id)) at++;
        return at;
    }

    /** From this millisecond, and with this player when it plays already. */
    private void open(int from, int place, MediaPlayer chained) {
        if (radio == null) return;
        int at = follows(from);
        if (at >= radio.items.size() || drifted) {
            if (radio.live()) {
                tune(radio.id);
                return;
            }
            kept().edit().remove("at:" + radio.id).apply();
            close(); // the end of the radio
            return;
        }
        index = at;
        startAt = reached = at == from ? place : 0;
        tries = 0;
        pausedAt = 0;
        cover = null;
        status = "";
        trouble = false;
        int now = ++turn;
        Radio.Item item = radio.items.get(at);
        if (!radio.live()) {
            kept().edit().putString("at:" + radio.id, radio.madeAt + ":" + at).apply();
        }
        if (chained == null) {
            load(item, true);
        } else {
            player = chained;
            ready = true;
            passed = 0;
            beganAt = System.currentTimeMillis() / 1000;
            watch();
        }
        show();
        if (radio.live() && !item.host) onAir(item, now);
        else fetch(now);
        web.execute(this::send); // what waited for the network
    }

    private void fetch(int now) {
        Radio playing = radio;
        int from = index;
        ahead.execute(() -> prepare(playing, from, now));
    }

    /** The host gets to work once somebody listens, and the radio tells what comes next. */
    private void onAir(Radio.Item heard, int now) {
        int number = heard.number;
        String on = radio.id;
        web.execute(() -> {
            Radio found = null;
            int since = 0;
            try {
                String said = new JSONObject().put("begins", number).put("on", on).toString();
                JSONObject answer = new JSONObject(new String(Home.ask(this, "/live",
                        said.getBytes(StandardCharsets.UTF_8), 60_000), StandardCharsets.UTF_8));
                found = Radio.live(answer);
                since = answer.getInt("position");
            } catch (IOException | JSONException | IllegalArgumentException later) {
                Log.i(HostService.TAG, "it goes on with what it knows: " + later);
            }
            Radio got = found;
            int there = since;
            main.post(() -> {
                if (turn != now || radio == null) return;
                if (got != null) {
                    replace(got, number);
                    // After a long tunnel, go back to what is on. Not in the middle of a track.
                    long air = got.items.isEmpty() ? 0 : got.items.get(0).startsAt + there;
                    long here = heard.startsAt + position() / 1000;
                    for (Radio.Item one : got.items) {
                        if (!one.host && one.number == number) here = one.startsAt
                                + position() / 1000;
                    }
                    drifted = air > 0 && Math.abs(air - here) > DRIFT;
                }
                fetch(now);
                main.postDelayed(() -> news(number, now), NEWS);
            });
        });
    }

    /** The host speaks before a track that comes: it was not recorded when this one began. */
    private void news(int number, int now) {
        if (turn != now || !wanted) return;
        main.postDelayed(() -> news(number, now), NEWS);
        String on = radio.id;
        web.execute(() -> {
            try {
                Radio got = Radio.live(new JSONObject(new String(Home.ask(this,
                        "/" + on + ".json", null), StandardCharsets.UTF_8)));
                main.post(() -> {
                    if (turn != now || radio == null || !replace(got, number)) return;
                    fetch(now);
                });
            } catch (IOException | JSONException | IllegalArgumentException later) {
                Log.i(HostService.TAG, "no news of the air: " + later);
            }
        });
    }

    /** Take what comes next from this list, without touching what plays. */
    private boolean replace(Radio got, int number) {
        StringBuilder before = new StringBuilder(), then = new StringBuilder();
        for (Radio.Item one : radio.items) before.append(one.id).append(one.text);
        for (Radio.Item one : got.items) then.append(one.id).append(one.text);
        before.append(radio.presented == null ? "" : radio.presented.id);
        then.append(got.presented == null ? "" : got.presented.id);
        if (before.toString().contentEquals(then)) return false;
        for (int i = 0; i < got.items.size(); i++) {
            Radio.Item one = got.items.get(i);
            if (one.host || one.number != number) continue;
            radio = got;
            index = i;
            unchain();
            chain();
            show();
            return true;
        }
        return false;
    }

    private MediaPlayer made(Radio.Item item) {
        MediaPlayer made = new MediaPlayer();
        made.setAudioAttributes(kind(item.host));
        made.setWakeMode(this, PowerManager.PARTIAL_WAKE_LOCK);
        made.setOnCompletionListener(p -> {
            if (p == player) over();
        });
        return made;
    }

    /** The track is over: the next one plays already, or begins now. */
    private void over() {
        int next = follows(index + 1);
        MediaPlayer goes = after != null && afterAt == next && !drifted ? after : null;
        if (goes != null) after = null; // not to be closed with this one
        leave(false);
        try {
            if (goes != null && !goes.isPlaying()) goes.start();
        } catch (IllegalStateException early) {
            Log.i(HostService.TAG, "not open yet: " + early);
            goes.release();
            goes = null;
        }
        open(next, 0, goes);
    }

    /**
     * In a car, Android did not always tell that a track was over: the clock of the player went
     * on for minutes, in silence. So look at it, and go on.
     */
    private final Runnable look = this::look;

    private void watch() {
        main.removeCallbacks(look);
        seen = -1;
        movedAt = SystemClock.elapsedRealtime();
        main.postDelayed(look, LOOK);
    }

    private void look() {
        if (player == null || !ready || !wanted || radio == null) return;
        main.postDelayed(look, LOOK);
        int here = position(), known = duration();
        // A length may be a guess: believe the longest, not to cut a track.
        int end = Math.max(known, current().seconds * 1000);
        long now = SystemClock.elapsedRealtime();
        if (here != seen) {
            seen = here;
            movedAt = now;
        }
        long still = now - movedAt;
        if (follower()) {
            over();
        } else if (end > 0 && here > end + PAST || known > 0 && here > known - STILL && still > STILL) {
            HostService.report(this, "the end of " + current().title + " was not told: at "
                    + here / 1000 + " s of " + end / 1000 + ", " + route());
            over();
        } else if (still > STUCK) {
            HostService.report(this, current().title + " is stuck at " + here / 1000 + " s, "
                    + route());
            failed();
        }
    }

    /** Android began the next track itself. What tells it may still be on its way. */
    private boolean follower() {
        try {
            return after != null && after.isPlaying();
        } catch (IllegalStateException early) {
            return false;
        }
    }

    /** Where the sound goes, by its number in AudioDeviceInfo: a car is not a loudspeaker. */
    private String route() {
        AudioDeviceInfo to = player == null ? null : player.getRoutedDevice();
        return "to the device of type " + (to == null ? "unknown" : to.getType());
    }

    private void load(Radio.Item item, boolean mayKeep) {
        File here = sound(item);
        boolean local = mayKeep && here.exists();
        MediaPlayer made = made(item);
        player = made;
        ready = false;
        made.setOnPreparedListener(p -> {
            if (p != player) return;
            ready = true;
            if (tries > 0) fetch(turn); // what comes next was not fetched either
            tries = passed = 0;
            status = "";
            if (startAt > 0) p.seekTo(startAt, MediaPlayer.SEEK_CLOSEST);
            chain();
            if (wanted) play();
            else show();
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

    /** Open the next sound before the end of this one: an album has no holes. */
    private void chain() {
        if (after != null || player == null || !ready || radio == null) return;
        int at = follows(index + 1);
        if (at >= radio.items.size() || !sound(radio.items.get(at)).exists()) return;
        Radio.Item item = radio.items.get(at);
        MediaPlayer made = made(item);
        after = made;
        afterAt = at;
        made.setOnPreparedListener(p -> {
            if (p != after || player == null || !ready) return;
            try {
                player.setNextMediaPlayer(p);
            } catch (IllegalStateException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not chained: " + error);
                unchain();
            }
        });
        made.setOnErrorListener((p, what, extra) -> {
            if (p == after) {
                sound(item).delete();
                unchain();
            } else if (p == player) {
                failed();
            }
            return true;
        });
        try {
            made.setDataSource(sound(item).getPath());
            made.prepareAsync();
        } catch (IOException | IllegalStateException error) {
            Log.i(HostService.TAG, "not chained: " + error);
            unchain();
        }
    }

    private void unchain() {
        if (after == null) return;
        try {
            if (player != null) player.setNextMediaPlayer(null);
        } catch (IllegalStateException broken) {
            Log.i(HostService.TAG, "no longer chained: " + broken);
        }
        after.release();
        after = null;
    }

    /** Without network, go to what is on the phone, else wait for it to come back. */
    private void failed() {
        int place = position();
        leave(false);
        startAt = place;
        drifted = false;
        for (int at = follows(index + 1); at < radio.items.size() && at <= index + AHEAD_HOME;
                at = follows(at + 1)) {
            if (radio.items.get(at).host || !sound(radio.items.get(at)).exists()) continue;
            open(radio.opening(at) > index ? radio.opening(at) : at, 0, null);
            return;
        }
        int now = turn;
        if (++tries > TRIES || !wanted) {
            wanted = false;
            trouble = true;
            status = "Ce titre n'arrive pas. Tailscale est-il activé ? Lecture pour réessayer, "
                    + "ou titre suivant.";
            show();
            return;
        }
        status = "Le réseau manque : la musique reprendra seule.";
        show();
        main.postDelayed(() -> {
            if (turn != now || !wanted || player != null) return;
            if (radio.live()) tune(radio.id); // where the air is by then
            else load(current(), true);
        }, Math.min(20_000, 1500L * tries));
        if (tries == 4) web.execute(() -> missing(now)); // is it the network, or this sound?
    }

    /** The radio answers, but does not have this sound: go on. Not through a whole playlist. */
    private void missing(int now) {
        try {
            Home.ask(this, "/talks.json", null);
        } catch (IOException away) {
            return;
        }
        main.post(() -> {
            if (turn != now || ready || passed > 3) return;
            int some = ++passed;
            leave(false);
            open(index + 1, 0, null);
            passed = some;
        });
    }

    private void play() {
        wanted = true;
        resume = false;
        if (radio == null) {
            if (!tuning) again();
            return;
        }
        long away = pausedAt == 0 ? 0 : System.currentTimeMillis() - pausedAt;
        // Without a player, it was turned off or the network was missing.
        if (radio.live() && (player == null || away > AWAY)) {
            tune(radio.id);
            return;
        }
        hold();
        if (player == null) {
            open(index, startAt, null); // after a failure
            return;
        }
        if (ready) {
            if (audio.requestAudioFocus(focus) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
                wanted = false;
            } else {
                if (beganAt == 0) beganAt = System.currentTimeMillis() / 1000;
                player.start();
                pausedAt = 0;
                watch();
            }
        }
        show();
    }

    /** The owner stops the sound. A radio has no pause: it is turned off, and goes on. */
    private void pause() {
        if (radio != null && radio.live() || tuning) off();
        else hush();
    }

    private void off() {
        leave(false);
        turn++;
        wanted = resume = tuning = false;
        startAt = 0;
        if (radio == null) {
            close();
            return;
        }
        status = "Radio éteinte. Elle continue sans vous : Écouter pour la rejoindre.";
        audio.abandonAudioFocusRequest(focus);
        show();
    }

    private void hush() {
        wanted = false;
        resume = false;
        if (ready && player.isPlaying()) {
            player.pause();
            pausedAt = System.currentTimeMillis();
        }
        show();
    }

    private void seek(int place) {
        if (radio == null || radio.live()) return;
        if (ready) {
            player.seekTo(place, MediaPlayer.SEEK_CLOSEST);
            reached = place;
        }
        show();
        main.postDelayed(this::show, 300); // once it is there
    }

    /** A call, another music, or the voice of the host between two tracks of Spotify. */
    private void others(int change) {
        if (change == AudioManager.AUDIOFOCUS_GAIN) {
            if (resume) play();
        } else if (change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) {
            boolean was = wanted;
            hush();
            resume = was;
        } else if (change == AudioManager.AUDIOFOCUS_LOSS) {
            pause();
        }
    }

    /** Close the current sound, and remember how it went. */
    private void leave(boolean skipped) {
        Radio.Item item = current();
        if (item != null && !item.host && beganAt > 0) {
            int seconds = Math.min(position(), Math.max(duration(), item.seconds * 1000)) / 1000;
            try {
                keep("/heard", new JSONObject().put("id", item.id).put("at", beganAt)
                        .put("seconds", seconds).put("skipped", skipped));
            } catch (JSONException impossible) {
                throw new IllegalStateException(impossible);
            }
        }
        unchain();
        beganAt = 0;
        ready = false;
        if (player != null) player.release();
        player = null;
    }

    /** One press gives an opinion, the same again takes it back. */
    private void press(String says) {
        Radio.Item item = track();
        if (item != null) say(item.marks.pressed(says));
    }

    private void say(String says) {
        Radio.Item item = track();
        if (item == null) return;
        try {
            keep("/say", new JSONObject().put("id", item.id).put("says", says));
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
        item.marks.said(says);
        // The playlist still names it: this phone passes over it from now on.
        banned(this, item.id, BAN.equals(says));
        if (BAN.equals(says)) go(radio.track(index) + 1); // but on the air it ends first
        status = (BAN.equals(says) ? "Plus jamais : " : LIKE.equals(says) ? "Aimé : "
                : "Avis retiré : ") + item.title;
        show();
    }

    static void banned(Context context, String id, boolean now) {
        SharedPreferences kept = HostService.kept(context);
        Set<String> banned = new HashSet<>(kept.getStringSet("banned", Set.of()));
        if (now ? banned.add(id) : banned.remove(id)) {
            kept.edit().putStringSet("banned", banned).apply();
        }
    }

    // --- What the car shows

    private static final String ROOT = "root", RECENT = "recent", NOW = "now", LISTS = "lists",
            ALBUMS = "albums", LIST = "list:", ALBUM = "album:";

    @Override
    public BrowserRoot onGetRoot(String who, int uid, Bundle hints) {
        if (!known(who, uid)) return null;
        boolean recent = hints != null && hints.getBoolean(BrowserRoot.EXTRA_RECENT);
        return new BrowserRoot(recent ? RECENT : ROOT, null);
    }

    /** The car, the assistant, the watch and Android itself. Not any app of the phone. */
    private boolean known(String who, int uid) {
        PackageManager apps = getPackageManager();
        return uid == Process.myUid() || uid == Process.SYSTEM_UID
                || apps.checkSignatures(uid, Process.myUid()) == PackageManager.SIGNATURE_MATCH
                || apps.checkPermission("android.permission.MEDIA_CONTENT_CONTROL", who)
                == PackageManager.PERMISSION_GRANTED
                || Set.of("com.google.android.projection.gearhead", "com.google.android.carassistant",
                "com.google.android.googlequicksearchbox", "com.google.android.wearable.app",
                "com.google.android.apps.wearable.companion").contains(who);
    }

    @Override
    public void onLoadChildren(String parent, Result<List<MediaBrowser.MediaItem>> result) {
        if (!radios.isEmpty()) {
            result.sendResult(children(parent));
            return;
        }
        result.detach();
        web.execute(() -> {
            refresh(this);
            main.post(() -> result.sendResult(children(parent)));
        });
    }

    private List<MediaBrowser.MediaItem> children(String parent) {
        List<MediaBrowser.MediaItem> made = new ArrayList<>();
        SharedPreferences kept = kept();
        List<Radio> all = new ArrayList<>(radios);
        boolean albums = false;
        for (Radio one : all) albums |= Albums.some(one.albums());
        switch (parent) {
            case ROOT -> {
                made.add(folder(NOW, "À l'écoute"));
                if (!all.isEmpty()) made.add(folder(LISTS, "Playlists"));
                if (albums) made.add(folder(ALBUMS, "Albums"));
            }
            case NOW, RECENT -> {
                all.removeIf(one -> !kept.contains("played:" + one.id));
                all.sort(Comparator.comparingLong(one -> -kept.getLong("played:" + one.id, 0)));
                String last = kept.getString("last", Radio.LIVE);
                boolean lists = parent.equals(RECENT) && !all.isEmpty()
                        && !Radio.onAir(last);
                for (String one : Radio.AIR) {
                    // Android shows one thing only to go on with.
                    if (parent.equals(RECENT) && (lists || !one.equals(last))) continue;
                    made.add(playable(one, Radio.name(one), Radio.about(one), null));
                }
                int most = parent.equals(NOW) ? 6 : lists ? 1 : 0;
                for (Radio one : all.subList(0, Math.min(all.size(), most))) made.add(list(one));
            }
            case LISTS -> {
                all.sort(Comparator.comparingLong(one -> -one.cover.changedAt));
                for (Radio one : all) made.add(list(one));
            }
            case ALBUMS -> {
                Set<String> seen = new HashSet<>();
                for (Radio one : all) {
                    if (!Albums.some(one.albums())) continue;
                    for (Albums.Block block : Albums.blocks(one.albums())) {
                        Radio.Item first = one.items.get(one.track(block.from()));
                        if (!block.whole() || !seen.add(block.album() + first.artist)) continue;
                        List<String> artists = new ArrayList<>();
                        for (Radio.Item item : one.items.subList(block.from(), block.to())) {
                            if (!item.host) artists.add(item.artist);
                        }
                        made.add(playable(ALBUM + one.id + ":" + block.from(), block.album(),
                                Albums.who(artists), null));
                    }
                }
            }
            default -> { }
        }
        return made;
    }

    private static MediaBrowser.MediaItem folder(String id, String name) {
        return new MediaBrowser.MediaItem(new MediaDescription.Builder().setMediaId(id)
                .setTitle(name).build(), MediaBrowser.MediaItem.FLAG_BROWSABLE);
    }

    private static MediaBrowser.MediaItem playable(String id, String name, String under,
            Bitmap picture) {
        return new MediaBrowser.MediaItem(new MediaDescription.Builder().setMediaId(id)
                .setTitle(name).setSubtitle(under).setIconBitmap(picture).build(),
                MediaBrowser.MediaItem.FLAG_PLAYABLE);
    }

    private MediaBrowser.MediaItem list(Radio one) {
        int side = 192;
        Sleeve sleeve = new Sleeve(this, one.name, one.cover, false);
        int exactly = View.MeasureSpec.makeMeasureSpec(side, View.MeasureSpec.EXACTLY);
        sleeve.measure(exactly, exactly);
        sleeve.layout(0, 0, side, side);
        Bitmap picture = Bitmap.createBitmap(side, side, Bitmap.Config.ARGB_8888);
        sleeve.draw(new Canvas(picture));
        int tracks = one.tracks();
        return playable(LIST + one.id, one.name, tracks + (tracks > 1 ? " titres" : " titre"),
                picture);
    }

    private void chosen(String id) {
        if (Radio.onAir(id)) {
            tune(id);
            return;
        }
        String[] parts = id.split(":");
        for (Radio one : radios) {
            if (parts.length < 2 || !one.id.equals(parts[1])) continue;
            Shelf.played(this, one.id);
            begin(one, id.startsWith(ALBUM) ? Integer.parseInt(parts[2]) : last(this, one));
            return;
        }
        again(); // it is gone since the car showed it
    }

    /** « Mets du Miles Davis » : a playlist of this name, else a track, an album, an artist. */
    private void spoken(String words) {
        String asked = plain(words);
        if (asked.contains("vinyl") || asked.contains("disque")) {
            tune(Radio.VINYL);
            return;
        }
        for (Radio one : radios) {
            if (asked.isEmpty() || !plain(one.name).contains(asked)) continue;
            chosen(LIST + one.id);
            return;
        }
        for (Radio one : radios) {
            for (int i = 0; !asked.isEmpty() && i < one.items.size(); i++) {
                Radio.Item item = one.items.get(i);
                if (item.host || !plain(item.title + " " + item.artist + " " + item.album + " "
                        + item.title).contains(asked)) continue;
                Shelf.played(this, one.id);
                begin(one, i);
                return;
            }
        }
        tune(Radio.LIVE);
    }

    private static String plain(String text) {
        return Normalizer.normalize(text, Normalizer.Form.NFD).replaceAll("\\p{M}", "")
                .toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]+", " ").trim();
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
        Radio.Item item = playing.items.get(playing.track(from));
        int far = getSystemService(ConnectivityManager.class).isActiveNetworkMetered()
                ? AHEAD : AHEAD_HOME;
        Set<String> wantedHere = new HashSet<>();
        List<Radio.Item> next = playing.items.subList(Math.max(0, from - 1),
                Math.min(playing.items.size(), from + AHEAD_HOME + 1));
        for (Radio.Item one : next) wantedHere.add(one.id);
        File[] here = new File(getCacheDir(), "originals").listFiles();
        for (File old : here == null ? new File[0] : here) {
            if (!wantedHere.contains(old.getName())) old.delete();
        }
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
            chain(); // it may be there already
        });
        for (int i = from + 1; i <= from + far && i < playing.items.size(); i++) {
            if (turn != asked) return;
            Radio.Item one = playing.items.get(i);
            int place = i;
            try {
                // A whole FLAC is heavy: what the owner went past leaves the network to the rest.
                Home.fetch(this, "/sounds/" + one.id, sound(one), () -> radio == playing
                        && place > index && place <= index + far);
                main.post(() -> {
                    if (turn == asked) chain();
                });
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
                    byte[] back = Home.ask(this, one.getString("path"),
                            one.getString("body").getBytes(StandardCharsets.UTF_8));
                    if (one.getString("path").equals("/say")) told(back);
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

    /** What the opinion changes, as the radio says it. */
    private void told(byte[] answer) {
        String line;
        try {
            line = new JSONObject(new String(answer, StandardCharsets.UTF_8)).optString("told");
        } catch (JSONException older) {
            return;
        }
        main.post(() -> {
            if (running == null || radio == null || line.isEmpty()) return;
            status = line;
            show();
        });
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
        Radio.Item item = current(), track = track();
        if (item == null) {
            PlaybackState.Builder now = state(tuning ? PlaybackState.STATE_CONNECTING
                    : PlaybackState.STATE_ERROR);
            if (!tuning) now.setErrorMessage(status);
            session.setMetadata(new MediaMetadata.Builder().putString(
                    MediaMetadata.METADATA_KEY_TITLE, Radio.name(station)).build());
            session.setPlaybackState(now.build());
            if (held) getSystemService(NotificationManager.class).notify(2, notification());
            return;
        }
        MediaMetadata.Builder said = new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, title(item, track))
                .putString(MediaMetadata.METADATA_KEY_ARTIST, artist(item, track))
                .putString(MediaMetadata.METADATA_KEY_ALBUM, track.album)
                .putLong(MediaMetadata.METADATA_KEY_DURATION, duration());
        if (cover != null) said.putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, cover);
        session.setMetadata(said.build());
        queue();
        // Waiting for the network is no error: the car would show a wall instead of the player.
        PlaybackState.Builder state = state(trouble ? PlaybackState.STATE_ERROR
                : !wanted ? PlaybackState.STATE_PAUSED : ready ? PlaybackState.STATE_PLAYING
                : PlaybackState.STATE_BUFFERING).setActiveQueueItemId(index);
        if (trouble) state.setErrorMessage(status);
        state.addCustomAction(LIKE, track.marks.liked() ? "Ne plus aimer" : "J'aime",
                track.marks.liked() ? R.drawable.like : R.drawable.like_open);
        if (!radio.live() && Albums.some(radio.albums())) {
            state.addCustomAction(NEXT_ALBUM, "Album suivant", R.drawable.next_album);
            state.addCustomAction(BACK_ALBUM, "Album précédent", R.drawable.previous_album);
        }
        state.addCustomAction(BAN, "Plus jamais", R.drawable.ban);
        session.setPlaybackState(state.build());
        if (held) getSystemService(NotificationManager.class).notify(2, notification());
    }

    /** What the host says is too long for a dashboard: it tells who speaks, and of what. */
    private String title(Radio.Item item, Radio.Item track) {
        return item.host ? HostService.name(this) + " présente" : item.title;
    }

    private String artist(Radio.Item item, Radio.Item track) {
        return item.host && track != item ? track.title + " – " + track.artist : item.artist;
    }

    private PlaybackState.Builder state(int now) {
        // The headphones and the wheel only know "pause": on the air it turns the radio off.
        long actions = PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE
                | PlaybackState.ACTION_PLAY_PAUSE | PlaybackState.ACTION_STOP
                | PlaybackState.ACTION_PLAY_FROM_MEDIA_ID | PlaybackState.ACTION_PLAY_FROM_SEARCH;
        if (radio == null ? !tuning : !radio.live()) {
            actions |= PlaybackState.ACTION_SKIP_TO_NEXT | PlaybackState.ACTION_SKIP_TO_PREVIOUS
                    | PlaybackState.ACTION_SEEK_TO | PlaybackState.ACTION_SKIP_TO_QUEUE_ITEM;
        }
        return new PlaybackState.Builder().setActions(actions)
                .setState(now, position(), 1);
    }

    /** What comes next, to be chosen from the wheel. */
    private void queue() {
        if (queued == radio && index >= queuedAt && index < queuedAt + 30) return;
        queued = radio;
        queuedAt = index;
        if (radio.live()) { // nothing to choose there
            session.setQueue(null);
            return;
        }
        List<MediaSession.QueueItem> made = new ArrayList<>();
        for (int i = index; i < Math.min(radio.items.size(), index + 60); i++) {
            Radio.Item item = radio.items.get(i);
            Radio.Item track = radio.items.get(radio.track(i));
            made.add(new MediaSession.QueueItem(new MediaDescription.Builder().setMediaId("" + i)
                    .setTitle(title(item, track)).setSubtitle(artist(item, track)).build(), i));
        }
        session.setQueueTitle(radio.name);
        session.setQueue(made);
    }

    private Notification notification() {
        Radio.Item item = current(), track = track();
        return new Notification.Builder(this, "player").setSmallIcon(R.drawable.logo)
                .setColor(getColor(R.color.petrol))
                .setContentTitle(item == null ? "LinerNodes" : title(item, track))
                .setContentText(item == null ? status : artist(item, track))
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
