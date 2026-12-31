"""The graph of the library, a part at a time: thousands of notes at once are a cloud, no map.

It holds the albums the owner has, who made them, who recommended them, and what ties those
who did. Albums and artists come first. Who recommended is for the owner only: what an AI may
read is made without `friends`.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ..text import normalize_name, normalize_title
from .french import role
from .shelf import SAME

MOST = 60  # notes of one map
# How many of each kind come next to the one in the middle, in this order.
NEAR = {"album": 14, "artist": 10, "person": 10, "friend": 5, "genre": 5, "label": 4}
GIVEN = 40  # albums next to the one who recommended them
FOUND = 20  # answers to a search
TIES = ("member_of", "influenced_by", "taught_by", "collaborated_with")
# What makes an album without making its music.
ASIDE = (
    "art direction", "booklet editor", "cover art", "design", "design/illustration",
    "graphic design", "illustration", "legal representation", "liner notes", "mastering",
    "misc", "photography", "translator",
)  # fmt: skip
_AND = re.compile(
    r"\s*(?:,|;|&|/|\bfeat\.?|\bft\.?|\bwith\b|\bet\b|\band\b)\s*", re.IGNORECASE
)


@dataclass
class Note:
    id: str
    kind: str
    name: str
    says: str = ""
    listens: int = 0
    last_at: int = 0
    links: set[str] = field(default_factory=set)
    same: set[str] = field(default_factory=set)  # the other names of a person


class Atlas:
    def __init__(self, conn: sqlite3.Connection, friends: bool = True) -> None:
        self.notes: dict[str, Note] = {}
        self._songs: dict[tuple[str, str], set[str]] = defaultdict(set)
        self._artists: dict[str, set[str]] = defaultdict(set)
        roles: dict[str, Counter[str]] = defaultdict(Counter)
        albums = self._albums(conn)
        performers: set[str] = set()
        links: list[tuple[str, str]] = []
        self._made: dict[str, set[str]] = defaultdict(set)
        self._given: dict[str, set[str]] = defaultdict(set)
        for album, other, kind, does in conn.execute(
            "SELECT source_id, target_id, relationship_type, role FROM relationships "
            "WHERE source_id IN (SELECT entity_id FROM albums) AND relationship_type "
            "IN ('performed_by', 'contributor', 'has_genre', 'released_by', "
            "'recommended_by')"
        ):
            if kind == "recommended_by" and not friends:
                continue
            if kind == "contributor":
                if does in ASIDE:
                    continue
                roles[other][does] += 1
            elif kind == "performed_by":
                performers.add(other)
            (self._given if kind == "recommended_by" else self._made)[other].add(album)
            links.append((album, other))
        wanted = {other for _, other in links}
        for identity, kind, name in conn.execute(
            "SELECT id, entity_type, name FROM entities "
            "WHERE entity_type IN ('artist', 'person', 'genre', 'label')"
        ):
            # "[unknown]", "[no label]": nobody, and nothing.
            if identity in wanted and not name.startswith("["):
                if kind in ("artist", "person"):
                    kind = "artist" if identity in performers else "person"
                    if identity in self._given and identity not in self._made:
                        kind = "friend"
                self.notes[identity] = Note(identity, kind, name)
        for one, other in links:
            self._link(one, other)
        marks = ", ".join("?" * len(TIES))
        for one, other in conn.execute(
            "SELECT source_id, target_id FROM relationships "
            f"WHERE relationship_type IN ({marks}, 'subgenre_of')",
            TIES,
        ):
            self._link(one, other)
        for one, other in conn.execute(
            "SELECT source_id, target_id FROM relationships "
            "WHERE relationship_type = 'related_to' AND role IN (?, ?)",
            SAME,
        ):
            self._link(one, other)
            if one in self.notes and other in self.notes:
                self.notes[one].same.add(other)
                self.notes[other].same.add(one)
        for identity, listens, last_at in conn.execute(
            "SELECT entity_id, listens, last_at FROM entity_listens"
        ):
            if note := self.notes.get(identity):
                note.listens, note.last_at = listens, last_at
        for album in albums:
            by = [
                self.notes[i].name
                for i in self._given
                if album in self._given[i] and i in self.notes
            ]
            if by:
                self.notes[album].says += f"\nRecommandé par {', '.join(sorted(by))}"
        for note in self.notes.values():
            if note.kind != "album":
                note.says = self._says(note, roles[note.id])
            if note.kind in ("artist", "person"):
                self._artists[normalize_name(note.name)].add(note.id)

    def _albums(self, conn: sqlite3.Connection) -> set[str]:
        noted = {
            row[0]
            for row in conn.execute(
                "SELECT entity_id FROM entity_origins WHERE origin = 'note'"
            )
        }
        for identity, title, artist, date in conn.execute(
            "SELECT entity_id, title, artist_credit, release_date FROM albums "
            "WHERE entity_id IS NOT NULL ORDER BY id"
        ):
            says = f"Album {_of(artist)}" if artist else "Album"
            if re.match(r"\d{4}", str(date or "")):
                says += f", {str(date)[:4]}"
            if identity in noted:
                says += "\nDans vos notes"
            self.notes.setdefault(identity, Note(identity, "album", title, says))
        for title, artist, album in conn.execute(
            "SELECT t.title, coalesce(t.artist_credit, a.artist_credit, ''), a.entity_id "
            "FROM tracks t JOIN albums a ON a.id = t.album_id "
            "WHERE a.entity_id IS NOT NULL"
        ):
            for who in _people(artist):
                self._songs[who, normalize_title(title)].add(album)
        return set(self.notes)

    def _link(self, one: str, other: str) -> None:
        if one != other and one in self.notes and other in self.notes:
            self.notes[one].links.add(other)
            self.notes[other].links.add(one)

    def _says(self, note: Note, roles: Counter[str]) -> str:
        given = f"a recommandé {_albums(len(self._given.get(note.id, ())))}"
        if note.kind == "friend":
            return f"Vous {given}"
        count = len(self._made.get(note.id, ()))
        what = {"artist": "Artiste", "genre": "Genre", "label": "Label"}.get(note.kind)
        if what is None:
            does = [role(one) for one, _ in roles.most_common(4)]
            what = ", ".join(list(dict.fromkeys(filter(None, does)))[:2])
            what = what[:1].upper() + what[1:] or "Musique"
        says = f"{what}, {_albums(count)}" if count else what
        return f"{says}\nVous {given}" if note.id in self._given else says

    def middle(self) -> str:
        """Where to begin: the album heard last, else the one with the most links."""
        albums = [n for n in self.notes.values() if n.kind == "album"]
        if not albums:
            return ""
        return max(albums, key=lambda n: (n.last_at, len(n.links), n.id)).id

    def around(self, identity: str, most: int = MOST) -> list[Note]:
        """A note, what it is linked to, then what is tied to several of those."""
        if identity not in self.notes:
            return []
        chosen = [identity]
        near = [self.notes[other] for other in self.notes[identity].links]
        for kind, count in NEAR.items():
            some = sorted((n for n in near if n.kind == kind), key=_weight)
            if kind == "album" and self.notes[identity].kind == "friend":
                count = GIVEN
            chosen += [n.id for n in some[:count]]
        # A genre or a label leads everywhere: nothing is reached through them.
        through = [
            i for i in chosen[1:] if self.notes[i].kind not in ("genre", "label")
        ]
        ties: Counter[str] = Counter()
        for one in through:
            ties.update(self.notes[one].links - set(chosen))
        # Of each kind in turn: people are many more than all the rest.
        rows = [
            sorted(
                (i for i in ties if self.notes[i].kind == kind),
                key=lambda i: (-ties[i], _weight(self.notes[i])),
            )
            for kind in NEAR
        ]
        room = most - len(chosen)
        shares = (0.4, 0.3, 0.15, 0.05, 0.05, 0.05)
        for row, share in zip(rows, shares, strict=True):
            chosen += row[: round(room * share)]
        return [self.notes[i] for i in chosen]

    def find(self, typed: str) -> list[Note]:
        """The notes with all these words in their name, albums and artists first."""
        words, whole = _words(typed), normalize_name(typed)
        if not words:
            return []
        order = list(NEAR)
        found = []
        for note in self.notes.values():
            name, key = _words(note.name), normalize_name(note.name)
            if key.startswith(whole) or all(
                any(one.startswith(word) for one in name) for word in words
            ):
                found.append(
                    (key != whole, order.index(note.kind) > 1, _weight(note), note)
                )
        found.sort(key=lambda one: one[:3])
        return [one[3] for one in found[:FOUND]]

    def holding(self, tracks: Iterable[dict[str, Any]]) -> set[str]:
        """The albums and artists that are in a playlist, by the names of its tracks."""
        held: set[str] = set()
        for track in tracks:
            title = normalize_title(track.get("title") or "")
            for who in _people(track.get("artist") or ""):
                held |= self._artists.get(who, set())
                held |= self._songs.get((who, title), set())
        return held


def _words(name: str) -> list[str]:
    parts = re.split(r"[\s/-]+", name.strip())
    return [normalize_name(one) for one in parts if one]


def _albums(count: int) -> str:
    return f"{count} album{'s' if count > 1 else ''}"


def _of(name: str) -> str:
    vowel = normalize_name(name)[:1] in ("a", "e", "i", "o", "u")
    return f"d'{name}" if vowel else f"de {name}"


def _people(credit: str) -> set[str]:
    """Who a credit names: together, since "Simon & Garfunkel" are one, and each."""
    return {n for one in (credit, *_AND.split(credit)) if (n := normalize_name(one))}


def _weight(note: Note) -> tuple[int, int, str]:
    return -note.listens, -len(note.links), note.id
