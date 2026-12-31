package fr.matiasceau.linernodes;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import android.util.Log;
import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.IntConsumer;
import org.json.JSONException;
import org.json.JSONObject;

/** The folder of notes that is on this phone, when there is one. It is only read. */
final class Vault {
    static final int PICK = 40; // the request to the picker of folders
    private static final String FOLDER = "notes", INDEX = "notes.json";
    private static final int FORM = 1; // of what is kept: another one is read again
    private static final int DEEP = 4, FOLDERS = 200; // how far the notes are looked for
    private static final long FRESH = 30_000; // for so long the folder is not looked at again

    private static Library library;
    private static Uri of; // the folder it was read from
    private static long lookedAt;

    private Vault() {}

    /** A note or a folder, as Android tells it. */
    private record Entry(String id, String name, boolean folder, String state) {}

    // --- Which folder

    static Uri folder(Context context) {
        String kept = HostService.kept(context).getString(FOLDER, "");
        return kept.isEmpty() ? null : Uri.parse(kept);
    }

    /** « brain-dump/music ». */
    static String name(Uri folder) {
        String id = DocumentsContract.getTreeDocumentId(folder);
        return id.substring(id.indexOf(':') + 1);
    }

    static void choose(Activity from) {
        from.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE), PICK);
    }

    /** Keep the folder that was chosen, to read it only. */
    static boolean chosen(Context context, Intent answer) {
        Uri folder = answer == null ? null : answer.getData();
        if (folder == null) return false;
        Uri before = folder(context);
        context.getContentResolver().takePersistableUriPermission(folder,
                Intent.FLAG_GRANT_READ_URI_PERMISSION);
        if (before != null && !before.equals(folder)) release(context, before);
        HostService.kept(context).edit().putString(FOLDER, folder.toString()).apply();
        return true;
    }

    static void forget(Context context) {
        Uri folder = folder(context);
        if (folder != null) release(context, folder);
        HostService.kept(context).edit().remove(FOLDER).apply();
        new File(context.getFilesDir(), INDEX).delete();
    }

    private static void release(Context context, Uri folder) {
        try {
            context.getContentResolver().releasePersistableUriPermission(folder,
                    Intent.FLAG_GRANT_READ_URI_PERMISSION);
        } catch (SecurityException gone) {
            Log.i(HostService.TAG, "not held any more: " + gone);
        }
    }

    // --- What is in it

    /** The library of the notes, where only those that changed are read. Not on the main thread. */
    static synchronized Library library(Context context, IntConsumer reading) throws IOException {
        Uri folder = folder(context);
        if (folder == null) throw new IOException("no folder");
        long now = System.currentTimeMillis();
        if (library != null && folder.equals(of) && Math.abs(now - lookedAt) < FRESH) {
            return library;
        }
        try {
            File place = new File(context.getFilesDir(), INDEX);
            JSONObject index = index(place, folder);
            JSONObject before = index.getJSONObject("notes");
            Map<String, Entry> there = notes(context.getContentResolver(), folder);
            Map<String, JSONObject> notes = new HashMap<>();
            List<Entry> changed = new ArrayList<>();
            for (Entry one : there.values()) {
                JSONObject known = before.optJSONObject(one.id);
                if (known != null) notes.put(one.id, known);
                if (known == null || !one.state.equals(known.optString("state"))) changed.add(one);
            }
            boolean same = changed.isEmpty() && before.length() == there.size();
            if (!same || library == null || !folder.equals(of)) {
                notes.putAll(read(context.getContentResolver(), folder, changed, reading));
                library = new Library(notes.values(), roles(context));
                of = folder;
            }
            if (!same) {
                index.put("notes", new JSONObject(notes));
                Home.write(place, index.toString().getBytes(StandardCharsets.UTF_8));
            }
            lookedAt = now;
            Log.i(HostService.TAG, notes.size() + " notes, " + changed.size() + " read, in "
                    + (System.currentTimeMillis() - now) + " ms");
            return library;
        } catch (JSONException | RuntimeException error) { // the folder is gone, or its access
            throw new IOException(error);
        }
    }

    private static JSONObject index(File place, Uri folder) throws JSONException {
        try {
            JSONObject kept = new JSONObject(new String(Files.readAllBytes(place.toPath()),
                    StandardCharsets.UTF_8));
            if (kept.getInt("form") == FORM && kept.getString("folder").equals(folder.toString())) {
                return kept;
            }
        } catch (IOException | JSONException none) {
            Log.i(HostService.TAG, "all notes to read: " + none);
        }
        return new JSONObject().put("form", FORM).put("folder", folder.toString())
                .put("notes", new JSONObject());
    }

    private static Map<String, JSONObject> read(ContentResolver from, Uri folder,
            List<Entry> wanted, IntConsumer reading) {
        Map<String, JSONObject> notes = new ConcurrentHashMap<>();
        AtomicInteger done = new AtomicInteger();
        wanted.parallelStream().forEach(one -> {
            Uri place = DocumentsContract.buildDocumentUriUsingTree(folder, one.id);
            try (InputStream in = from.openInputStream(place)) {
                if (in == null) throw new IOException("nothing");
                String text = new String(in.readAllBytes(), StandardCharsets.UTF_8);
                notes.put(one.id, Library.read(one.name, text).put("state", one.state));
            } catch (IOException | JSONException | RuntimeException error) {
                // It may be on its way from another machine: it is read next time.
                Log.i(HostService.TAG, "a note not read: " + error.getClass().getSimpleName());
            }
            int count = done.incrementAndGet();
            if (count % 50 == 0) reading.accept(count * 100 / wanted.size());
        });
        return notes;
    }

    /** All the notes under the folder of the music, by their ID. */
    private static Map<String, Entry> notes(ContentResolver from, Uri folder) throws IOException {
        Map<String, Entry> found = new HashMap<>();
        Deque<String> left = new ArrayDeque<>(List.of(music(from, folder)));
        while (!left.isEmpty()) {
            for (Entry one : in(from, folder, left.removeFirst())) {
                if (one.folder) left.addLast(one.id);
                else if (one.name.endsWith(".md") && !one.name.contains(".sync-conflict-")) {
                    found.put(one.id, one);
                }
            }
        }
        return found;
    }

    /** The folder that holds "albums": the one chosen, or the nearest under it. */
    private static String music(ContentResolver from, Uri folder) throws IOException {
        List<String> level = List.of(DocumentsContract.getTreeDocumentId(folder));
        int seen = 0;
        for (int deep = 0; deep < DEEP; deep++) {
            List<String> next = new ArrayList<>();
            for (String id : level) {
                if (++seen > FOLDERS) throw new IOException("no notes near");
                for (Entry one : in(from, folder, id)) {
                    if (!one.folder) continue;
                    if (one.name.equals("albums") && in(from, folder, one.id).stream()
                            .anyMatch(note -> note.name.endsWith(".md"))) return id;
                    next.add(one.id);
                }
            }
            level = next;
        }
        throw new IOException("no notes");
    }

    /** What a folder holds, without what is hidden. */
    private static List<Entry> in(ContentResolver from, Uri folder, String id) throws IOException {
        List<Entry> found = new ArrayList<>();
        try (Cursor rows = from.query(
                DocumentsContract.buildChildDocumentsUriUsingTree(folder, id),
                new String[] {Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME,
                    Document.COLUMN_MIME_TYPE, Document.COLUMN_LAST_MODIFIED,
                    Document.COLUMN_SIZE}, null, null, null)) {
            if (rows == null) throw new IOException("the folder does not answer");
            while (rows.moveToNext()) {
                String name = rows.getString(1);
                if (name == null || name.startsWith(".")) continue;
                found.add(new Entry(rows.getString(0), name,
                        Document.MIME_TYPE_DIR.equals(rows.getString(2)),
                        rows.getLong(3) + "/" + rows.getLong(4)));
            }
        }
        return found;
    }

    /** What the radio calls each role in French: the same words here. */
    private static Map<String, String> roles(Context context) throws IOException {
        Map<String, String> found = new HashMap<>();
        try (BufferedReader lines = new BufferedReader(new InputStreamReader(
                context.getResources().openRawResource(R.raw.roles), StandardCharsets.UTF_8))) {
            for (String line = lines.readLine(); line != null; line = lines.readLine()) {
                String[] both = line.split("\t");
                if (both.length == 2) found.put(both[0], both[1]);
            }
        }
        return found;
    }

    // --- What the playlists hold, to tell which of them a note is in

    static Map<String[], List<String[]>> playlists() {
        Map<String[], List<String[]>> found = new java.util.LinkedHashMap<>();
        Program program = HostService.program;
        for (Shelf.One one : Shelf.all()) {
            List<String[]> tracks = new ArrayList<>();
            if (one.radio != null) {
                for (Radio.Item item : one.radio.items) {
                    if (!item.host) tracks.add(new String[] {item.artist, item.title});
                }
            } else if (program != null) {
                for (Program.Track track : program.tracks) {
                    if (one.key.equals(track.playlist)) {
                        tracks.add(new String[] {track.artist, track.title});
                    }
                }
            }
            found.put(new String[] {one.key, one.name}, tracks);
        }
        return found;
    }

    /** Artist and title of what plays, or nothing. */
    static String[] playing() {
        Program.Track track = HostService.playing;
        return track == null ? null : new String[] {track.artist, track.title};
    }
}
