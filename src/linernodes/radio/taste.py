"""What the owner likes: what they said, and what their likes, bans and skips teach.

What is learned leans the choices, and never closes them: a radio that only gave more of the
same would teach itself nothing.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping

from ..text import normalize_name, normalize_title
from .shelf import Shelf, Track
from .store import Advice

SAID = {"more": 3.0, "less": 1 / 3}
MOST = 4.0  # what is learned multiplies the chances by this at most, or divides them
# How many votes make half of it: one tag says less of a taste than one artist.
ARTIST_HALF, GENRE_HALF = 3.0, 10.0
SKIP = 0.3  # it may be the wrong moment, and not the wrong music


def votes(
    opinions: Mapping[str, str],
    skips: Mapping[str, int],
    liked: Iterable[str],
    banned: Iterable[str],
) -> dict[str, float]:
    """What the owner thinks of each recording, from -1 to 1."""
    found: dict[str, float] = defaultdict(float)
    for recording, times in skips.items():
        found[recording] -= SKIP * times
    for recording in liked:
        found[recording] = 1.0
    for recording, opinion in opinions.items():
        if opinion == "like":
            found[recording] = 1.0
        elif opinion == "ban":
            found[recording] = -1.0
    for recording in banned:
        found[recording] = -1.0
    return {r: max(-1.0, vote) for r, vote in found.items() if vote}


def by_song(
    shelf: Shelf, named: Mapping[str, tuple[str, str, str]]
) -> tuple[dict[str, str], dict[str, float]]:
    """Opinions by the recordings of this shelf, and votes for the artists of the others.

    A track liked in a playlist of Spotify has another ID than the file at home, or than
    the listen of it. What was said of it holds for the song.
    """
    opinions = {recording: one[0] for recording, one in named.items()}
    others = {r: one for r, one in named.items() if r not in shelf.by_recording}
    people: dict[str, float] = defaultdict(float)
    for opinion, artist, title in others.values():
        same = shelf.of_song((normalize_name(artist), normalize_title(title)))
        if same:
            opinions[same.recording] = opinion
        elif opinion != "none" and (person := shelf.called(artist)):
            people[person] += 1.0 if opinion == "like" else -1.0
    return opinions, dict(people)


class Taste:
    def __init__(
        self,
        shelf: Shelf,
        advice: Iterable[Advice] = (),
        given: Mapping[str, float] | None = None,
        people: Mapping[str, float] | None = None,  # votes for music not on the shelf
    ) -> None:
        self.shelf, self.advice, self.given = shelf, list(advice), dict(given or {})
        self.artists: dict[str, float] = defaultdict(float)
        self.genres: dict[str, float] = defaultdict(float)
        self.people = dict(people or {})
        for artist, vote in self.people.items():
            self.artists[artist] += vote
        for recording, vote in self.given.items():
            track = shelf.by_recording.get(recording)
            if track:
                for artist in track.artists:
                    self.artists[artist] += vote
                for genre in track.genres:
                    self.genres[genre] += vote
        self._said: dict[str, dict[str, str]] = defaultdict(dict)
        for one in self.advice:
            self._said[one.kind][normalize_name(one.name)] = one.says
        self._people = {
            person: self._said["artist"][name]
            for person, names in (
                shelf.graph.known if self._said["artist"] else {}
            ).items()
            for name in map(normalize_name, names)
            if name in self._said["artist"]
        }
        self._weights: dict[Track, float] = {}

    def __bool__(self) -> bool:
        return bool(self.artists or self.genres or any(self._said.values()))

    def updated(
        self,
        advice: list[Advice],
        given: Mapping[str, float],
        people: Mapping[str, float],
    ) -> Taste:
        """The same one when nothing was said since."""
        if (advice, given, people) == (self.advice, self.given, self.people):
            return self
        return Taste(self.shelf, advice, given, people)

    def never(self, track: Track) -> bool:
        if not self._said:
            return False
        # To play on the record of somebody else is not to be its artist.
        return "never" in self._about(track, track.artists)

    def weight(self, track: Track) -> float:
        """How much more often a track is chosen. 1 without any taste."""
        known = self._weights.get(track)
        if known is None:
            known = self._weights[track] = self._weigh(track)
        return known

    def _weigh(self, track: Track) -> float:
        if not self:
            return 1.0
        weight = 1.0
        said = self._about(track, track.artists | track.players.keys())
        for says, times in SAID.items():
            if says in said:
                weight *= times
        # What was said of this very track weighs on it already.
        own = self.given.get(track.recording, 0.0)
        artist = sum(self.artists.get(a, own) - own for a in track.artists)
        genres = [self.genres.get(g, own) - own for g in track.genres]
        genre = sum(genres) / len(genres) if genres else 0.0
        lean = (_part(artist, ARTIST_HALF) + _part(genre, GENRE_HALF)) / 2
        return weight * MOST**lean

    def _about(self, track: Track, people: Iterable[str]) -> set[str]:
        """What was said of a track, by its people, album and genres."""
        said = {self._people[p] for p in people if p in self._people}
        if self._said["artist"]:
            said.add(self._said["artist"].get(normalize_name(track.artist), ""))
        if self._said["album"]:
            said.add(self._said["album"].get(normalize_name(track.album), ""))
        if self._said["genre"]:
            for genre in track.genres:
                name = normalize_name(self.shelf.name(genre))
                said.add(self._said["genre"].get(name, ""))
        return said


def _part(score: float, half: float) -> float:
    return score / (abs(score) + half)


def kind_of(shelf: Shelf, name: str) -> str | None:
    """What a name is, in the music that can be played."""
    wanted = normalize_name(name)
    if shelf.genre(name):
        return "genre"
    people = shelf.graph.known.items()
    if any(
        p in shelf.by_player and wanted in map(normalize_name, n) for p, n in people
    ):
        return "artist"
    if any(normalize_name(t.artist) == wanted for t in shelf.tracks):
        return "artist"
    if any(normalize_name(t.album) == wanted for t in shelf.tracks):
        return "album"
    return None
