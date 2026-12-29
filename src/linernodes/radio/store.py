"""What the radio played and what the owner thinks of it. This file can never be rebuilt."""

from __future__ import annotations

import sqlite3
from collections import Counter
from pathlib import Path
from typing import Literal, Self

from ..backend.database.database import default_db_path

Opinion = Literal["like", "ban", "none"]

# Numbered steps that only add.
MIGRATIONS = (
    """
    CREATE TABLE plays (
        id INTEGER PRIMARY KEY,
        played_at INTEGER NOT NULL,
        recording TEXT NOT NULL,
        artist TEXT NOT NULL,
        title TEXT NOT NULL,
        kind TEXT NOT NULL,
        why TEXT NOT NULL,
        seconds INTEGER NOT NULL,
        skipped INTEGER NOT NULL
    );
    CREATE INDEX idx_plays_recording ON plays(recording);
    CREATE TABLE opinions (
        id INTEGER PRIMARY KEY,
        given_at INTEGER NOT NULL,
        recording TEXT NOT NULL,
        artist TEXT NOT NULL,
        title TEXT NOT NULL,
        opinion TEXT NOT NULL
    );
    CREATE TRIGGER plays_are_kept BEFORE DELETE ON plays
    BEGIN SELECT RAISE(ABORT, 'plays are never deleted'); END;
    CREATE TRIGGER opinions_are_kept BEFORE DELETE ON opinions
    BEGIN SELECT RAISE(ABORT, 'opinions are never deleted'); END;
    """,
)


def default_radio_path() -> Path:
    return default_db_path().with_name("radio.db")


class RadioStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_radio_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30.0)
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

    def played(
        self,
        at: int,
        recording: str,
        artist: str,
        title: str,
        kind: str,
        why: str,
        seconds: int,
        skipped: bool,
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO plays (played_at, recording, artist, title, kind, why, seconds, skipped) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (at, recording, artist, title, kind, why, seconds, skipped),
            )

    def say(
        self, at: int, recording: str, artist: str, title: str, opinion: Opinion
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO opinions (given_at, recording, artist, title, opinion) "
                "VALUES (?, ?, ?, ?, ?)",
                (at, recording, artist, title, opinion),
            )

    def opinions(self) -> dict[str, str]:
        """The last opinion given on each recording."""
        rows = self.conn.execute("SELECT recording, opinion FROM opinions ORDER BY id")
        return dict(rows.fetchall())

    def skips(self) -> Counter[str]:
        rows = self.conn.execute(
            "SELECT recording, COUNT(*) FROM plays WHERE skipped GROUP BY recording"
        )
        return Counter(dict(rows.fetchall()))

    def last_played(self) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT recording, MAX(played_at) FROM plays GROUP BY recording"
        )
        return dict(rows.fetchall())
