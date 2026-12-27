"""Find which owned tracks were heard."""

from collections import defaultdict

from ..backend.database.database import LinerDatabase
from ..text import normalize_name, normalize_title
from .store import HistoryStore


def match_listens(store: HistoryStore, library: LinerDatabase) -> dict[str, int]:
    """Link heard recordings to owned tracks: by recording ID, else by artist and title.

    The links live in the library database, so they can always be computed again.
    """
    by_mbid: dict[str, set[int]] = defaultdict(set)
    by_name: dict[tuple[str, str], set[int]] = defaultdict(set)
    with library.connection() as conn:
        for row in conn.execute(
            "SELECT t.id, t.title, t.mbid, t.artist_credit, a.artist_credit AS album_artist "
            "FROM tracks t LEFT JOIN albums a ON a.id = t.album_id"
        ):
            if row["mbid"]:
                by_mbid[row["mbid"]].add(row["id"])
            for artist in {row["artist_credit"], row["album_artist"]} - {None, ""}:
                by_name[normalize_name(artist), normalize_title(row["title"])].add(
                    row["id"]
                )

        wanted: set[tuple[str, int]] = set()
        counts = {
            "recordings": 0,
            "owned_recordings": 0,
            "listens": 0,
            "owned_listens": 0,
        }
        for heard in store.recordings():
            found = (
                by_mbid.get(heard["recording_mbid"])
                if heard["recording_mbid"]
                else None
            )
            if not found and heard["artist"] and heard["title"]:
                found = by_name.get(
                    (normalize_name(heard["artist"]), normalize_title(heard["title"]))
                )
            counts["recordings"] += 1
            counts["listens"] += heard["plays"]
            if found:
                counts["owned_recordings"] += 1
                counts["owned_listens"] += heard["plays"]
                wanted.update((heard["recording_msid"], track_id) for track_id in found)

        known = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT recording_msid, track_id FROM listen_tracks"
            )
        }
        conn.executemany(
            "DELETE FROM listen_tracks WHERE recording_msid = ? AND track_id = ?",
            known - wanted,
        )
        conn.executemany("INSERT INTO listen_tracks VALUES (?, ?)", wanted - known)
    return counts
