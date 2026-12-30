"""What the owner says of a track in Navidrome, or in an app that plays from it."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

LIKED = 4  # stars, or more
BANNED = 1


def opinions(database: Path, music: str) -> tuple[set[str], set[str]]:
    """The files liked and those banned, from the music folder. Nothing is written.

    `music` is that folder as Navidrome sees it.
    """
    # A file name may hold what an address gives a meaning to.
    where = f"{database.expanduser().absolute().as_uri()}?mode=ro"
    with closing(sqlite3.connect(where, uri=True, timeout=10)) as conn:
        rows = conn.execute(
            "SELECT rtrim(l.path, '/') || '/' || m.path, a.starred, a.rating "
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
