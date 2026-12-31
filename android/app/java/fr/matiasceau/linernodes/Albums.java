package fr.matiasceau.linernodes;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

/** Where the albums begin and end in a list of tracks, each told by the name of its album. */
final class Albums {
    private static final int WHOLE = 3; // tracks in a row: less is a chance

    /** Tracks that follow one another, up to this one excluded, and the album they make. */
    record Block(int from, int to, String album) {
        boolean whole() {
            return !album.isEmpty() && to - from >= WHOLE;
        }
    }

    private Albums() {}

    static List<Block> blocks(List<String> albums) {
        List<Block> found = new ArrayList<>();
        for (int from = 0, to; from < albums.size(); from = to) {
            String album = albums.get(from);
            to = from + 1;
            while (!album.isEmpty() && to < albums.size()
                    && Objects.equals(albums.get(to), album)) to++;
            found.add(new Block(from, to, album));
        }
        return found;
    }

    /** Whether one may go from album to album there. */
    static boolean some(List<String> albums) {
        int whole = 0;
        for (Block one : blocks(albums)) if (one.whole()) whole++;
        return whole > 1;
    }

    /** Whose album it is: a compilation is of nobody. */
    static String who(List<String> artists) {
        for (String one : artists) {
            int his = 0;
            for (String other : artists) if (other.startsWith(one)) his++; // or with a guest
            if (his * 2 > artists.size()) return one;
        }
        return "Plusieurs artistes";
    }

    /** The first track of the next album, or of the one before. -1 when there is none. */
    static int beside(List<String> albums, int at, boolean next) {
        List<Block> all = blocks(albums);
        for (int i = 0; i < all.size(); i++) {
            Block one = all.get(i);
            if (at < one.from || at >= one.to) continue;
            if (next) return i + 1 < all.size() ? all.get(i + 1).from : -1;
            // As with a track: the first press goes back to its beginning.
            return at > one.from || i == 0 ? one.from : all.get(i - 1).from;
        }
        return -1;
    }
}
