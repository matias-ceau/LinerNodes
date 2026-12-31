package fr.matiasceau.linernodes;

import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** What the owner thinks of a track, and what they wrote about it. */
final class Marks {
    static final String LIKE = "like", BAN = "ban", NONE = "none";

    record Note(long id, String text) {}

    volatile String opinion;
    final List<Note> notes = new ArrayList<>();

    Marks(JSONObject from) throws JSONException {
        opinion = from.optString("opinion");
        JSONArray all = from.optJSONArray("notes");
        for (int i = 0; all != null && i < all.length(); i++) {
            JSONObject one = all.getJSONObject(i);
            notes.add(new Note(one.getLong("id"), one.getString("text")));
        }
    }

    boolean liked() {
        return LIKE.equals(opinion);
    }

    boolean banned() {
        return BAN.equals(opinion);
    }

    /** What a press on "like" or "ban" says: a second one takes it back. */
    String pressed(String says) {
        return says.equals(opinion) ? NONE : says;
    }

    void said(String says) {
        opinion = NONE.equals(says) ? "" : says;
    }
}
