"""What sounds like what, from what AcousticBrainz measured of the recordings."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Mapping
from heapq import nsmallest
from typing import Any

from .shelf import Link, Shelf, Track

CLOSE = 24  # tracks that sound the most like one
FAR = 0.16  # of the scale, in mean: above, they do not sound alike
_MOODS = (
    ("mood_acoustic", "acoustic"),
    ("mood_electronic", "electronic"),
    ("mood_aggressive", "aggressive"),
    ("mood_relaxed", "relaxed"),
    ("mood_party", "party"),
    ("mood_sad", "sad"),
    ("voice_instrumental", "instrumental"),
    ("timbre", "bright"),
    ("danceability", "danceable"),
)
# What the ends of some scales are called, the high one first.
_CALLED = {
    2: ("acoustic", ""),
    3: ("electronic", ""),
    4: ("rough", ""),
    5: ("relaxed", "restless"),
    8: ("instrumental", ""),
    10: ("danceable", ""),
}
CALM, DRIVING = 0.25, 0.75


class Near:
    """The sound of each recording, as places on scales from 0 to 1."""

    def __init__(self, shelf: Shelf, measured: Mapping[str, dict[str, Any]]) -> None:
        self.shelf = shelf
        raw = {
            track.recording: found
            for track in shelf.tracks
            if (found := _raw(measured.get(track.recording)))
        }
        columns = [sorted(column) for column in zip(*raw.values(), strict=True)]
        self.at = {
            recording: tuple(
                bisect_left(column, value) / len(column)
                for column, value in zip(columns, values, strict=True)
            )
            for recording, values in raw.items()
        }
        self.bpm = {recording: round(values[0]) for recording, values in raw.items()}
        self._tracks = [t for t in shelf.tracks if t.recording in self.at]

    def to(self, track: Track, among: Iterable[Track] | None = None) -> list[Track]:
        """What sounds the most like a track, by others, the closest first."""
        here = self.at.get(track.recording)
        if here is None:
            return []

        def far(other: Track) -> float:
            there = self.at[other.recording]
            return sum(abs(a - b) for a, b in zip(here, there, strict=True)) / len(here)

        others = (
            t
            for t in (self._tracks if among is None else among)
            if t.recording in self.at and not t.artists & track.artists
        )
        return [t for t in nsmallest(CLOSE, others, key=far) if far(t) <= FAR]

    def links(self, track: Track) -> list[Link]:
        found = self.to(track)
        if not found:
            return []
        why = f"They sound alike: {', '.join(self.words(track))}."
        return [Link("sound", "", 1, tuple(found), why)]

    def words(self, track: Track) -> list[str]:
        """How a track sounds, in a few words. Nothing when it was not measured."""
        here = self.at.get(track.recording)
        if here is None:
            return []
        drive = (here[1] + here[11]) / 2
        said = ["calm"] if drive <= CALM else ["driving"] if drive >= DRIVING else []
        for place, (high, low) in _CALLED.items():
            if here[place] >= 0.8:
                said.append(high)
            elif low and here[place] <= 0.2:
                said.append(low)
        return [*said[:3], f"{self.bpm[track.recording]} bpm"]


def _raw(said: dict[str, Any] | None) -> list[float] | None:
    if not said:
        return None
    try:
        return [
            float(said["rhythm"]["bpm"]),
            float(said["rhythm"]["onset_rate"]),
            *(float(said["moods"][mood][value]) for mood, value in _MOODS),
            float(said["lowlevel"]["average_loudness"]),
        ]
    except (KeyError, TypeError, ValueError):
        return None
