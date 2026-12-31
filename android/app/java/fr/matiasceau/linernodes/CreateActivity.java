package fr.matiasceau.linernodes;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ContentValues;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.text.Editable;
import android.text.InputType;
import android.text.SpannableString;
import android.text.TextWatcher;
import android.text.style.StyleSpan;
import android.text.style.UnderlineSpan;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.io.IOException;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Make a playlist: type its titles, or tell the host what it should be. */
public final class CreateActivity extends Activity {
    private static final int PHOTO = 1, FILE = 2;
    private static final String AWAY = "La radio ne répond pas. Tailscale est-il activé ?";
    private static List<Joined> joined = new ArrayList<>(); // kept when the screen turns

    private final Handler main = new Handler(Looper.getMainLooper());
    private ExecutorService web;
    private Draft draft;
    private LinearLayout picture, second, news, modes, adds, asks, found, talk, files;
    private TextView count, place, empty, state;
    private EditText name, typed, words;
    private Tracks tracks;
    private ScrollView foundView, talkView;
    private boolean sending;
    private Uri photo; // the one being taken
    private int search; // the last one: what comes back for another is late
    private List<Draft.Item> near = List.of(), far = List.of();

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        web = Executors.newFixedThreadPool(4);
        draft = Draft.kept(this);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_HIDDEN);
        boolean wide = getResources().getConfiguration().orientation
                == Configuration.ORIENTATION_LANDSCAPE;
        LinearLayout all = Look.still(this, R.color.paper), list = Look.column(this);
        if (wide) all.setOrientation(LinearLayout.HORIZONTAL);
        all.addView(list, wide ? new LinearLayout.LayoutParams(0, -1, 1)
                : new LinearLayout.LayoutParams(-1, 0, 1));
        int edge = Look.dp(this, Look.EDGE);
        head(list);
        tracks = new Tracks(this, this::changed);
        tracks.setPadding(edge - Look.dp(this, 8), 0, Look.dp(this, 8), edge);
        list.addView(tracks, new LinearLayout.LayoutParams(-1, 0, 1));
        empty = Look.voice(this, "Cherchez un titre pour commencer. Ou dites à "
                + HostService.NAME + " ce que vous voulez écouter : une photo de disques lui "
                + "suffit.");
        empty.setPadding(edge, edge, edge, edge);
        list.addView(empty, new LinearLayout.LayoutParams(-1, 0, 1));
        LinearLayout low = panel();
        all.addView(low, wide ? new LinearLayout.LayoutParams(0, -1, 1)
                : new LinearLayout.LayoutParams(-1, -2));
        for (View one : new View[] {list, found, talk}) { // once their height is known
            one.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> v.post(this::fit));
        }
        // fullScroll would take the focus from what is being written.
        talkView.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) ->
                v.post(() -> v.scrollTo(0, talk.getHeight())));
        Look.tabs(this, 1, R.color.card, R.color.ink, R.color.ink_soft);
        if (before != null) {
            typed.setText(before.getCharSequence("typed"));
            words.setText(before.getCharSequence("words"));
            photo = before.getParcelable("photo", Uri.class);
        }
        show();
    }

    // --- What is on the screen

    private void head(LinearLayout list) {
        LinearLayout head = Look.row(this);
        int edge = Look.dp(this, Look.EDGE);
        head.setPadding(edge, Look.dp(this, 12), edge, 0);
        picture = Look.row(this);
        head.addView(picture);
        LinearLayout column = Look.column(this);
        column.setPadding(Look.dp(this, 14), 0, 0, 0);
        name = field("Nom de la playlist", InputType.TYPE_TEXT_FLAG_CAP_SENTENCES, 1);
        name.setTypeface(Typeface.create("sans-serif-condensed", Typeface.BOLD));
        name.setTextSize(22);
        name.setText(draft.name);
        name.addTextChangedListener(after(() -> {
            draft.name = name.getText().toString().trim();
            draft.keep(this);
        }));
        Look.add(column, name, 0);
        count = Look.add(column, Look.small(this, ""), 0);
        count.setPadding(Look.dp(this, 4), 0, 0, 0); // under the letters of the name
        head.addView(column, new LinearLayout.LayoutParams(0, -2, 1));
        list.addView(head);
        second = Look.row(this);
        second.setPadding(edge, Look.dp(this, 4), edge, Look.dp(this, 4));
        place = Look.link(this, "", v -> place());
        second.addView(place, new LinearLayout.LayoutParams(0, -2, 1));
        second.addView(Look.primary(this, "Enregistrer", v -> save()));
        list.addView(second);
        news = Look.row(this);
        news.setPadding(edge, 0, edge, 0);
        list.addView(news);
    }

    private LinearLayout panel() {
        LinearLayout low = Look.column(this);
        low.setBackgroundColor(getColor(R.color.card));
        int edge = Look.dp(this, Look.EDGE), gap = Look.dp(this, 10);
        low.setPadding(edge, gap, edge, gap);
        modes = Look.add(low, Look.row(this), 0);
        state = Look.add(low, Look.small(this, ""), 6);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        Look.say(state, "");

        adds = Look.column(this);
        found = Look.column(this);
        foundView = new ScrollView(this);
        foundView.addView(found);
        adds.addView(foundView, new LinearLayout.LayoutParams(-1, 0));
        typed = field("Titre, artiste ou album", InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS, 1);
        typed.addTextChangedListener(after(this::typed));
        typed.setOnEditorActionListener((v, action, key) -> {
            if (found.getChildCount() > 0) found.getChildAt(0).performClick();
            return true; // the keyboard stays, for the next one
        });
        Look.add(adds, typed, 0);
        low.addView(adds, new LinearLayout.LayoutParams(-1, -2));

        asks = Look.column(this);
        talk = Look.column(this);
        talkView = new ScrollView(this);
        talkView.addView(talk);
        LinearLayout.LayoutParams under = new LinearLayout.LayoutParams(-1, 0);
        under.topMargin = Look.dp(this, 8);
        asks.addView(talkView, under);
        files = Look.add(asks, Look.column(this), 0);
        LinearLayout write = Look.add(asks, Look.row(this), 8);
        write.addView(Look.disc(this, 48, R.drawable.join, "Joindre une photo ou un fichier",
                false, v -> join()));
        words = field("Une ambiance, moins de rock…", InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
                | InputType.TYPE_TEXT_FLAG_MULTI_LINE, 4);
        write.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        write.addView(Look.disc(this, 48, R.drawable.send, "Envoyer", true, v -> ask()));
        low.addView(asks, new LinearLayout.LayoutParams(-1, -2));
        return low;
    }

    private EditText field(String hint, int kind, int lines) {
        EditText made = new EditText(this);
        made.setHint(hint);
        made.setInputType(InputType.TYPE_CLASS_TEXT | kind);
        made.setMaxLines(lines);
        made.setMinHeight(Look.dp(this, 48));
        made.setTextColor(getColor(R.color.ink));
        made.setHintTextColor(getColor(R.color.ink_soft));
        // On its side, the keyboard would hide what is found.
        made.setImeOptions(EditorInfo.IME_FLAG_NO_EXTRACT_UI
                | (lines == 1 ? EditorInfo.IME_ACTION_DONE : 0));
        return made;
    }

    private static TextWatcher after(Runnable then) {
        return new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence text, int start, int count, int after) {}

            @Override
            public void onTextChanged(CharSequence text, int start, int before, int count) {}

            @Override
            public void afterTextChanged(Editable text) {
                then.run();
            }
        };
    }

    /** What is found, and what is said, take the room of the list while one writes. */
    private void fit() {
        View root = getWindow().getDecorView();
        WindowInsets insets = root.getRootWindowInsets();
        boolean writes = insets != null && insets.isVisible(WindowInsets.Type.ime());
        boolean wide = getResources().getConfiguration().orientation
                == Configuration.ORIENTATION_LANDSCAPE;
        boolean looks = !draft.asks && found.getChildCount() > 0;
        boolean talks = draft.asks && talk.getChildCount() > 0;
        shown(second, !writes);
        shown(modes, !writes || !wide);
        View all = (View) ((View) tracks.getParent()).getParent();
        int room = all.getHeight() - all.getPaddingTop() - all.getPaddingBottom();
        int other = height(modes) + height(state) + Look.dp(this, 32)
                + (draft.asks ? asks.getHeight() - talkView.getHeight()
                : adds.getHeight() - foundView.getHeight());
        if (!wide) other += writes ? picture.getHeight() + Look.dp(this, 40) : 0;
        int most = Math.max(0, room - other);
        if (!wide && !writes) { // the list keeps half of what is left
            int head = ((View) tracks.getParent()).getHeight()
                    - height(tracks) - height(empty);
            most = Math.max(0, most - head) / 2;
        }
        high(foundView, looks ? Math.min(most, found.getHeight()) : 0);
        high(talkView, talks ? wide ? most : Math.min(most, talk.getHeight()) : 0);
    }

    /** A view that is gone keeps the size that it had. */
    private static int height(View view) {
        return view.getVisibility() == View.GONE ? 0 : view.getHeight();
    }

    private static void shown(View view, boolean there) {
        int wanted = there ? View.VISIBLE : View.GONE;
        if (view.getVisibility() != wanted) view.setVisibility(wanted);
    }

    private static void high(View view, int height) {
        if (view.getLayoutParams().height == height) return;
        view.getLayoutParams().height = height;
        view.requestLayout();
    }

    private void show() {
        picture.removeAllViews();
        int side = Look.dp(this, 56);
        picture.addView(new Sleeve(this, draft.name, new Cover(new JSONObject()),
                draft.to.equals(Draft.SPOTIFY)), new LinearLayout.LayoutParams(side, side));
        place.setText(draft.to.equals(Draft.SPOTIFY) ? "Dans Spotify  ▾" : "Vos fichiers  ▾");
        place.setContentDescription("Destination : "
                + (draft.to.equals(Draft.SPOTIFY) ? "Spotify" : "vos fichiers"));
        int seconds = 0;
        for (Draft.Item one : draft.items) seconds += one.seconds;
        count.setText(draft.items.isEmpty() ? "Aucun titre" : draft.items.size()
                + (draft.items.size() > 1 ? " titres" : " titre")
                + (seconds > 0 ? ", " + PlaylistActivity.length(seconds) : ""));
        tracks.show(draft);
        shown(tracks, !draft.items.isEmpty());
        shown(empty, draft.items.isEmpty());
        news.removeAllViews();
        int some = draft.news();
        if (some > 0) {
            String those = some > 1 ? " les " + some + " propositions" : " la proposition";
            TextView kept = Look.link(this, "Garder" + those, v -> {
                for (Draft.Item one : draft.items) one.news = "";
                changed();
            });
            news.addView(kept, new LinearLayout.LayoutParams(0, -2, 1));
            TextView gone = Look.link(this, "Retirer", v -> {
                draft.items.removeIf(one -> !one.news.isEmpty());
                changed();
            });
            gone.setContentDescription("Retirer" + those);
            gone.setPadding(Look.dp(this, 18), 0, 0, 0);
            news.addView(gone);
        }
        modes.removeAllViews();
        Look.chip(modes, "Ajouter", !draft.asks, v -> mode(false));
        Look.chip(modes, "Demander", draft.asks, v -> mode(true));
        View room = new View(this);
        modes.addView(room, new LinearLayout.LayoutParams(0, 1, 1));
        if (!draft.items.isEmpty() || !draft.talk.isEmpty()) {
            modes.addView(Look.link(this, "Effacer", v -> new AlertDialog.Builder(this)
                    .setMessage("Effacer ce brouillon et repartir de zéro ?")
                    .setPositiveButton("Effacer", (d, w) -> clear())
                    .setNegativeButton("Annuler", null).show()));
        }
        shown(adds, !draft.asks);
        shown(asks, draft.asks);
        talk();
        files();
    }

    private void mode(boolean asked) {
        if (draft.asks == asked) return;
        draft.asks = asked;
        draft.keep(this);
        Look.say(state, "");
        show();
    }

    private void changed() {
        draft.keep(this);
        show();
        look();
    }

    private void clear() {
        String to = draft.to;
        draft = new Draft();
        draft.to = to;
        joined = new ArrayList<>();
        name.setText("");
        typed.setText("");
        words.setText("");
        Look.say(state, "");
        changed();
    }

    // --- Adding a title

    private final Runnable soon = () -> search(false), later = () -> search(true);

    private void typed() {
        search++;
        near = List.of();
        main.removeCallbacks(soon);
        main.removeCallbacks(later);
        if (typed.getText().toString().trim().isEmpty()) {
            far = List.of();
            found();
            Look.say(state, "");
            return;
        }
        main.postDelayed(soon, 120);
        if (draft.to.equals(Draft.SPOTIFY)) main.postDelayed(later, 350);
    }

    private void search(boolean spotify) {
        String text = typed.getText().toString().trim();
        String where = spotify ? Draft.SPOTIFY : draft.to.equals(Draft.OWN) ? Draft.OWN : "";
        int mine = search;
        web.execute(() -> {
            List<Draft.Item> back = null;
            boolean ready = true;
            try {
                JSONObject said = get("/find.json?in=" + where + "&q=" + coded(text));
                ready = said.getBoolean("ready");
                back = Draft.items(said.getJSONArray("tracks"));
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "nothing found: " + error);
            }
            List<Draft.Item> got = back;
            boolean read = ready;
            back(() -> {
                if (mine != search) return;
                if (!read) {
                    Look.say(state, "La radio lit votre bibliothèque…");
                    main.postDelayed(soon, 1500);
                    return;
                }
                if (spotify) far = got == null ? List.of() : got;
                else near = got == null ? List.of() : got;
                found();
                Look.say(state, got == null ? spotify
                        ? "Spotify ne répond pas : seuls les titres connus sont proposés." : AWAY
                        : found.getChildCount() > 0 ? "" : spotify || !draft.to.equals(
                        Draft.SPOTIFY) ? "Rien ne ressemble à cela." : "");
            });
        });
    }

    /** Those that are known come first, then what Spotify has more. */
    private void found() {
        List<Draft.Item> all = new ArrayList<>(near);
        for (Draft.Item one : far) {
            Draft.Item known = null;
            for (Draft.Item other : all) if (other.song.equals(one.song)) known = other;
            if (known == null) all.add(one);
            else if (known.uri.isEmpty()) known.uri = one.uri;
        }
        if (!far.isEmpty() && near.size() > 5) { // the others would hide it
            List<Draft.Item> last = new ArrayList<>(all.subList(5, near.size()));
            all.removeAll(last);
            all.addAll(last);
        }
        found.removeAllViews();
        for (Draft.Item one : all) found.addView(result(one));
        foundView.scrollTo(0, 0);
    }

    private View result(Draft.Item item) {
        LinearLayout row = Look.pressed(this, v -> add(item));
        row.setPadding(0, Look.dp(this, 6), 0, Look.dp(this, 6));
        GradientDrawable mark = new GradientDrawable(); // a sleeve or a record, as in the list
        boolean own = !item.own.isEmpty();
        mark.setShape(own ? GradientDrawable.RECTANGLE : GradientDrawable.OVAL);
        mark.setColor(getColor(own ? R.color.sleeve : R.color.record));
        View sign = new View(this);
        sign.setBackground(mark);
        int side = Look.dp(this, 14);
        row.addView(sign, new LinearLayout.LayoutParams(side, side));
        LinearLayout column = Look.column(this);
        column.setPadding(Look.dp(this, 14), 0, Look.dp(this, 8), 0);
        SpannableString title = new SpannableString(item.title);
        for (int one : item.marks) {
            if (one >= item.title.codePointCount(0, item.title.length())) continue;
            int start = item.title.offsetByCodePoints(0, one);
            int end = item.title.offsetByCodePoints(start, 1);
            title.setSpan(new StyleSpan(Typeface.BOLD), start, end, 0);
            title.setSpan(new UnderlineSpan(), start, end, 0);
        }
        TextView first = Look.body(this, "");
        first.setText(title);
        Look.add(column, first, 0);
        String of = item.artist + (item.album.isEmpty() ? "" : ", " + item.album)
                + (item.year == 0 ? "" : " (" + item.year + ")");
        TextView under = Look.small(this, of);
        under.setSingleLine();
        under.setEllipsize(android.text.TextUtils.TruncateAt.END);
        Look.add(column, under, 0);
        row.addView(column, new LinearLayout.LayoutParams(0, -2, 1));
        boolean there = Draft.find(draft.items, item) != null;
        if (there) row.addView(Look.small(this, "Déjà là"));
        row.setContentDescription((there ? "Déjà là : " : "Ajouter ") + item.title + ", " + of
                + (own ? ", dans vos fichiers" : ", sur Spotify"));
        return row;
    }

    private void add(Draft.Item item) {
        Draft.Item known = Draft.find(draft.items, item);
        if (known == null) {
            item.marks = new int[0];
            draft.items.add(item);
        } else if (!known.news.isEmpty()) {
            known.news = "";
        }
        typed.setText("");
        changed();
        tracks.show(draft.items.indexOf(known == null ? item : known));
    }

    // --- Where it goes

    private void place() {
        String[] names = {"Dans Spotify", "Dans vos fichiers"};
        new AlertDialog.Builder(this).setTitle("Où l'enregistrer ?").setSingleChoiceItems(names,
                draft.to.equals(Draft.SPOTIFY) ? 0 : 1, (dialog, which) -> {
                    draft.to = which == 0 ? Draft.SPOTIFY : Draft.OWN;
                    for (Draft.Item one : draft.items) one.absent = "";
                    dialog.dismiss();
                    changed();
                    typed();
                }).show();
    }

    /** Look for each track in the place where the playlist goes, when it is not known there. */
    private void look() {
        Draft of = draft;
        String to = draft.to;
        for (Draft.Item one : draft.items) {
            if (one.in(to) || one.absent.equals(to) || one.absent.equals("?" + to)) continue;
            one.absent = "?" + to; // being looked for
            web.execute(() -> {
                Draft.Item other = null;
                boolean told = false;
                try {
                    JSONArray back = get("/find.json?in=" + to + "&artist=" + coded(one.artist)
                            + "&title=" + coded(one.title)).getJSONArray("tracks");
                    if (back.length() > 0) other = Draft.Item.read(back.getJSONObject(0));
                    told = true;
                } catch (IOException | JSONException | IllegalArgumentException error) {
                    Log.i(HostService.TAG, "not looked for: " + error); // the radio will
                }
                Draft.Item same = other;
                boolean known = told;
                back(() -> {
                    if (one.absent.equals("?" + to)) one.absent = known && same == null ? to : "";
                    if (same != null) {
                        if (one.own.isEmpty()) one.own = same.own;
                        if (one.uri.isEmpty()) one.uri = same.uri;
                    }
                    if (draft != of || !known) return;
                    draft.keep(this);
                    if (same == null) show();
                });
            });
        }
    }

    // --- Talking with the host

    private void talk() {
        talk.removeAllViews();
        for (Draft.Said one : draft.talk) {
            TextView said = one.host() ? Look.voice(this, one.text()) : Look.body(this, one.text());
            if (one.host()) {
                int inside = Look.dp(this, 12);
                said.setPadding(inside, inside, inside, inside);
                Look.ground(said, R.color.voice);
                said.setTextColor(getColor(R.color.on_voice));
            } else {
                said.setTypeface(null, Typeface.BOLD);
            }
            Look.add(talk, said, 10);
        }
        if (draft.work.equals("ask")) {
            TextView wait = Look.small(this, HostService.NAME + " réfléchit…");
            wait.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            Look.add(talk, wait, 10);
        }
    }

    private void files() {
        files.removeAllViews();
        if (joined.isEmpty()) return;
        LinearLayout row = Look.row(this);
        for (Joined one : joined) {
            Look.chip(row, one.name() + "  ×", false, v -> {
                joined.remove(one);
                files();
            });
            row.getChildAt(row.getChildCount() - 1)
                    .setContentDescription("Ne plus joindre " + one.name());
        }
        HorizontalScrollView slide = new HorizontalScrollView(this);
        slide.setHorizontalScrollBarEnabled(false);
        slide.addView(row);
        Look.add(files, slide, 10);
    }

    private void join() {
        String[] ways = {"Prendre une photo", "Choisir une image", "Choisir un fichier"};
        new AlertDialog.Builder(this).setItems(ways, (dialog, which) -> {
            try {
                if (which == 0) take();
                else if (which == 1) {
                    startActivityForResult(new Intent(MediaStore.ACTION_PICK_IMAGES)
                            .setType("image/*"), FILE);
                } else {
                    startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
                            .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
                            .putExtra(Intent.EXTRA_MIME_TYPES, new String[] {"image/*",
                                "text/*", "application/pdf"}), FILE);
                }
            } catch (ActivityNotFoundException none) {
                Look.say(state, "Aucune application ne sait faire cela sur ce téléphone.");
            }
        }).show();
    }

    /** The camera writes in the gallery, for it is not ours; the photo is taken away after. */
    private void take() {
        ContentValues about = new ContentValues();
        about.put(MediaStore.Images.Media.DISPLAY_NAME, "LinerNodes.jpg");
        about.put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg");
        photo = getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, about);
        if (photo == null) return;
        Intent camera = new Intent(MediaStore.ACTION_IMAGE_CAPTURE)
                .putExtra(MediaStore.EXTRA_OUTPUT, photo)
                .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        | Intent.FLAG_GRANT_READ_URI_PERMISSION);
        camera.setClipData(ClipData.newRawUri("", photo));
        try {
            startActivityForResult(camera, PHOTO);
        } catch (ActivityNotFoundException none) {
            getContentResolver().delete(photo, null, null);
            throw none;
        }
    }

    @Override
    protected void onActivityResult(int asked, int result, Intent data) {
        super.onActivityResult(asked, result, data);
        Uri taken = asked == PHOTO ? photo : null;
        Uri given = taken != null ? taken : data == null ? null : data.getData();
        photo = null;
        if (given == null) return;
        if (result == RESULT_OK) Look.say(state, "Lecture du fichier…");
        web.execute(() -> {
            List<Joined> read = null;
            if (result == RESULT_OK) {
                try {
                    read = Joined.read(getContentResolver(), given);
                } catch (IOException | SecurityException error) {
                    Log.i(HostService.TAG, "not read: " + error);
                }
            }
            if (taken != null) getContentResolver().delete(taken, null, null);
            if (result != RESULT_OK) return;
            List<Joined> got = read;
            back(() -> {
                Look.say(state, got == null
                        ? "Ce fichier ne se lit pas : il faut une image, un PDF ou un texte."
                        : joined.size() + got.size() > Joined.MOST
                        ? Joined.MOST + " fichiers ou pages au plus à la fois." : "");
                if (got == null) return;
                for (Joined one : got) if (joined.size() < Joined.MOST) joined.add(one);
                files();
            });
        });
    }

    private void ask() {
        String text = words.getText().toString().trim();
        if (text.isEmpty() && joined.isEmpty() || !draft.work.isEmpty()) return;
        try {
            JSONArray sent = new JSONArray(), said = new JSONArray();
            for (Joined one : joined) sent.put(one.written());
            for (Draft.Said one : draft.talk) {
                said.put(new JSONObject().put("who", one.host() ? "Verso" : "listener")
                        .put("said", one.text()));
            }
            JSONObject asked = asked("ask").put("text", text).put("files", sent)
                    .put("before", said);
            StringBuilder shown = new StringBuilder(text);
            for (Joined one : joined) {
                shown.append(shown.length() == 0 ? "" : "\n").append("+ ").append(one.name());
            }
            draft.talk.add(new Draft.Said(false, shown.toString()));
            draft.sent = new ArrayList<>(draft.items);
            begin("ask", asked);
            getSystemService(InputMethodManager.class)
                    .hideSoftInputFromWindow(words.getWindowToken(), 0);
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private JSONObject asked(String what) throws JSONException {
        return new JSONObject().put("do", what).put("to", draft.to).put("name", draft.name)
                .put("tracks", Draft.written(draft.items));
    }

    // --- What takes some time

    private void begin(String what, JSONObject asked) {
        draft.work = what;
        draft.waits = "";
        sending = true;
        draft.keep(this);
        Look.say(state, what.equals("save") ? "Enregistrement…" : "");
        show();
        Draft of = draft;
        web.execute(() -> {
            String number = null;
            try {
                byte[] body = asked.toString().getBytes(StandardCharsets.UTF_8);
                number = new JSONObject(new String(Home.ask(this, "/make", body, 30_000),
                        StandardCharsets.UTF_8)).getString("id");
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "not asked: " + error);
            }
            String got = number;
            back(() -> {
                sending = false;
                if (draft != of) return;
                if (got == null) {
                    failed(AWAY);
                    return;
                }
                draft.waits = got;
                draft.keep(this);
                if (what.equals("ask")) {
                    words.setText("");
                    joined = new ArrayList<>();
                    files();
                }
                main.removeCallbacks(asks_);
                main.postDelayed(asks_, 1000);
            });
        });
    }

    private final Runnable asks_ = this::report;

    /** Ask for the answer until it is there. */
    private void report() {
        main.removeCallbacks(asks_);
        if (draft.waits.isEmpty()) return;
        Draft of = draft;
        String number = draft.waits;
        web.execute(() -> {
            JSONObject said = null;
            boolean lost = false;
            try {
                said = get("/make/" + number);
            } catch (Home.Refused gone) {
                lost = true;
            } catch (IOException | JSONException | IllegalArgumentException error) {
                Log.i(HostService.TAG, "no answer yet: " + error);
            }
            JSONObject got = said;
            boolean gone = lost;
            back(() -> {
                if (draft != of || !draft.waits.equals(number)) return;
                String now = got == null ? "" : got.optString("state");
                if (gone) failed("La radio a redémarré : recommencez.");
                else if (now.equals("done")) done(got);
                else if (now.equals("failed")) failed(got.optString("answer"));
                else main.postDelayed(asks_, 1000);
            });
        });
    }

    private void failed(String why) {
        if (draft.work.equals("ask") && !draft.talk.isEmpty()) {
            // Said again as it was, unless something else is being written.
            Draft.Said last = draft.talk.remove(draft.talk.size() - 1);
            String text = last.text().replaceAll("(?m)^\\+ .*$", "").trim();
            if (words.getText().length() == 0) words.setText(text);
        }
        draft.work = draft.waits = "";
        draft.keep(this);
        Look.say(state, why);
        show();
    }

    private void done(JSONObject said) {
        String what = draft.work, answer = said.optString("answer");
        draft.work = draft.waits = "";
        String missing = missing(said.optJSONArray("missing"));
        if (what.equals("save")) {
            clear();
            Toast.makeText(this, answer, Toast.LENGTH_LONG).show();
            Intent home = new Intent(this, MainActivity.class)
                    .addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
            if (missing.isEmpty()) {
                startActivity(home);
            } else {
                new AlertDialog.Builder(this).setTitle(answer)
                        .setMessage("Laissés de côté :\n" + missing)
                        .setPositiveButton("Voir la liste", (d, w) -> startActivity(home))
                        .show();
            }
            return;
        }
        try {
            draft.answered(Draft.items(said.getJSONArray("tracks")));
        } catch (JSONException broken) {
            failed("La réponse ne se lit pas.");
            return;
        }
        draft.talk.add(new Draft.Said(true, answer
                + (missing.isEmpty() ? "" : "\n\nIntrouvables :\n" + missing)));
        if (draft.name.isEmpty()) name.setText(said.optString("name"));
        changed();
        for (int i = 0; i < draft.items.size(); i++) {
            if (draft.items.get(i).news.isEmpty()) continue;
            tracks.show(i);
            break;
        }
    }

    private static String missing(JSONArray from) {
        StringBuilder made = new StringBuilder();
        for (int i = 0; from != null && i < from.length(); i++) {
            made.append(i == 0 ? "" : "\n").append(from.optString(i));
        }
        return made.toString();
    }

    // --- Saving

    private void save() {
        if (!draft.work.isEmpty()) return;
        int left = 0;
        for (Draft.Item one : draft.items) if (one.absent.equals(draft.to)) left++;
        int some = draft.items.size() - left, propositions = draft.news();
        if (some == 0) {
            Look.say(state, "Ajoutez d'abord un titre.");
            return;
        }
        if (draft.name.isEmpty()) {
            Look.say(state, "Donnez-lui un nom.");
            name.requestFocus();
            getSystemService(InputMethodManager.class).showSoftInput(name, 0);
            return;
        }
        String told = some + (some > 1 ? " titres iront dans " : " titre ira dans ")
                + (draft.to.equals(Draft.SPOTIFY) ? "Spotify." : "vos fichiers.")
                + (propositions == 0 ? "" : "\nLes propositions de " + HostService.NAME
                + " que vous n'avez pas retirées en font partie.")
                + (left == 0 ? "" : left > 1 ? "\n" + left + " introuvables seront laissés."
                : "\n1 introuvable sera laissé.")
                + "\n\n" + HostService.NAME + " peut la présenter : ses interventions arrivent "
                + "quelques minutes après.";
        new AlertDialog.Builder(this).setTitle("« " + draft.name + " »").setMessage(told)
                .setPositiveButton("Avec " + HostService.NAME, (d, w) -> save(true))
                .setNegativeButton("Sans " + HostService.NAME, (d, w) -> save(false))
                .setNeutralButton("Annuler", null).show();
    }

    private void save(boolean host) {
        try {
            begin("save", asked("save").put("host", host));
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    // --- The rest

    /** On the screen, if it is still there: another one may hold the draft by now. */
    private void back(Runnable then) {
        main.post(() -> {
            if (!isDestroyed()) then.run();
        });
    }

    private JSONObject get(String path) throws IOException, JSONException {
        return new JSONObject(new String(Home.ask(this, path, null, 15_000),
                StandardCharsets.UTF_8));
    }

    private static String coded(String text) {
        return URLEncoder.encode(text, StandardCharsets.UTF_8);
    }

    @Override
    protected void onSaveInstanceState(Bundle kept) {
        super.onSaveInstanceState(kept);
        kept.putCharSequence("typed", typed.getText());
        kept.putCharSequence("words", words.getText());
        kept.putParcelable("photo", photo);
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (!draft.work.isEmpty() && draft.waits.isEmpty() && !sending) {
            failed(draft.work.equals("ask") ? "Votre demande n'est pas partie."
                    : "Envoi interrompu : regardez la liste avant de recommencer.");
        }
        for (Draft.Item one : draft.items) if (one.absent.startsWith("?")) one.absent = "";
        look();
        report();
    }

    @Override
    protected void onPause() {
        super.onPause();
        main.removeCallbacks(asks_);
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        main.removeCallbacksAndMessages(null);
        web.shutdownNow();
    }
}
