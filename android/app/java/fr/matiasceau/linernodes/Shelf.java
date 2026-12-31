package fr.matiasceau.linernodes;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import java.text.Collator;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;

/** All the playlists in one list, those of Spotify and those of the owner's own files. */
final class Shelf {
    static final String[] FILTERS = {"Toutes", "Spotify", "Vos fichiers"};
    static final String[] SORTS = {"Modifiées récemment", "Créées récemment",
        "Écoutées récemment", "Par nom", "Les plus longues"};

    private Shelf() {}

    /** One playlist, wherever it comes from. */
    static final class One {
        final String key, name; // its address on Spotify, or its ID at home
        final Cover cover;
        final Radio radio; // null when it is on Spotify
        int tracks, voices, seconds; // no length is known on Spotify

        One(String key, String name, Cover cover, Radio radio) {
            this.key = key;
            this.name = name;
            this.cover = cover;
            this.radio = radio;
        }

        boolean spotify() {
            return radio == null;
        }

        String source() {
            return (spotify() ? "Spotify, " : "Vos fichiers, ")
                    + tracks + (tracks > 1 ? " titres" : " titre");
        }
    }

    static List<One> all() {
        List<One> found = new ArrayList<>();
        Program program = HostService.program;
        if (program != null) {
            for (Program.Playlist playlist : program.playlists) {
                One one = new One(playlist.address, playlist.name, playlist.cover, null);
                for (Program.Track track : program.tracks) {
                    if (!playlist.address.equals(track.playlist)) continue;
                    one.tracks++;
                    if (track.voice != null) one.voices++;
                }
                found.add(one);
            }
        }
        for (Radio radio : PlayerService.radios) {
            One one = new One(radio.id, radio.name, radio.cover, radio);
            one.tracks = radio.tracks();
            one.voices = radio.items.size() - one.tracks;
            for (Radio.Item item : radio.items) one.seconds += item.seconds;
            found.add(one);
        }
        return found;
    }

    static One find(String key) {
        for (One one : all()) if (one.key.equals(key)) return one;
        return null;
    }

    /** Those to show, in the order chosen. */
    static List<One> shown(Context context) {
        List<One> found = all();
        int filter = filter(context);
        if (filter > 0) found.removeIf(one -> one.spotify() != (filter == 1));
        SharedPreferences kept = HostService.kept(context);
        Collator names = Collator.getInstance(Locale.FRENCH);
        found.sort(switch (sort(context)) {
            case 1 -> Comparator.comparingLong((One one) -> -one.cover.createdAt);
            case 2 -> Comparator.comparingLong((One one) -> -kept.getLong("played:" + one.key, 0));
            case 3 -> (one, other) -> names.compare(one.name, other.name);
            case 4 -> Comparator.comparingInt((One one) -> -one.tracks);
            default -> Comparator.comparingLong((One one) -> -one.cover.changedAt);
        });
        return found;
    }

    /** The last ones played, made or changed, the latest first. */
    static List<One> recent(Context context) {
        SharedPreferences kept = HostService.kept(context);
        List<One> found = all();
        found.sort(Comparator.comparingLong((One one) -> -Math.max(
                kept.getLong("played:" + one.key, 0), one.cover.changedAt * 1000)));
        return found;
    }

    static int filter(Context context) {
        return Look.within(HostService.kept(context).getInt("filter", 0), 0, FILTERS.length - 1);
    }

    static int sort(Context context) {
        return Look.within(HostService.kept(context).getInt("sort", 0), 0, SORTS.length - 1);
    }

    static void played(Context context, String key) {
        HostService.kept(context).edit()
                .putLong("played:" + key, System.currentTimeMillis()).apply();
    }

    static void play(Activity from, One one) {
        played(from, one.key);
        if (!one.spotify()) {
            play(from, one.radio, PlayerService.last(from, one.radio));
            return;
        }
        awake(from);
        Intent open = new Intent(Intent.ACTION_VIEW, Uri.parse(one.key));
        try {
            from.startActivity(new Intent(open).setPackage(HostService.SPOTIFY));
        } catch (ActivityNotFoundException absent) {
            from.startActivity(open);
        }
    }

    /** The host has to listen to Spotify, or nobody would speak. */
    static void awake(Activity from) {
        if (HostService.running) return;
        from.startForegroundService(new Intent(from, HostService.class).setAction(""));
    }

    /** Join a radio that never stops, unless it plays already. */
    static void tune(Activity from, String station) {
        Radio now = PlayerService.radio;
        PlayerService service = PlayerService.running;
        if (now == null || !now.id.equals(station) || service == null || !service.playing()) {
            from.startForegroundService(new Intent(from, PlayerService.class)
                    .setAction(PlayerService.PLAY).putExtra("radio", station));
        }
        from.startActivity(new Intent(from, PlayerActivity.class));
    }

    /** Play it from there, unless it plays already and nothing else was asked. */
    static void play(Activity from, Radio radio, int index) {
        Radio now = PlayerService.radio;
        if (now == null || !now.id.equals(radio.id) || now.madeAt != radio.madeAt
                || index != PlayerService.index) {
            from.startForegroundService(new Intent(from, PlayerService.class)
                    .setAction(PlayerService.PLAY).putExtra("radio", radio.id)
                    .putExtra("index", index));
        }
        from.startActivity(new Intent(from, PlayerActivity.class));
    }

    /** « Modifiée hier, créée le 3 mai ». */
    static String dates(Cover cover) {
        if (cover.changedAt == 0) return "";
        String changed = "Modifiée " + day(cover.changedAt);
        return cover.createdAt == 0 || day(cover.createdAt).equals(day(cover.changedAt))
                ? changed : changed + ", créée " + day(cover.createdAt);
    }

    private static String day(long at) {
        LocalDate day = Instant.ofEpochSecond(at).atZone(ZoneId.systemDefault()).toLocalDate();
        LocalDate today = LocalDate.now();
        long ago = ChronoUnit.DAYS.between(day, today);
        if (ago <= 0) return "aujourd'hui";
        if (ago == 1) return "hier";
        if (ago < 7) return "il y a " + ago + " jours";
        String how = day.getYear() == today.getYear() ? "d MMMM" : "d MMMM yyyy";
        String said = day.format(DateTimeFormatter.ofPattern(how, Locale.FRENCH));
        return "le " + (day.getDayOfMonth() == 1 ? said.replaceFirst("^1 ", "1er ") : said);
    }
}
