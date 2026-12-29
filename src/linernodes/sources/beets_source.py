"""Read-only access to a beets library."""

import sqlite3
from collections import Counter
from collections.abc import Iterable, Iterator
from itertools import combinations
from os import fsdecode
from pathlib import Path
from typing import Any

from ..knowledge_graph.graph_db import (
    GraphData,
    NameRank,
    entity_id,
    make_relationship,
)
from ..knowledge_graph.models import (
    Album,
    Artist,
    EntityType,
    Genre,
    Label,
    RelationshipType,
)
from ..text import is_latin, normalize_name
from .base import LocalSource, SourceTrack, source_registry

ORIGIN = "beets"
_SEPARATOR = "\\\u2400"  # beets joins multiple values with a backslash and U+2400
_CREDITS = {
    "composers": "composer",
    "lyricists": "lyricist",
    "arrangers": "arranger",
    "remixers": "remixer",
}
_ITEM_COLUMNS = (
    "id", "album_id", "path", "title", "artist", "artists", "mb_artistid", "mb_artistids",
    "mb_trackid", "mb_releasetrackid", "track", "disc", "length", "genres", "year", "original_year",
    "bpm", "format", *_CREDITS,
)  # fmt: skip
_ALBUM_COLUMNS = (
    "id", "album", "albumartist", "albumartists", "mb_albumartistid", "mb_albumartistids",
    "mb_albumid", "mb_releasegroupid", "label", "genres", "year", "original_year", "country",
)  # fmt: skip


class BeetsSchemaError(RuntimeError):
    """The beets library does not have the expected columns."""


def split_values(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(_SEPARATOR) if part.strip()]


def _only_artist_id(item: sqlite3.Row) -> str | None:
    """The ID of the artist of a track, None when it is credited to several."""
    ids = split_values(item["mb_artistids"]) or [item["mb_artistid"]]
    return ids[0] or None if len(ids) == 1 else None


class BeetsSource(LocalSource):
    """The beets library: owned tracks, and the links its tags describe."""

    @property
    def source_type(self) -> str:
        return ORIGIN

    @property
    def library(self) -> Path:
        return Path(
            self.config.get("library", "~/.config/beets/library.db")
        ).expanduser()

    @property
    def directory(self) -> Path:
        """The music folder: recent beets versions store paths relative to it."""
        return Path(self.config.get("directory", "~/music")).expanduser().absolute()

    def is_available(self) -> bool:
        return self.library.is_file()

    def _rows(self, table: str, columns: tuple[str, ...]) -> list[sqlite3.Row]:
        conn = sqlite3.connect(f"{self.library.resolve().as_uri()}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            present = {
                row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
            }
            missing = [c for c in columns if c not in present]
            if missing:
                raise BeetsSchemaError(
                    f"{self.library}: table {table} lacks {', '.join(missing)}"
                )
            return conn.execute(
                f"SELECT {', '.join(columns)} FROM {table} ORDER BY id"
            ).fetchall()
        finally:
            conn.close()

    def get_track_stream_url(self, source_id: str) -> str | None:
        for track in self.scan_tracks():
            if track.source_id == source_id:
                return track.source_url
        return None

    def scan_tracks(self) -> Iterator[SourceTrack]:
        items = self._rows("items", _ITEM_COLUMNS)
        albums = {row["id"]: row for row in self._rows("albums", _ALBUM_COLUMNS)}
        shared = Counter(row["mb_releasetrackid"] for row in items)
        directory = self.directory
        for item in items:
            album: Any = albums.get(item["album_id"])
            path = fsdecode(item["path"])
            # Not every file has its own release-track ID, and duplicates share one.
            unique = (
                item["mb_releasetrackid"]
                if shared[item["mb_releasetrackid"]] == 1
                else ""
            )
            yield SourceTrack(
                title=item["title"] or Path(path).stem,
                source_type=ORIGIN,
                source_id=unique
                or path.encode("utf-8", "surrogateescape").decode("utf-8", "replace"),
                source_url=(directory / path).as_uri(),
                artist=item["artist"] or None,
                album=album["album"] if album else None,
                album_artist=album["albumartist"] if album else None,
                album_key=str(album["id"]) if album else None,
                album_mbid=(album["mb_albumid"] or None) if album else None,
                release_group_mbid=(album["mb_releasegroupid"] or None)
                if album
                else None,
                track_number=item["track"] or None,
                disc_number=item["disc"] or None,
                duration_ms=round((item["length"] or 0) * 1000) or None,
                genre="; ".join(split_values(item["genres"])) or None,
                year=item["original_year"] or item["year"] or None,
                bpm=round(item["bpm"]) if item["bpm"] else None,
                format=item["format"] or None,
                mbid=item["mb_trackid"] or None,
                artist_mbid=_only_artist_id(item),
            )

    def graph_data(self) -> GraphData:
        items = self._rows("items", _ITEM_COLUMNS)
        albums = self._rows("albums", _ALBUM_COLUMNS)
        data = GraphData()
        artists = _ArtistIndex(items, albums)

        def artist(name: str, mbid: str | None) -> str:
            name = artists.name(mbid) or name if mbid else name
            identity = entity_id(EntityType.ARTIST, name, mbid)
            return data.add_entity(
                Artist(id=identity, entity_type=EntityType.ARTIST, name=name, mbid=mbid)
            )

        def link(
            source: str,
            target: str,
            kind: RelationshipType,
            reference: str,
            role: str = "",
        ) -> None:
            if source != target:
                data.link(
                    make_relationship(source, target, kind, ORIGIN, reference, role)
                )

        releases: dict[int, str] = {}
        for row in albums:
            title = row["album"] or "Unknown Album"
            credit = row["albumartist"] or "Unknown Artist"
            mbid = row["mb_albumid"] or None
            identity = entity_id(EntityType.ALBUM, f"{credit} {title}", mbid)
            genres = split_values(row["genres"])
            year = row["original_year"] or row["year"]
            data.add_entity(
                Album(
                    id=identity,
                    entity_type=EntityType.ALBUM,
                    name=title,
                    mbid=mbid,
                    artist_credit=credit,
                    label=row["label"] or None,
                    country=row["country"] or None,
                    genres=genres,
                    metadata={"year": year} if year else {},
                )
            )
            releases[row["id"]] = identity
            for name, artist_mbid in artists.pairs(
                row, "albumartist", "mb_albumartist"
            ):
                link(
                    identity,
                    artist(name, artist_mbid),
                    RelationshipType.PERFORMED_BY,
                    identity,
                )
            for genre in genres:
                genre_id = entity_id(EntityType.GENRE, genre)
                data.add_entity(
                    Genre(id=genre_id, entity_type=EntityType.GENRE, name=genre)
                )
                link(identity, genre_id, RelationshipType.HAS_GENRE, identity)
            if row["label"]:
                label_id = entity_id(EntityType.LABEL, row["label"])
                data.add_entity(
                    Label(id=label_id, entity_type=EntityType.LABEL, name=row["label"])
                )
                link(identity, label_id, RelationshipType.RELEASED_BY, identity)

        for row in items:
            release = releases.get(row["album_id"])
            if release is None:
                continue
            performers = sorted(
                {artist(n, i) for n, i in artists.pairs(row, "artist", "mb_artist")}
            )
            for first, second in combinations(performers, 2):
                link(first, second, RelationshipType.COLLABORATED_WITH, release)
            for column, role in _CREDITS.items():
                # beets does not keep names and IDs aligned here, so only names are safe.
                for name in split_values(row[column]):
                    person = artist(name, artists.only_id(name))
                    link(release, person, RelationshipType.CONTRIBUTOR, release, role)
        for mbid, names in artists.names():
            identity = entity_id(EntityType.ARTIST, "", mbid)
            if identity in data.entities:
                usual = artists.name(mbid)
                for name, uses in names.items():
                    # A name in another script is kept, but a readable one comes first.
                    chosen = name == usual and is_latin(name)
                    rank = NameRank.LIBRARY if chosen else NameRank.ALSO
                    data.name(identity, name, rank, uses)
        return data


class _ArtistIndex:
    """Names known for each MusicBrainz artist, and the reverse."""

    def __init__(self, items: list[sqlite3.Row], albums: list[sqlite3.Row]) -> None:
        self._names: dict[str, Counter[str]] = {}
        self._ids: dict[str, set[str]] = {}
        for rows, name, mbid in (
            (items, "artist", "mb_artist"),
            (albums, "albumartist", "mb_albumartist"),
        ):
            for row in rows:
                for artist, identifier in self.pairs(row, name, mbid):
                    if identifier:
                        self._names.setdefault(identifier, Counter())[artist] += 1
                        self._ids.setdefault(normalize_name(artist), set()).add(
                            identifier
                        )

    def names(self) -> Iterable[tuple[str, Counter[str]]]:
        """Each artist ID with the names the library uses for it."""
        return self._names.items()

    def name(self, mbid: str) -> str | None:
        names = self._names.get(mbid)
        return min(names, key=lambda n: (-names[n], n)) if names else None

    def only_id(self, name: str) -> str | None:
        """The artist ID behind a name, when exactly one artist bears it.

        One wrong tag may give a name the ID of somebody else: when several IDs
        compete, only those mostly used with this name count.
        """
        key = normalize_name(name)
        found = self._ids.get(key, set())
        if len(found) > 1:
            found = {i for i in found if normalize_name(self.name(i) or "") == key}
        return next(iter(found)) if len(found) == 1 else None

    def pairs(
        self, row: sqlite3.Row, name: str, mbid: str
    ) -> list[tuple[str, str | None]]:
        names, ids = split_values(row[f"{name}s"]), split_values(row[f"{mbid}ids"])
        if names and len(names) == len(ids):
            return list(zip(names, ids, strict=True))
        credit = row[name] or ""
        if len(ids) <= 1:
            identifier = ids[0] if ids else row[f"{mbid}id"] or None
            return [(credit, identifier)] if credit else []
        # Several IDs for one joined credit: keep those named elsewhere.
        known = [(n, i) for i in ids if (n := self.name(i))]
        return list(known)


source_registry.register_source_class(ORIGIN, BeetsSource)
