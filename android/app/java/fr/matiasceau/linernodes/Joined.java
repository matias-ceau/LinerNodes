package fr.matiasceau.linernodes;

import android.content.ContentResolver;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.ImageDecoder;
import android.graphics.pdf.PdfRenderer;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.util.Base64;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONException;
import org.json.JSONObject;

/** A file given to the host to read: a picture, or a text. */
record Joined(String name, byte[] picture, String text) {
    static final int MOST = 4;
    private static final int SIDE = 1600, LETTERS = 20_000; // enough to read a list

    /** Of a PDF, each page is a picture. */
    static List<Joined> read(ContentResolver files, Uri place) throws IOException {
        String kind = files.getType(place);
        if (kind != null && kind.startsWith("image/")) {
            Bitmap made = ImageDecoder.decodeBitmap(ImageDecoder.createSource(files, place),
                    (decoder, info, source) -> {
                        decoder.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE);
                        int wide = info.getSize().getWidth(), high = info.getSize().getHeight();
                        float less = Math.min(1, SIDE / (float) Math.max(wide, high));
                        decoder.setTargetSize(Math.max(1, Math.round(wide * less)),
                                Math.max(1, Math.round(high * less)));
                    });
            return List.of(new Joined("Photo", jpeg(made), null)); // its name is a number
        }
        String name = name(files, place);
        if ("application/pdf".equals(kind)) return pages(files, place, name);
        try (InputStream in = files.openInputStream(place)) {
            if (in == null) throw new IOException("nothing in " + place);
            String text = new String(in.readNBytes(4 * LETTERS), StandardCharsets.UTF_8);
            if (text.indexOf('\0') >= 0) throw new IOException("not a text");
            return List.of(new Joined(name, null,
                    text.substring(0, Math.min(LETTERS, text.length()))));
        }
    }

    private static List<Joined> pages(ContentResolver files, Uri place, String name)
            throws IOException {
        List<Joined> made = new ArrayList<>();
        ParcelFileDescriptor file = files.openFileDescriptor(place, "r");
        if (file == null) throw new IOException("nothing in " + place);
        try (PdfRenderer all = new PdfRenderer(file)) { // which closes the file
            for (int i = 0; i < Math.min(MOST, all.getPageCount()); i++) {
                try (PdfRenderer.Page page = all.openPage(i)) {
                    float size = SIDE / (float) Math.max(page.getWidth(), page.getHeight());
                    Bitmap paper = Bitmap.createBitmap(
                            Math.max(1, Math.round(page.getWidth() * size)),
                            Math.max(1, Math.round(page.getHeight() * size)),
                            Bitmap.Config.ARGB_8888);
                    paper.eraseColor(Color.WHITE);
                    page.render(paper, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
                    made.add(new Joined(name + ", page " + (i + 1), jpeg(paper), null));
                }
            }
        } catch (SecurityException locked) {
            throw new IOException("a password is needed", locked);
        }
        return made;
    }

    private static byte[] jpeg(Bitmap from) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        from.compress(Bitmap.CompressFormat.JPEG, 85, out);
        from.recycle();
        return out.toByteArray();
    }

    private static String name(ContentResolver files, Uri place) {
        try (Cursor found = files.query(place, new String[] {OpenableColumns.DISPLAY_NAME},
                null, null, null)) {
            if (found != null && found.moveToFirst() && found.getString(0) != null) {
                return found.getString(0);
            }
        }
        return "Fichier";
    }

    JSONObject written() throws JSONException {
        return picture == null ? new JSONObject().put("name", name).put("text", text)
                : new JSONObject().put("picture", Base64.encodeToString(picture, Base64.NO_WRAP));
    }
}
