package fr.matiasceau.linernodes;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.widget.Toast;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

/** Hear the host again, whatever plays: it stops for that time, and goes on. */
final class Voice {
    private static Voice now;

    private final AudioManager audio;
    private final AudioFocusRequest focus;
    private final Context context;
    private final List<String> left;
    private MediaPlayer player = new MediaPlayer();

    /** The addresses of the sounds, from the radio. */
    static void play(Context from, List<String> sounds) {
        if (now != null) now.stop();
        if (!sounds.isEmpty()) new Voice(from.getApplicationContext(), sounds).next();
    }

    private Voice(Context context, List<String> sounds) {
        this.context = context;
        left = new ArrayList<>(sounds);
        audio = context.getSystemService(AudioManager.class);
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(kind()).setOnAudioFocusChangeListener(change -> {
                    if (change < 0) stop();
                }, new Handler(Looper.getMainLooper())).build();
        now = this;
        audio.requestAudioFocus(focus);
    }

    private static AudioAttributes kind() {
        return new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
    }

    private void next() {
        if (player == null) return;
        if (left.isEmpty()) {
            stop();
            return;
        }
        try {
            player.reset();
            player.setAudioAttributes(kind());
            player.setDataSource(Home.address(context, left.remove(0)));
            player.setOnPreparedListener(MediaPlayer::start);
            player.setOnCompletionListener(done -> next());
            player.setOnErrorListener((failed, what, extra) -> {
                refused("" + what);
                return true;
            });
            player.prepareAsync();
        } catch (IOException | IllegalStateException error) {
            refused(error.toString());
        }
    }

    private void refused(String why) {
        Log.i(HostService.TAG, "not heard again: " + why);
        Toast.makeText(context, Asking.AWAY, Toast.LENGTH_LONG).show();
        stop();
    }

    private void stop() {
        if (player == null) return;
        player.release();
        player = null;
        now = null;
        audio.abandonAudioFocusRequest(focus);
    }
}
