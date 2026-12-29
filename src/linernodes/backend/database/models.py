"""
Database models for LinerNodes internal database.
Provides high-level interfaces to the SQLite database operations.
"""

from __future__ import annotations

import hashlib
import os
import pickle
import sqlite3
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ...knowledge_graph.graph_db import entity_id
from ...knowledge_graph.models import EntityType
from .database import LinerDatabase

if TYPE_CHECKING:
    from ...sources.base import SourceTrack

# To raise when `get_graph_data_bulk` shows something else: a graph kept in the cache by
# an earlier version is then read again.
GRAPH_CONTENT = 2


@dataclass
class Artist:
    """Artist entity model representing musicians, bands, and music creators.

    This class represents individual artists or groups with comprehensive metadata
    including biographical information, MusicBrainz integration, and database
    persistence capabilities.

    Attributes:
        name (str): Primary artist name as displayed
        id (Optional[int]): Database primary key, auto-assigned
        mbid (Optional[str]): MusicBrainz ID for canonical identification
        sort_name (Optional[str]): Name formatted for alphabetical sorting
        type (Optional[str]): Artist type (Person, Group, Orchestra, etc.)
        disambiguation (Optional[str]): Clarification for similar named artists
        begin_date (Optional[date]): Career start or birth date
        end_date (Optional[date]): Career end or death date
        country (Optional[str]): Country of origin or activity
        bio_summary (Optional[str]): Brief biographical description
        created_at (Optional[datetime]): Record creation timestamp
        updated_at (Optional[datetime]): Last modification timestamp

    Example:
        >>> artist = Artist(
        ...     name="Miles Davis",
        ...     sort_name="Davis, Miles",
        ...     type="Person",
        ...     country="US",
        ...     begin_date=date(1926, 5, 26),
        ...     end_date=date(1991, 9, 28)
        ... )
        >>> artist_id = artist.save(database)
    """

    name: str
    id: int | None = None
    mbid: str | None = None
    sort_name: str | None = None
    type: str | None = None  # Person, Group, Orchestra, etc.
    disambiguation: str | None = None
    begin_date: date | None = None
    end_date: date | None = None
    country: str | None = None
    bio_summary: str | None = None
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)

    def save(self, db: LinerDatabase) -> int:
        data = {
            k: v
            for k, v in asdict(self).items()
            if k not in ["id", "created_at", "updated_at"] and v is not None
        }
        self.id = db.add_artist(**data)
        return self.id


@dataclass
class Album:
    title: str
    id: int | None = None
    mbid: str | None = None  # MusicBrainz release, shared by several owned copies
    copy_key: str | None = None
    entity_id: str | None = None
    release_group_mbid: str | None = None
    artist_credit: str | None = None
    release_date: date | None = None
    release_date_precision: str | None = None
    type: str | None = None
    status: str | None = None
    barcode: str | None = None
    total_tracks: int | None = None
    total_discs: int | None = None
    cover_art_url: str | None = None
    cover_art_local_path: str | None = None
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    actual_track_count: int | None = None
    total_duration_ms: int | None = None
    artists: list[str] = field(default_factory=list)

    def save(self, db: LinerDatabase) -> int:
        data = {
            k: v
            for k, v in asdict(self).items()
            if k
            not in [
                "id",
                "created_at",
                "updated_at",
                "actual_track_count",
                "total_duration_ms",
                "artists",
            ]
            and v is not None
        }
        self.id = db.add_album(**data)
        return self.id


@dataclass
class Track:
    title: str
    album_id: int
    id: int | None = None
    mbid: str | None = None
    artist_credit: str | None = None
    track_number: int | None = None
    disc_number: int | None = None
    duration_ms: int | None = None
    isrc: str | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    file_format: str | None = None
    genre: str | None = None
    year: int | None = None
    bpm: int | None = None
    key_signature: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    # Computed fields from joins
    album_title: str | None = None
    release_date: date | None = None
    available_sources: str | None = None
    source_count: int | None = None

    def save(self, db: LinerDatabase) -> int:
        """Save track to database."""
        data = {
            k: v
            for k, v in asdict(self).items()
            if k
            not in [
                "id",
                "created_at",
                "updated_at",
                "album_title",
                "release_date",
                "available_sources",
                "source_count",
            ]
            and v is not None
        }
        self.id = db.add_track(**data)
        return self.id

    @property
    def duration_formatted(self) -> str:
        """Format duration as MM:SS."""
        if not self.duration_ms:
            return "0:00"
        minutes, seconds = divmod(self.duration_ms // 1000, 60)
        return f"{minutes}:{seconds:02d}"


@dataclass
class Source:
    """Source reference model."""

    track_id: int
    source_type: str  # local, spotify, s3, google_drive, etc.
    source_id: str  # file path, URI, etc.
    id: int | None = None
    source_url: str | None = None
    source_metadata: dict[str, Any] | None = field(default_factory=dict)
    quality: str | None = None
    availability: str = "available"
    last_verified: datetime | None = None
    created_at: datetime = field(default_factory=datetime.now)

    def save(self, db: LinerDatabase) -> int:
        data = {
            k: v
            for k, v in asdict(self).items()
            if k not in ["id", "created_at"] and v is not None
        }
        self.id = db.add_source(**data)
        return self.id

    @property
    def is_local(self) -> bool:
        """Check if this is a local file source."""
        return self.source_type == "local"

    @property
    def file_path(self) -> Path | None:
        """Get file path for local sources."""
        if self.is_local:
            return Path(self.source_id)
        return None


class DatabaseManager:
    """High-level database management interface."""

    def __init__(self, db_path: Path | None = None):
        self.db = LinerDatabase(db_path)
        # Register automatic cache invalidation on data changes
        self.db.register_cache_invalidation_callback(self.invalidate_graph_cache)

    def search_music(self, query: str, limit: int = 50) -> list[Track]:
        """Search for tracks across the database."""
        results = self.db.search_tracks(query, limit)
        tracks = []
        for result in results:
            # Ensure album_id is provided, default to 0 if missing
            if "album_id" not in result:
                result["album_id"] = 0
            tracks.append(Track(**result))
        return tracks

    def get_all_albums(self, limit: int = 100) -> list[Album]:
        """Get all albums with metadata."""
        results = self.db.get_albums(limit)
        return [Album(**result) for result in results]

    def get_unique_artists(self, limit: int = 100) -> list[str]:
        """Get unique artist names from the database."""
        with self.db.connection() as conn:
            cursor = conn.execute(
                """
                SELECT DISTINCT artist_credit 
                FROM tracks 
                WHERE artist_credit IS NOT NULL 
                ORDER BY artist_credit 
                LIMIT ?
            """,
                (limit,),
            )
            return [row[0] for row in cursor.fetchall()]

    def get_track_by_id(self, track_id: int) -> Track | None:
        """Get a specific track by ID."""
        with self.db.connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM track_details WHERE id = ?", (track_id,)
            )
            result = cursor.fetchone()
            return Track(**dict(result)) if result else None

    def get_album_tracks(self, album_id: int) -> list[Track]:
        """Get all tracks for an album."""
        with self.db.connection() as conn:
            cursor = conn.execute(
                """SELECT * FROM track_details WHERE id IN 
                   (SELECT id FROM tracks WHERE album_id = ?)
                   ORDER BY disc_number, track_number""",
                (album_id,),
            )
            return [Track(**dict(row)) for row in cursor.fetchall()]

    def get_track_sources(self, track_id: int) -> list[Source]:
        """Get all sources for a track."""
        results = self.db.get_track_sources(track_id)
        return [Source(**result) for result in results]

    def get_graph_data_bulk(self, limit: int = 5000) -> dict:
        """Get bulk graph data in single query - optimized for graph building."""
        with self.db.connection() as conn:
            # Single query to get all relationships using smart sampling
            cursor = conn.execute(
                """
                SELECT * FROM graph_relationships
                -- A release group repeats its albums: drawn, it would look like one more.
                WHERE relationship_type != 'edition_of'
                ORDER BY weight DESC, relationship_type, source_name
                LIMIT ?
            """,
                (limit,),
            )

            relationships = [dict(row) for row in cursor.fetchall()]

            # Extract unique nodes and edges efficiently
            nodes = {}
            edges = []

            for rel in relationships:
                # Add source node
                if rel["source_id"] not in nodes:
                    nodes[rel["source_id"]] = {
                        "id": rel["source_id"],
                        "name": rel["source_name"][:50],  # Truncate for performance
                        "type": rel["source_type"],
                    }

                # Add target node
                if rel["target_id"] not in nodes:
                    nodes[rel["target_id"]] = {
                        "id": rel["target_id"],
                        "name": rel["target_name"][:50],  # Truncate for performance
                        "type": rel["target_type"],
                    }

                # Add edge
                edges.append(
                    {
                        "source": rel["source_id"],
                        "target": rel["target_id"],
                        "type": rel["relationship_type"],
                    }
                )

            return {
                "nodes": list(nodes.values()),
                "edges": edges,
                "stats": {
                    "node_count": len(nodes),
                    "edge_count": len(edges),
                    "relationship_count": len(relationships),
                },
            }

    def get_relationships_batch(
        self, node_types: list[str] | None = None, limit: int = 10000
    ) -> list[dict]:
        """Get relationships in batch for specific node types."""
        with self.db.connection() as conn:
            if node_types:
                placeholders = ",".join(["?" for _ in node_types])
                query = f"""
                    SELECT * FROM graph_relationships 
                    WHERE source_type IN ({placeholders}) OR target_type IN ({placeholders})
                    ORDER BY relationship_type
                    LIMIT ?
                """
                params = node_types + node_types + [limit]
            else:
                query = """
                    SELECT * FROM graph_relationships 
                    ORDER BY relationship_type
                    LIMIT ?
                """
                params = [limit]

            cursor = conn.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def get_graph_cache_path(self) -> Path:
        """Get path for persistent graph cache."""
        cache_dir = Path.home() / ".cache" / "linernodes"
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir / "graph_cache.pkl"

    def get_database_fingerprint(self) -> str:
        """Get fingerprint of database state for cache invalidation."""
        with self.db.connection() as conn:
            # Get row counts for key tables
            tables_info = []
            for table in ["albums", "tracks", "entities", "relationships"]:
                try:
                    count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    tables_info.append((table, count))
                except Exception:
                    tables_info.append((table, 0))

            # Add database file modification time
            db_stat = os.stat(self.db.db_path)
            fingerprint_data = {
                "shows": GRAPH_CONTENT,
                "path": str(self.db.db_path),
                "tables": dict(tables_info),
                "db_mtime": db_stat.st_mtime,
                "db_size": db_stat.st_size,
            }

            return hashlib.md5(str(fingerprint_data).encode()).hexdigest()

    def get_cached_graph_data(self, max_nodes: int = 5000) -> dict | None:
        """Get pre-computed graph data from persistent cache."""
        cache_path = self.get_graph_cache_path()

        if not cache_path.exists():
            return None

        try:
            with open(cache_path, "rb") as f:
                cached = pickle.load(f)

            # Check if cache is still valid
            current_fingerprint = self.get_database_fingerprint()
            if cached.get("fingerprint") != current_fingerprint:
                return None  # Cache is stale

            # Check if cached data has enough nodes
            if cached.get("max_nodes", 0) < max_nodes:
                return None  # Need more nodes

            return cached.get("data")

        except Exception:
            # Cache corrupted, remove it
            cache_path.unlink(missing_ok=True)
            return None

    def cache_graph_data(self, data: dict, max_nodes: int):
        """Store graph data in persistent cache."""
        cache_path = self.get_graph_cache_path()

        cached = {
            "data": data,
            "fingerprint": self.get_database_fingerprint(),
            "max_nodes": max_nodes,
            "created_at": datetime.now().isoformat(),
        }

        try:
            with open(cache_path, "wb") as f:
                pickle.dump(cached, f)
        except Exception as e:
            print(f"Warning: Could not cache graph data: {e}")

    def invalidate_graph_cache(self):
        """Invalidate the persistent graph cache."""
        cache_path = self.get_graph_cache_path()
        cache_path.unlink(missing_ok=True)

    def get_graph_data_bulk_cached(self, limit: int = 5000) -> dict:
        """Get bulk graph data with persistent caching."""
        # Try to get from cache first
        cached_data = self.get_cached_graph_data(limit)
        if cached_data:
            return cached_data

        # Cache miss - compute and store
        data = self.get_graph_data_bulk(limit)
        self.cache_graph_data(data, limit)

        return data

    def find_or_create_artist(self, name: str, mbid: str | None = None) -> Artist:
        """Find existing artist or create new one."""
        with self.db.connection() as conn:
            # Try to find by MBID first
            if mbid:
                cursor = conn.execute("SELECT * FROM artists WHERE mbid = ?", (mbid,))
                result = cursor.fetchone()
                if result:
                    return Artist(**dict(result))

            # Try to find by name
            cursor = conn.execute("SELECT * FROM artists WHERE name = ?", (name,))
            result = cursor.fetchone()
            if result:
                return Artist(**dict(result))

            # Create new artist
            artist = Artist(name=name, mbid=mbid)
            artist.save(self.db)
            return artist

    def find_or_create_album(
        self, title: str, artist_credit: str = "Unknown Artist", mbid: str | None = None
    ) -> Album:
        """Find existing album or create new one."""
        # Ensure we have a valid title
        if not title or title.strip() == "":
            title = "Unknown Album"

        with self.db.connection() as conn:
            # Try to find by MBID first
            if mbid:
                cursor = conn.execute("SELECT * FROM albums WHERE mbid = ?", (mbid,))
                result = cursor.fetchone()
                if result:
                    return Album(**dict(result))

            # Try to find by title and artist
            cursor = conn.execute(
                "SELECT * FROM albums WHERE title = ? AND artist_credit = ?",
                (title, artist_credit),
            )
            result = cursor.fetchone()
            if result:
                return Album(**dict(result))

            # Create new album
            album = Album(title=title, artist_credit=artist_credit, mbid=mbid)
            album.save(self.db)
            return album

    def sync_source_tracks(
        self, source_type: str, tracks: Iterable[SourceTrack]
    ) -> dict[str, int]:
        """Make the library match what a source currently holds, in one transaction.

        New tracks are added, changed ones updated, and missing ones removed: this
        database is a copy, the source is the reference.
        """
        counts = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0}
        with self.db.connection() as conn:
            known = {
                row["source_id"]: row
                for row in conn.execute(
                    """SELECT s.source_id, s.availability, s.track_id, s.source_url,
                              t.title, t.artist_credit, t.album_id, t.track_number, t.disc_number,
                              t.duration_ms, t.genre, t.year, t.bpm, t.file_format, t.mbid,
                              t.artist_mbid
                       FROM sources s JOIN tracks t ON t.id = s.track_id
                       WHERE s.source_type = ?""",
                    (source_type,),
                )
            }
            albums: dict[str, int] = {}
            seen: set[str] = set()
            for track in tracks:
                if track.source_id in seen:
                    continue
                seen.add(track.source_id)
                values = {
                    "title": track.title,
                    "artist_credit": track.artist,
                    "album_id": self._sync_album(conn, source_type, track, albums),
                    "track_number": track.track_number,
                    "disc_number": track.disc_number or 1,
                    "duration_ms": track.duration_ms,
                    "genre": track.genre,
                    "year": track.year,
                    "bpm": track.bpm,
                    "file_format": track.format,
                    "mbid": track.mbid,
                    "artist_mbid": track.artist_mbid,
                }
                row = known.get(track.source_id)
                if row is None:
                    cursor = conn.execute(
                        f"INSERT INTO tracks ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                        tuple(values.values()),
                    )
                    conn.execute(
                        "INSERT INTO sources (track_id, source_type, source_id, source_url) VALUES (?, ?, ?, ?)",
                        (
                            cursor.lastrowid,
                            source_type,
                            track.source_id,
                            track.source_url,
                        ),
                    )
                    counts["added"] += 1
                elif (
                    row["availability"] == "available"
                    and row["source_url"] == track.source_url
                    and all(row[k] == v for k, v in values.items())
                ):
                    counts["unchanged"] += 1
                else:
                    conn.execute(
                        f"UPDATE tracks SET {', '.join(f'{k} = ?' for k in values)}, "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (*values.values(), row["track_id"]),
                    )
                    conn.execute(
                        "UPDATE sources SET availability = 'available', source_url = ? "
                        "WHERE source_type = ? AND source_id = ?",
                        (track.source_url, source_type, track.source_id),
                    )
                    counts["updated"] += 1
            gone = [(row["track_id"],) for key, row in known.items() if key not in seen]
            conn.executemany("DELETE FROM tracks WHERE id = ?", gone)
            # Sources reuse the numbers of deleted albums: an empty album must not linger.
            conn.execute(
                "DELETE FROM albums WHERE copy_key IS NOT NULL "
                "AND id NOT IN (SELECT album_id FROM tracks WHERE album_id IS NOT NULL)"
            )
            counts["removed"] = len(gone)
        self.invalidate_graph_cache()
        return counts

    def _sync_album(
        self,
        conn: sqlite3.Connection,
        source_type: str,
        track: SourceTrack,
        cache: dict[str, int],
    ) -> int:
        title = (track.album or "").strip() or "Unknown Album"
        artist = track.album_artist or track.artist or "Unknown Artist"
        key = f"{source_type}:{track.album_key or f'{artist}/{title}'}"
        if key not in cache:
            identity = entity_id(
                EntityType.ALBUM, f"{artist} {title}", track.album_mbid
            )
            values = (
                title,
                artist,
                track.album_mbid,
                identity,
                track.release_group_mbid,
            )
            row = conn.execute(
                "SELECT id, title, artist_credit, mbid, entity_id, release_group_mbid "
                "FROM albums WHERE copy_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                cursor = conn.execute(
                    "INSERT INTO albums (title, artist_credit, mbid, entity_id, release_group_mbid, copy_key) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (*values, key),
                )
                cache[key] = cursor.lastrowid or 0
            else:
                if tuple(row)[1:] != values:
                    conn.execute(
                        "UPDATE albums SET title = ?, artist_credit = ?, mbid = ?, entity_id = ?, "
                        "release_group_mbid = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (*values, row["id"]),
                    )
                cache[key] = row["id"]
        return cache[key]

    def get_stats(self) -> dict[str, Any]:
        stats: dict[str, Any] = dict(self.db.get_database_stats())

        if stats.get("tracks", 0) > 0:
            stats["coverage_percent"] = (
                stats.get("available_tracks", 0) / stats["tracks"]
            ) * 100
        else:
            stats["coverage_percent"] = 0.0

        return stats

    def vacuum_and_optimize(self):
        """Optimize database performance."""
        self.db.vacuum_database()
