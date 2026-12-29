"""
Internal SQLite database manager for LinerNodes.
Serves as the authoritative source of truth for music metadata across all sources.
"""

import json
import logging
import os
import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ...knowledge_graph.graph_db import GRAPH_SCHEMA, LATER_TABLES


# XDG fallback without external dependency
def xdg_data_home():
    """Get XDG data home directory with fallback."""
    return os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))


logger = logging.getLogger(__name__)


def default_db_path() -> Path:
    return Path(xdg_data_home()) / "linernodes" / "music.db"


SCHEMA_VERSION = 2

# Tables of older versions holding what the user entered. Never discarded.
USER_TABLES = (
    "playback_history",
    "track_ratings",
    "playlists",
    "playlist_tracks",
    "tags",
    "track_tags",
)


class SchemaMismatchError(RuntimeError):
    """The database was written by another version of LinerNodes."""


class LinerDatabase:
    """Internal SQLite database for music metadata and relationships."""

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        # callbacks that invalidate higher-level caches when data mutates
        self._cache_invalidation_callbacks: list[Callable[[], None]] = []
        self._ensure_database()

    def register_cache_invalidation_callback(
        self, callback: Callable[[], None]
    ) -> None:
        """Register a callback to be called when data changes."""
        self._cache_invalidation_callbacks.append(callback)

    def _invalidate_caches(self):
        """Call all registered cache invalidation callbacks."""
        for callback in self._cache_invalidation_callbacks:
            try:
                callback()
            except Exception as e:
                logger.warning(f"Cache invalidation callback failed: {e}")

    def _ensure_database(self):
        """Create the schema, or refuse a database written by another version."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA_VERSION:
                self._add_what_is_new(conn)
                return
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1"
            ).fetchone():
                raise SchemaMismatchError(
                    f"{self.db_path} uses schema {version}, this version needs {SCHEMA_VERSION}. "
                    "Run: linernodes database rebuild"
                )
            conn.executescript(GRAPH_SCHEMA)
            self._create_tables(conn)
            self._create_indexes(conn)
            self._create_views(conn)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _add_what_is_new(self, conn: sqlite3.Connection) -> None:
        """Give a file made by an earlier step what it lacks. The next sync fills it."""
        for table in LATER_TABLES:
            conn.execute(table)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(tracks)")}
        if "artist_mbid" not in columns:
            conn.execute("ALTER TABLE tracks ADD COLUMN artist_mbid TEXT")

    @contextmanager
    def connection(self):
        """Context manager for database connections."""
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row  # Enable dict-like access
        conn.execute("PRAGMA foreign_keys = ON")  # Enable foreign key constraints
        conn.execute(
            "PRAGMA journal_mode = WAL"
        )  # Enable WAL mode for concurrent access
        conn.execute(
            "PRAGMA synchronous = NORMAL"
        )  # Faster writes while maintaining safety
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _create_tables(self, conn: sqlite3.Connection):
        """Create all database tables."""

        # Artists table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS artists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mbid TEXT UNIQUE,
                name TEXT NOT NULL,
                sort_name TEXT,
                type TEXT,
                disambiguation TEXT,
                begin_date DATE,
                end_date DATE,
                country TEXT,
                bio_summary TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Albums table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS albums (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                copy_key TEXT UNIQUE,  -- one row per owned copy of a release
                entity_id TEXT,  -- release in the graph
                mbid TEXT,
                release_group_mbid TEXT,
                title TEXT NOT NULL,
                artist_credit TEXT,
                release_date DATE,
                release_date_precision TEXT,
                type TEXT,
                status TEXT,
                barcode TEXT,
                total_tracks INTEGER,
                total_discs INTEGER DEFAULT 1,
                cover_art_url TEXT,
                cover_art_local_path TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Tracks table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mbid TEXT,  -- recording, shared by every album it appears on
                title TEXT NOT NULL,
                artist_credit TEXT,
                album_id INTEGER,
                track_number INTEGER,
                disc_number INTEGER DEFAULT 1,
                duration_ms INTEGER,
                isrc TEXT,
                bitrate INTEGER,
                sample_rate INTEGER,
                file_format TEXT,
                genre TEXT,
                year INTEGER,
                bpm INTEGER,
                key_signature TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                artist_mbid TEXT,  -- when the track is credited to one artist
                FOREIGN KEY (album_id) REFERENCES albums(id) ON DELETE CASCADE
            )
        """)

        # Sources table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track_id INTEGER NOT NULL,
                source_type TEXT NOT NULL,
                source_id TEXT NOT NULL,
                source_url TEXT,
                source_metadata TEXT,  -- JSON as TEXT
                quality TEXT,
                availability TEXT DEFAULT 'available',
                last_verified TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE,
                UNIQUE(source_type, source_id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS listen_tracks (
                recording_msid TEXT NOT NULL,
                track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
                PRIMARY KEY (recording_msid, track_id)
            ) WITHOUT ROWID
        """)

        # System tables
        conn.execute("""
            CREATE TABLE IF NOT EXISTS musicbrainz_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity_type TEXT NOT NULL,
                mbid TEXT NOT NULL,
                data TEXT NOT NULL,  -- JSON as TEXT
                cached_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP,
                UNIQUE(entity_type, mbid)
            )
        """)

    def _create_indexes(self, conn: sqlite3.Connection):
        """Create performance indexes."""
        indexes = [
            # Primary search indexes
            "CREATE INDEX IF NOT EXISTS idx_artists_name ON artists(name)",
            "CREATE INDEX IF NOT EXISTS idx_albums_title ON albums(title)",
            "CREATE INDEX IF NOT EXISTS idx_albums_artist_credit ON albums(artist_credit)",
            "CREATE INDEX IF NOT EXISTS idx_tracks_title ON tracks(title)",
            "CREATE INDEX IF NOT EXISTS idx_tracks_album ON tracks(album_id)",
            "CREATE INDEX IF NOT EXISTS idx_tracks_artist_credit ON tracks(artist_credit)",
            # MusicBrainz ID indexes
            "CREATE INDEX IF NOT EXISTS idx_artists_mbid ON artists(mbid)",
            "CREATE INDEX IF NOT EXISTS idx_albums_mbid ON albums(mbid)",
            "CREATE INDEX IF NOT EXISTS idx_tracks_mbid ON tracks(mbid)",
            # Source lookup indexes
            "CREATE INDEX IF NOT EXISTS idx_sources_track ON sources(track_id)",
            "CREATE INDEX IF NOT EXISTS idx_sources_type ON sources(source_type)",
            "CREATE INDEX IF NOT EXISTS idx_sources_availability ON sources(availability)",
        ]

        for index in indexes:
            conn.execute(index)

    def _create_views(self, conn: sqlite3.Connection):
        """Create useful views for common queries."""

        # Complete track information view
        conn.execute("""
            CREATE VIEW IF NOT EXISTS track_details AS
            SELECT 
                t.id,
                t.title,
                t.artist_credit,
                t.album_id,
                a.title as album_title,
                a.release_date,
                t.track_number,
                t.disc_number,
                t.duration_ms,
                t.genre,
                t.year,
                GROUP_CONCAT(s.source_type) as available_sources,
                COUNT(s.id) as source_count
            FROM tracks t
            LEFT JOIN albums a ON t.album_id = a.id
            LEFT JOIN sources s ON t.id = s.track_id AND s.availability = 'available'
            GROUP BY t.id
        """)

        # Album with tracks view
        conn.execute("""
            CREATE VIEW IF NOT EXISTS album_details AS
            SELECT 
                a.*,
                COUNT(t.id) as actual_track_count,
                SUM(t.duration_ms) as total_duration_ms
            FROM albums a
            LEFT JOIN tracks t ON a.id = t.album_id
            GROUP BY a.id
        """)

        # Typed links first, then tracks, so that a limited graph keeps the links.
        conn.execute("""
            CREATE VIEW IF NOT EXISTS graph_relationships AS
            SELECT
                source.entity_type as source_type,
                source.id as source_id,
                source.name as source_name,
                target.entity_type as target_type,
                target.id as target_id,
                target.name as target_name,
                r.relationship_type as relationship_type,
                2 as weight
            FROM relationships r
            JOIN entities source ON source.id = r.source_id
            JOIN entities target ON target.id = r.target_id
            GROUP BY r.source_id, r.target_id, r.relationship_type

            UNION ALL

            SELECT
                'track', 'track:' || t.id, t.title,
                'album', COALESCE(a.entity_id, 'album:' || a.id), a.title,
                'belongs_to', 1
            FROM tracks t
            JOIN albums a ON t.album_id = a.id
        """)

    # CRUD operations for core entities

    def add_artist(self, name: str, **kwargs) -> int:
        """Add an artist to the database."""
        with self.connection() as conn:
            cursor = conn.execute(
                """INSERT INTO artists (name, sort_name, type, disambiguation,
                   begin_date, end_date, country, bio_summary, mbid)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    name,
                    kwargs.get("sort_name"),
                    kwargs.get("type"),
                    kwargs.get("disambiguation"),
                    kwargs.get("begin_date"),
                    kwargs.get("end_date"),
                    kwargs.get("country"),
                    kwargs.get("bio_summary"),
                    kwargs.get("mbid"),
                ),
            )
            self._invalidate_caches()
            return cursor.lastrowid or 0

    def add_album(self, title: str, **kwargs) -> int:
        """Add an album to the database."""
        with self.connection() as conn:
            cursor = conn.execute(
                """INSERT INTO albums (title, artist_credit, release_date,
                   release_date_precision, type, status, barcode, total_tracks,
                   total_discs, cover_art_url, cover_art_local_path, mbid,
                   copy_key, entity_id, release_group_mbid)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    title,
                    kwargs.get("artist_credit"),
                    kwargs.get("release_date"),
                    kwargs.get("release_date_precision"),
                    kwargs.get("type"),
                    kwargs.get("status"),
                    kwargs.get("barcode"),
                    kwargs.get("total_tracks"),
                    kwargs.get("total_discs", 1),
                    kwargs.get("cover_art_url"),
                    kwargs.get("cover_art_local_path"),
                    kwargs.get("mbid"),
                    kwargs.get("copy_key"),
                    kwargs.get("entity_id"),
                    kwargs.get("release_group_mbid"),
                ),
            )
            self._invalidate_caches()
            return cursor.lastrowid or 0

    def add_track(self, title: str, album_id: int, **kwargs) -> int:
        """Add a track to the database."""
        with self.connection() as conn:
            cursor = conn.execute(
                """INSERT INTO tracks (title, artist_credit, album_id, track_number,
                   disc_number, duration_ms, isrc, bitrate, sample_rate, file_format,
                   genre, year, bpm, key_signature, mbid)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    title,
                    kwargs.get("artist_credit"),
                    album_id,
                    kwargs.get("track_number"),
                    kwargs.get("disc_number", 1),
                    kwargs.get("duration_ms"),
                    kwargs.get("isrc"),
                    kwargs.get("bitrate"),
                    kwargs.get("sample_rate"),
                    kwargs.get("file_format"),
                    kwargs.get("genre"),
                    kwargs.get("year"),
                    kwargs.get("bpm"),
                    kwargs.get("key_signature"),
                    kwargs.get("mbid"),
                ),
            )
            self._invalidate_caches()
            return cursor.lastrowid or 0

    def add_source(
        self, track_id: int, source_type: str, source_id: str, **kwargs
    ) -> int:
        """Add a source reference for a track."""
        with self.connection() as conn:
            metadata_json = json.dumps(kwargs.get("source_metadata", {}))
            cursor = conn.execute(
                """INSERT OR REPLACE INTO sources
                   (track_id, source_type, source_id, source_url, source_metadata,
                    quality, availability, last_verified)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    track_id,
                    source_type,
                    source_id,
                    kwargs.get("source_url"),
                    metadata_json,
                    kwargs.get("quality"),
                    kwargs.get("availability", "available"),
                    kwargs.get("last_verified"),
                ),
            )
            self._invalidate_caches()
            return cursor.lastrowid or 0

    # Search and query methods

    def search_tracks(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        """Search tracks by title, artist, or album."""
        with self.connection() as conn:
            cursor = conn.execute(
                """SELECT * FROM track_details 
                   WHERE title LIKE ? OR artist_credit LIKE ? OR album_title LIKE ?
                   ORDER BY title LIMIT ?""",
                (f"%{query}%", f"%{query}%", f"%{query}%", limit),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_albums(self, limit: int = 100) -> list[dict[str, Any]]:
        """Get all albums with details."""
        with self.connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM album_details ORDER BY title LIMIT ?", (limit,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_track_sources(self, track_id: int) -> list[dict[str, Any]]:
        """Get all sources for a specific track."""
        with self.connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM sources WHERE track_id = ? AND availability = 'available'",
                (track_id,),
            )
            sources = []
            for row in cursor.fetchall():
                source = dict(row)
                # Parse JSON metadata
                if source["source_metadata"]:
                    try:
                        source["source_metadata"] = json.loads(
                            source["source_metadata"]
                        )
                    except json.JSONDecodeError:
                        source["source_metadata"] = {}
                sources.append(source)
            return sources

    def get_database_stats(self) -> dict[str, int]:
        """Get database statistics."""
        with self.connection() as conn:
            stats = {}

            # Count each table
            tables = ["albums", "tracks", "sources", "relationships"]
            for table in tables:
                cursor = conn.execute(f"SELECT COUNT(*) FROM {table}")
                stats[table] = cursor.fetchone()[0]

            cursor = conn.execute(
                "SELECT COUNT(*) FROM entities WHERE entity_type IN ('artist', 'person')"
            )
            stats["artists"] = cursor.fetchone()[0]

            # Available tracks (with sources)
            cursor = conn.execute(
                "SELECT COUNT(DISTINCT track_id) FROM sources WHERE availability = 'available'"
            )
            stats["available_tracks"] = cursor.fetchone()[0]

            return stats

    def vacuum_database(self):
        """Optimize database performance."""
        with self.connection() as conn:
            conn.execute("VACUUM")
            conn.execute("ANALYZE")
