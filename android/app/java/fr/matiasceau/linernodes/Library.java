package fr.matiasceau.linernodes;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * The library as the owner's notes tell it. It answers as the radio does to "/graph.json", with
 * the same rules as its atlas.py.
 */
final class Library {
    static final String MARK = "note/"; // how the ID of a note starts: the radio has others
    private static final int MOST = 60, FOUND = 20;
    private static final int GIVEN = 40; // albums next to the one who recommended them
    private static final int LINKED = 8; // an album with less makes a poor map to begin with
    private static final List<String> KINDS =
            List.of("album", "artist", "person", "friend", "note", "genre", "label");
    private static final int[] NEAR = {14, 10, 10, 5, 6, 5, 4};
    private static final double[] SHARES = {0.4, 0.25, 0.15, 0.05, 0.05, 0.05, 0.05};
    // What makes an album without making its music.
    private static final Set<String> ASIDE = Set.of("art direction", "artwork", "booklet editor",
            "cover art", "design", "design/illustration", "graphic design", "illustration",
            "legal representation", "liner notes", "mastering", "misc", "photography",
            "translator");
    private static final Map<String, String> FIELDS = Map.ofEntries(Map.entry("personnel", ""),
            Map.entry("composer", "composer"), Map.entry("producer", "producer"),
            Map.entry("produced_by", "producer"), Map.entry("engineer", "engineer"),
            Map.entry("recorded_by", "recording engineer"), Map.entry("mixed_by", "mixing"),
            Map.entry("mastered_by", "mastering"), Map.entry("cover_by", "cover art"),
            Map.entry("cover_design", "cover art"), Map.entry("artwork_by", "cover art"));

    private static final Pattern KEY = Pattern.compile("([A-Za-z_][\\w-]*)\\s*:(?:\\s+(.*))?");
    private static final Pattern FIELD = Pattern.compile("([A-Za-z_]\\w*)\\**\\s*::(.*)");
    private static final Pattern LINK =
            Pattern.compile("\\[\\[([^\\]|#]+)(?:#[^\\]|]*)?(?:\\|([^\\]]*))?\\]\\]");
    private static final Pattern GENRE =
            Pattern.compile("(?<![\\p{L}\\p{N}_/])#?GENRE/([\\p{L}\\p{N}_/&'-]+)");
    private static final Pattern CREDIT = Pattern.compile("- (\\[\\[.+?\\]\\])[^:]*: (.+)");
    private static final Pattern MADE = Pattern.compile(
            "([A-Z][a-z]+(?: [a-z]+)*): (.+?)\\.(?= [A-Z][a-z]+(?: [a-z]+)*: |$)");
    private static final Pattern SONG = Pattern.compile("\\+ \\d+ (.+)");
    private static final Pattern AND = Pattern.compile(
            "\\s*(?:,|;|&|/|\\bfeat\\.?|\\bft\\.?|\\bwith\\b|\\bet\\b|\\band\\b)\\s*",
            Pattern.CASE_INSENSITIVE);
    private static final String VERSION = "(?:\\d{4}\\s+)?(?:digital(?:ly)?\\s+)?remaster(?:ed)?"
            + "|mono|stereo|bonus track|album version";
    private static final Pattern BRACKETED = Pattern.compile("\\s*[(\\[]\\s*(?:feat\\.?|ft\\.?"
            + "|featuring|with|avec|explicit|" + VERSION + ")\\b[^)\\]]*[)\\]]",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern DASHED = Pattern.compile("\\s+-\\s+(?:" + VERSION + ")\\b.*$",
            Pattern.CASE_INSENSITIVE);

    // --- One note

    /** What is kept of a note: its own words stay in its file. */
    static JSONObject read(String place, String text) throws JSONException {
        String stem = place.substring(place.lastIndexOf('/') + 1).replaceFirst("\\.md$", "");
        String[] lines = text.replace("\uFEFF", "").split("\r?\n");
        Map<String, String> header = new HashMap<>();
        int start = 0;
        if (lines[0].trim().equals("---")) {
            for (start = 1; start < lines.length && !lines[start].trim().equals("---"); start++) {
                Matcher key = KEY.matcher(lines[start].trim());
                if (key.matches()) header.putIfAbsent(key.group(1), bare(key.group(2)));
            }
            start++;
        }
        String kind = header.getOrDefault("ntype", "");
        boolean album = kind.equals("album");
        JSONArray links = new JSONArray(), songs = new JSONArray();
        Set<String> genres = new LinkedHashSet<>();
        String block = "";
        for (int i = start; i < lines.length; i++) {
            String line = lines[i].trim();
            if (line.startsWith("%% ai:begin id=")) {
                block = line.substring(15).split(" ")[0];
            } else if (line.startsWith("%% ai:end")) {
                block = "";
            } else if (block.isEmpty()) {
                own(line, links, genres);
                Matcher song = SONG.matcher(line);
                if (album && song.matches()) songs.put(song.group(1));
            } else if (block.equals("credits") || block.equals("collection")) {
                written(line, links);
            }
        }
        String title = header.getOrDefault("title", "");
        if (title.startsWith("\"\"")) title = title.replaceAll("^\"+|\"+$", ""); // quoted twice
        String found = header.getOrDefault("discovery_date", "");
        if (title.isEmpty()) title = album ? stem.replaceFirst(" \\([^()]*\\)$", "") : stem;
        String year = header.getOrDefault("year", "");
        return new JSONObject().put("stem", stem).put("title", title)
                .put("kind", album || kind.equals("person") ? kind : "note")
                .put("artist", header.getOrDefault("albumartist", ""))
                .put("year", year.matches("1[1-9]\\d\\d|[2-9]\\d{3}") ? year : "")
                .put("found", found.matches("\\d{4}-.*") ? found : "")
                .put("links", links).put("songs", songs).put("genres", new JSONArray(genres));
    }

    private static String bare(String value) {
        if (value == null) return "";
        String text = value.trim();
        if (text.length() < 2 || text.charAt(0) != text.charAt(text.length() - 1)) return text;
        String inner = text.substring(1, text.length() - 1);
        return switch (text.charAt(0)) {
            case '"' -> inner.replace("\\\"", "\"").replace("\\\\", "\\");
            case '\'' -> inner.replace("''", "'");
            default -> text;
        };
    }

    /** A line of the owner: a field with links, genres, or links in a sentence. */
    private static void own(String line, JSONArray links, Set<String> genres) {
        Matcher genre = GENRE.matcher(line);
        while (genre.find()) genres.add(genre.group(1));
        Matcher field = FIELD.matcher(line);
        String key = field.find() ? field.group(1).toLowerCase(Locale.ROOT) : "";
        String how = key.equals("artist") || key.equals("label") ? key
                : FIELDS.containsKey(key) ? "does" : key.equals("member_of") ? "tie"
                : key.equals("recommended_by") ? "gives" : "free";
        Matcher link = LINK.matcher(line);
        while (link.find()) links.put(link(how, link, FIELDS.getOrDefault(key, "")));
    }

    /** A line of a block that LinerNodes wrote. */
    private static void written(String line, JSONArray links) {
        Matcher credit = CREDIT.matcher(line);
        Matcher link = LINK.matcher(line);
        if (credit.matches()) {
            if (link.find()) links.put(link("does", link, credit.group(2)));
        } else if (line.startsWith("Written by ")) {
            while (link.find()) links.put(link("does", link, "writer"));
        } else if (line.startsWith("Also ") || line.startsWith("#")) {
            return; // albums in common: their credits say it
        } else if (!link.find()) {
            Matcher made = MADE.matcher(line);
            while (made.find()) {
                for (String who : made.group(2).split(", ")) {
                    links.put(new JSONArray(Arrays.asList("does", who, who,
                            made.group(1).toLowerCase(Locale.ROOT))));
                }
            }
        } else {
            String how = MADE.matcher(line).find() && !line.startsWith("Members") ? "does" : "tie";
            String does = how.equals("tie") ? ""
                    : line.substring(0, line.indexOf(':')).toLowerCase(Locale.ROOT);
            do links.put(link(how, link, does)); while (link.find());
        }
    }

    private static JSONArray link(String how, Matcher link, String does) {
        String to = link.group(1).trim(), said = link.group(2);
        return new JSONArray(Arrays.asList(how, to,
                said == null || said.isBlank() ? to : said.trim(), does));
    }

    // --- All of them

    private static final class Node {
        final String id, kind;
        String name, says = "", found = "";
        final Set<Node> links = new LinkedHashSet<>();
        final Map<String, Set<Node>> roles = new LinkedHashMap<>(); // on which albums

        Node(String id, String kind, String name) {
            this.id = id;
            this.kind = kind;
            this.name = name;
        }
    }

    private static final Comparator<Node> WEIGHT =
            Comparator.comparingInt((Node n) -> -n.links.size()).thenComparing(n -> n.id);

    private final Map<String, String> french; // what somebody does, in English and in French
    private final Map<String, Node> nodes = new LinkedHashMap<>();
    private final Map<String, Node> files = new HashMap<>(); // by the name of their file
    private final Set<Node> performers = new HashSet<>();
    private final Set<Node> makers = new HashSet<>(); // of music, whatever they do
    private final Map<Node, Set<Node>> given = new HashMap<>(); // albums, by who recommended them
    private final Map<String, Set<Node>> songs = new HashMap<>();

    Library(Collection<JSONObject> notes, Map<String, String> french) throws JSONException {
        this.french = french;
        for (JSONObject one : notes) {
            String stem = one.getString("stem"), kind = one.getString("kind");
            Node node = kind.equals("person") ? person(stem, one.getString("title"))
                    : node(kind, stem.toLowerCase(Locale.ROOT), one.getString("title"));
            files.put(stem.toLowerCase(Locale.ROOT), node);
            node.found = one.getString("found");
        }
        // Links in a sentence lead to what is known by then, and make nobody.
        for (boolean free : new boolean[] {false, true}) {
            for (JSONObject one : notes) link(one, free);
        }
        for (JSONObject one : notes) if (one.getString("kind").equals("album")) album(one);
        for (Node one : nodes.values()) if (!one.kind.equals("album")) one.says = says(one);
    }

    private Node node(String kind, String key, String name) {
        return nodes.computeIfAbsent(MARK + kind + "/" + key, id -> new Node(id, kind, name));
    }

    private Node person(String stem, String name) {
        Node one = node("person", plain(stem), name);
        // A file cannot bear every name: "V.S.O.P_" is said "V.S.O.P.".
        if (one.name.contains("_") && !name.contains("_")) one.name = name;
        return one;
    }

    private static void tie(Node one, Node other) {
        if (one == other) return;
        one.links.add(other);
        other.links.add(one);
    }

    private void link(JSONObject note, boolean free) throws JSONException {
        Node from = files.get(note.getString("stem").toLowerCase(Locale.ROOT));
        JSONArray links = note.getJSONArray("links");
        for (int i = 0; i < links.length(); i++) {
            JSONArray link = links.getJSONArray(i);
            String how = link.getString(0), to = link.getString(1);
            if (how.equals("free") != free || to.startsWith("[")) continue;
            Node there = files.get(to.toLowerCase(Locale.ROOT));
            if (free) {
                if (there == null) there = nodes.get(MARK + "person/" + plain(to));
                if (there != null) tie(from, there);
                continue;
            }
            if (how.equals("label")) {
                tie(from, node("label", plain(to), to));
                continue;
            }
            List<String> roles = new ArrayList<>();
            if (how.equals("does")) {
                boolean aside = false;
                for (String role : link.getString(3).split(", ")) {
                    role = role.replaceFirst(" \\(\\d+\\)$", "").trim();
                    if (ASIDE.contains(role)) aside = true;
                    else if (!role.isEmpty()) roles.add(role);
                }
                if (aside && roles.isEmpty()) continue;
            }
            if (there == null) there = person(to, link.getString(2));
            tie(from, there);
            if (how.equals("gives")) {
                if (from.kind.equals("album")) {
                    given.computeIfAbsent(there, one -> new HashSet<>()).add(from);
                }
                continue;
            }
            makers.add(there);
            if (from.kind.equals("person")) makers.add(from);
            if (how.equals("artist")) performers.add(there);
            Node who = from.kind.equals("person") ? from : there;
            for (String role : roles) {
                who.roles.computeIfAbsent(role, r -> new HashSet<>()).add(who == from ? there : from);
            }
        }
        if (free) return;
        JSONArray genres = note.getJSONArray("genres");
        for (int i = 0; i < genres.length(); i++) {
            Node parent = null;
            for (String part : genres.getString(i).split("/")) {
                if (part.isEmpty()) continue;
                Node genre = node("genre", plain(part), capitals(part.replace('_', ' ')));
                if (parent != null) tie(parent, genre);
                parent = genre;
            }
            if (parent != null) tie(from, parent);
        }
    }

    private void album(JSONObject note) throws JSONException {
        Node album = files.get(note.getString("stem").toLowerCase(Locale.ROOT));
        String artist = note.getString("artist"), year = note.getString("year");
        Set<String> who = new HashSet<>(people(artist));
        for (Node one : album.links) {
            if (!performers.contains(one) || gave(one, album)) continue;
            if (artist.isEmpty()) artist = one.name;
            who.add(plain(one.name));
        }
        album.says = (artist.isEmpty() ? "Album" : "Album " + of(artist))
                + (year.isEmpty() ? "" : ", " + year);
        List<String> by = album.links.stream().filter(one -> gave(one, album))
                .map(one -> one.name).sorted().toList();
        if (!by.isEmpty()) album.says += "\nRecommandé par " + String.join(", ", by);
        JSONArray titles = note.getJSONArray("songs");
        for (int i = 0; i < titles.length(); i++) {
            for (String one : who) {
                songs.computeIfAbsent(one + "\n" + title(titles.getString(i)),
                        key -> new HashSet<>()).add(album);
            }
        }
    }

    private String kind(Node one) {
        if (performers.contains(one)) return "artist";
        return one.kind.equals("person") && given.containsKey(one) && !makers.contains(one)
                ? "friend" : one.kind;
    }

    private boolean gave(Node one, Node album) {
        return given.getOrDefault(one, Set.of()).contains(album);
    }

    private static String albums(long count) {
        return count + (count > 1 ? " albums" : " album");
    }

    private String says(Node one) {
        int gave = given.getOrDefault(one, Set.of()).size();
        if (kind(one).equals("friend")) return "Vous a recommandé " + albums(gave);
        long count = one.links.stream().filter(n -> n.kind.equals("album") && !gave(one, n))
                .count();
        String what = switch (kind(one)) {
            case "artist" -> "Artiste";
            case "genre" -> "Genre";
            case "label" -> "Label";
            case "note" -> "Une de vos notes";
            default -> {
                List<String> does = one.roles.entrySet().stream()
                        .sorted(Comparator.comparingInt(role -> -role.getValue().size())).limit(4)
                        .map(role -> french.getOrDefault(role.getKey(), ""))
                        .filter(role -> !role.isEmpty()).distinct().limit(2).toList();
                yield does.isEmpty() ? "Musique" : first(String.join(", ", does));
            }
        };
        return (count == 0 ? what : what + ", " + albums(count))
                + (gave == 0 ? "" : "\nVous a recommandé " + albums(gave));
    }

    // --- What is asked of it

    /** Around a note, or where to begin when it is not known: what plays, else what is new. */
    JSONObject around(String id, String[] playing, Map<String[], List<String[]>> playlists)
            throws JSONException {
        Node middle = nodes.get(id);
        if (middle == null && playing != null) {
            middle = holding(List.<String[]>of(playing)).stream().min(Comparator
                    .comparingInt((Node n) -> KINDS.indexOf(kind(n))).thenComparing(WEIGHT))
                    .orElse(null);
        }
        if (middle == null) {
            middle = nodes.values().stream().filter(n -> n.kind.equals("album"))
                    .max(Comparator.comparing((Node n) -> n.links.size() >= LINKED)
                            .thenComparing(n -> n.found).thenComparing(WEIGHT.reversed()))
                    .orElse(null);
        }
        JSONArray told = new JSONArray();
        if (middle == null) return new JSONObject().put("notes", told);
        List<Node> chosen = around(middle);
        Map<String[], Set<Node>> held = new LinkedHashMap<>();
        playlists.forEach((list, tracks) -> held.put(list, holding(tracks)));
        for (int i = 0; i < chosen.size(); i++) {
            Node one = chosen.get(i);
            Set<Integer> links = new TreeSet<>();
            for (int n = 0; n < i; n++) if (one.links.contains(chosen.get(n))) links.add(n);
            JSONArray lists = new JSONArray();
            for (Map.Entry<String[], Set<Node>> list : held.entrySet()) {
                if (!list.getValue().contains(one)) continue;
                lists.put(new JSONObject().put("key", list.getKey()[0])
                        .put("name", list.getKey()[1]));
            }
            told.put(told(one).put("links", new JSONArray(links)).put("playlists", lists));
        }
        return new JSONObject().put("notes", told);
    }

    /** A note, what it is linked to, then what is tied to several of those. */
    private List<Node> around(Node middle) {
        Set<Node> chosen = new LinkedHashSet<>(List.of(middle));
        for (int k = 0; k < NEAR.length; k++) {
            String kind = KINDS.get(k);
            middle.links.stream().filter(n -> kind(n).equals(kind)).sorted(WEIGHT)
                    .limit(k == 0 && kind(middle).equals("friend") ? GIVEN : NEAR[k]).forEach(chosen::add);
        }
        Map<Node, Integer> ties = new HashMap<>();
        for (Node one : chosen) {
            // A genre or a label leads everywhere: nothing is reached through them.
            if (one == middle || one.kind.equals("genre") || one.kind.equals("label")) continue;
            for (Node other : one.links) {
                if (!chosen.contains(other)) ties.merge(other, 1, Integer::sum);
            }
        }
        int room = MOST - chosen.size();
        for (int k = 0; k < SHARES.length; k++) { // people are many more than all the rest
            String kind = KINDS.get(k);
            ties.keySet().stream().filter(n -> kind(n).equals(kind))
                    .sorted(Comparator.comparingInt((Node n) -> -ties.get(n)).thenComparing(WEIGHT))
                    .limit(Math.round(room * SHARES[k])).forEach(chosen::add);
        }
        return new ArrayList<>(chosen);
    }

    /** The notes with all these words in their name, albums and artists first. */
    JSONArray find(String typed) throws JSONException {
        List<String> asked = words(typed);
        String whole = plain(typed);
        JSONArray told = new JSONArray();
        if (asked.isEmpty()) return told;
        List<Node> found = nodes.values().stream().filter(n -> {
            List<String> name = words(n.name);
            return plain(n.name).startsWith(whole) || asked.stream().allMatch(
                    word -> name.stream().anyMatch(one -> one.startsWith(word)));
        }).sorted(Comparator.comparing((Node n) -> !plain(n.name).equals(whole))
                .thenComparing(n -> KINDS.indexOf(kind(n)) > 1).thenComparing(WEIGHT))
                .limit(FOUND).toList();
        for (Node one : found) told.put(told(one));
        return told;
    }

    /** The albums and artists that these tracks come from: artist and title of each. */
    private Set<Node> holding(List<String[]> tracks) {
        Set<Node> held = new HashSet<>();
        for (String[] track : tracks) {
            for (String who : people(track[0] == null ? "" : track[0])) {
                Node one = nodes.get(MARK + "person/" + who);
                if (one != null) held.add(one);
                held.addAll(songs.getOrDefault(
                        who + "\n" + title(track[1] == null ? "" : track[1]), Set.of()));
            }
        }
        return held;
    }

    private JSONObject told(Node one) throws JSONException {
        return new JSONObject().put("id", one.id).put("kind", kind(one)).put("name", one.name)
                .put("says", one.says);
    }

    // --- Names, compared as the radio does

    /** Without case, accents nor punctuation, unless there is nothing else. */
    static String plain(String name) {
        String apart = Normalizer.normalize(name, Normalizer.Form.NFKD).toLowerCase(Locale.ROOT);
        StringBuilder key = new StringBuilder();
        apart.codePoints().filter(Character::isLetterOrDigit).forEach(key::appendCodePoint);
        return key.length() > 0 ? key.toString()
                : name.toLowerCase(Locale.ROOT).replaceAll("\\s+", "");
    }

    private static List<String> words(String name) {
        return Stream.of(name.trim().split("[\\s/-]+")).filter(word -> !word.isEmpty())
                .map(Library::plain).filter(word -> !word.isEmpty()).toList();
    }

    private static String title(String title) {
        String kept = DASHED.matcher(BRACKETED.matcher(title).replaceAll("")).replaceAll("");
        return plain(kept.isBlank() ? title : kept);
    }

    /** Who a credit names: together, since "Simon & Garfunkel" are one, and each. */
    private static Set<String> people(String credit) {
        Set<String> found = new LinkedHashSet<>();
        found.add(plain(credit));
        for (String one : AND.split(credit)) found.add(plain(one));
        found.remove("");
        return found;
    }

    private static String of(String name) {
        String key = plain(name);
        return (!key.isEmpty() && "aeiou".indexOf(key.charAt(0)) >= 0 ? "d'" : "de ") + name;
    }

    private static String first(String text) {
        return text.substring(0, 1).toUpperCase(Locale.FRENCH) + text.substring(1);
    }

    private static String capitals(String text) {
        StringBuilder made = new StringBuilder();
        boolean inside = false;
        for (char one : text.toCharArray()) {
            made.append(inside ? Character.toLowerCase(one) : Character.toUpperCase(one));
            inside = Character.isLetter(one);
        }
        return made.toString();
    }
}
