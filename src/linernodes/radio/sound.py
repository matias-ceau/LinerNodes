"""How calm or lively the music is, from what AcousticBrainz measured of the recordings."""

from __future__ import annotations

import json
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable, Iterable
from statistics import mean
from typing import Any

from ..backend.database.database import LinerDatabase
from ..history.store import HistoryStore
from ..knowledge_graph.lookups import LookupStore
from ..knowledge_graph.musicbrainz_credits import tracks_of
from ..knowledge_graph.polite_client import PoliteClient, ServiceError
from ..knowledge_graph.wikidata import is_mbid
from .shelf import Shelf, Track

HOST, SERVICE, KIND = "acousticbrainz.org", "acousticbrainz", "recording"
AT_ONCE = 25  # recordings it takes in one request
INTERVAL = 0.3  # it allows 100 requests in 10 seconds
ENOUGH = 5  # measured tracks before a genre says something
_LOW = (
    "lowlevel.average_loudness",
    "rhythm.onset_rate",
    "rhythm.bpm",
)  # the replay gain comes with every answer
# Each is wrong at times. Together they hold. The sign says which end is lively. Left out:
# the replay gain, "aggressive" and "danceable", which take the quieter mastering of old
# records for calm.
_MOODS = (
    ("mood_party", "party", 1),
    ("mood_happy", "happy", 1),
    ("mood_relaxed", "relaxed", -1),
    ("mood_acoustic", "acoustic", -1),
    ("mood_sad", "sad", -1),
)


def recordings(
    library: LinerDatabase, history: HistoryStore | None, lookups: LookupStore
) -> set[str]:
    """Every recording the radio may choose."""
    with library.connection() as conn:
        found = {row[0] for row in conn.execute("SELECT mbid FROM tracks")}
    if history:
        rows = history.conn.execute("SELECT DISTINCT recording_mbid FROM listens")
        found |= {row[0] for row in rows}
    for answer in lookups.answers("musicbrainz", "release"):
        found |= {recording.get("id") for _, recording in tracks_of(answer.json())}
    return {mbid for mbid in found if mbid and is_mbid(mbid)}


def ask(
    client: PoliteClient,
    lookups: LookupStore,
    wanted: Iterable[str],
    step: Callable[[int], None] = lambda count: None,
) -> int:
    """Ask about the recordings, and keep the answers. Return how many are known."""
    left = sorted(set(wanted) - lookups.keys(SERVICE, KIND))
    known = 0
    for start in range(0, len(left), AT_ONCE):
        some = left[start : start + AT_ONCE]
        ids = ";".join(some)
        high = _get(client, f"/api/v1/high-level?recording_ids={ids}")
        low = _get(
            client,
            f"/api/v1/low-level?features={';'.join(_LOW)}&recording_ids={ids}",
        )
        for mbid in some:
            url = f"https://{HOST}/{mbid}"
            said = _kept(high.get(mbid), low.get(mbid))
            if said:
                lookups.put(SERVICE, KIND, mbid, json.dumps(said).encode(), url)
                known += 1
            else:
                lookups.put_missing(SERVICE, KIND, mbid, url)
        step(len(some))
    return known


def _get(client: PoliteClient, path: str) -> dict[str, Any]:
    answer = client.get(path)
    said = json.loads(answer) if answer is not None else None
    # Without this, a failure would be kept as 25 recordings nobody knows.
    if not isinstance(said, dict):
        raise ServiceError(f"{HOST} answered with something unexpected")
    return said


def _kept(high: Any, low: Any) -> dict[str, Any] | None:
    """The measures of the first analysis, without what says how it was made."""
    try:
        moods = {k: v["all"] for k, v in high["0"]["highlevel"].items()}
        first = low["0"]
        gain = first["metadata"]["audio_properties"]["replay_gain"]
        said = {
            "moods": moods,
            "replay_gain": gain,
            "lowlevel": first["lowlevel"],
            "rhythm": first["rhythm"],
        }
        _signs(said)
    except (KeyError, TypeError):
        return None
    return said


def _signs(said: dict[str, Any]) -> list[float]:
    return [
        float(said["lowlevel"]["average_loudness"]),
        float(said["rhythm"]["onset_rate"]),
        *(sign * float(said["moods"][mood][value]) for mood, value, sign in _MOODS),
    ]


def scale(lookups: LookupStore) -> dict[str, float]:
    """Each measured recording, from 0, the calmest, to 1, the liveliest."""
    signs = {a.key: _signs(a.json()) for a in lookups.answers(SERVICE, KIND)}
    columns = [sorted(column) for column in zip(*signs.values(), strict=True)]
    return {
        mbid: mean(
            bisect_left(column, value) / len(column)
            for column, value in zip(columns, values, strict=True)
        )
        for mbid, values in signs.items()
    }


def third(shelf: Shelf, measured: dict[str, float], lively: bool) -> list[Track]:
    """The tracks at one end of the scale."""
    if not measured:
        return []
    ranked = sorted(measured.values())
    low, high = ranked[len(ranked) // 3], ranked[-1 - len(ranked) // 3]
    albums: dict[str, list[float]] = defaultdict(list)
    genres: dict[str, list[float]] = defaultdict(list)
    for track in shelf.tracks:
        value = measured.get(track.recording)
        if value is not None:
            albums[track.album_id].append(value)
            for genre in track.genres:
                genres[genre].append(value)
    by_genre = {g: mean(found) for g, found in genres.items() if len(found) >= ENOUGH}

    def level(track: Track) -> float | None:
        if track.recording in measured:
            return measured[track.recording]
        if track.album_id and track.album_id in albums:
            return mean(albums[track.album_id])
        said = [by_genre[g] for g in track.genres if g in by_genre]
        return mean(said) if said else None

    found = ((t, level(t)) for t in shelf.tracks)
    return [
        t for t, at in found if at is not None and (at >= high if lively else at <= low)
    ]
