"""Graph of typed links between music entities, stored in SQLite.

Every entity and relationship records its origin (beets, note, musicbrainz...).
`replace_origin` swaps everything one origin contributed, and nothing else.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable, Iterator
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from enum import IntEnum
from functools import cache
from pathlib import Path
from typing import Any

from ..text import normalize_name
from .models import (
    Album,
    Artist,
    BaseEntity,
    EntityType,
    Genre,
    Label,
    Person,
    Recording,
    Relationship,
    RelationshipType,
)

GRAPH_SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    name TEXT NOT NULL,
    mbid TEXT,
    attributes TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS entity_origins (
    entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    origin TEXT NOT NULL,
    PRIMARY KEY (entity_id, origin)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS relationships (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    target_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    relationship_type TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    attributes TEXT NOT NULL DEFAULT '{}',
    begin_date TEXT,
    end_date TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entity_names (
    entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    origin TEXT NOT NULL,
    rank INTEGER NOT NULL,
    uses INTEGER NOT NULL,
    PRIMARY KEY (entity_id, name, origin)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS entity_listens (
    entity_id TEXT PRIMARY KEY,
    listens INTEGER NOT NULL,
    first_at INTEGER NOT NULL,
    last_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS only_heard (
    origin TEXT NOT NULL,
    thing TEXT NOT NULL,
    name TEXT NOT NULL,
    credited INTEGER NOT NULL,
    PRIMARY KEY (origin, thing, name)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(entity_type);
CREATE INDEX IF NOT EXISTS idx_entities_mbid ON entities(mbid);
CREATE INDEX IF NOT EXISTS idx_relationships_source ON relationships(source_id);
CREATE INDEX IF NOT EXISTS idx_relationships_target ON relationships(target_id);
CREATE INDEX IF NOT EXISTS idx_relationships_origin ON relationships(origin);
"""

# Tables that files of the same version may lack, being older than them.
LATER_TABLES = tuple(
    statement
    for statement in GRAPH_SCHEMA.split(";")
    if "TABLE IF NOT EXISTS entity_names" in statement
    or "TABLE IF NOT EXISTS entity_listens" in statement
    or "TABLE IF NOT EXISTS only_heard" in statement
)

LISTENS_ORIGIN = "listenbrainz"  # what the listening history alone says
SERVICES = ("musicbrainz", "wikidata")
# What these alone hold is not of the library, nor noted.
OUTSIDE = (*SERVICES, LISTENS_ORIGIN)

_CLASSES: dict[EntityType, type[BaseEntity]] = {
    EntityType.ALBUM: Album,
    EntityType.ARTIST: Artist,
    EntityType.GENRE: Genre,
    EntityType.LABEL: Label,
    EntityType.PERSON: Person,
    EntityType.RECORDING: Recording,
}
_PEOPLE = {EntityType.ARTIST, EntityType.PERSON}
_COLUMNS = {"id", "entity_type", "name", "mbid"}
_DATES = {
    "created_at",
    "updated_at",
    "release_date",
    "begin_date",
    "end_date",
    "birth_date",
    "death_date",
}


class NameRank(IntEnum):
    """How much a name counts when an artist is known under several. The lowest wins."""

    REFERENCE = 1  # MusicBrainz's own name for the artist
    LIBRARY = 2  # what the library most often calls them
    DERIVED = 3  # worked out from a sort name
    ALSO = 4  # how one record credited them


_KINDS = {kind: kind.value for kind in EntityType} | {
    EntityType.PERSON: EntityType.ARTIST.value
}


def entity_id(entity_type: EntityType, name: str, mbid: str | None = None) -> str:
    """Stable identity: MusicBrainz ID when known, else the normalized name.

    Artists and people share one space: a musician is one node, leader or sideman.
    """
    kind = _KINDS[entity_type]
    return f"{kind}:{mbid}" if mbid else f"{kind}:name:{normalize_name(name)}"


def make_relationship(
    source_id: str,
    target_id: str,
    relationship_type: RelationshipType,
    origin: str,
    reference: str = "",
    role: str = "",
) -> Relationship:
    """Build a relationship whose id depends only on its content."""
    key = f"{source_id}\x1f{target_id}\x1f{relationship_type.value}\x1f{role}\x1f{origin}\x1f{reference}"
    return Relationship(
        id=hashlib.sha256(key.encode("utf-8", "surrogateescape")).hexdigest()[:32],
        source_id=source_id,
        target_id=target_id,
        relationship_type=relationship_type,
        role=role,
        origin=origin,
        reference=reference,
    )


@dataclass
class GraphData:
    """Everything one origin contributes to the graph."""

    entities: dict[str, BaseEntity] = field(default_factory=dict)
    relationships: dict[str, Relationship] = field(default_factory=dict)
    # (entity, name) -> [rank, uses]
    names: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    # What only the answers about heard music say: (entity or link, "") or (entity, name)
    # -> whether `enrich --credited` would have asked for such an answer too
    heard: dict[tuple[str, str], bool] = field(default_factory=dict)
    # Entities described on purpose, not only named in passing. See `absorb`.
    described: set[str] = field(default_factory=set)
    # Entities the latest answer describes, name included -> when it was fetched, and its
    # key. What is not dated, or not any more, keeps its description. See `absorb`.
    dated: dict[str, tuple[int, str]] = field(default_factory=dict)

    def name(self, entity_id: str, name: str, rank: NameRank, uses: int = 1) -> None:
        """Record that an entity is called `name`. It will bear its strongest name."""
        known = self.names.setdefault((entity_id, name), [int(rank), 0])
        known[0] = min(known[0], int(rank))
        known[1] += uses

    def add_entity(self, entity: BaseEntity) -> str:
        assert entity.id is not None
        self.entities.setdefault(entity.id, entity)
        return entity.id

    def link(self, relationship: Relationship) -> None:
        assert relationship.id is not None
        self.relationships.setdefault(relationship.id, relationship)

    def absorb(self, other: GraphData) -> None:
        """Add all that `other` holds, as if it had been written here in the first place.

        What is already here stays, but for the entities `other` describes on purpose:
        of those, only the name stays. Of two dated descriptions the latest stays, whole.
        `other` must not be used afterwards.
        """
        for identity, fetched in other.dated.items():
            if identity not in self.entities:
                self.dated[identity] = fetched
            elif identity in self.dated and self.dated[identity] < fetched:
                self.dated[identity] = fetched
                self.entities[identity] = other.entities[identity]
        for identity, entity in other.entities.items():
            known = self.entities.setdefault(identity, entity)
            if known is not entity and identity in other.described:
                entity.name = known.name
                self.entities[identity] = entity
        self.described |= other.described
        for called, (rank, uses) in other.names.items():
            known_name = self.names.setdefault(called, [rank, 0])
            known_name[0] = min(known_name[0], rank)
            known_name[1] += uses
        for link in other.relationships.values():
            self.link(link)


@dataclass(frozen=True)
class InCollection:
    """What is of the collection. Everything else in the graph is only heard."""

    # entity of the collection -> the origins that make it so
    held_by: dict[str, set[str]]
    heard_links: frozenset[str]
    heard_names: frozenset[tuple[str, str, str]]  # entity, name, origin

    def __contains__(self, entity: object) -> bool:
        return entity in self.held_by


# The identities of the release groups, for GLOB.
_GROUPS = f"{EntityType.RELEASE_GROUP.value}:*"

# Which marks, under the name `h`, say that a thing is only heard.
_ASIDE = "NOT (h.credited AND :credited)"


def in_collection(conn: sqlite3.Connection, credited: bool = False) -> InCollection:
    """Tell what is of the collection from what is only heard: the one definition of it.

    Of the collection is what beets, a note or `manual` holds, and what the services say
    without the answers only `enrich --heard` asks for. With `credited`, the answers
    `enrich --credited` would ask for count too.
    """
    params = {"credited": credited, "listens": LISTENS_ORIGIN}
    links = conn.execute(
        "SELECT id FROM relationships WHERE origin = :listens "
        # CROSS JOIN: SQLite reads the marks first, then each link by its ID.
        "UNION SELECT r.id FROM only_heard h CROSS JOIN relationships r "
        "ON r.id = h.thing AND r.origin = h.origin "
        f"WHERE h.name = '' AND {_ASIDE}",
        params,
    )
    names = conn.execute(
        f"SELECT thing, name, origin FROM only_heard h WHERE h.name != '' AND {_ASIDE}",
        params,
    )
    return InCollection(
        held_in_collection(conn, credited),
        frozenset(row[0] for row in links),
        frozenset(map(tuple, names)),
    )


def held_in_collection(
    conn: sqlite3.Connection, credited: bool = False
) -> dict[str, set[str]]:
    """The `held_by` of `in_collection` alone, for who needs neither links nor names."""
    held_by: dict[str, set[str]] = {}
    for entity, origin, heard in _holders(conn, credited):
        if not heard:
            held_by.setdefault(entity, set()).add(origin)
    return held_by


def _holders(
    conn: sqlite3.Connection, credited: bool = False
) -> Iterator[tuple[str, str, int]]:
    """Each entity with each origin that holds it, and whether as something only heard."""
    return _tuples(
        conn,
        "SELECT entity_id, origin, origin = :listens OR EXISTS (SELECT 1 FROM only_heard h "
        "WHERE h.origin = o.origin AND h.thing = o.entity_id AND h.name = '' "
        f"AND {_ASIDE}) FROM entity_origins o",
        {"credited": credited, "listens": LISTENS_ORIGIN},
    )


def _tuples(conn: sqlite3.Connection, sql: str, params: Any = ()) -> sqlite3.Cursor:
    """Run a query that gives plain tuples, whatever the connection gives."""
    cursor = conn.cursor()
    cursor.row_factory = None
    return cursor.execute(sql, params)


def _to_json(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"cannot store {type(value).__name__}")


_TIMES = ("created_at", "updated_at")

# As `json.dumps`, which would make a new encoder for each of the many calls.
_dumps = json.JSONEncoder(ensure_ascii=False, default=_to_json).encode


@cache
def _extra_fields(kind: type[BaseEntity]) -> tuple[str, ...]:
    """What the attributes of an entity hold: all that has no column of its own."""
    return tuple(f.name for f in fields(kind) if f.name not in _COLUMNS)


@cache
def _lasting_fields(kind: type[BaseEntity]) -> tuple[str, ...]:
    return tuple(name for name in _extra_fields(kind) if name not in _TIMES)


def _lasting(entity: BaseEntity) -> dict[str, Any]:
    """All of `_extra` but the times."""
    return {name: getattr(entity, name) for name in _lasting_fields(type(entity))}


def _extra(entity: BaseEntity) -> dict[str, Any]:
    return {name: getattr(entity, name) for name in _extra_fields(type(entity))}


def _details(r: Relationship) -> tuple[str, str | None, str | None]:
    """What a link says beyond its identity, as stored."""
    return (
        _dumps(r.attributes) if r.attributes else "{}",
        r.begin_date.isoformat() if r.begin_date else None,
        r.end_date.isoformat() if r.end_date else None,
    )


def _differ(new: tuple[Any, ...], stored: tuple[Any, ...]) -> bool:
    """Compare details by meaning: the order of keys in the stored text does not count."""
    if new == stored:
        return False
    return (json.loads(new[0]), *new[1:]) != (json.loads(stored[0]), *stored[1:])


def check_storable(data: GraphData) -> None:
    """Raise `TypeError` or `ValueError` when something in `data` could not be written."""
    entities, links = data.entities.values(), data.relationships.values()
    if not (entities or links or data.names):
        return
    try:
        # All in one go, as nearly every answer passes.
        said: list[Any] = [_dumps([_lasting(e) for e in entities])]
        said.append(_dumps([r.attributes for r in links]))
        said += [name for _, name in data.names]
        for e in entities:
            said += (e.id, e.name, e.mbid or "")
            said += (e.created_at.isoformat(), e.updated_at.isoformat())
        for r in links:
            said += (r.id, r.source_id, r.target_id, r.role, r.reference or "")
        "\n".join(said).encode("utf-8")
        return
    except (AttributeError, TypeError, ValueError):
        pass  # look closer, to tell what is wrong

    def text(value: Any) -> None:
        if not isinstance(value, str):
            raise TypeError(f"{value!r} is not text")
        value.encode("utf-8")  # half a character cannot be stored

    for entity in data.entities.values():
        text(_dumps(_extra(entity)))
        for value in (entity.id, entity.name, entity.mbid or ""):
            text(value)
    for _, name in data.names:
        text(name)
    for link in data.relationships.values():
        for value in (link.id, link.source_id, link.target_id, link.role):
            text(value)
        text(link.reference or "")
        text(_details(link)[0])


# Who describes an entity when several origins name it, the strongest first. What is written
# by hand, or by an origin not listed, comes before them all.
_BY_NAME = ("beets", "note", *SERVICES, LISTENS_ORIGIN)
# Beets and the notes only name an artist: MusicBrainz has dates and a country.
_ARTIST = ("musicbrainz", "beets", "note", "wikidata", LISTENS_ORIGIN)
# The title a player gives is the one the owner sees: it comes before the services.
_ALBUM = ("beets", "note", LISTENS_ORIGIN, *SERVICES)


def _may_describe(
    entity: BaseEntity,
    origin: str,
    heard: bool,
    others: dict[str, bool],
    answered: AbstractSet[str],
) -> bool:
    """Whether what `origin` says of an entity replaces what is stored.

    `heard` tells whether `origin` says it as something only heard, `others` the same of
    each other origin that holds the entity. It never depends on who came first, so that
    a graph brought up to date and one built again describe an entity alike.

    `answered` are the entities a service has links for that name an answer. Beets and the
    notes leave alone an album a service holds without one: it cannot be told again.
    """
    is_album = entity.entity_type is EntityType.ALBUM
    if (
        is_album
        and origin in ("beets", "note")
        and LISTENS_ORIGIN not in others
        and entity.id not in answered
        and others.keys() & set(SERVICES)
    ):
        return False
    order = _BY_NAME
    if is_album:
        order = _ALBUM
    elif entity.entity_type in _PEOPLE:
        order = _ARTIST

    def strength(speaker: str, only_heard: bool) -> tuple[bool, int, str]:
        rank = order.index(speaker) if speaker in order else -1
        return only_heard and not is_album, rank, speaker

    mine = strength(origin, heard)
    return all(mine < strength(*other) for other in others.items())


# How the attributes of an entity start, as `_entity_row` writes them.
_START = re.compile(r'\{"created_at": "[^"\\]*", "updated_at": "[^"\\]*", ')


def _entity_row(entity: BaseEntity, stored: tuple[Any, ...] | None) -> tuple[Any, ...]:
    """The row of an entity, which is `stored` when that already says the same.

    A new sync of the same facts is not an update: the times stored stay.
    """
    row = entity.id, entity.entity_type.value, entity.name, entity.mbid
    if stored:
        said = _dumps(_lasting(entity))[1:]
        written: str = stored[4]
        if written.endswith(said) and _START.fullmatch(
            written, 0, len(written) - len(said)
        ):
            return *row, written
    attributes = json.loads(json.dumps(_extra(entity), default=_to_json))
    if stored:
        previous = json.loads(stored[4])
        attributes["created_at"] = previous.get("created_at", attributes["created_at"])
        if attributes | {"updated_at": None} == previous | {"updated_at": None}:
            attributes = previous
    return *row, _dumps(attributes)


def _strongest(names: Iterable[tuple[str, int, int]]) -> str:
    """Of names given with a rank and a number of uses, the one that counts most."""
    found: dict[str, list[int]] = {}
    for name, rank, uses in names:
        known = found.setdefault(name, [rank, 0])
        known[0] = min(known[0], rank)
        known[1] += uses
    return min(found, key=lambda name: (found[name][0], -found[name][1], name))


def _to_datetime(value: Any) -> Any:
    return datetime.fromisoformat(value) if isinstance(value, str) else value


class KnowledgeGraphDB:
    """Entities and relationships, in `music.db` unless told otherwise."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if str(db_path) == ":memory:":
            self.conn = sqlite3.connect(":memory:")
            self.conn.executescript(GRAPH_SCHEMA)
        else:
            from ..backend.database.database import LinerDatabase

            path = LinerDatabase(Path(db_path) if db_path else None).db_path
            self.conn = sqlite3.connect(path, timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self.conn.close()

    # Entities

    def add_entity(self, entity: BaseEntity, origin: str = "manual") -> bool:
        with self.conn:
            stored = self._stored_row(entity.id or "")
            self._write_entities([_entity_row(entity, stored)])
            self.conn.execute(
                "INSERT OR IGNORE INTO entity_origins VALUES (?, ?)",
                (entity.id, origin),
            )
        return True

    def _write_entities(self, rows: Iterable[tuple[Any, ...]]) -> None:
        self.conn.executemany(
            "INSERT INTO entities (id, entity_type, name, mbid, attributes) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET "
            "name = excluded.name, mbid = excluded.mbid, "
            "entity_type = excluded.entity_type, attributes = excluded.attributes",
            rows,
        )

    def get_entity(self, entity_id: str) -> BaseEntity | None:
        row = self.conn.execute(
            "SELECT * FROM entities WHERE id = ?", (entity_id,)
        ).fetchone()
        return self._row_to_entity(row) if row else None

    def get_albums(self) -> list[Album]:
        rows = self.conn.execute(
            "SELECT * FROM entities WHERE entity_type = 'album' ORDER BY name"
        )
        return [e for e in map(self._row_to_entity, rows) if isinstance(e, Album)]

    def search_entities(
        self, query: str, entity_type: EntityType | None = None
    ) -> list[BaseEntity]:
        """Find entities whose name contains the query, exact names first."""
        wanted = normalize_name(query) if query.strip() else ""
        sql, params = "SELECT * FROM entities", ()
        if entity_type:
            sql, params = f"{sql} WHERE entity_type = ?", (entity_type.value,)
        found = [
            (key != wanted, row["name"], row)
            for row in self.conn.execute(sql, params)
            if wanted in (key := normalize_name(row["name"]))
        ]
        found.sort(key=lambda item: item[:2])
        return [self._row_to_entity(row) for _, _, row in found]

    def _row_to_entity(self, row: sqlite3.Row) -> BaseEntity:
        kind = EntityType(row["entity_type"])
        attributes = {
            k: _to_datetime(v) if k in _DATES else v
            for k, v in json.loads(row["attributes"]).items()
        }
        return _CLASSES.get(kind, BaseEntity)(
            id=row["id"],
            entity_type=kind,
            name=row["name"],
            mbid=row["mbid"],
            **attributes,
        )

    # Relationships

    def add_relationship(self, relationship: Relationship) -> bool:
        with self.conn:
            self._write_relationships([relationship])
            # Both ends now also belong to this origin: another one cannot remove them.
            self.conn.executemany(
                "INSERT OR IGNORE INTO entity_origins VALUES (?, ?)",
                [
                    (end, relationship.origin)
                    for end in (relationship.source_id, relationship.target_id)
                ],
            )
            if relationship.relationship_type is RelationshipType.EDITION_OF:
                self._sum_editions()
        return True

    def _write_relationships(self, relationships: Iterable[Relationship]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO relationships VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    r.id,
                    r.source_id,
                    r.target_id,
                    r.relationship_type.value,
                    r.role,
                    r.origin,
                    r.reference,
                    *_details(r),
                    r.created_at.isoformat(),
                )
                for r in relationships
            ),
        )

    def get_relationships(self, entity_id: str) -> list[Relationship]:
        rows = self.conn.execute(
            "SELECT * FROM relationships WHERE source_id = ? OR target_id = ? "
            "ORDER BY relationship_type, origin, id",
            (entity_id, entity_id),
        )
        return [
            Relationship(
                id=row["id"],
                source_id=row["source_id"],
                target_id=row["target_id"],
                relationship_type=RelationshipType(row["relationship_type"]),
                role=row["role"],
                origin=row["origin"],
                reference=row["reference"],
                attributes=json.loads(row["attributes"]),
                begin_date=_to_datetime(row["begin_date"]),
                end_date=_to_datetime(row["end_date"]),
                created_at=_to_datetime(row["created_at"]),
            )
            for row in rows
        ]

    def get_connected_entities(
        self, entity_id: str, relationship_type: RelationshipType | None = None
    ) -> list[BaseEntity]:
        found: dict[str, BaseEntity] = {}
        for rel in self.get_relationships(entity_id):
            if relationship_type and rel.relationship_type != relationship_type:
                continue
            other = rel.target_id if rel.source_id == entity_id else rel.source_id
            if other != entity_id and other not in found:
                entity = self.get_entity(other)
                if entity:
                    found[other] = entity
        return list(found.values())

    # Imports

    def replace_origin(self, origin: str, data: GraphData) -> dict[str, int]:
        """Replace everything `origin` contributed, in one transaction.

        Returns how many relationships were added and removed.
        """
        with self.conn:
            before = {
                row[0]: row[1:]
                for row in _tuples(
                    self.conn,
                    "SELECT id, attributes, begin_date, end_date FROM relationships WHERE origin = ?",
                    (origin,),
                )
            }
            stale = before.keys() - data.relationships.keys()
            self.conn.executemany(
                "DELETE FROM relationships WHERE id = ?", ((i,) for i in stale)
            )
            self._write_only_heard(origin, data)
            # Who holds each entity beside `origin`, whose earlier word counts no more.
            others: dict[str, dict[str, bool]] = {}
            collection: set[str] = set()
            held: set[str] = set()
            for identity, holder, heard in _holders(self.conn):
                if holder == origin:
                    held.add(identity)
                    continue
                others.setdefault(identity, {})[holder] = bool(heard)
                if not heard:
                    collection.add(identity)
            stored = {row[0] for row in _tuples(self.conn, "SELECT id FROM entities")}
            answered = {
                row[0]
                for row in _tuples(
                    self.conn,
                    "SELECT DISTINCT source_id FROM relationships "
                    "WHERE origin IN (?, ?) AND reference != ''",
                    SERVICES,
                )
            }
            rows = []
            now_ours = []
            for identity, entity in data.entities.items():
                heard = origin == LISTENS_ORIGIN or (identity, "") in data.heard
                if not heard:
                    now_ours.append(identity)
                known = None
                if identity in stored:
                    if not _may_describe(
                        entity, origin, heard, others.get(identity, {}), answered
                    ):
                        continue
                    known = self._stored_row(identity)
                row = _entity_row(entity, known)
                if row != known:
                    rows.append(row)
            self._write_entities(rows)
            self.conn.executemany(
                "DELETE FROM entity_origins WHERE entity_id = ? AND origin = ?",
                ((i, origin) for i in held - data.entities.keys()),
            )
            self.conn.executemany(
                "INSERT INTO entity_origins VALUES (?, ?)",
                ((i, origin) for i in data.entities if i not in held),
            )
            self._write_relationships(
                r for i, r in data.relationships.items() if i not in before
            )
            # The same link may come back with other details: tracks, dates.
            self.conn.executemany(
                "UPDATE relationships SET attributes = ?, begin_date = ?, end_date = ? WHERE id = ?",
                (
                    (*details, i)
                    for i, r in data.relationships.items()
                    if i in before and _differ(details := _details(r), before[i])
                ),
            )
            self.conn.execute(
                "DELETE FROM entities WHERE id NOT IN (SELECT entity_id FROM entity_origins)"
            )
            known_elsewhere = {
                i for i, by in others.items() if by.keys() != {LISTENS_ORIGIN}
            }
            if origin != LISTENS_ORIGIN:
                known_elsewhere |= data.entities.keys()
            self._write_names(origin, data)
            self._call_by_strongest_name(collection.union(now_ours), known_elsewhere)
            self._sum_editions()
        return {
            "added": len(data.relationships.keys() - before.keys()),
            "removed": len(stale),
        }

    def _stored_row(self, identity: str) -> tuple[Any, ...] | None:
        return _tuples(
            self.conn,
            "SELECT id, entity_type, name, mbid, attributes FROM entities WHERE id = ?",
            (identity,),
        ).fetchone()

    def _write_only_heard(self, origin: str, data: GraphData) -> None:
        """Replace the marks on what only the answers about heard music say."""
        before = {
            (thing, name): credited
            for thing, name, credited in _tuples(
                self.conn,
                "SELECT thing, name, credited FROM only_heard WHERE origin = ?",
                (origin,),
            )
        }
        self.conn.executemany(
            "DELETE FROM only_heard WHERE origin = ? AND thing = ? AND name = ?",
            ((origin, *said) for said in before.keys() - data.heard.keys()),
        )
        self.conn.executemany(
            "INSERT OR REPLACE INTO only_heard VALUES (?, ?, ?, ?)",
            (
                (origin, *said, credited)
                for said, credited in data.heard.items()
                if before.get(said) != credited
            ),
        )

    def _write_names(self, origin: str, data: GraphData) -> None:
        """Replace the names `origin` gives."""
        before = {
            (entity, name): [rank, uses]
            for entity, name, rank, uses in _tuples(
                self.conn,
                "SELECT entity_id, name, rank, uses FROM entity_names WHERE origin = ?",
                (origin,),
            )
        }
        self.conn.executemany(
            "DELETE FROM entity_names WHERE origin = ? AND entity_id = ? AND name = ?",
            ((origin, *said) for said in before.keys() - data.names.keys()),
        )
        self.conn.executemany(
            "INSERT OR REPLACE INTO entity_names (entity_id, name, origin, rank, uses) "
            "SELECT ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM entities WHERE id = ?)",
            (
                (entity, name, origin, *counted, entity)
                for (entity, name), counted in data.names.items()
                if before.get((entity, name)) != counted
            ),
        )

    def _call_by_strongest_name(
        self, collection: AbstractSet[str], known_elsewhere: AbstractSet[str]
    ) -> None:
        """Give each entity the strongest of its names.

        `known_elsewhere` are the entities another origin than the listens holds.
        """
        # (what the listens say, what others say, what others say of the collection)
        said: dict[str, tuple[list[tuple[str, int, int]], ...]] = {}
        for entity, name, given_by, rank, uses, heard in _tuples(
            self.conn,
            "SELECT entity_id, name, origin, rank, uses, EXISTS (SELECT 1 FROM only_heard h "
            "WHERE h.origin = n.origin AND h.thing = n.entity_id AND h.name = n.name) "
            # Most entities bear the only name they ever had.
            "FROM entity_names n WHERE entity_id IN (SELECT o.entity_id FROM entity_names o "
            "JOIN entities e ON e.id = o.entity_id WHERE o.name != e.name)",
        ):
            listens, theirs, ours = said.setdefault(entity, ([], [], []))
            found = name, rank, uses
            if given_by == LISTENS_ORIGIN:
                listens.append(found)
                continue
            theirs.append(found)
            if not heard:
                ours.append(found)
        renamed = []
        for entity, (listens, theirs, ours) in said.items():
            # What is only heard names nobody of the collection, and the listens nobody
            # another origin knows.
            names = ours
            if entity not in collection:
                names = theirs or ours
                if entity not in known_elsewhere:
                    names = listens or names
            if names:
                strongest = _strongest(names)
                renamed.append((strongest, entity, strongest))
        self.conn.executemany(
            "UPDATE entities SET name = ? WHERE id = ? AND name != ?", renamed
        )

    def replace_listens(self, listens: dict[str, tuple[int, int, int]]) -> None:
        """Replace how much each album and artist was heard: listens, first and last time."""
        rows = [(entity, *found) for entity, found in sorted(listens.items())]
        with self.conn:
            stored = _tuples(
                self.conn,
                "SELECT * FROM entity_listens WHERE entity_id NOT GLOB ? ORDER BY rowid",
                (_GROUPS,),
            )
            if stored.fetchall() != rows:
                self.conn.execute(
                    "DELETE FROM entity_listens WHERE entity_id NOT GLOB ?", (_GROUPS,)
                )
                self.conn.executemany(
                    "INSERT INTO entity_listens VALUES (?, ?, ?, ?)", rows
                )
            self._sum_editions()

    def _sum_editions(self) -> None:
        """Give each release group the listens of its editions together.

        They follow from the rows of the albums and from the links `edition_of`: whatever
        writes either calls this in the same transaction.
        """
        rows = _tuples(
            self.conn,
            "SELECT e.release_group, SUM(l.listens), MIN(l.first_at), MAX(l.last_at) FROM "
            # DISTINCT: two links that say the same do not count an album twice.
            # CROSS JOIN: the groups are few, the links of all kinds are many.
            "(SELECT DISTINCT g.id AS release_group, r.source_id AS album "
            "FROM entities g CROSS JOIN relationships r ON r.target_id = g.id "
            "WHERE g.entity_type = ? AND r.relationship_type = ?) e "
            "JOIN entity_listens l ON l.entity_id = e.album GROUP BY e.release_group",
            (EntityType.RELEASE_GROUP.value, RelationshipType.EDITION_OF.value),
        )
        found = {row[0]: row for row in rows}
        stored = {
            row[0]: row
            for row in _tuples(
                self.conn,
                "SELECT * FROM entity_listens WHERE entity_id GLOB ?",
                (_GROUPS,),
            )
        }
        self.conn.executemany(
            "DELETE FROM entity_listens WHERE entity_id = ?",
            ((group,) for group in stored.keys() - found.keys()),
        )
        self.conn.executemany(
            "INSERT OR REPLACE INTO entity_listens VALUES (?, ?, ?, ?)",
            (row for group, row in found.items() if stored.get(group) != row),
        )

    def names(self, without: str | None = None) -> dict[str, set[str]]:
        """Every name recorded for each entity, leaving out what one origin says."""
        found: dict[str, set[str]] = {}
        for entity, name in self.conn.execute(
            "SELECT entity_id, name FROM entity_names WHERE origin IS NOT ?",
            (without,),
        ):
            found.setdefault(entity, set()).add(name)
        return found

    def unreferenced(self, origin: str) -> GraphData:
        """Links of `origin` that name no reference, with the entities they join.

        They were written straight into the graph: nothing kept can give them again.
        """
        data = GraphData()
        sources = self.conn.execute(
            "SELECT DISTINCT source_id FROM relationships "
            "WHERE origin = ? AND COALESCE(reference, '') = ''",
            (origin,),
        ).fetchall()
        for (source_id,) in sources:
            for rel in self.get_relationships(source_id):
                if rel.origin == origin and not rel.reference:
                    data.link(rel)
                    for end in (rel.source_id, rel.target_id):
                        entity = self.get_entity(end)
                        if entity:
                            data.add_entity(entity)
        self._export_names(origin, data)
        return data

    def _export_names(self, origin: str, data: GraphData) -> None:
        """Add to `data` the names `origin` gives to the entities it holds."""
        for entity, name, rank, uses in self.conn.execute(
            "SELECT entity_id, name, rank, uses FROM entity_names WHERE origin = ?",
            (origin,),
        ):
            if entity in data.entities:
                data.names[entity, name] = [rank, uses]

    def export_origins(self, excluded: Iterable[str]) -> dict[str, GraphData]:
        """Return the contribution of every origin not listed in `excluded`."""
        skipped = set(excluded)
        exported: dict[str, GraphData] = {}
        for origin, identifier in self.conn.execute(
            "SELECT origin, entity_id FROM entity_origins"
        ).fetchall():
            entity = None if origin in skipped else self.get_entity(identifier)
            if entity:
                exported.setdefault(origin, GraphData()).add_entity(entity)
        rows = self.conn.execute(
            "SELECT DISTINCT source_id, origin FROM relationships"
        ).fetchall()
        for source_id, origin in rows:
            if origin in skipped:
                continue
            data = exported.setdefault(origin, GraphData())
            for rel in self.get_relationships(source_id):
                if rel.origin == origin:
                    data.link(rel)
                    for end in (rel.source_id, rel.target_id):
                        entity = self.get_entity(end)
                        if entity:
                            data.add_entity(entity)
        for origin, data in exported.items():
            self._export_names(origin, data)
        return exported
