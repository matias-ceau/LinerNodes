package fr.matiasceau.linernodes;

import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** A playlist of the radio, made of the owner's own files. */
final class Radio {
    static final class Item {
        String id, title, artist, why;
        boolean host; // the host speaks, and it is no track
        int seconds;
    }

    String id, name;
    long madeAt;
    Cover cover;
    final List<Item> items = new ArrayList<>();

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
            JSONArray items = one.getJSONArray("items");
            for (int n = 0; n < items.length(); n++) {
                JSONObject said = items.getJSONObject(n);
                Item item = new Item();
                item.id = id(said);
                item.title = said.getString("title");
                item.artist = said.getString("artist");
                item.why = said.optString("shown", said.getString("why"));
                item.host = said.getBoolean("host");
                item.seconds = said.getInt("seconds");
                radio.items.add(item);
            }
            if (!radio.items.isEmpty()) radios.add(radio);
        }
        return radios;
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
