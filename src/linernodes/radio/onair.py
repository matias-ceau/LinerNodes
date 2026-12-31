"""The radio that never stops. It goes on by the clock, and nothing runs while nobody listens.

What is on the air is only a list of tracks with the hour each begins. It is made when somebody
asks: the tracks that would have played meanwhile are chosen then, one after the other.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from .chooser import Choice, Chooser, NothingToPlay
from .store import Aired, RadioStore

AHEAD = 6  # tracks known after the one on the air
LATE = 2 * 3600  # after a longer silence, only the last hours are imagined
AGAIN = 400  # tracks before one comes back: about a day

Choosers = Callable[[Sequence[Aired]], Chooser]


def on_air(
    store: RadioStore, choosers: Choosers, now: int, ahead: int = AHEAD
) -> list[Aired]:
    """What plays now, and what comes after it."""
    there = store.aired(now, ahead + 1)
    if len(there) <= ahead:
        _go_on(store, choosers, now, ahead + 1 - len(there))
        there = store.aired(now, ahead + 1)
    return there


def _go_on(store: RadioStore, choosers: Choosers, now: int, missing: int) -> None:
    known = store.last_aired(AGAIN)
    chooser = choosers(known)
    at = known[-1].ends_at if known else 0
    at = max(at, now - LATE)
    made: list[Aired] = []
    while missing > 0:
        choice = _next(chooser)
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
        )
        made.append(one)
        at = one.ends_at
        missing -= at > now
    store.air(made)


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
