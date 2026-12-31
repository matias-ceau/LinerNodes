"""The radios that never stop. They go on by the clock, and nothing runs while nobody listens.

What is on the air is only a list of tracks with the hour each begins. It is made when somebody
asks: the tracks that would have played meanwhile are chosen then, one after the other. Nobody
moves the clock: who listens hears what is on, as on any radio.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from .chooser import Choice, Chooser, NothingToPlay
from .store import Aired, RadioStore

AHEAD = 6  # tracks known after the one on the air
LATE = 2 * 3600  # after a longer silence, only the last hours are imagined
AGAIN = 400  # tracks before one comes back: about a day
ALBUM = "album"  # the kind of a track that goes on with the album of the one before

Choosers = Callable[[Sequence[Aired]], Chooser]
Whole = Callable[[Choice], list[Choice]]


def alone(choice: Choice) -> list[Choice]:
    return [choice]


def on_air(
    store: RadioStore,
    choosers: Choosers,
    now: int,
    ahead: int = AHEAD,
    station: str = "live",
    whole: Whole = alone,
) -> list[Aired]:
    """What plays now, and what comes after it: `ahead` tracks, or whole albums."""
    there = store.aired(now, station=station)
    if not there or _after(there) < ahead:
        _go_on(store, choosers, now, ahead - max(0, _after(there)), station, whole)
        there = store.aired(now, station=station)
    return there


def pieces(there: Sequence[Aired]) -> list[list[Aired]]:
    """What is played as one: a track, or an album. The first may have begun before."""
    found: list[list[Aired]] = []
    for one in there:
        if one.kind == ALBUM and found:
            found[-1].append(one)
        else:
            found.append([one])
    return found


def _after(there: Sequence[Aired]) -> int:
    return len(pieces(there)) - 1


def _go_on(
    store: RadioStore,
    choosers: Choosers,
    now: int,
    missing: int,
    station: str,
    whole: Whole,
) -> None:
    known = store.last_aired(AGAIN, station)
    chooser = choosers(known)
    at = max(known[-1].ends_at if known else 0, now - LATE)
    made: list[Aired] = []
    while missing > 0:
        some = whole(_next(chooser))
        if len(some) > 1:
            chooser.resume([*chooser.chosen[:-1], *(one.track for one in some)])
        made += timed(some, at, station)
        at = made[-1].ends_at
        # What was over before now was imagined, and what is on now is not ahead.
        missing -= made[-len(some)].starts_at > now
    store.air(made)


def timed(choices: Sequence[Choice], at: int, station: str) -> list[Aired]:
    """Choices, one after the other from this second."""
    made = []
    for choice in choices:
        track = choice.track
        one = Aired(
            0,
            at,
            track.seconds,
            track.recording,
            track.path,
            track.artist,
            track.title,
            track.album,
            choice.kind,
            choice.why,
            station,
        )
        made.append(one)
        at = one.ends_at
    return made


def _next(chooser: Chooser) -> Choice:
    """A small library comes round: what played long ago may then be chosen again."""
    left = chooser.chosen
    last = left[-1] if left else None
    while True:
        try:
            return chooser.after(last) if last else chooser.first()
        except NothingToPlay:
            if not left:
                raise
            left = left[len(left) // 2 + 1 :]
            chooser.resume(left)
