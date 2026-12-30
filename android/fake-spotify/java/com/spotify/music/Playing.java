package com.spotify.music;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.media.MediaMetadata;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Log;

/** A tone that stops and goes on as a music app does, and says which "track" begins. */
public final class Playing extends Service {
    private AudioTrack tone;
    private MediaSession session; // kept, or the system forgets it
    private boolean stubborn; // does not go on by itself
    private String id;
    private long place;
    private boolean silent; // announces nothing, as when its setting is off

    @Override
    public void onCreate() {
        getSystemService(NotificationManager.class).createNotificationChannel(
                new NotificationChannel("fake", "fake", NotificationManager.IMPORTANCE_LOW));
        startForeground(1, new Notification.Builder(this, "fake")
                .setSmallIcon(android.R.drawable.ic_media_play).build(),
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        AudioAttributes kind = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build();
        short[] wave = new short[44100];
        for (int i = 0; i < wave.length; i++) {
            wave[i] = (short) (8000 * Math.sin(2 * Math.PI * 440 * i / 44100));
        }
        tone = new AudioTrack.Builder().setAudioAttributes(kind)
                .setAudioFormat(new AudioFormat.Builder().setSampleRate(44100)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setTransferMode(AudioTrack.MODE_STATIC).setBufferSizeInBytes(88200).build();
        tone.write(wave, 0, wave.length);
        tone.setLoopPoints(0, wave.length, -1);
        session = new MediaSession(this, "fake");
        session.setCallback(new MediaSession.Callback() {
            @Override
            public void onPlay() {
                go(true, "key");
            }

            @Override
            public void onPause() {
                go(false, "key");
            }

            @Override
            public void onSeekTo(long to) {
                Log.i("FakeSpotify", "SEEK " + to);
            }

            @Override
            public void onSkipToNext() {
                Log.i("FakeSpotify", "NEXT");
            }
        });
        state(true);
        session.setActive(true);
        getSystemService(AudioManager.class).requestAudioFocus(
                new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                        .setAudioAttributes(kind).setOnAudioFocusChangeListener(change -> {
                            if (change < 0) go(false, "focus " + change);
                            else if (!stubborn) go(true, "focus " + change);
                        }).build());
        go(true, "start");
        registerReceiver(new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent asked) {
                stubborn = asked.getBooleanExtra("stubborn", false);
                silent = asked.getBooleanExtra("silent", false);
                if (asked.hasExtra("playing")) go(asked.getBooleanExtra("playing", true), "test");
                if (asked.hasExtra("id")) {
                    id = asked.getStringExtra("id");
                    metadata(asked.getStringExtra("track"), asked.getStringExtra("artist"));
                }
            }
        }, new IntentFilter("fake.TRACK"), Context.RECEIVER_EXPORTED);
    }

    private void state(boolean on) {
        session.setPlaybackState(new PlaybackState.Builder()
                .setActions(PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE
                        | PlaybackState.ACTION_SKIP_TO_NEXT | PlaybackState.ACTION_SEEK_TO)
                .setState(on ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_PAUSED, place, 1)
                .build());
    }

    private void metadata(String track, String artist) {
        Log.i("FakeSpotify", "TRACK " + track);
        // As the real one may: the name first, and its place in the track only later.
        place = 200_000;
        state(true);
        new Handler(Looper.getMainLooper()).postDelayed(() -> {
            place = 0;
            state(true);
        }, 700);
        session.setMetadata(new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_MEDIA_ID, id)
                .putString(MediaMetadata.METADATA_KEY_TITLE, track)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, artist).build());
        if (silent) return;
        sendBroadcast(new Intent("com.spotify.music.metadatachanged").putExtra("id", id)
                .putExtra("track", track).putExtra("artist", artist)
                .putExtra("timeSent", System.currentTimeMillis()));
    }

    private void go(boolean on, String why) {
        Log.i("FakeSpotify", (on ? "PLAY " : "PAUSE ") + why);
        if (on) tone.play();
        else tone.pause();
        state(on);
        sendBroadcast(new Intent("com.spotify.music.playbackstatechanged").putExtra("playing", on));
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
