"""What the listens say about albums and artists, owned or not.

Nothing here writes: the sync service puts the result in the graph.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from typing import Any

from ..backend.database.database import LinerDatabase
from ..knowledge_graph.graph_db import (
    LISTENS_ORIGIN,
    GraphData,
    NameRank,
    entity_id,
    make_relationship,
)
from ..knowledge_graph.models import EntityFactory, EntityType, RelationshipType
from ..knowledge_graph.notes import is_utf8
from ..knowledge_graph.wikidata import is_mbid
from .store import HistoryStore

ORIGIN = LISTENS_ORIGIN
MIN_LISTENS = 3


@dataclass(frozen=True)
class Heard:
    graph: GraphData  # what the origin `listenbrainz` says
    listens: dict[
        str, tuple[int, int, int]
    ]  # entity ID -> (listens, first_at, last_at)
    not_placed: int  # listens that count for nothing
    known: _Library | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class Plays:
    """Listens of one recording that all say the same thing."""

    recording_msid: str
    title: str | None  # of the album, as the player sent it
    release: str | None
    artists: dict[str, set[str]]  # MusicBrainz ID -> credited names
    times: int
    first_at: int
    last_at: int


def heard(
    store: HistoryStore, library: LinerDatabase, min_listens: int = MIN_LISTENS
) -> Heard:
    return weigh(read_plays(store), library, min_listens)


def read_plays(store: HistoryStore) -> list[Plays]:
    """Read every listen once. What they mean for the library can then be worked out again."""
    path = "$.track_metadata.mbid_mapping"
    with closing(
        store.conn.execute(
            # A listen can be neither corrected nor deleted: SQLite must not stop at one
            # that it cannot read. Python may still read it: it writes NaN, for one.
            "SELECT recording_msid, release, json_valid(raw) AS valid, "
            "CASE WHEN json_valid(raw) THEN "
            "CASE json_type(raw, :path) WHEN 'object' THEN json_extract(raw, :path) END "
            "ELSE raw END AS stored, COUNT(*), MIN(listened_at), MAX(listened_at) "
            "FROM listens GROUP BY 1, 2, 3, 4",
            {"path": path},
        )
    ) as rows:
        found = []
        for recording, title, valid, stored, times, first, last in rows:
            matched = _json(stored)
            for key in () if valid else path.split(".")[1:]:
                matched = matched.get(key) if isinstance(matched, dict) else None
            release, artists = _read_match(matched)
            title = _text(title)
            found.append(Plays(recording, title, release, artists, times, first, last))
        return found


def _json(stored: str | bytes | None) -> Any:
    try:
        return json.loads(stored) if stored else None
    except (ValueError, RecursionError):  # also a number or a nesting Python refuses
        return None


def _read_match(matched: Any) -> tuple[str | None, dict[str, set[str]]]:
    """The release and the artists of a match, passing over whatever is not what it should be."""
    if not isinstance(matched, dict):
        return None, {}
    artists: dict[str, set[str]] = {}
    for artist in _list(matched.get("artists")):
        if isinstance(artist, dict) and (mbid := _mbid(artist.get("artist_mbid"))):
            names = artists.setdefault(mbid, set())
            if name := _text(artist.get("artist_credit_name")):
                names.add(name)
    for identifier in _list(matched.get("artist_mbids")):
        if mbid := _mbid(identifier):
            artists.setdefault(mbid, set())
    return _mbid(matched.get("release_mbid")), artists


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any) -> str | None:
    """A title or a name, if that is what it is and it can be stored."""
    if not isinstance(value, str) or not value.strip() or not is_utf8(value):
        return None
    return value


def _mbid(value: Any) -> str | None:
    return value if isinstance(value, str) and is_mbid(value) else None


class _Library:
    """What the library and the graph know, apart from what the listens put there."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.names: dict[str, str] = {}  # what another origin holds
        bearers: dict[str, list[str]] = defaultdict(list)
        for identity, kind, name in conn.execute(
            "SELECT id, entity_type, name FROM entities WHERE id IN "
            "(SELECT entity_id FROM entity_origins WHERE origin != ?)",
            (ORIGIN,),
        ):
            self.names[identity] = name
            if kind in ("artist", "person"):
                bearers[name].append(identity)
        self.releases = {row[0] for row in conn.execute("SELECT entity_id FROM albums")}
        # Recording -> album and artist of the owned track with the smallest ID.
        self.owned: dict[str, tuple[str | None, str | None]] = {}
        for msid, album, credit, mbid in conn.execute(
            "SELECT l.recording_msid, a.entity_id, t.artist_credit, t.artist_mbid "
            "FROM listen_tracks l JOIN tracks t ON t.id = l.track_id "
            "LEFT JOIN albums a ON a.id = t.album_id ORDER BY t.id DESC"
        ):
            self.owned[msid] = album, _credited(credit or "", mbid, bearers)

    def says_the_same(self, other: _Library) -> bool:
        return vars(self) == vars(other)


def _credited(
    credit: str, mbid: str | None, bearers: dict[str, list[str]]
) -> str | None:
    """The artist the library credits a track to, if there is exactly one."""
    own = entity_id(EntityType.ARTIST, credit, mbid)
    if mbid:
        return own
    found = bearers.get(credit, [])
    if own in found:
        return own  # what the library calls an artist without an ID
    return found[0] if len(found) == 1 else None


class _Counts:
    """How often, first and last, for each identity."""

    def __init__(self) -> None:
        self.found: dict[str, tuple[int, int, int]] = {}

    def add(self, identity: str, plays: Plays) -> None:
        times, first, last = self.found.get(
            identity, (0, plays.first_at, plays.last_at)
        )
        self.found[identity] = (
            times + plays.times,
            min(first, plays.first_at),
            max(last, plays.last_at),
        )


def weigh(
    plays: Iterable[Plays],
    library: LinerDatabase,
    min_listens: int,
    last: Heard | None = None,
) -> Heard:
    """Say which albums and artists the listens count for, and which enter the graph.

    `last` is what the same plays gave with the same threshold: it stands as long as the
    library and the graph know the same.
    """
    if min_listens < 1:
        raise ValueError(f"the threshold must be at least 1, not {min_listens}")
    with library.connection() as conn:
        known = _Library(conn)
    if last and last.known and last.known.says_the_same(known):
        return last

    counts = _Counts()
    not_placed = 0
    titles: dict[str, Counter[str]] = defaultdict(Counter)
    credited: dict[str, Counter[str]] = defaultdict(Counter)
    on_release: dict[str, set[str]] = defaultdict(set)
    for played in plays:
        owned = known.owned.get(played.recording_msid)
        artists = {entity_id(EntityType.ARTIST, "", mbid) for mbid in played.artists}
        if owned:
            album = owned[0]
            if not artists and owned[1]:
                artists = {owned[1]}
        elif played.release:
            album = entity_id(EntityType.ALBUM, "", played.release)
            on_release[played.release].update(played.artists)
            if played.title:
                titles[played.release][played.title] += played.times
        else:
            album = None
        for mbid, names in played.artists.items():
            credited[mbid].update(dict.fromkeys(names, played.times))
        for identity in artists | ({album} if album else set()):
            counts.add(identity, played)
        if not album and not artists:
            not_placed += played.times

    def enough(kind: EntityType, mbid: str) -> bool:
        return counts.found[entity_id(kind, "", mbid)][0] >= min_listens

    graph = GraphData()
    entering = {mbid for mbid in credited if enough(EntityType.ARTIST, mbid)}
    links: list[tuple[str, str]] = []
    for release in sorted(titles):
        identity = entity_id(EntityType.ALBUM, "", release)
        if identity in known.releases or not enough(EntityType.ALBUM, release):
            continue
        title = _most_frequent(titles[release])
        graph.add_entity(EntityFactory.create_album(title, id=identity, mbid=release))
        entering |= on_release[release]
        links += [(release, artist) for artist in sorted(on_release[release])]
    for mbid in sorted(entering):
        identity = entity_id(EntityType.ARTIST, "", mbid)
        names = credited[mbid]
        name = _most_frequent(names) if names else known.names.get(identity)
        if name is None:
            continue  # nobody can say who this is
        graph.add_entity(EntityFactory.create_artist(name, id=identity, mbid=mbid))
        for said, times in sorted(names.items()):
            graph.name(identity, said, NameRank.ALSO, times)
    for release, mbid in links:
        artist = entity_id(EntityType.ARTIST, "", mbid)
        if artist in graph.entities:
            album = entity_id(EntityType.ALBUM, "", release)
            graph.link(
                make_relationship(
                    album, artist, RelationshipType.CONTRIBUTOR, ORIGIN, release
                )
            )
    return Heard(
        graph,
        {
            identity: found
            for identity, found in sorted(counts.found.items())
            if identity in known.names or identity in graph.entities
        },
        not_placed,
        known,
    )


def _most_frequent(names: Counter[str]) -> str:
    return min(names, key=lambda name: (-names[name], name))


def owned_ids(conn: sqlite3.Connection) -> set[str]:
    """The albums the library holds, and the artists it has an album or a track of."""
    rows = conn.execute(
        "SELECT entity_id FROM albums WHERE entity_id IS NOT NULL "
        "UNION SELECT target_id FROM relationships "
        "WHERE origin = 'beets' AND relationship_type = 'performed_by' "
        # The library names every artist of an album or a track who has an ID.
        "UNION SELECT entity_id FROM entity_names WHERE origin = 'beets'"
    )
    found = {row[0] for row in rows}
    credits = conn.execute(
        "SELECT DISTINCT artist_credit FROM tracks "
        "WHERE artist_credit != '' AND artist_mbid IS NULL"
    )
    return found | {entity_id(EntityType.ARTIST, row[0]) for row in credits}
