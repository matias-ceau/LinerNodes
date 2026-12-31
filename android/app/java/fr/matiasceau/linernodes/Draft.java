package fr.matiasceau.linernodes;

import android.content.Context;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The playlist being made. The phone holds it: the radio only answers. */
final class Draft {
    static final String OWN = "own", SPOTIFY = "spotify";

    /** A track, at home, on Spotify, or both. */
    static final class Item {
        String own = "", uri = "", song = "", title = "", artist = "", album = "";
        String news = ""; // "read" or "idea": until the owner keeps it
        String absent = ""; // where it was looked for in vain
        int year, seconds;
        int[] marks = {}; // the letters of the title that were typed

        static Item read(JSONObject from) {
            Item made = new Item();
            made.own = from.optString("own");
            made.uri = from.optString("uri");
            made.song = from.optString("song");
            made.title = from.optString("title");
            made.artist = from.optString("artist");
            made.album = from.optString("album");
            made.news = from.optString("news");
            made.absent = from.optString("absent");
            made.year = from.optInt("year");
            made.seconds = from.optInt("seconds");
            JSONArray marks = from.optJSONArray("marks");
            made.marks = new int[marks == null ? 0 : marks.length()];
            for (int i = 0; i < made.marks.length; i++) made.marks[i] = marks.optInt(i);
            return made;
        }

        JSONObject written() throws JSONException {
            return new JSONObject().put("own", own).put("uri", uri).put("song", song)
                    .put("title", title).put("artist", artist).put("album", album)
                    .put("news", news).put("absent", absent)
                    .put("year", year == 0 ? JSONObject.NULL : year).put("seconds", seconds);
        }

        boolean same(Item other) {
            if (!own.isEmpty() && !other.own.isEmpty()) return own.equals(other.own);
            if (!uri.isEmpty() && !other.uri.isEmpty()) return uri.equals(other.uri);
            return song.equals(other.song);
        }

        /** It has what a playlist of this place needs. */
        boolean in(String place) {
            return !(place.equals(OWN) ? own : uri).isEmpty();
        }
    }

    /** What was said, by the owner or by the host. */
    record Said(boolean host, String text) {}

    private final String key; // where it is kept
    String playlist = ""; // the one being changed, if it exists
    String name = "", to = SPOTIFY;
    boolean asks; // the owner talks with the host, and does not type titles
    String waits = "", work = ""; // the number of what is being done, and what it is
    List<Item> items = new ArrayList<>();
    List<Item> sent = new ArrayList<>(); // the list as it was when it was spoken of
    final List<Said> talk = new ArrayList<>();

    Draft(String key) {
        this.key = key;
    }

    static Draft kept(Context context, String key) {
        Draft made = new Draft(key);
        try {
            JSONObject from = new JSONObject(HostService.kept(context).getString(key, "{}"));
            made.name = from.optString("name");
            made.playlist = from.optString("playlist");
            made.to = from.optString("to", SPOTIFY);
            made.asks = from.optBoolean("asks");
            made.waits = from.optString("waits");
            made.work = from.optString("work");
            made.items = items(from.optJSONArray("items"));
            made.sent = items(from.optJSONArray("sent"));
            JSONArray talk = from.optJSONArray("talk");
            for (int i = 0; talk != null && i < talk.length(); i++) {
                JSONObject one = talk.getJSONObject(i);
                made.talk.add(new Said(one.getBoolean("host"), one.getString("text")));
            }
        } catch (JSONException broken) {
            return new Draft(key);
        }
        return made;
    }

    void keep(Context context) {
        try {
            JSONArray said = new JSONArray();
            for (Said one : talk.subList(Math.max(0, talk.size() - 40), talk.size())) {
                said.put(new JSONObject().put("host", one.host).put("text", one.text));
            }
            HostService.kept(context).edit().putString(key, new JSONObject()
                    .put("name", name).put("playlist", playlist).put("to", to).put("asks", asks)
                    .put("waits", waits).put("work", work)
                    .put("items", written(items)).put("sent", written(sent))
                    .put("talk", said).toString()).apply();
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    static List<Item> items(JSONArray from) throws JSONException {
        List<Item> found = new ArrayList<>();
        for (int i = 0; from != null && i < from.length(); i++) {
            found.add(Item.read(from.getJSONObject(i)));
        }
        return found;
    }

    static JSONArray written(List<Item> items) throws JSONException {
        JSONArray made = new JSONArray();
        for (Item one : items) made.put(one.written());
        return made;
    }

    static Item find(List<Item> items, Item wanted) {
        for (Item one : items) if (one.same(wanted)) return one;
        return null;
    }

    int news() {
        int found = 0;
        for (Item one : items) if (!one.news.isEmpty()) found++;
        return found;
    }

    /** Take the list that comes back, without undoing what the owner did meanwhile. */
    void answered(List<Item> back) {
        boolean still = items.size() == sent.size();
        for (int i = 0; still && i < items.size(); i++) still = items.get(i).same(sent.get(i));
        List<Item> made = new ArrayList<>();
        if (still) {
            for (Item one : back) {
                Item known = find(items, one);
                made.add(known == null ? one : known);
            }
        } else {
            for (Item one : items) {
                if (find(back, one) != null || find(sent, one) == null) made.add(one);
            }
            for (int i = 0; i < back.size(); i++) {
                Item one = back.get(i);
                if (find(sent, one) != null || find(made, one) != null) continue;
                Item before = i == 0 ? null : find(made, back.get(i - 1));
                made.add(i == 0 ? 0 : before == null ? made.size() : made.indexOf(before) + 1,
                        one);
            }
        }
        items = made;
    }
}
