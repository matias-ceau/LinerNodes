package fr.matiasceau.linernodes;

import java.util.ArrayList;
import java.util.List;
import java.util.Random;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Notes and their links, each with a place in space: a part of the library, or an example. */
final class Graph {
    enum Kind {
        ALBUM("Albums", R.color.node_album, 15), ARTIST("Artistes", R.color.node_artist, 15),
        PERSON("Personnes", R.color.node_person, 8),
        FRIEND("Recommandé par", R.color.node_friend, 9), GENRE("Genres", R.color.node_genre, 9),
        LABEL("Labels", R.color.node_label, 9), NOTE("Vos notes", R.color.node_note, 8);

        final String name;
        final int color, size; // dp

        Kind(String name, int color, int size) {
            this.name = name;
            this.color = color;
            this.size = size;
        }

        /** What the library is about: always named, and larger. */
        boolean first() {
            return this == ALBUM || this == ARTIST;
        }
    }

    static final class Note {
        final Kind kind;
        final String name, says;
        final List<Note> links = new ArrayList<>();
        final float[] at = new float[3], push = new float[3];
        String id = ""; // for the radio; nothing in the example
        final List<String[]> playlists = new ArrayList<>(); // key and name of those it is in

        Note(Kind kind, String name, String says) {
            this.kind = kind;
            this.name = name;
            this.says = says;
        }
    }

    final List<Note> notes = new ArrayList<>();

    private Note add(Kind kind, String name, String says, Note... links) {
        Note made = new Note(kind, name, says);
        for (Note one : links) {
            made.links.add(one);
            one.links.add(made);
        }
        notes.add(made);
        return made;
    }

    /** The answer of the radio, whose first note is in the middle. */
    static Graph of(JSONObject said) throws JSONException {
        Graph graph = new Graph();
        JSONArray all = said.getJSONArray("notes");
        for (int i = 0; i < all.length(); i++) {
            JSONObject one = all.getJSONObject(i);
            JSONArray links = one.getJSONArray("links"), lists = one.getJSONArray("playlists");
            Note[] linked = new Note[links.length()];
            for (int n = 0; n < linked.length; n++) linked[n] = graph.notes.get(links.getInt(n));
            Note note = graph.add(kind(one), one.getString("name"), one.getString("says"), linked);
            note.id = one.getString("id");
            for (int n = 0; n < lists.length(); n++) {
                JSONObject list = lists.getJSONObject(n);
                note.playlists.add(new String[] {list.getString("key"), list.getString("name")});
            }
        }
        graph.settle();
        return graph;
    }

    static Kind kind(JSONObject one) throws JSONException {
        try {
            return Kind.valueOf(one.getString("kind").toUpperCase(java.util.Locale.ROOT));
        } catch (IllegalArgumentException unknown) {
            return Kind.NOTE;
        }
    }

    boolean has(Kind kind) {
        for (Note one : notes) if (one.kind == kind) return true;
        return false;
    }

    static Graph example() {
        Graph graph = new Graph();
        Note blueNote = graph.add(Kind.LABEL, "Blue Note", "Label");
        Note columbia = graph.add(Kind.LABEL, "Columbia", "Label");
        Note postBop = graph.add(Kind.GENRE, "Post-bop", "Genre");
        Note free = graph.add(Kind.GENRE, "Jazz d'avant-garde", "Genre");
        Note davis = graph.add(Kind.ARTIST, "Miles Davis", "Artiste, trompette", postBop);
        Note hancock = graph.add(Kind.ARTIST, "Herbie Hancock", "Artiste, piano", postBop);
        Note shorter = graph.add(Kind.ARTIST, "Wayne Shorter", "Artiste, saxophone", postBop);
        Note dolphy = graph.add(Kind.ARTIST, "Eric Dolphy", "Artiste, saxophone et flûte", free);
        Note carter = graph.add(Kind.PERSON, "Ron Carter", "Contrebasse");
        Note williams = graph.add(Kind.PERSON, "Tony Williams", "Batterie");
        Note hubbard = graph.add(Kind.PERSON, "Freddie Hubbard", "Trompette");
        Note jones = graph.add(Kind.PERSON, "Elvin Jones", "Batterie");
        Note hutcherson = graph.add(Kind.PERSON, "Bobby Hutcherson", "Vibraphone");
        graph.add(Kind.ALBUM, "E.S.P.", "Album de Miles Davis", davis, shorter, hancock, carter,
                williams, columbia);
        graph.add(Kind.ALBUM, "Nefertiti", "Album de Miles Davis", davis, shorter, hancock,
                carter, williams, columbia);
        graph.add(Kind.ALBUM, "Speak No Evil", "Album de Wayne Shorter", shorter, hancock,
                hubbard, carter, jones, blueNote);
        Note voyage = graph.add(Kind.ALBUM, "Maiden Voyage", "Album de Herbie Hancock", hancock,
                hubbard, carter, williams, blueNote);
        graph.add(Kind.ALBUM, "Empyrean Isles", "Album de Herbie Hancock", hancock, hubbard,
                carter, williams, blueNote);
        Note lunch = graph.add(Kind.ALBUM, "Out to Lunch!", "Album d'Eric Dolphy", dolphy, hubbard,
                hutcherson, williams, blueNote);
        graph.add(Kind.NOTE, "Le second quintette", "Une de vos notes", davis, shorter, hancock,
                carter, williams);
        graph.add(Kind.NOTE, "À réécouter le soir", "Une de vos notes", voyage, lunch);
        graph.settle();
        return graph;
    }

    /** Linked notes come near each other, and all the others keep away. */
    private void settle() {
        if (notes.isEmpty()) return;
        Random chance = new Random(5);
        for (Note one : notes) for (int i = 0; i < 3; i++) one.at[i] = chance.nextFloat() - 0.5f;
        for (int turn = 0; turn < 400; turn++) {
            for (Note one : notes) {
                for (Note other : notes) {
                    if (one == other) continue;
                    float far = Math.max(0.05f, distance(one, other));
                    float force = -0.05f / (far * far);
                    if (one.links.contains(other)) {
                        force += 0.3f * (far - 0.4f) / Math.min(one.links.size(), other.links.size());
                    }
                    for (int i = 0; i < 3; i++) {
                        one.push[i] += force * (other.at[i] - one.at[i]) / far;
                    }
                }
            }
            for (Note one : notes) {
                for (int i = 0; i < 3; i++) {
                    one.at[i] += Look.within(one.push[i], -0.1f, 0.1f) * 0.5f;
                    one.push[i] = 0;
                }
            }
        }
        float[] middle = new float[3];
        for (Note one : notes) for (int i = 0; i < 3; i++) middle[i] += one.at[i] / notes.size();
        float[] wide = new float[3]; // as wide each way: it fills a screen however it is turned
        for (Note one : notes) {
            for (int i = 0; i < 3; i++) wide[i] += (float) Math.pow(one.at[i] - middle[i], 2);
        }
        float far = 0;
        for (Note one : notes) {
            for (int i = 0; i < 3; i++) {
                one.at[i] = (one.at[i] - middle[i]) / Math.max(0.01f, (float) Math.sqrt(wide[i]));
            }
            far = Math.max(far, (float) Math.hypot(Math.hypot(one.at[0], one.at[1]), one.at[2]));
        }
        for (Note one : notes) for (int i = 0; i < 3; i++) one.at[i] /= Math.max(0.01f, far);
    }

    private static float distance(Note one, Note other) {
        return (float) Math.hypot(Math.hypot(one.at[0] - other.at[0], one.at[1] - other.at[1]),
                one.at[2] - other.at[2]);
    }
}
