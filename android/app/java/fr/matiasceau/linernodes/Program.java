package fr.matiasceau.linernodes;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The tracks of the playlist, and what the host says before some of them. */
final class Program {
    static final class Track {
        String id, uri, title, artist, after, afterTitle, voice;
    }

    final long madeAt;
    final String playlist; // its address on Spotify
    final List<Track> tracks = new ArrayList<>();

    Program(String text) throws JSONException {
        JSONObject said = new JSONObject(text);
        madeAt = said.getLong("made_at");
        playlist = text(said, "playlist");
        JSONArray found = said.getJSONArray("tracks");
        for (int i = 0; i < found.length(); i++) {
            JSONObject one = found.getJSONObject(i);
            Track track = new Track();
            track.id = one.getString("id");
            track.uri = text(one, "uri");
            track.title = text(one, "title");
            track.artist = text(one, "artist");
            track.after = text(one, "after");
            track.afterTitle = text(one, "after_title");
            track.voice = text(one, "voice");
            if (track.voice != null && !track.voice.matches("[0-9a-f]{16}\\.mp3")) {
                throw new JSONException("not the name of a voice");
            }
            tracks.add(track);
        }
    }

    private static String text(JSONObject from, String key) {
        return from.isNull(key) ? null : from.optString(key);
    }

    /** Spotify may play another copy of a track than the one asked for: then the names tell. */
    Track find(String uri, String title, String artist) {
        for (Track track : tracks) {
            if (uri != null && uri.equals(track.uri)) return track;
        }
        for (Track track : tracks) {
            if (same(title, track.title) && alike(artist, track.artist)) return track;
        }
        return null;
    }

    /** The title before which the host speaks next, or nothing. */
    String next(Track now) {
        for (Track track : tracks.subList(tracks.indexOf(now) + 1, tracks.size())) {
            if (track.voice != null) return track.title;
        }
        return "";
    }

    /** What is said may name the track before: in another order it would be false. */
    static boolean holds(Track track, String uriBefore, String titleBefore) {
        return track.after == null
                || track.after.equals(uriBefore)
                || same(titleBefore, track.afterTitle);
    }

    private static boolean same(String one, String other) {
        return one != null && other != null && !one.trim().isEmpty()
                && one.trim().equalsIgnoreCase(other.trim());
    }

    private static boolean alike(String one, String other) {
        if (one == null || other == null || one.isEmpty() || other.isEmpty()) return false;
        String a = one.toLowerCase(Locale.ROOT), b = other.toLowerCase(Locale.ROOT);
        return a.contains(b) || b.contains(a);
    }
}
