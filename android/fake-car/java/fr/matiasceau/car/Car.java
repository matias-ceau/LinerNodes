package fr.matiasceau.car;

import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.media.MediaMetadata;
import android.media.browse.MediaBrowser;
import android.media.session.MediaController;
import android.media.session.PlaybackState;
import android.os.Bundle;
import android.util.Log;
import java.util.List;

/**
 * Writes in the log all that a car would show, and presses what it is told:
 * am broadcast -a fake.CAR --es do id --es of live
 */
public final class Car extends Activity {
    private static final String TAG = "FakeCar";
    private MediaBrowser browser;
    private MediaController player;

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        browser = new MediaBrowser(this, new ComponentName("fr.matiasceau.linernodes",
                "fr.matiasceau.linernodes.PlayerService"), new MediaBrowser.ConnectionCallback() {
            @Override
            public void onConnected() {
                Log.i(TAG, "CONNECTED " + browser.getRoot());
                look(browser.getRoot(), "");
                player = new MediaController(Car.this, browser.getSessionToken());
                player.registerCallback(shows);
            }

            @Override
            public void onConnectionFailed() {
                Log.i(TAG, "REFUSED");
            }
        }, null);
        browser.connect();
        registerReceiver(new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent asked) {
                String of = asked.getStringExtra("of");
                MediaController.TransportControls keys = player.getTransportControls();
                switch (asked.getStringExtra("do")) {
                    case "id" -> keys.playFromMediaId(of, null);
                    case "search" -> keys.playFromSearch(of, null);
                    case "play" -> keys.play();
                    case "pause" -> keys.pause();
                    case "next" -> keys.skipToNext();
                    case "queue" -> keys.skipToQueueItem(Long.parseLong(of));
                    case "seek" -> keys.seekTo(Long.parseLong(of));
                    case "custom" -> keys.sendCustomAction(of, null);
                    case "leave" -> browser.disconnect();
                    default -> Log.i(TAG, "unknown key");
                }
            }
        }, new IntentFilter("fake.CAR"), Context.RECEIVER_EXPORTED);
    }

    private void look(String parent, String under) {
        browser.subscribe(parent, new MediaBrowser.SubscriptionCallback() {
            @Override
            public void onChildrenLoaded(String of, List<MediaBrowser.MediaItem> found) {
                for (MediaBrowser.MediaItem one : found) {
                    Log.i(TAG, "SHELF " + under + one.getDescription().getTitle() + " / "
                            + one.getDescription().getSubtitle() + " / " + one.getMediaId()
                            + (one.getDescription().getIconBitmap() == null ? "" : " / picture"));
                    if (one.isBrowsable()) look(one.getMediaId(), under + "  ");
                }
            }
        });
    }

    private final MediaController.Callback shows = new MediaController.Callback() {
        @Override
        public void onPlaybackStateChanged(PlaybackState state) {
            StringBuilder keys = new StringBuilder();
            for (PlaybackState.CustomAction one : state.getCustomActions()) {
                keys.append(one.getName()).append(", ");
            }
            Log.i(TAG, "STATE " + state.getState() + " at " + state.getPosition() + " ["
                    + keys + "] " + (state.getErrorMessage() == null ? ""
                    : state.getErrorMessage()));
        }

        @Override
        public void onMetadataChanged(MediaMetadata said) {
            Log.i(TAG, "SHOWS " + said.getString(MediaMetadata.METADATA_KEY_TITLE) + " / "
                    + said.getString(MediaMetadata.METADATA_KEY_ARTIST) + " / "
                    + said.getString(MediaMetadata.METADATA_KEY_ALBUM)
                    + (said.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART) == null ? ""
                    : " / picture"));
        }

        @Override
        public void onQueueChanged(List<android.media.session.MediaSession.QueueItem> queue) {
            Log.i(TAG, "QUEUE " + (queue == null ? 0 : queue.size()));
        }
    };
}
