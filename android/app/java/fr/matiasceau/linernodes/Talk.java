package fr.matiasceau.linernodes;

import android.content.Context;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** What was said to the radio, and what it answered. */
final class Talk {
    /** The place of a track in what a button asks for: the radio knows its number. */
    static final String THIS = "this";

    final long number;
    final String asked, about, answer, state, playlist;
    final List<String> done = new ArrayList<>();

    private Talk(JSONObject said) throws JSONException {
        number = said.getLong("number");
        asked = said.getString("asked");
        playlist = said.optString("playlist");
        about = said.getString("about");
        answer = said.getString("answer");
        state = said.getString("state");
        JSONArray lines = said.getJSONArray("done");
        for (int i = 0; i < lines.length(); i++) done.add(lines.getString(i));
    }

    boolean waited() {
        return state.equals("waiting") || state.equals("working");
    }

    /** All that was answered, for a place with one text only. */
    String all() {
        List<String> parts = new ArrayList<>(done);
        if (!answer.isEmpty()) parts.add(0, answer);
        return String.join("\n", parts);
    }

    /** Say something about a track, or do what a button means. Return the number of the talk. */
    static long say(Context context, String text, Program.Track track, JSONObject action)
            throws IOException, JSONException {
        return say(context, text, track == null ? "" : track.playlist,
                track == null ? "" : track.uri,
                action == null ? null : new JSONArray().put(action), new JSONArray());
    }

    /** About a playlist, on Spotify or at home, or about one of its tracks. */
    static long say(Context context, String text, String playlist, String track,
            JSONArray actions, JSONArray files) throws IOException, JSONException {
        JSONObject body = new JSONObject().put("text", text).put("playlist", playlist)
                .put("uri", track).put("files", files);
        if (actions != null) body.put("actions", actions);
        byte[] got = Home.ask(context, "/talk", body.toString().getBytes(StandardCharsets.UTF_8),
                30_000);
        return new JSONObject(new String(got, StandardCharsets.UTF_8)).getLong("id");
    }

    /** The last talks, the oldest first, from this phone or not. */
    static Last last(Context context) throws IOException, JSONException {
        byte[] got = Home.ask(context, "/talks.json", null);
        return new Last(new JSONObject(new String(got, StandardCharsets.UTF_8)));
    }

    static final class Last {
        final List<Talk> talks = new ArrayList<>();
        final long radiosAt; // the playlists of the owner's files
        final long madeAt; // the program: another one is to be fetched when it changed

        private Last(JSONObject said) throws JSONException {
            madeAt = said.getLong("made_at");
            radiosAt = said.optLong("radios_at");
            JSONArray some = said.getJSONArray("talks");
            for (int i = 0; i < some.length(); i++) talks.add(new Talk(some.getJSONObject(i)));
        }

        Talk get(long number) {
            for (Talk one : talks) if (one.number == number) return one;
            return null;
        }
    }
}
