"""Choose what comes next: known or new, by which kind of link, through whom, which track."""

from __future__ import annotations

import math
import random
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from statistics import fmean

from .shelf import Link, Shelf, Track
from .store import RadioStore
from .taste import Taste, by_song, votes

DAY = 86_400
WEIGHTS = {
    "tune": 4.0,
    "musician": 6.0,
    "tie": 4.0,
    "writer": 2.0,
    "label": 2.0,
    "genre": 3.0,
    "sound": 3.0,
}
WEAK = ("genre", "sound")  # links that many tracks share
ARTIST_GAP = 5  # tracks before the same artist comes back
AGAIN_AFTER = 14 * DAY  # before the radio plays a recording again
TRIES = 6  # to find on Spotify something never heard
FAVOURITE, FORGOTTEN = 5, 180 * DAY  # heard so often, and not for so long


def _any(_: Track) -> bool:
    return True


@dataclass(frozen=True)
class Choice:
    track: Track
    kind: str  # of the link, "start" or "favourite" without one
    why: str
    surprise: bool = False  # chosen without the tastes


def trust(judged: Iterable[tuple[str, str]]) -> dict[str, float]:
    """How much more a kind of link is followed, from its verdicts: from half to twice."""
    votes_: dict[str, int] = defaultdict(int)
    for kind, verdict in judged:
        votes_[kind] += 1 if verdict == "good" else -1
    return {kind: 2 ** (n / (abs(n) + 3)) for kind, n in votes_.items()}


class NothingToPlay(RuntimeError):
    """No track is left that the options allow."""


class Chooser:
    def __init__(
        self,
        shelf: Shelf,
        store: RadioStore | None = None,
        *,
        # How often to leave what is known, or what says it from the last choices.
        explore: float | Callable[[list[Track]], float] = 0.4,
        among: Iterable[Track] | None = None,
        rng: random.Random | None = None,
        liked: Iterable[str] = (),  # recordings, beside the opinions of the store
        banned: Iterable[str] = (),
        clock: Callable[[], float] = time.time,
        discover: float = 0,  # how often to give what was never heard
        locate: Callable[[Track], bool] = lambda track: True,  # can it be played?
        surprise: float = 0,  # how often to forget the tastes
        beside: Callable[[Track], Iterable[Link]] = lambda track: (),  # more links
    ) -> None:
        self.shelf, self.store, self.explore = shelf, store, explore
        allowed = set(shelf.tracks if among is None else among)
        self.fresh = {t for t in allowed if t.new}
        self.among = allowed - self.fresh
        self.discover, self.locate, self.surprise = discover, locate, surprise
        self.beside = beside
        self.rng, self.clock = rng or random.Random(), clock
        self.chosen: list[Track] = []
        self.liked, self.banned = frozenset(liked), frozenset(banned)
        self._songs: set[tuple[str, str]] = set()
        self._recordings: set[str] = set()
        self._opinions: dict[str, str] = {}
        self._skips: dict[str, int] = {}
        self._recent: set[str] = set()
        self.taste = Taste(shelf)
        self._refused: set[tuple[str, str]] = set()  # passages judged bad
        self._trust: dict[str, float] = {}
        self._surprising = False

    def first(self, tracks: list[Track] | None = None) -> Choice:
        """A favourite, or one of the tracks asked for."""
        self._read_store()
        if tracks is None:
            return self._favourite("start", "To start with, one of yours.")
        allowed = [t for t in tracks if t in self.among]
        open_ = self._open(allowed, gap=False) or self._open(
            allowed, gap=False, again=True
        )
        if not open_:
            raise NothingToPlay("nothing by that name can be played")
        return self._take(self._draw(open_), "start", "To start with, as you asked.")

    def after(self, before: Track) -> Choice:
        """What follows a track."""
        self._read_store()
        self._surprising = bool(
            self.surprise and self.taste and self.rng.random() < self.surprise
        )
        try:
            return self._after(before)
        finally:
            self._surprising = False

    def _after(self, before: Track) -> Choice:
        links = [*self.shelf.links(before), *self.beside(before)]
        strong = [link for link in links if link.kind not in WEAK]
        # No draw without need: the same seed keeps giving the same choices.
        if self.discover and self.rng.random() < self.discover:
            for _ in range(TRIES):
                found = self._follow(before, strong, _any, False, True) or self._follow(
                    before, links, _any, False, True
                )
                if not found:
                    break
                if self.locate(found[1]):
                    return self._followed(before, *found)
                self.fresh.discard(found[1])
        explore = self.explore(self.chosen) if callable(self.explore) else self.explore
        new = self._surprising or self.rng.random() < explore
        # What the owner knows best is often what has the fewest credits. Half of the time,
        # a true link counts more than having the wanted sort.
        if self.rng.random() < 0.5:
            for wanted in (new, not new):
                found = self._follow(
                    before, strong, lambda t, w=wanted: t.known != w, False
                )
                if found:
                    return self._followed(before, *found)
        for again in (False, True):
            for wanted in (new, not new):
                found = self._follow(
                    before, links, lambda t, w=wanted: t.known != w, again
                )
                if found:
                    return self._followed(before, *found)
        return self._favourite(
            "favourite", "Nothing leads on from there: one of yours."
        )

    def resume(self, tracks: Iterable[Track]) -> None:
        """Go on after these: none of them comes again yet."""
        self.chosen = list(tracks)
        self._recordings = {t.recording for t in self.chosen}
        self._songs = {t.song for t in self.chosen}

    def _followed(self, before: Track, link: Link, track: Track) -> Choice:
        return self._take(track, link.kind, self.shelf.why(link, before, track))

    def _follow(
        self,
        before: Track,
        links: list[Link],
        wanted: Callable[[Track], bool],
        again: bool,
        fresh: bool = False,
    ) -> tuple[Link, Track] | None:
        kinds: dict[str, list[tuple[Link, list[Track]]]] = defaultdict(list)
        for link in links:
            open_ = self._open(link.tracks, again=again, fresh=fresh)
            tracks = [
                t
                for t in open_
                if wanted(t) and (before.recording, t.recording) not in self._refused
            ]
            if tracks:
                kinds[link.kind].append((link, tracks))
        if not kinds:
            return None
        names = sorted(kinds)
        kind = self.rng.choices(
            names, [WEIGHTS[k] * self._trust.get(k, 1.0) for k in names]
        )[0]
        ways = kinds[kind]
        weights = [
            way.weight * fmean(self._liking(t) for t in open_) for way, open_ in ways
        ]
        link, tracks = self.rng.choices(ways, weights)[0]
        if kind == "genre" and before.year:
            # Jazz of 1959 is closer to jazz of 1962 than to jazz of 2015.
            near = [t for t in tracks if t.year and abs(t.year - before.year) <= 12]
            tracks = near or tracks
        return link, self._draw(tracks)

    def allowed(self, tracks: Iterable[Track]) -> list[Track]:
        """Those of the tracks that may come next, whatever their artist."""
        self._read_store()
        return self._open(tracks, gap=False)

    def weight(self, track: Track) -> float:
        """How much the owner is thought to want it."""
        return self._weight(track)

    def loves(self, track: Track) -> bool:
        return (
            track.recording in self.liked
            or self._opinions.get(track.recording) == "like"
        )

    def _favourite(self, kind: str, why: str) -> Choice:
        everything = sorted(self.among, key=lambda t: t.path)
        for gap, again in ((True, False), (True, True), (False, True)):
            tracks = self._open(everything, gap=gap, again=again)
            if tracks:
                known = [t for t in tracks if t.known]
                return self._take(self._draw(known or tracks), kind, why)
        raise NothingToPlay("nothing is left to play")

    def _open(
        self,
        tracks: Iterable[Track],
        *,
        gap: bool = True,
        again: bool = False,
        fresh: bool = False,
    ) -> list[Track]:
        """Those of the tracks that may be chosen now."""
        last = self.chosen[-ARTIST_GAP:] if gap else []
        artists = {a for t in last for a in t.artists}
        names = {t.song[0] for t in last}
        among = self.fresh if fresh else self.among
        return [
            t
            for t in tracks
            if t in among
            and t.recording not in self._recordings
            and self._opinions.get(t.recording) != "ban"
            and t.recording not in self.banned
            and not self.taste.never(t)
            and (again or t.recording not in self._recent)
            and not t.artists & artists
            and t.song[0] not in names
            and t.song not in self._songs
        ]

    def _draw(self, tracks: list[Track]) -> Track:
        return self.rng.choices(tracks, [self._weight(t) for t in tracks])[0]

    def _liking(self, track: Track) -> float:
        return 1.0 if self._surprising else self.taste.weight(track)

    def _weight(self, track: Track) -> float:
        now = self.clock()
        weight = 1.0
        if track.known:
            weight = math.log2(1 + track.heard)
            if track.heard >= FAVOURITE and now - track.last_at >= FORGOTTEN:
                weight *= 3
        if track.last_at and now - track.last_at < 3 * DAY:
            weight /= 10
        if (
            track.recording in self.liked
            or self._opinions.get(track.recording) == "like"
        ):
            weight *= 3
        weight *= self._liking(track)
        return weight * 0.5 ** min(self._skips.get(track.recording, 0), 20)

    def _take(self, track: Track, kind: str, why: str) -> Choice:
        self.chosen.append(track)
        self._recordings.add(track.recording)
        self._songs.add(track.song)
        return Choice(track, kind, why, self._surprising)

    def _read_store(self) -> None:
        """Read again each time: a like may come from another terminal."""
        if self.store is None:
            return
        self._opinions, people = by_song(self.shelf, self.store.named_opinions())
        self._skips = self.store.skips()
        self.taste = self.taste.updated(
            self.store.advice(self.clock()),
            votes(self._opinions, self._skips, self.liked, self.banned),
            people,
        )
        verdicts = self.store.verdicts()
        self._refused = {p for p, one in verdicts.items() if one.verdict == "bad"}
        self._trust = trust((v.kind, v.verdict) for v in verdicts.values())
        since = self.clock() - AGAIN_AFTER
        self._recent = {r for r, at in self.store.last_given().items() if at > since}
