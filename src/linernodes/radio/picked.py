"""A playlist somebody made on Spotify, as tracks the host can present.

Wikidata knows the artists by their page on Spotify, and their albums: nobody is taken for a
namesake. The shelf adds what is known of the owner's listens.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from ..knowledge_graph import wikidata
from ..knowledge_graph.lookups import LookupStore
from ..knowledge_graph.polite_client import PoliteClient
from ..text import normalize_name
from .chooser import WEIGHTS, Choice
from .shelf import Shelf, Track
from .spotify import Found
from .spotify_shelf import SpotifyShelf

SERVICE, KIND = "wikidata", "works-by-spotify-artist"
_PAGE = re.compile(r"\w{22}")
_ITEM = re.compile(r"http://www\.wikidata\.org/entity/(Q\d+)")
_WHO = '?who wdt:P1902 "%s" ; wdt:P434 ?artist .'
# Somebody whose page nobody noted: by their name, unless it is the one of several.
_NAMESAKE = """VALUES ?name { %s } ?who rdfs:label ?name ; wdt:P434 ?artist .
  FILTER NOT EXISTS { ?who wdt:P1902 [] }"""
_QUERY = """SELECT DISTINCT ?artist ?item ?album ?title ?date ?links WHERE {
  %s
  OPTIONAL {
    ?item wdt:P175 ?who ; rdfs:label ?title ; wikibase:sitelinks ?links .
    FILTER(LANG(?title) IN ("en", "fr", "mul"))
    OPTIONAL { ?item wdt:P436 ?album }
    OPTIONAL { ?item wdt:P577 ?date }
  }
}"""
UNKNOWN = 9999  # a year
ASKED = "Chosen by the listener for this playlist."


@dataclass(frozen=True)
class Known:
    """Whose a track is, and from which album."""

    artist: str = ""  # MusicBrainz ID
    group: str = ""  # of the album, whatever its edition
    year: int | None = None
    song: str = ""  # its own item on Wikidata


class PickedShelf(SpotifyShelf):
    def about(self, track: Track) -> list[str]:
        said = super().about(track)
        # Only a part of what they heard in their life is known here.
        return said if track.heard else [ASKED, *said[1:]]


def identify(
    lookups: LookupStore, found: Iterable[Found], client: PoliteClient
) -> dict[str, Known]:
    """Whose each track is, by its address. The answers are kept: nothing is asked twice."""
    found = list(found)
    names = {
        page: name
        for page, name in (one.artists[0] for one in found)
        if _PAGE.fullmatch(page)
    }
    for page in sorted(names.keys() - lookups.keys(SERVICE, KIND)):
        said = json.dumps(names[page], ensure_ascii=False)
        body = _ask(client, _WHO % page)
        if not _rows(body):
            body = _ask(
                client, _NAMESAKE % " ".join(f"{said}@{c}" for c in ("en", "fr", "mul"))
            )
        lookups.put(SERVICE, KIND, page, body, f"https://{wikidata.HOST}")
    records = {page: _works(lookups, page) for page in names}
    artists = {page: artist for page, (artist, _) in records.items() if artist}
    known = {}
    for one in found:
        if one.artists[0][0] not in artists:
            continue
        works = records[one.artists[0][0]][1]
        albums = [w for n in _names(one.album) for w in works.get(n, ()) if w.group]
        album = albums[0] if albums else None
        songs = [w for n in _names(one.title) for w in works.get(n, ()) if w.links]
        # The first track of "Tutu" is not the album of that name.
        songs = [w for w in songs if album is None or w.group != album.group]
        known[one.uri] = Known(
            artists[one.artists[0][0]],
            album.group if album else "",
            album.year if album else None,
            songs[0].item if songs else "",
        )
    return known


def _ask(client: PoliteClient, who: str) -> bytes:
    body = client.post(wikidata.PATH, {"query": _QUERY % who, "format": "json"})
    return body or b"{}"


def _rows(body: bytes) -> list[dict[str, str]]:
    try:
        rows = json.loads(body)["results"]["bindings"]
        return [{name: v["value"] for name, v in row.items()} for row in rows]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


@dataclass(frozen=True)
class _Work:
    links: int  # how many articles tell of it
    item: str
    group: str  # of an album or a single
    year: int | None


def _works(lookups: LookupStore, page: str) -> tuple[str, dict[str, list[_Work]]]:
    """An artist, and what they made by its name, the best known first."""
    answer = lookups.get(SERVICE, KIND, page)
    rows = _rows(answer.body) if answer and answer.found else []
    artists = {row["artist"] for row in rows}
    if len(artists) != 1:
        return "", {}
    works: dict[str, set[_Work]] = defaultdict(set)
    for row in rows:
        item = _ITEM.fullmatch(row.get("item", ""))
        if item:
            date = row.get("date", "")[:4]
            year = int(date) if date.isdigit() else None
            work = _Work(int(row["links"]), item[1], row.get("album", ""), year)
            works[normalize_name(row["title"])].add(work)
    return artists.pop(), {
        name: sorted(some, key=lambda w: (-w.links, w.year or UNKNOWN, w.item))
        for name, some in works.items()
    }


def _names(said: str) -> list[str]:
    """A name with and without what a shop adds: "Tutu (Deluxe)", "Aerials - Live"."""
    short = said.partition(" (")[0].partition(" [")[0]
    names = (said, short, short.partition(" - ")[0])
    return [name for name in map(normalize_name, names) if name]


def choices(
    shelf: Shelf, found: Sequence[Found], known: dict[str, Known]
) -> list[Choice]:
    """The playlist in its own order, with what ties each track to the one before."""
    heard: dict[tuple[str, str], Track] = {}
    for track in shelf.by_recording.values():
        other = heard.get(track.song)
        if other is None or track.heard > other.heard:
            heard[track.song] = track
    tracks = [_track(shelf, one, known.get(one.uri) or Known(), heard) for one in found]
    shelf.add(tracks)
    made = []
    for number, track in enumerate(tracks):
        before = tracks[number - 1] if number else None
        kind, why = tie(shelf, before, track) if before else ("start", "")
        made.append(Choice(track, kind, why))
    return made


def _track(
    shelf: Shelf, one: Found, who: Known, heard: dict[tuple[str, str], Track]
) -> Track:
    named = f"artist:{who.artist}" if who.artist else shelf.called(one.artists[0][1])
    artists = frozenset({named} if named else ())
    for artist in artists:
        shelf.graph.names.setdefault(artist, one.artists[0][1])
    album = ""
    if who.group:
        album = f"picked:{who.group}"
        shelf.groups[album] = who.group
    track = Track(
        path=one.uri,
        recording=one.uri,
        title=one.title,
        artist=one.artists[0][1],
        album_id=album,
        album=one.album,
        year=who.year or one.year,
        seconds=one.seconds,
        artists=artists,
        genres=frozenset().union(*(shelf.genres.get(a, ()) for a in artists)),
        owned=False,
        uri=one.uri,
    )
    if who.song:
        shelf.songs[one.uri] = who.song
    same = heard.get(track.song)
    if same is None:
        return track
    # Another edition of a track they know: its credits and their listens hold.
    return replace(
        track,
        recording=same.recording,
        artists=same.artists or artists,
        genres=same.genres or track.genres,
        players=same.players,
        tunes=same.tunes,
        writers=same.writers,
        labels=same.labels,
        heard=same.heard,
        last_at=same.last_at,
        owned=same.owned,
    )


def tie(shelf: Shelf, before: Track, after: Track) -> tuple[str, str]:
    ways = [link for link in shelf.links(before) if after in link.tracks]
    if not any(link.kind == "tune" for link in ways):
        # Who made both comes before who played on both.
        if before.artists & after.artists or before.song[0] == after.song[0]:
            return "artist", f"Both are by {after.artist}."
        for one in sorted(before.artists):
            for other in sorted(after.artists & shelf.same(one)):
                return "tie", shelf.one_person(one, other)
    if not ways:
        return "", ""
    best = max(ways, key=lambda link: (link.kind != "genre", WEIGHTS[link.kind]))
    return best.kind, shelf.why(best, before, after)
