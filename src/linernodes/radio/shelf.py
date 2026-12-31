"""The tracks that can be played, and what ties them to one another. Nothing here writes."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from os import fsdecode
from pathlib import Path
from typing import Any
from urllib.parse import unquote_to_bytes, urlsplit

from ..backend.database.database import LinerDatabase
from ..history.store import HistoryStore
from ..knowledge_graph.musicbrainz_credits import VARIOUS_ARTISTS
from ..knowledge_graph.note_credits import CreditsGraph
from ..text import is_utf8, normalize_name, normalize_title

# How MusicBrainz ties the names of one person: AFX, Aphex Twin and Richard D. James.
SAME = ("is person", "artist rename")
SURE = 0.9  # of the listens of a name go to one artist: it is them
VARIOUS = f"artist:{VARIOUS_ARTISTS}"
KNOWN = 3  # heard this often, a track is known
SHORTEST = 60
VOICES = ("vocals", "choir")
# They say no more than the name.
_VAGUE = {"performer", "instrument", "other instruments", "performing orchestra"}
_VERBS = {
    "performer": "performs",
    "conductor": "conducts",
    "arranger": "arranged",
    "instrument arranger": "arranged",
    "vocal arranger": "arranged the voices",
    "orchestrator": "orchestrated",
    "chorus master": "leads the choir",
    "concertmaster": "leads the orchestra",
    "handclaps": "claps",
    "spoken vocals": "speaks",
}
_PLAIN = {
    "drums (drum set)": "drums",
    "guitar family": "guitar",
    "violin family": "strings",
    "bağlama (saz) family": "bağlama",
}


@dataclass(eq=False)
class Track:
    path: str  # from the music folder, as MPD names it
    recording: str  # MusicBrainz ID, else the path
    title: str
    artist: str
    album_id: str
    album: str
    year: int | None
    seconds: int
    artists: frozenset[str]
    genres: frozenset[str]
    players: dict[str, list[str]] = field(default_factory=dict)  # person -> roles
    tunes: frozenset[str] = frozenset()
    writers: frozenset[str] = frozenset()
    labels: frozenset[str] = frozenset()
    heard: int = 0
    last_at: int = 0
    owned: bool = True
    uri: str = ""  # on Spotify

    @property
    def known(self) -> bool:
        return self.heard >= KNOWN

    @property
    def new(self) -> bool:
        """Neither owned nor ever heard."""
        return not self.owned and not self.heard

    @property
    def song(self) -> tuple[str, str]:
        """The same for every version of a title by one artist."""
        return normalize_name(self.artist), normalize_title(self.title)


@dataclass(frozen=True)
class Link:
    """Why a track may follow another."""

    kind: str
    through: str  # the person, tune or genre that ties them
    weight: float  # against the other links of the same kind
    tracks: tuple[Track, ...]
    also: str = ""  # for a tie: how, and with whom


class Shelf:
    """Everything the radio knows of the library, read once."""

    def __init__(
        self,
        library: LinerDatabase,
        history: HistoryStore | None,
        music: Path,
        longest: int = 900,
        heard: bool = False,  # also what the graph says of music that is only heard
    ) -> None:
        self.music, self.graph = music, CreditsGraph(library, heard)
        with library.connection() as conn:
            rows = conn.execute(
                "SELECT t.id, t.mbid, t.title, t.artist_credit, t.artist_mbid, t.disc_number, "
                "t.track_number, t.duration_ms, t.year, a.entity_id, a.title AS album, "
                "a.artist_credit AS album_artist, s.source_url "
                "FROM tracks t JOIN albums a ON a.id = t.album_id "
                "JOIN sources s ON s.track_id = t.id AND s.availability = 'available' "
                "ORDER BY s.source_url"
            ).fetchall()
            genres: dict[str, set[str]] = defaultdict(set)
            self.genre_names: dict[str, str] = {}
            for album, genre, name in conn.execute(
                "SELECT r.source_id, e.id, e.name FROM relationships r "
                "JOIN entities e ON e.id = r.target_id WHERE r.relationship_type = 'has_genre' "
                "AND (? OR r.source_id IN (SELECT entity_id FROM albums))",
                (heard,),
            ):
                genres[album].add(genre)
                self.genre_names[genre] = name
            self.labels: dict[str, set[str]] = defaultdict(set)
            self.label_names: dict[str, str] = {}
            for album, label, name in conn.execute(
                "SELECT r.source_id, e.id, e.name FROM relationships r "
                "JOIN entities e ON e.id = r.target_id "
                "WHERE r.relationship_type = 'released_by'"
            ):
                if not name.startswith("["):  # [no label]
                    self.labels[album].add(label)
                    self.label_names[label] = name
            self.groups = {
                album: group
                for album, group in conn.execute(
                    "SELECT entity_id, release_group_mbid FROM albums"
                )
                if group
            }
            for album, group in conn.execute(
                "SELECT source_id, target_id FROM relationships "
                "WHERE relationship_type = 'edition_of'"
            ):
                self.groups.setdefault(album, group.removeprefix("release_group:"))
            matched: dict[int, list[str]] = defaultdict(list)
            for msid, track in conn.execute(
                "SELECT recording_msid, track_id FROM listen_tracks"
            ):
                matched[track].append(msid)
            self._same: dict[str, set[str]] = defaultdict(set)
            for one, other in conn.execute(
                "SELECT source_id, target_id FROM relationships "
                "WHERE relationship_type = 'related_to' AND role IN (?, ?)",
                SAME,
            ):
                self._same[one].add(other)
                self._same[other].add(one)
            self._listened = dict(
                conn.execute("SELECT entity_id, listens FROM entity_listens")
            )
        self._true_genres: dict[str, frozenset[str]] = {}
        self._songs: dict[tuple[str, str], Track] | None = None
        self._called: dict[str, str] = {}  # name -> artist, once it was looked for
        self._bearers: dict[str, set[str]] = defaultdict(set)
        for person in self.graph.people:
            for name in self.graph.known.get(person, ()):
                self._bearers[normalize_name(name)].add(person)
        self.songs: dict[str, str] = {}  # path -> its own item on Wikidata, if known
        self.listens = listens = _listens(history)
        self.genres = genres
        self.by_msid: dict[str, Track] = {}
        # One recording owned twice is one track: the listens match both copies.
        self.by_recording: dict[str, Track] = {}
        self.by_path: dict[str, Track] = {}
        for row in rows:
            path = _in_folder(row["source_url"], music)
            if path is None:
                continue
            seconds = round((row["duration_ms"] or 0) / 1000)
            recording = row["mbid"] or path
            known = self.by_recording.get(recording)
            if known:
                self.by_msid.update(dict.fromkeys(matched[row["id"]], known))
                self.by_path[path] = known
                continue
            track = self._track(row, path, recording, seconds, genres)
            counts = [listens[m] for m in matched[row["id"]] if m in listens]
            track.heard = sum(times for times, _ in counts)
            track.last_at = max((last for _, last in counts), default=0)
            self.by_recording[recording] = self.by_path[path] = track
            self.by_msid.update(dict.fromkeys(matched[row["id"]], track))
        self.tracks = [
            t for t in self.by_recording.values() if SHORTEST <= t.seconds <= longest
        ]
        self._index()

    def _track(
        self,
        row: Any,
        path: str,
        recording: str,
        seconds: int,
        genres: dict[str, set[str]],
    ) -> Track:
        album, graph = row["entity_id"], self.graph
        place = f"{row['disc_number'] or 1}.{row['track_number']}"
        artists = {f"artist:{row['artist_mbid']}"} if row["artist_mbid"] else set()
        # A track with guests has no single ID: "Grimes feat. Doldrums" is by the artist of
        # its album, as its name starts with theirs.
        credit, leader = row["artist_credit"] or "", row["album_artist"] or ""
        same = credit == leader or re.match(
            re.escape(leader) + r"\W", credit, re.IGNORECASE
        )
        if not artists and leader and same:
            artists = set(graph.artists.get(album, ()))
        players, tunes, writers = self.credits(album, place)
        return Track(
            path=path,
            recording=recording,
            title=row["title"],
            artist=credit or leader or "Unknown Artist",
            album_id=album,
            album=row["album"],
            year=row["year"],
            seconds=seconds,
            artists=frozenset(artists - {VARIOUS}),
            genres=frozenset(genres.get(album, ())),
            players=players,
            tunes=tunes,
            writers=writers,
            labels=frozenset(self.labels.get(album, ())),
        )

    def credits(
        self, album: str, place: str
    ) -> tuple[dict[str, list[str]], frozenset[str], frozenset[str]]:
        """Who plays on a track of an album, its tunes, and who wrote them."""
        graph = self.graph
        players: dict[str, list[str]] = {}
        for played in graph.played(album):
            if place in played.tracks and played.person != VARIOUS:
                roles = players.setdefault(played.person, [])
                role = _PLAIN.get(played.role, played.role)
                if role not in roles:
                    roles.append(role)
        tunes = {tune for tune, on in graph.tunes.get(album, {}).items() if place in on}
        writers = frozenset().union(*(graph.writers.get(t, set()) for t in tunes))
        return players, frozenset(tunes), writers

    def of_song(self, song: tuple[str, str]) -> Track | None:
        """A version of a title, by its artist and title made plain."""
        if self._songs is None:
            self._songs = {t.song: t for t in self.by_recording.values()}
        return self._songs.get(song)

    def add(self, tracks: Iterable[Track]) -> None:
        """Tracks from elsewhere, so that the links lead to them too."""
        self.tracks = [*self.tracks, *tracks]
        self._index()

    # --- Who is who

    def called(self, name: str) -> str:
        """The artist of this name, when it is sure which one. Else nothing."""
        key = normalize_name(name)
        if key not in self._called:
            some = self._bearers.get(key, set())
            by = {one: self._listened.get(one, 0) for one in some}
            best = max(sorted(by), key=lambda one: by[one], default="")
            alone = len(some) == 1 or (
                by.get(best, 0) and by[best] >= SURE * sum(by.values())
            )
            self._called[key] = best if alone else ""
        return self._called[key]

    def learn(
        self,
        same: Iterable[Collection[str]] = (),
        ties: Iterable[tuple[str, str, str]] = (),
        genres: Iterable[Sequence[str]] = (),  # an artist, then what they play
    ) -> None:
        """What the owner taught: names of one person, ties of two artists, genres.

        The tracks whose artist nobody identified then get theirs, when the name is enough.
        """
        for names in same:
            ids = {self._taught(name) for name in names}
            for one in ids:
                self._same[one] |= ids - {one}
        for kind, one, other in ties:
            if (kind, False) in self.graph.ties:
                first, second = self._taught(one), self._taught(other)
                self.graph.ties[kind, False][first].add(second)
                self.graph.ties[kind, True][second].add(first)
        for track in self.tracks:
            if not track.artists and (who := self.called(track.artist)):
                track.artists = frozenset({who})
        by_name = {normalize_name(n): i for i, n in sorted(self.genre_names.items())}
        for artist, *names in genres:
            for name in names:
                key = normalize_name(name)
                identity = by_name.setdefault(key, f"genre:name:{key}")
                self.genre_names.setdefault(identity, name.title())
            self._true_genres[normalize_name(artist)] = frozenset(
                by_name[normalize_name(name)] for name in names
            )
        self._index()

    def _taught(self, name: str) -> str:
        identity = self.called(name)
        if not identity:
            key = normalize_name(name)
            identity = self._called[key] = f"artist:name:{key}"
            self.graph.names.setdefault(identity, name)
            self.graph.known[identity].add(name)
        return identity

    def same(self, artist: str) -> set[str]:
        """The other names of an artist."""
        found, left = {artist}, [artist]
        while left:
            for other in self._same.get(left.pop(), ()):
                if other not in found:
                    found.add(other)
                    left.append(other)
        return found - {artist}

    def one_person(self, artist: str, other: str) -> str:
        """Why two names are one person, in a sentence."""
        me, them = self.name(artist), self.name(other)
        between = self._same[artist] & self._same[other]
        # A name said by the owner is linked to all the others: nobody is in the middle.
        if len(between) == 1 and other not in self._same[artist]:
            return f"{me} and {them} are both {self.name(min(between))}."
        return f"{me} and {them} are one and the same."

    def _index(self) -> None:
        self.on_tune: dict[str, list[Track]] = defaultdict(list)
        self.by_player: dict[str, list[Track]] = defaultdict(list)
        self.by_artist: dict[str, list[Track]] = defaultdict(list)
        self.by_writer: dict[str, list[Track]] = defaultdict(list)
        self.of_genre: dict[str, list[Track]] = defaultdict(list)
        self.on_label: dict[str, list[Track]] = defaultdict(list)
        for track in self.tracks:
            if self._true_genres:
                known = self._true_genres.get(normalize_name(track.artist))
                track.genres = known or track.genres
            for keys, index in (
                (track.tunes, self.on_tune),
                (track.players.keys() | track.artists, self.by_player),
                (track.artists, self.by_artist),
                (track.writers, self.by_writer),
                (track.genres, self.of_genre),
                (track.labels, self.on_label),
            ):
                for key in keys:
                    index[key].append(track)

    def name(self, identity: str) -> str:
        return (
            self.graph.names.get(identity)
            or self.genre_names.get(identity)
            or self.label_names.get(identity, "?")
        )

    def links(self, track: Track) -> Iterator[Link]:
        """Every link that leaves a track. The tracks it leads to include the track itself."""
        for tune in sorted(track.tunes):
            yield Link("tune", tune, 1, tuple(self.on_tune[tune]))
        for person in sorted(track.players.keys() | track.artists):
            # Their own records are not news: a player is followed to those of others.
            others = [
                t for t in self.by_player[person] if not t.artists & track.artists
            ]
            yield Link("musician", person, 1, tuple(others))
        for artist in sorted(track.artists):
            for other in sorted(self.same(artist)):
                found = tuple(self.by_artist.get(other, ()))
                why = self.one_person(artist, other)
                yield Link("tie", f"same {other}", 1, found, why)
            yield from self._ties(artist)
        for writer in sorted(track.writers):
            others = [t for t in self.by_writer[writer] if not t.tunes & track.tunes]
            yield Link("writer", writer, 1, tuple(others))
        for label in sorted(track.labels):
            others = [t for t in self.on_label[label] if not t.artists & track.artists]
            # Two records of a small label have more in common than two of a major.
            rare = math.log(1 + len(self.tracks) / max(1, len(others)))
            yield Link("label", label, rare**2, tuple(others))
        for genre in sorted(track.genres):
            found = self.of_genre[genre]
            rare = math.log(1 + len(self.tracks) / max(1, len(found)))
            # One tag may be a mistake: two in common are a kinship.
            close = [t for t in found if len(t.genres & track.genres) > 1]
            if len(track.genres) == 1 or close:
                yield Link("genre", genre, rare**2, tuple(close or found))

    def _ties(self, artist: str) -> Iterator[Link]:
        ties, me = self.graph.ties, self.name(artist)
        said = {
            ("member_of", False): "{me} was a member of {them}.",
            ("member_of", True): "{them} was a member of {me}.",
            ("taught_by", False): "{them} taught {me}.",
            ("taught_by", True): "{me} taught {them}.",
            ("influenced_by", False): "{them} influenced {me}.",
            ("influenced_by", True): "{me} influenced {them}.",
        }
        for (kind, back), found in ties.items():
            for other in sorted(found.get(artist, ())):
                them = self.name(other)
                why = said[kind, back].format(me=me, them=them)
                yield Link("tie", other, 1, tuple(self.by_artist.get(other, ())), why)
        # Two bands with a member in common, two people of one band.
        for back in (False, True):
            for middle in sorted(ties["member_of", back].get(artist, ())):
                for other in sorted(ties["member_of", not back].get(middle, ())):
                    if other != artist:
                        them, who = self.name(other), self.name(middle)
                        why = (
                            f"{who} was a member of both {me} and {them}."
                            if back
                            else f"{me} and {them} were both members of {who}."
                        )
                        found = tuple(self.by_artist.get(other, ()))
                        yield Link("tie", f"{middle} {other}", 1, found, why)

    def why(self, link: Link, before: Track, after: Track) -> str:
        name = self.name(link.through)
        if link.kind == "tune":
            return f'The same tune, "{name}".'
        if link.kind in ("tie", "sound"):
            return link.also
        if link.kind == "writer":
            return f"{name} wrote both."
        if link.kind == "label":
            return f"Both came out on {name}."
        if link.kind == "genre":
            shared = sorted(
                before.genres & after.genres - {link.through},
                key=lambda genre: (len(self.of_genre[genre]), genre),
            )
            return f"Both are {' and '.join([name, *map(self.name, shared[:1])])}."
        here, there = (self._does(t, link.through) for t in (before, after))
        if here == there:
            return f"{name} {here} on both."
        return f"{name}, who {here} on the one before, {there} here."

    def _does(self, track: Track, person: str) -> str:
        roles = track.players.get(person)
        if not roles:
            return "leads"
        role = next((r for r in roles if r not in _VAGUE), "performer")
        if role in _VERBS:
            return _VERBS[role]
        if any(voice in role for voice in VOICES):
            return "sings"
        return f"plays {role}"

    def about(self, track: Track) -> list[str]:
        """What is known of a track, the reason it is played apart."""
        said = []
        if track.heard:
            times = {1: "once", 2: "twice"}.get(track.heard, f"{track.heard} times")
            last = f"{datetime.fromtimestamp(track.last_at):%B %Y}"
            where = "" if track.owned else ", not on your shelf"
            said.append(f"Heard {times}, last in {last}{where}.")
        else:
            said.append("On your shelf, never heard.")
        names = {self.name(o) for a in track.artists for o in self.same(a)}
        if names := sorted(names - {track.artist, "?"})[:6]:
            said.append(f"{track.artist} is also known as {', '.join(names)}.")
        others = []
        for person, roles in track.players.items():
            if person not in track.artists:
                plays = [role for role in roles if role not in _VAGUE][:2]
                name = self.name(person)
                others.append(f"{name} ({', '.join(plays)})" if plays else name)
        if others:
            more = f" and {len(others) - 4} more" if len(others) > 4 else ""
            said.append(f"With {', '.join(others[:4])}{more}.")
        return said

    def find(self, name: str) -> list[Track]:
        """The tracks of the artist, else of the album, else of the title of that name."""
        wanted = normalize_name(name)
        artists = {
            person
            for person, names in self.graph.known.items()
            if person in self.by_artist and wanted in map(normalize_name, names)
        }
        return (
            [
                t
                for t in self.tracks
                if t.artists & artists or normalize_name(t.artist) == wanted
            ]
            or [t for t in self.tracks if normalize_name(t.album) == wanted]
            or [t for t in self.tracks if normalize_name(t.title) == wanted]
        )

    def genre(self, name: str) -> list[Track]:
        wanted = normalize_name(name)
        ids = {
            i for i, said in self.genre_names.items() if normalize_name(said) == wanted
        }
        return [t for t in self.tracks if t.genres & ids]


def _in_folder(url: str | None, music: Path) -> str | None:
    """The path of a file from the music folder, None when MPD cannot be asked for it."""
    parts = urlsplit(url or "")
    if parts.scheme != "file":
        return None
    path = Path(fsdecode(unquote_to_bytes(parts.path)))
    if not path.is_relative_to(music):
        return None
    inside = str(path.relative_to(music))
    # MPD speaks UTF-8, and one line at a time.
    return None if not is_utf8(inside) or "\n" in inside or "\r" in inside else inside


def _listens(history: HistoryStore | None) -> dict[str, tuple[int, int]]:
    if history is None:
        return {}
    rows = history.conn.execute(
        "SELECT recording_msid, COUNT(*), MAX(listened_at) FROM listens GROUP BY 1"
    )
    return {msid: (times, last) for msid, times, last in rows}
