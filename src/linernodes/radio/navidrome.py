"""What the owner says of a track in Navidrome, or in an app that plays from it."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

LIKED = 4  # stars, or more
BANNED = 1
_FILES = "rtrim(l.path, '/') || '/' || m.path"


def opinions(database: Path, music: str) -> tuple[set[str], set[str]]:
    """The files liked and those banned, from the music folder. Nothing is written.

    `music` is that folder as Navidrome sees it.
    """
    with closing(_open(database)) as conn:
        rows = conn.execute(
            f"SELECT {_FILES}, a.starred, a.rating "
            "FROM annotation a JOIN media_file m ON m.id = a.item_id "
            "JOIN library l ON l.id = m.library_id "
            "WHERE a.item_type = 'media_file' AND (a.starred OR a.rating > 0)"
        ).fetchall()
    folder = music.rstrip("/") + "/"
    liked, banned = set(), set()
    for path, starred, rating in rows:
        if path.startswith(folder):
            file = path.removeprefix(folder)
            if rating == BANNED:
                banned.add(file)
            elif starred or (rating or 0) >= LIKED:
                liked.add(file)
    return liked, banned


def last_played(database: Path, music: str, count: int) -> list[tuple[str, int]]:
    """The last files played, from the music folder, with when. The latest comes first."""
    folder = music.rstrip("/") + "/"
    with closing(_open(database)) as conn:
        rows = conn.execute(
            f"SELECT {_FILES} AS file, s.submission_time FROM scrobbles s "
            "JOIN media_file m ON m.id = s.media_file_id "
            "JOIN library l ON l.id = m.library_id "
            "WHERE substr(file, 1, ?) = ? ORDER BY s.submission_time DESC LIMIT ?",
            (len(folder), folder, count),
        ).fetchall()
    return [(file.removeprefix(folder), at) for file, at in rows]


def _open(database: Path) -> sqlite3.Connection:
    # A file name may hold what an address gives a meaning to.
    where = f"{database.expanduser().absolute().as_uri()}?mode=ro"
    return sqlite3.connect(where, uri=True, timeout=10)
