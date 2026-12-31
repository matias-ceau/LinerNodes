package fr.matiasceau.linernodes;

import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** A playlist of the radio, made of the owner's own files. */
final class Radio {
    // Those that never stop: nobody pauses them, nor goes past a track.
    static final String LIVE = "live", VINYL = "vinyl";
    static final List<String> AIR = List.of(LIVE, VINYL);

    static final class Item {
        String id, title, artist, album, why;
        String text; // what the host says, when it is them
        boolean host; // the host speaks, and it is no track
        int seconds, number; // its place on the air, for the one that never stops
        long startsAt; // on the air, in seconds
        Marks marks;
    }

    String id, name;
    long madeAt;
    Cover cover;
    Item presented; // what the host said of the record on the air, for who comes late
    final List<Item> items = new ArrayList<>();
    private List<String> albums;

    static List<Radio> all(String text) throws JSONException {
        List<Radio> radios = new ArrayList<>();
        JSONArray found = new JSONObject(text).getJSONArray("radios");
        for (int i = 0; i < found.length(); i++) {
            JSONObject one = found.getJSONObject(i);
            Radio radio = new Radio();
            radio.id = id(one);
            radio.name = one.getString("name");
            radio.madeAt = one.getLong("made_at");
            radio.cover = new Cover(one);
            radio.read(one.getJSONArray("items"));
            if (!radio.items.isEmpty()) radios.add(radio);
        }
        return radios;
    }

    /** What is on the air now, and what comes after it. */
    static Radio live(JSONObject from) throws JSONException {
        Radio radio = new Radio();
        radio.id = from.getString("id");
        if (!onAir(radio.id)) throw new JSONException("not a station");
        radio.name = from.getString("name");
        radio.cover = new Cover(from);
        radio.read(from.getJSONArray("items"));
        JSONObject sleeve = from.optJSONObject("presented");
        if (sleeve != null) {
            radio.presented = new Item();
            radio.presented.id = id(sleeve);
            radio.presented.text = sleeve.getString("text");
        }
        return radio;
    }

    static boolean onAir(String id) {
        return AIR.contains(id);
    }

    static String name(String station) {
        return VINYL.equals(station) ? "Vinyle" : "Radio en continu";
    }

    static String about(String station) {
        return VINYL.equals(station) ? "Un disque après l'autre, de bout en bout"
                : "Vos fichiers, sans fin";
    }

    private void read(JSONArray from) throws JSONException {
        for (int i = 0; i < from.length(); i++) {
            JSONObject said = from.getJSONObject(i);
            if (live() && said.getString("id").isEmpty()) continue; // its file is gone
            Item item = new Item();
            item.id = id(said);
            item.title = said.getString("title");
            item.artist = said.getString("artist");
            item.album = said.optString("album");
            item.why = said.optString("shown", said.optString("why"));
            item.host = said.getBoolean("host");
            item.text = said.optString("text", item.host ? item.title : "");
            item.seconds = said.getInt("seconds");
            item.number = said.optInt("number");
            item.startsAt = said.optLong("starts_at");
            item.marks = new Marks(said);
            items.add(item);
        }
    }

    boolean live() {
        return onAir(id);
    }

    /** The track that a place of the list is about: the one the host speaks before, or itself. */
    int track(int at) {
        while (at < items.size() - 1 && items.get(at).host) at++;
        return at;
    }

    /** Where the host begins to speak before a track. */
    int opening(int track) {
        while (track > 0 && items.get(track - 1).host) track--;
        return track;
    }

    /** What the host says before a track, or nothing. */
    String said(int track) {
        List<String> all = new ArrayList<>();
        for (int i = opening(track); i < track; i++) all.add(items.get(i).text);
        return String.join("\n", all);
    }

    /** The album of each place, the host being of the one they open. */
    List<String> albums() {
        if (albums != null) return albums;
        List<String> found = new ArrayList<>();
        for (int i = 0; i < items.size(); i++) found.add(items.get(track(i)).album);
        return albums = found;
    }

    int tracks() {
        int count = 0;
        for (Item item : items) if (!item.host) count++;
        return count;
    }

    private static String id(JSONObject from) throws JSONException {
        String id = from.getString("id");
        if (!id.matches("[0-9a-f]{16}")) throw new JSONException("not an ID");
        return id;
    }
}
