"""Append-only storage of listens, in its own database."""

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Self

from ..backend.database.database import default_db_path
from .base import Listen

# Numbered steps that only add: this file can never be rebuilt.
MIGRATIONS = (
    """
    CREATE TABLE listens (
        id INTEGER PRIMARY KEY,
        account TEXT NOT NULL,
        listened_at INTEGER NOT NULL,
        recording_msid TEXT NOT NULL,
        artist TEXT NOT NULL,
        title TEXT NOT NULL,
        release TEXT,
        recording_mbid TEXT,
        raw TEXT NOT NULL,
        UNIQUE (account, listened_at, recording_msid)
    );
    CREATE INDEX idx_listens_time ON listens(listened_at);
    CREATE INDEX idx_listens_msid ON listens(recording_msid);
    CREATE TRIGGER listens_are_kept BEFORE DELETE ON listens
    BEGIN SELECT RAISE(ABORT, 'listens are never deleted'); END;
    CREATE TABLE sync_state (
        account TEXT NOT NULL,
        key TEXT NOT NULL,
        value INTEGER,
        PRIMARY KEY (account, key)
    ) WITHOUT ROWID;
    """,
)


def default_history_path() -> Path:
    return default_db_path().with_name("history.db")


class HistoryStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_history_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        try:
            self._migrate()
        except BaseException:
            self.conn.close()
            raise

    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(
                f"{self.path} was written by a newer version of LinerNodes"
            )
        for number, script in enumerate(MIGRATIONS[version:], version + 1):
            self.conn.executescript(
                f"BEGIN; {script} PRAGMA user_version = {number}; COMMIT;"
            )

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def add(
        self, account: str, listens: Iterable[Listen], cursor: int | None = None
    ) -> None:
        """Add listens in one transaction, ignoring those already known.

        A known listen only gains the MusicBrainz match it was missing.
        """
        with self.conn:
            self.conn.executemany(
                "INSERT INTO listens (account, listened_at, recording_msid, artist, title, release,"
                " recording_mbid, raw) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (account, listened_at, recording_msid) DO UPDATE SET "
                "recording_mbid = excluded.recording_mbid, "
                "raw = CASE WHEN json_valid(listens.raw) AND json_valid(excluded.raw) "
                "THEN json_set(listens.raw, '$.track_metadata.mbid_mapping', "
                "json(json_extract(excluded.raw, '$.track_metadata.mbid_mapping'))) "
                "ELSE listens.raw END "
                "WHERE listens.recording_mbid IS NULL AND excluded.recording_mbid IS NOT NULL",
                (
                    (
                        account,
                        x.listened_at,
                        x.recording_msid,
                        x.artist,
                        x.title,
                        x.release,
                        x.recording_mbid,
                        json.dumps(x.raw, ensure_ascii=False, separators=(",", ":")),
                    )
                    for x in listens
                ),
            )

    def count(self, account: str | None = None) -> int:
        sql, params = "SELECT COUNT(*) FROM listens", ()
        if account is not None:
            sql, params = f"{sql} WHERE account = ?", (account,)
        return self.conn.execute(sql, params).fetchone()[0]

    def latest(self, account: str) -> int:
        """Return the time of the last listen, 0 when there is none."""
        row = self.conn.execute(
            "SELECT MAX(listened_at) FROM listens WHERE account = ?", (account,)
        ).fetchone()
        return row[0] or 0

    def get_state(self, account: str, key: str) -> int | None:
        row = self.conn.execute(
            "SELECT value FROM sync_state WHERE account = ? AND key = ?", (account, key)
        ).fetchone()
        return row["value"] if row else None

    def set_state(self, account: str, **values: int | None) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO sync_state VALUES (?, ?, ?)",
                ((account, k, v) for k, v in values.items()),
            )

    def recordings(self) -> Iterator[sqlite3.Row]:
        """Yield each distinct recording heard, with its play count."""
        with closing(
            self.conn.execute(
                "SELECT recording_msid, artist, title, MAX(recording_mbid) AS recording_mbid, "
                "COUNT(*) AS plays FROM listens GROUP BY recording_msid ORDER BY recording_msid"
            )
        ) as cursor:
            yield from cursor
