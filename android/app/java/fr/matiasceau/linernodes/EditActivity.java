package fr.matiasceau.linernodes;

import android.app.AlertDialog;
import android.os.Bundle;
import android.util.Log;
import android.widget.Toast;
import java.io.IOException;
import java.util.ArrayList;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Change a playlist by hand: its tracks, their order, its name. All at once, when it is saved. */
public final class EditActivity extends CreateActivity {
    private String key, before; // the playlist, and the name it had
    private boolean opened;

    @Override
    protected void onCreate(Bundle kept) {
        key = getIntent().getStringExtra(PlaylistActivity.KEY);
        super.onCreate(kept);
        before = kept == null ? null : kept.getString("before");
        opened = before != null && key.equals(draft.playlist);
        if (!opened) open();
    }

    @Override
    String kept() {
        return "edit";
    }

    @Override
    boolean edits() {
        return true;
    }

    @Override
    Cover cover() {
        Shelf.One one = Shelf.find(key);
        return one == null ? super.cover() : one.cover;
    }

    /** As it is now: it may have changed since the app read it. */
    private void open() {
        draft = new Draft(kept());
        draft.playlist = key;
        draft.to = key.startsWith("https:") ? Draft.SPOTIFY : Draft.OWN;
        name.setText("");
        changed();
        Look.say(state, "Lecture de la playlist…");
        web.execute(() -> {
            JSONObject got = null;
            try {
                got = get("/playlist.json?of=" + coded(key));
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not opened: " + error);
            }
            JSONObject said = got;
            back(() -> {
                if (said == null) {
                    Look.say(state, AWAY);
                    return;
                }
                try {
                    draft.items = Draft.items(said.getJSONArray("tracks"));
                } catch (JSONException broken) {
                    Look.say(state, "Cette playlist ne se lit pas.");
                    return;
                }
                draft.sent = new ArrayList<>(draft.items);
                before = said.optString("name");
                name.setText(before);
                opened = true;
                Look.say(state, "");
                changed();
            });
        });
    }

    private boolean isChanged() {
        if (!opened) return false;
        if (!draft.name.equals(before) || draft.items.size() != draft.sent.size()) return true;
        for (int i = 0; i < draft.items.size(); i++) {
            if (!draft.items.get(i).same(draft.sent.get(i))) return true;
        }
        return false;
    }

    @Override
    void save() {
        if (!opened || !draft.work.isEmpty()) return;
        if (!isChanged()) {
            finish();
            return;
        }
        if (draft.items.isEmpty() || draft.name.isEmpty()) {
            Look.say(state, draft.name.isEmpty() ? "Donnez-lui un nom."
                    : "Une playlist garde au moins un titre.");
            return;
        }
        try {
            JSONArray was = new JSONArray();
            boolean own = draft.to.equals(Draft.OWN);
            for (Draft.Item one : draft.sent) was.put(own ? one.own : one.uri);
            begin("change", asked("change").put("playlist", key).put("was", was));
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    @Override
    void done(JSONObject said) {
        draft.work = draft.waits = "";
        opened = false; // nothing more to lose
        draft.keep(this);
        String missing = missing(said.optJSONArray("missing"));
        if (missing.isEmpty()) {
            Toast.makeText(this, "Playlist modifiée", Toast.LENGTH_SHORT).show();
            finish();
        } else {
            new AlertDialog.Builder(this).setTitle("Playlist modifiée")
                    .setMessage("Laissés de côté :\n" + missing)
                    .setPositiveButton("Fermer", null)
                    .setOnDismissListener(d -> finish()).show();
        }
    }

    @Override
    void leave() {
        if (!isChanged()) {
            finish();
            return;
        }
        new AlertDialog.Builder(this).setMessage("Abandonner vos changements ?")
                .setPositiveButton("Abandonner", (d, w) -> finish())
                .setNegativeButton("Continuer", null).show();
    }

    @Override
    @SuppressWarnings("deprecation") // the way that Android 13 knows
    public void onBackPressed() {
        leave();
    }

    @Override
    protected void onSaveInstanceState(Bundle kept) {
        super.onSaveInstanceState(kept);
        kept.putString("before", before);
    }
}
