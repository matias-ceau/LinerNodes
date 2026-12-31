package fr.matiasceau.linernodes;

import android.content.Context;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.function.BooleanSupplier;

/** The radio at home: what is asked of it, and what is kept of its answers. */
final class Home {
    private static final int LONG = 120_000; // it may have to turn a sound into FLAC first

    private Home() {}

    static String address(Context context, String path) throws IOException {
        String server = HostService.kept(context).getString("server", "");
        if (server.isEmpty()) throw new IOException("no server");
        return server + path;
    }

    static byte[] ask(Context context, String path, byte[] body) throws IOException {
        return ask(context, path, body, 8000);
    }

    static byte[] ask(Context context, String path, byte[] body, int wait) throws IOException {
        ByteArrayOutputStream got = new ByteArrayOutputStream();
        ask(context, path, body, wait, got, () -> true);
        return got.toByteArray();
    }

    /** Get a file, whole or not at all, as long as it is of use. */
    static void fetch(Context context, String path, File place, BooleanSupplier useful)
            throws IOException {
        if (place.exists()) return;
        File part = part(place);
        try (FileOutputStream out = new FileOutputStream(part)) {
            ask(context, path, null, LONG, out, useful);
        }
        if (!part.renameTo(place)) throw new IOException("cannot write " + place);
    }

    static void write(File place, byte[] what) throws IOException {
        File part = part(place);
        try (FileOutputStream out = new FileOutputStream(part)) {
            out.write(what);
        }
        if (!part.renameTo(place)) throw new IOException("cannot write " + place);
    }

    private static File part(File place) {
        File folder = place.getParentFile();
        if (folder != null) folder.mkdirs();
        return new File(folder, place.getName() + ".part");
    }

    private static void ask(Context context, String path, byte[] body, int wait,
            OutputStream out, BooleanSupplier useful) throws IOException {
        HttpURLConnection link =
                (HttpURLConnection) new URL(address(context, path)).openConnection();
        try {
            link.setConnectTimeout(4000);
            link.setReadTimeout(wait);
            if (body != null) {
                link.setDoOutput(true);
                link.setRequestProperty("X-LinerNodes", "1");
                link.getOutputStream().write(body);
            }
            if (link.getResponseCode() != 200) {
                throw new Refused("HTTP " + link.getResponseCode());
            }
            long wanted = link.getContentLengthLong(), had = 0;
            try (InputStream in = link.getInputStream()) {
                byte[] some = new byte[16384];
                for (int n = in.read(some); n >= 0; n = in.read(some)) {
                    if (!useful.getAsBoolean()) throw new IOException("no more of use");
                    out.write(some, 0, n);
                    had += n;
                }
            }
            if (wanted >= 0 && had != wanted) throw new IOException("cut short");
        } finally {
            link.disconnect();
        }
    }

    /** It answered, and will answer the same again. */
    static final class Refused extends IOException {
        private static final long serialVersionUID = 1;

        Refused(String why) {
            super(why);
        }
    }
}
