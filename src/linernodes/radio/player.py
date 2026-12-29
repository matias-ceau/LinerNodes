"""Play the radio through the owner's own MPD, beside whatever they queued there."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from mpd import CommandError, MPDClient, MPDError

from .chooser import Choice, Chooser, NothingToPlay
from .shelf import Track
from .store import RadioStore

PAUSE = 1.0  # seconds between two looks at the player
GIVE_UP_AFTER = 20  # files in a row the player does not have


class RadioError(RuntimeError):
    """The radio cannot play."""


def connect(host: str, port: int) -> Any:
    client = MPDClient()
    client.timeout = 10
    try:
        client.connect(host, port)
    except (OSError, MPDError) as error:
        raise RadioError(f"no MPD answers at {host}:{port}: {error}") from error
    return client


@dataclass
class _OnAir:
    choice: Choice
    song: str  # its number in the player's queue
    started_at: int = 0
    elapsed: float = 0.0


class Radio:
    def __init__(
        self,
        client: Any,
        chooser: Chooser,
        store: RadioStore,
        announce: Callable[[Choice], None],
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client, self.chooser, self.store = client, chooser, store
        self.announce, self.clock, self.sleep = announce, clock, sleep
        self.queued: dict[str, _OnAir] = {}
        self.now: _OnAir | None = None

    def run(self, start: list[Track] | None = None) -> str:
        """Play until something else does. Return why the radio ended."""
        try:
            status = self.client.status()
            on = [k for k in ("random", "single") if status.get(k, "0") != "0"]
            if on:
                raise RadioError(
                    f"MPD has {' and '.join(on)} on: turn it off first (mpc {on[0]} off)"
                )
            first = self._queue(lambda: self.chooser.first(start))
            self.client.playid(first.song)
            self._begin(first)
            while True:
                self.sleep(PAUSE)
                ended = self._look()
                if ended:
                    return ended
        except (OSError, MPDError) as error:
            raise RadioError(f"MPD stopped answering: {error}") from error
        finally:
            self._leave()

    def _look(self) -> str:
        """Follow the player for a moment. Say why the radio is over, if it is."""
        assert self.now is not None
        status = self.client.status()
        song = status.get("songid")
        if status.get("state") == "stop":
            return self._stopped(at_the_end=song is None)
        if song == self.now.song:
            self.now.elapsed = max(self.now.elapsed, float(status.get("elapsed") or 0))
            return ""
        if song not in self.queued:
            return "something else is playing"
        now = self.now
        self._close(skipped=now.elapsed < now.choice.track.seconds / 2)
        self._begin(self.queued[song])
        return ""

    def _stopped(self, at_the_end: bool) -> str:
        """Go on when the owner skipped faster than the radio looks. Else say why it ends."""
        ahead = next((o for o in self.queued.values() if not o.started_at), None)
        if ahead is None:
            return "nothing is left to play"
        # A player that is stopped keeps its current song. One that ran out has none.
        there = {song.get("id") for song in self.client.playlistid()}
        if not at_the_end or ahead.song not in there:
            return "the player was stopped"
        now = self.now
        assert now is not None
        self._close(skipped=now.elapsed < now.choice.track.seconds / 2)
        # The track queued ahead came and went between two looks.
        self.now, ahead.started_at = ahead, int(self.clock())
        self._close(skipped=True)
        try:  # from the last one heard, so that the reason makes sense
            following = self._queue(lambda: self.chooser.after(now.choice.track))
        except NothingToPlay:
            return "nothing is left to play"
        self.client.playid(following.song)
        self._begin(following)
        return ""

    def _begin(self, on_air: _OnAir) -> None:
        self.now = on_air
        on_air.started_at, on_air.elapsed = int(self.clock()), 0.0
        self.announce(on_air.choice)
        self._tidy()
        if all(o.started_at for o in self.queued.values()):
            track = on_air.choice.track
            with suppress(NothingToPlay):  # the current track is the last one
                self._queue(lambda: self.chooser.after(track), "+0")

    def _tidy(self) -> None:
        """Take the radio's older tracks out of the queue, but the last: one can go back."""
        done = [s for s, o in self.queued.items() if o.started_at and o is not self.now]
        for song in done[:-1]:
            self._take_back(song)
            del self.queued[song]

    def _take_back(self, song: str) -> None:
        try:
            self.client.deleteid(song)
        except CommandError:
            pass  # already gone, by the owner's hand

    def _queue(self, choose: Callable[[], Choice], *place: str) -> _OnAir:
        """Choose a track the player has and queue it: at the end, or at `place`."""
        for _ in range(GIVE_UP_AFTER):
            choice = choose()
            try:
                song = str(self.client.addid(choice.track.path, *place))
            except CommandError:
                continue  # the file is gone, or new to the player
            self.queued[song] = on_air = _OnAir(choice, song)
            return on_air
        raise RadioError(
            f"MPD does not have {GIVE_UP_AFTER} files in a row: run `mpc update`"
        )

    def _close(self, skipped: bool) -> None:
        """Remember how the current track went."""
        now, self.now = self.now, None
        if now is None:
            return
        track = now.choice.track
        self.store.played(
            now.started_at,
            track.recording,
            track.artist,
            track.title,
            now.choice.kind,
            now.choice.why,
            round(now.elapsed),
            skipped,
        )

    def _leave(self) -> None:
        """Take back what was queued ahead. What plays goes on."""
        self._close(skipped=False)  # to end the radio says nothing of the track
        with suppress(OSError, MPDError):  # the player may be gone
            for song, on_air in self.queued.items():
                if not on_air.started_at:
                    self._take_back(song)
