package fr.matiasceau.linernodes;

import android.app.AlertDialog;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.Log;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import org.json.JSONException;
import org.json.JSONObject;

/** The opinion of the owner on a track, and their notes: shown, and changed there. */
final class Marking extends LinearLayout {
    /** Says it to the radio in some way. */
    interface Sayer {
        void say(String says);
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private final String id, title;
    private final Marks marks;
    private final Sayer sayer;
    private final LinearLayout opinions, notes;
    private String shown = "";

    /** Without a sayer, it tells the radio itself. */
    Marking(Context context, String id, String title, Marks marks, Sayer sayer) {
        super(context);
        setOrientation(VERTICAL);
        this.id = id;
        this.title = title;
        this.marks = marks;
        this.sayer = sayer != null ? sayer : this::tell;
        opinions = Look.add(this, Look.row(context), 0);
        notes = Look.add(this, Look.column(context), 4);
        show();
    }

    /** Again when the opinion was given elsewhere: by the notification, or in the car. */
    void show() {
        String now = marks.opinion + marks.notes;
        if (now.equals(shown)) return;
        shown = now;
        opinions.removeAllViews();
        press(marks.liked(), marks.liked() ? "Aimé" : "J'aime",
                marks.liked() ? R.drawable.like : R.drawable.like_open, Marks.LIKE);
        press(marks.banned(), marks.banned() ? "Banni" : "Plus jamais", R.drawable.ban, Marks.BAN);
        notes.removeAllViews();
        for (Marks.Note one : marks.notes) {
            TextView text = Look.add(notes, Look.body(getContext(), "✎\uFE0E  " + one.text()), 6);
            text.setMinHeight(Look.dp(getContext(), 40));
            text.setOnClickListener(v -> write(one, one.text()));
            text.setContentDescription("Votre note : " + one.text());
        }
        Look.add(notes, Look.link(getContext(), "Ajouter une note", v -> write(null, "")), 0);
    }

    private void press(boolean holds, String text, int picture, String says) {
        View.OnClickListener then = v -> {
            String said = marks.pressed(says);
            marks.said(said);
            show();
            sayer.say(said);
        };
        Button made = holds ? Look.primary(getContext(), text, then)
                : Look.secondary(getContext(), text, then);
        Look.picture(Look.share(opinions, made), picture);
        made.setSelected(holds);
    }

    private void tell(String says) {
        String before = says.equals(Marks.NONE) ? marks.opinion : "";
        post("/say", () -> new JSONObject().put("id", id).put("says", says), said -> {
            if (said != null) {
                Toast.makeText(getContext(), said.optString("told"), Toast.LENGTH_LONG).show();
                PlayerService.banned(getContext(), id, Marks.BAN.equals(says));
                return;
            }
            marks.opinion = before;
            show();
        });
    }

    // --- The notes

    /** A few words, that go to the note of the track in Markdown. */
    private void write(Marks.Note old, String text) {
        Context context = getContext();
        EditText field = new EditText(context);
        field.setText(text);
        field.setSelection(field.length());
        field.setHint("Un souvenir, une anecdote, ce que vous y entendez…");
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE
                | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES | InputType.TYPE_TEXT_FLAG_AUTO_CORRECT);
        field.setMinLines(3);
        FrameLayout room = new FrameLayout(context);
        int edge = Look.dp(context, Look.EDGE);
        room.setPadding(edge, 0, edge, 0);
        room.addView(field);
        AlertDialog.Builder asked = new AlertDialog.Builder(context)
                .setTitle("Votre note sur « " + title + " »").setView(room)
                .setPositiveButton("Enregistrer", (d, w) -> {
                    String said = field.getText().toString().trim();
                    if (!said.isEmpty() && (old == null || !said.equals(old.text()))) {
                        change(old, said);
                    }
                }).setNegativeButton("Annuler", null);
        if (old != null) asked.setNeutralButton("Supprimer", (d, w) -> change(old, ""));
        AlertDialog made = asked.create();
        made.getWindow().setSoftInputMode(
                WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE);
        made.show();
        field.requestFocus();
    }

    private void change(Marks.Note old, String text) {
        post("/note", () -> {
            JSONObject asked = new JSONObject().put("id", id).put("text", text);
            if (old != null) asked.put("forget", old.id());
            return asked;
        }, said -> {
            if (said == null) {
                if (!text.isEmpty()) write(old, text); // what was written is not lost
                return;
            }
            try {
                marks.notes.clear();
                marks.notes.addAll(new Marks(said).notes);
            } catch (JSONException impossible) {
                throw new IllegalStateException(impossible);
            }
            show();
            Toast.makeText(getContext(), said.optString("told"), Toast.LENGTH_SHORT).show();
        });
    }

    // --- The radio

    private interface Body {
        JSONObject made() throws JSONException;
    }

    private interface Then {
        void answered(JSONObject said);
    }

    /** Nothing is given back when the radio does not answer, once the owner knows it. */
    private void post(String path, Body body, Then then) {
        Context app = getContext().getApplicationContext();
        new Thread(() -> {
            JSONObject said = null;
            try {
                said = new JSONObject(new String(Home.ask(app, path, body.made().toString()
                        .getBytes(StandardCharsets.UTF_8), 20_000), StandardCharsets.UTF_8));
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not said: " + error);
            }
            JSONObject got = said;
            main.post(() -> {
                if (got == null) Toast.makeText(app, Asking.AWAY, Toast.LENGTH_LONG).show();
                if (isAttachedToWindow()) then.answered(got);
            });
        }).start();
    }
}
