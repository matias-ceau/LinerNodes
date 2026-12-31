"""The map of the library that the phone shows, kept while the library does not change."""

from __future__ import annotations

import threading
from typing import Any

from ..backend.database.database import LinerDatabase, default_db_path
from ..radio.atlas import Atlas, Note
from ..radio.local import Local
from . import radio_covers


class Atlases:
    def __init__(self, local: Local | None = None) -> None:
        self._local, self._one = local, threading.Lock()
        self._read_at, self._atlas = (0.0, 0.0), None

    def _read(self) -> Atlas:
        """The library is read again when it was written since."""
        path = default_db_path()
        journal = path.with_name(f"{path.name}-wal")
        with self._one:
            at = tuple(
                p.stat().st_mtime if p.exists() else 0.0 for p in (path, journal)
            )
            if self._atlas is None or at != self._read_at:
                with LinerDatabase(path).connection() as conn:
                    self._atlas = Atlas(conn)
                at = tuple(
                    p.stat().st_mtime if p.exists() else 0.0 for p in (path, journal)
                )
                self._read_at = at
            return self._atlas

    def around(self, identity: str) -> dict[str, Any] | None:
        atlas = self._read()
        found = atlas.around(identity or atlas.middle())
        if not found:
            return None if identity else {"notes": []}
        places = {note.id: number for number, note in enumerate(found)}
        lists = [
            (one.key, one.name, atlas.holding(one.tracks))
            for one in radio_covers.playlists(self._local)
        ]
        return {
            # The first one is in the middle. A link is told once, by its second note.
            "notes": [
                {
                    **_told(note),
                    "links": sorted(
                        places[i] for i in note.links if places.get(i, n) < n
                    ),
                    "playlists": [
                        {"key": key, "name": name}
                        for key, name, held in lists
                        if note.id in held
                    ],
                }
                for n, note in enumerate(found)
            ]
        }

    def find(self, typed: str) -> list[dict[str, str]]:
        return [_told(note) for note in self._read().find(typed)]


def _told(note: Note) -> dict[str, str]:
    return {"id": note.id, "kind": note.kind, "name": note.name, "says": note.says}
