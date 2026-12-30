"""What the radio played and what the owner thinks of it. This file can never be rebuilt."""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Literal, NamedTuple, Self

from ..backend.database.database import default_db_path
from ..text import normalize_name

Opinion = Literal["like", "ban", "none"]


class Advice(NamedTuple):
    kind: str  # "artist", "album" or "genre", else "host": how to speak
    name: str  # for the host, what they were told
    says: str  # "more", "less", "never", "so" for the host, "none" once taken back
    until: int | None = None
    at: int = 0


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
    """
    CREATE TABLE offered (
        id INTEGER PRIMARY KEY,
        offered_at INTEGER NOT NULL,
        recording TEXT NOT NULL,
        artist TEXT NOT NULL,
        title TEXT NOT NULL,
        kind TEXT NOT NULL,
        why TEXT NOT NULL
    );
    CREATE INDEX idx_offered_recording ON offered(recording);
    CREATE TRIGGER offered_is_kept BEFORE DELETE ON offered
    BEGIN SELECT RAISE(ABORT, 'what was offered is never deleted'); END;
    """,
    """
    CREATE TABLE advice (
        id INTEGER PRIMARY KEY,
        given_at INTEGER NOT NULL,
        until INTEGER,
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        says TEXT NOT NULL
    );
    CREATE TRIGGER advice_is_kept BEFORE DELETE ON advice
    BEGIN SELECT RAISE(ABORT, 'advice is never deleted'); END;
    CREATE TABLE said (
        id INTEGER PRIMARY KEY,
        said_at INTEGER NOT NULL,
        playlist TEXT NOT NULL,
        recording TEXT NOT NULL,
        text TEXT NOT NULL,
        cost REAL NOT NULL
    );
    CREATE TRIGGER said_is_kept BEFORE DELETE ON said
    BEGIN SELECT RAISE(ABORT, 'what the host said is never deleted'); END;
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

    def offered(self, at: int, given: Iterable[tuple[str, str, str, str, str]]) -> None:
        """Remember a playlist: recording, artist, title, kind and why of each track."""
        with self.conn:
            self.conn.executemany(
                "INSERT INTO offered (offered_at, recording, artist, title, kind, why) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ((at, *one) for one in given),
            )

    def advise(self, advice: Advice) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO advice (kind, name, says, until, given_at) "
                "VALUES (?, ?, ?, ?, ?)",
                advice,
            )

    def advice(self, now: float) -> list[Advice]:
        """What holds now: the last word on each subject."""
        rows = self.conn.execute(
            "SELECT kind, name, says, until, given_at FROM advice ORDER BY id"
        )
        last: dict[tuple[str, str], Advice] = {}
        for one in map(Advice._make, rows):
            # Some days of "less" pause what was said before, they do not replace it.
            if one.until is None or one.until > now:
                last[one.kind, normalize_name(one.name)] = one
        return [one for one in last.values() if one.says != "none"]

    def spoke(
        self, at: int, playlist: str, recording: str, text: str, cost: float
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO said (said_at, playlist, recording, text, cost) "
                "VALUES (?, ?, ?, ?, ?)",
                (at, playlist, recording, text, cost),
            )

    def spent(self, since: int) -> float:
        """What the host cost, in dollars."""
        return self.conn.execute(
            "SELECT TOTAL(cost) FROM said WHERE said_at >= ?", (since,)
        ).fetchone()[0]

    def last_said(self, count: int) -> list[str]:
        rows = self.conn.execute(
            "SELECT text FROM said WHERE text != '' ORDER BY id DESC LIMIT ?", (count,)
        )
        return [text for (text,) in rows]

    def given(self, recording: str) -> tuple[str, str] | None:
        """The artist and title of a recording played or put in a playlist before."""
        return self.conn.execute(
            "SELECT artist, title FROM offered WHERE recording = ? "
            "UNION ALL SELECT artist, title FROM plays WHERE recording = ? LIMIT 1",
            (recording, recording),
        ).fetchone()

    def last_given(self) -> dict[str, int]:
        """When each recording was last played, or put in a playlist on Spotify."""
        rows = self.conn.execute(
            "SELECT recording, MAX(at) FROM "
            "(SELECT recording, played_at AS at FROM plays "
            "UNION ALL SELECT recording, offered_at FROM offered) GROUP BY recording"
        )
        return dict(rows.fetchall())
