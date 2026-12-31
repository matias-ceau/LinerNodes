package fr.matiasceau.linernodes;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The tracks of the playlists with a host, and what they say before some of them. */
final class Program {
    static final class Track {
        String id, uri, title, artist, after, afterTitle, voice, playlist, why, text;
        String album, says, linkSays; // what is said of the track, then of what leads to it
        Marks marks;
        String link; // said first, when the track before is the right one
        List<String> comments = Collections.emptyList(); // these hold after any track

        /** Everything that may be said there. */
        List<String> voices() {
            List<String> all = new ArrayList<>(comments);
            if (voice != null && !all.contains(voice)) all.add(voice);
            if (link != null) all.add(link);
            return all;
        }
    }

    static final class Playlist {
        final String name, address; // on Spotify
        final Cover cover;

        Playlist(String name, String address, Cover cover) {
            this.name = name;
            this.address = address;
            this.cover = cover;
        }
    }

    final long madeAt;
    final String host; // their name, or nothing
    final List<Playlist> playlists = new ArrayList<>(); // the last one made comes first
    final List<Track> tracks = new ArrayList<>();

    Program(String text) throws JSONException {
        JSONObject said = new JSONObject(text);
        madeAt = said.getLong("made_at");
        host = said.optString("host");
        JSONArray lists = said.optJSONArray("playlists");
        for (int i = 0; lists != null && i < lists.length(); i++) {
            JSONObject one = lists.getJSONObject(i);
            String address = one.getString("address");
            if (address.startsWith("https://open.spotify.com/")) {
                playlists.add(new Playlist(one.getString("name"), address, new Cover(one)));
            }
        }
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
            track.playlist = text(one, "playlist");
            track.why = text(one, "shown");
            track.text = text(one, "text");
            track.link = text(one, "link");
            track.album = one.isNull("album") ? "" : one.optString("album");
            track.says = text(one, "says");
            track.linkSays = text(one, "link_says");
            track.marks = new Marks(one);
            JSONArray some = one.optJSONArray("comments");
            if (some != null) {
                track.comments = new ArrayList<>();
                for (int j = 0; j < some.length(); j++) track.comments.add(some.getString(j));
            }
            for (String voice : track.voices()) {
                if (!voice.matches("[0-9a-f]{16}\\.mp3")) {
                    throw new JSONException("not the name of a voice");
                }
            }
            tracks.add(track);
        }
    }

    private static String text(JSONObject from, String key) {
        return from.isNull(key) ? null : from.optString(key);
    }

    /** Spotify may play another copy of a track than the one asked for: then the names tell. */
    Track find(String uri, String title, String artist, String uriBefore, String titleBefore) {
        Track found = null;
        for (Track track : tracks) {
            if (uri == null || !uri.equals(track.uri)) continue;
            // In two playlists, the one before tells which of them plays.
            if (holds(track, uriBefore, titleBefore) && track.after != null) return track;
            if (found == null) found = track;
        }
        if (found != null) return found;
        for (Track track : tracks) {
            if (!same(title, track.title) || !alike(artist, track.artist)) continue;
            if (holds(track, uriBefore, titleBefore) && track.after != null) return track;
            if (found == null) found = track;
        }
        return found;
    }

    /** Whether a track comes where its playlist has it. */
    boolean inOrder(Track track, String uriBefore, String titleBefore) {
        if (!holds(track, uriBefore, titleBefore)) return false;
        if (track.after != null || uriBefore == null) return true;
        // The first one opens the playlist, but not in the middle of a shuffled one.
        for (Track one : tracks) {
            if (Objects.equals(one.playlist, track.playlist)
                    && (uriBefore.equals(one.uri) || same(titleBefore, one.title))) return false;
        }
        return true;
    }

    /** The track of this program that another one had, in the same playlist. */
    Track same(Track old) {
        for (Track track : tracks) {
            if (Objects.equals(track.uri, old.uri)
                    && Objects.equals(track.playlist, old.playlist)) return track;
        }
        return null;
    }

    Playlist home(Track track) {
        for (Playlist one : playlists) if (one.address.equals(track.playlist)) return one;
        return null;
    }

    /** The first track of the next album of its playlist, or of the one before. Or null. */
    Track beside(Track now, boolean next) {
        List<Track> same = around(now.playlist);
        List<String> albums = new ArrayList<>();
        for (Track one : same) albums.add(one.album);
        if (!Albums.some(albums)) return null;
        int at = Albums.beside(albums, same.indexOf(now), next);
        return at < 0 ? null : same.get(at);
    }

    List<Track> around(String playlist) {
        List<Track> same = new ArrayList<>();
        for (Track one : tracks) if (Objects.equals(one.playlist, playlist)) same.add(one);
        return same;
    }

    /** The title before which the host speaks next, or nothing. */
    String next(Track now) {
        for (Track track : tracks.subList(tracks.indexOf(now) + 1, tracks.size())) {
            if (now != null && !Objects.equals(now.playlist, track.playlist)) break;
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
