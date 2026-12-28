"""Answers from MusicBrainz and Wikidata, kept as received.

`music.db` is rebuilt from this file, so nothing here is ever deleted: asking
again costs an hour of requests the services would rather not get.
"""

from __future__ import annotations

import json
import sqlite3
import time
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from ..backend.database.database import default_db_path

MIGRATIONS = (
    """
    CREATE TABLE answers (
        service TEXT NOT NULL,
        kind TEXT NOT NULL,
        key TEXT NOT NULL,
        found INTEGER NOT NULL,
        url TEXT NOT NULL,
        fetched_at INTEGER NOT NULL,
        body BLOB,
        UNIQUE (service, kind, key)
    );
    CREATE TABLE wanted (
        kind TEXT NOT NULL,
        key TEXT NOT NULL,
        added_at INTEGER NOT NULL,
        PRIMARY KEY (kind, key)
    ) WITHOUT ROWID;
    CREATE TRIGGER answers_are_kept BEFORE DELETE ON answers
    BEGIN SELECT RAISE(ABORT, 'kept answers are never deleted'); END;
    """,
)


def default_lookups_path() -> Path:
    return default_db_path().with_name("lookups.db")


@dataclass(frozen=True)
class Answer:
    service: str
    kind: str
    key: str
    found: bool
    url: str
    fetched_at: int
    packed: bytes = b""  # the answer as stored; unpacked only when read

    @property
    def body(self) -> bytes:
        """The answer as received. Raises `zlib.error` when the file was damaged."""
        return zlib.decompress(self.packed) if self.packed else b""

    def json(self) -> Any:
        return json.loads(self.body)


class LookupStore:
    def __init__(self, path: Path | None = None, create: bool = True) -> None:
        """Open the kept answers. With `create` off, a missing file reads as empty and stays missing."""
        self.path = path or default_lookups_path()
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        place = self.path if create or self.path.exists() else ":memory:"
        self.conn = sqlite3.connect(place, timeout=30.0)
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

    def put(
        self,
        service: str,
        kind: str,
        key: str,
        body: bytes,
        url: str,
        now: int | None = None,
    ) -> None:
        """Keep a complete answer, in place of any earlier one."""
        json.loads(body)  # a page for robots or a body cut short is not an answer
        with self.conn:
            self.conn.execute(
                "INSERT INTO answers VALUES (?, ?, ?, 1, ?, ?, ?) "
                "ON CONFLICT (service, kind, key) DO UPDATE SET found = 1, "
                "url = excluded.url, fetched_at = excluded.fetched_at, body = excluded.body",
                (service, kind, key, url, _when(now), zlib.compress(body, 6)),
            )

    def put_missing(
        self, service: str, kind: str, key: str, url: str, now: int | None = None
    ) -> None:
        """Remember that the service knows nothing, unless an answer is already kept."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO answers VALUES (?, ?, ?, 0, ?, ?, NULL) "
                "ON CONFLICT (service, kind, key) DO UPDATE SET "
                "url = excluded.url, fetched_at = excluded.fetched_at WHERE answers.found = 0",
                (service, kind, key, url, _when(now)),
            )

    def get(self, service: str, kind: str, key: str) -> Answer | None:
        row = self.conn.execute(
            "SELECT * FROM answers WHERE service = ? AND kind = ? AND key = ?",
            (service, kind, key),
        ).fetchone()
        return _answer(row) if row else None

    def keys(self, service: str, kind: str, found: bool | None = None) -> set[str]:
        rows = self.conn.execute(
            "SELECT key FROM answers WHERE service = ? AND kind = ? AND (? IS NULL OR found = ?)",
            (service, kind, found, found),
        )
        return {row[0] for row in rows}

    def asked_at(self, service: str, kind: str) -> dict[str, int]:
        """When each thing was last answered, found or not."""
        rows = self.conn.execute(
            "SELECT key, fetched_at FROM answers WHERE service = ? AND kind = ?",
            (service, kind),
        )
        return dict(rows.fetchall())

    def answers(self, service: str, kind: str) -> Iterator[Answer]:
        """Every kept answer of one kind, in a stable order."""
        rows = self.conn.execute(
            "SELECT * FROM answers WHERE service = ? AND kind = ? AND found = 1 ORDER BY key",
            (service, kind),
        ).fetchall()
        return map(_answer, rows)

    def want(self, kind: str, key: str) -> None:
        """Ask for something the library does not hold, picked by hand."""
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO wanted VALUES (?, ?, ?)",
                (kind, key, _when(None)),
            )

    def wanted(self, kind: str) -> set[str]:
        rows = self.conn.execute("SELECT key FROM wanted WHERE kind = ?", (kind,))
        return {row[0] for row in rows}

    def counts(self) -> dict[tuple[str, str], dict[str, int]]:
        rows = self.conn.execute(
            "SELECT service, kind, SUM(found), SUM(1 - found) FROM answers GROUP BY 1, 2"
        )
        return {
            (s, k): {"found": found, "missing": missing}
            for s, k, found, missing in rows
        }


def _when(now: int | None) -> int:
    return int(time.time()) if now is None else now


def _answer(row: tuple[Any, ...]) -> Answer:
    service, kind, key, found, url, fetched_at, body = row
    return Answer(
        service,
        kind,
        key,
        bool(found),
        url,
        fetched_at,
        body or b"",
    )
