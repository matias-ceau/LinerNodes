package fr.matiasceau.linernodes;

import android.graphics.Path;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** What a playlist shows of itself: its texts, its picture, its dates. Any may be missing. */
final class Cover {
    private static final Pattern TOKEN = Pattern.compile("[MLQCZ]|-?\\d+(?:\\.\\d+)?");

    final String summary, description;
    private final String speaking; // "soon" or "cut" while the host has not said all
    final long createdAt, changedAt; // seconds, or 0
    final Path strokes; // in 100 by 100, or null
    final float[] holes; // x then y of each

    /** From the playlist that holds it, as `radio_covers.shown` writes it. */
    Cover(JSONObject from) {
        summary = from.optString("summary");
        description = from.optString("description");
        speaking = from.optString("speaking");
        createdAt = from.optLong("created_at");
        changedAt = from.optLong("changed_at", from.optLong("made_at"));
        Path path = null;
        float[] found = {};
        JSONObject picture = from.optJSONObject("picture");
        try {
            if (picture != null) {
                Path made = new Path();
                JSONArray all = picture.getJSONArray("strokes");
                for (int i = 0; i < all.length(); i++) draw(made, all.getString(i));
                JSONArray points = picture.getJSONArray("holes");
                found = new float[points.length() * 2];
                for (int i = 0; i < found.length; i++) {
                    found[i] = (float) points.getJSONArray(i / 2).getDouble(i % 2);
                }
                path = made;
            }
        } catch (JSONException | IllegalArgumentException unreadable) {
            found = new float[0]; // the sleeve made from the name does
        }
        strokes = path;
        holes = found;
    }

    /** Where the host stands, when all they say is not there yet. Else nothing. */
    String awaited(String host) {
        return switch (speaking) {
            case "soon" -> host + " prépare ses interventions, elles arrivent une à une";
            case "cut" -> host + " n'a pas pu tout enregistrer";
            default -> "";
        };
    }

    private static void draw(Path path, String stroke) {
        Matcher tokens = TOKEN.matcher(stroke);
        float[] at = new float[6];
        char what = 0;
        int had = 0;
        while (tokens.find()) {
            String token = tokens.group();
            if (Character.isLetter(token.charAt(0))) {
                if (had > 0) throw new IllegalArgumentException(stroke);
                what = token.charAt(0);
                if (what == 'Z') path.close();
                continue;
            }
            if (what == 0 || what == 'Z') throw new IllegalArgumentException(stroke);
            at[had++] = Float.parseFloat(token);
            if (had < (what == 'C' ? 6 : what == 'Q' ? 4 : 2)) continue;
            had = 0;
            switch (what) {
                case 'M' -> {
                    path.moveTo(at[0], at[1]);
                    what = 'L'; // as in SVG
                }
                case 'L' -> path.lineTo(at[0], at[1]);
                case 'Q' -> path.quadTo(at[0], at[1], at[2], at[3]);
                default -> path.cubicTo(at[0], at[1], at[2], at[3], at[4], at[5]);
            }
        }
        if (had > 0) throw new IllegalArgumentException(stroke);
    }
}
