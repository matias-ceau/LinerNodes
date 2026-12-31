package fr.matiasceau.linernodes;

import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ContentValues;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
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
import android.widget.TextView;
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

/** A screen where one writes to the host, with files to join. */
abstract class Asking extends Sized {
    static final String AWAY = "La radio ne répond pas. Tailscale est-il activé ?";
    private static final int PHOTO = 1, FILE = 2;

    final Handler main = new Handler(Looper.getMainLooper());
    ExecutorService web;
    List<Joined> joined = new ArrayList<>();
    LinearLayout files; // what is joined
    TextView state;
    EditText words;
    private Uri photo; // the one being taken

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        web = Executors.newFixedThreadPool(4);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_HIDDEN);
        if (getLastNonConfigurationInstance() instanceof Asking last) joined = last.joined;
        if (before != null) photo = before.getParcelable("photo", Uri.class);
    }

    @Override
    @SuppressWarnings("deprecation") // the other way needs a library
    public Object onRetainNonConfigurationInstance() {
        return this; // for what is joined, too large for the state
    }

    /** What is said of what goes on, above the field. */
    TextView state(LinearLayout column) {
        state = Look.add(column, Look.small(this, ""), 6);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        Look.say(state, "");
        return state;
    }

    /** The files joined, then the field between its two buttons. */
    void writing(LinearLayout column, String hint, Runnable send) {
        files = Look.add(column, Look.column(this), 0);
        LinearLayout write = Look.add(column, Look.row(this), 8);
        write.addView(Look.disc(this, 48, R.drawable.join, "Joindre une photo ou un fichier",
                false, v -> join()));
        words = field(hint, InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
                | InputType.TYPE_TEXT_FLAG_MULTI_LINE, 4);
        words.setTextSize(16);
        write.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        write.addView(Look.disc(this, 48, R.drawable.send, "Envoyer", true, v -> send.run()));
    }

    void hideKeyboard() {
        getSystemService(InputMethodManager.class)
                .hideSoftInputFromWindow(words.getWindowToken(), 0);
    }

    boolean writes() {
        WindowInsets insets = getWindow().getDecorView().getRootWindowInsets();
        return insets != null && insets.isVisible(WindowInsets.Type.ime());
    }

    JSONArray written() throws JSONException {
        JSONArray made = new JSONArray();
        for (Joined one : joined) made.put(one.written());
        return made;
    }

    /** What was asked is on the right, the host along a pink line: no heavy ground nor letters. */
    static TextView said(LinearLayout talk, boolean host, String text, int ground) {
        android.content.Context context = talk.getContext();
        TextView said = host ? Look.voice(context, text) : Look.body(context, text);
        said.setTextSize(15);
        said.setTextIsSelectable(true);
        if (host) {
            LinearLayout row = new LinearLayout(context);
            View line = new View(context);
            line.setBackgroundColor(context.getColor(R.color.voice));
            row.addView(line, new LinearLayout.LayoutParams(Look.dp(context, 3), -1));
            said.setPadding(Look.dp(context, 10), 0, 0, 0);
            row.addView(said, new LinearLayout.LayoutParams(0, -2, 1));
            Look.add(talk, row, 8);
            return said;
        }
        said.setPadding(Look.dp(context, 12), Look.dp(context, 6), Look.dp(context, 12),
                Look.dp(context, 6));
        Look.ground(said, ground);
        LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(-2, -2);
        place.gravity = Gravity.END;
        place.setMargins(Look.dp(context, 48), Look.dp(context, 14), 0, 0);
        talk.addView(said, place);
        return said;
    }

    /** One thing asked, what was answered, and what was done. */
    static void said(LinearLayout talk, Talk one, int ground) {
        String of = one.about.isEmpty() || one.asked.contains(one.about) ? ""
                : "\n(« " + one.about + " »)";
        said(talk, false, one.asked + of, ground);
        if (!one.answer.isEmpty()) said(talk, true, one.answer, ground);
        for (String line : one.done) {
            TextView made = Look.small(talk.getContext(), line);
            made.setPadding(Look.dp(talk.getContext(), 13), 0, 0, 0); // under what was answered
            android.text.util.Linkify.addLinks(made, android.text.util.Linkify.WEB_URLS);
            Look.add(talk, made, 4);
        }
        if (one.waited()) waits(talk);
    }

    static void waits(LinearLayout talk) {
        TextView wait = Look.small(talk.getContext(), HostService.name(talk.getContext()) + " réfléchit…");
        wait.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        Look.add(talk, wait, 10);
    }

    EditText field(String hint, int kind, int lines) {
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

    static TextWatcher after(Runnable then) {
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

    /** A view that is gone keeps the size that it had. */
    static int height(View view) {
        return view.getVisibility() == View.GONE ? 0 : view.getHeight();
    }

    static void shown(View view, boolean there) {
        int wanted = there ? View.VISIBLE : View.GONE;
        if (view.getVisibility() != wanted) view.setVisibility(wanted);
    }

    static void high(View view, int height) {
        if (view.getLayoutParams().height == height) return;
        view.getLayoutParams().height = height;
        view.requestLayout();
    }

    void files() {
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

    /** On the screen, if it is still there: another one may hold the draft by now. */
    void back(Runnable then) {
        main.post(() -> {
            if (!isDestroyed()) then.run();
        });
    }

    JSONObject get(String path) throws IOException, JSONException {
        return new JSONObject(new String(Home.ask(this, path, null, 15_000),
                StandardCharsets.UTF_8));
    }

    static String coded(String text) {
        return URLEncoder.encode(text, StandardCharsets.UTF_8);
    }

    @Override
    protected void onSaveInstanceState(Bundle kept) {
        super.onSaveInstanceState(kept);
        kept.putParcelable("photo", photo);
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        main.removeCallbacksAndMessages(null);
        web.shutdownNow();
    }
}
