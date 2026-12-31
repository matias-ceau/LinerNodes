"""Find a track while its name is being typed, the way fzf does.

The letters must be there in their order, not side by side: "spknoevl" finds Speak No Evil.
Words may come in any order, from the title, the artist or the album. What is said of a letter
holds for all its accents.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import NamedTuple

from ..text import normalize_name, normalize_title

# As in fzf: what a letter found is worth, and where it is found.
MATCH, GAP, FURTHER, START, NEXT = 16, -3, -1, 8, 4
FIELDS = (1.0, 0.95, 0.7)  # a word found in the title, the artist, the album
WEAK = 0.62  # of the best a word may get: under it, its letters are there by chance


class Entry(NamedTuple):
    title: str
    artist: str
    album: str
    year: int | None
    seconds: int
    path: str = ""  # from the music folder, when the owner has it
    uri: str = ""  # on Spotify, when it is known
    heard: int = 0

    @property
    def song(self) -> str:
        """The same for every version of a title by one artist."""
        return f"{normalize_name(self.artist)}/{normalize_title(self.title)}"


class Hit(NamedTuple):
    entry: Entry
    score: float
    marks: list[int]  # the letters of the title that were found


@lru_cache(maxsize=1 << 12)
def _fold(letter: str) -> str:
    plain = unicodedata.normalize("NFKD", letter).casefold()
    return plain[:1] or letter


def fold(text: str) -> str:
    """Without case nor accents, and as long as before: a place in one is one in the other."""
    return text.lower() if text.isascii() else "".join(map(_fold, text))


def _worth(word: str, text: str, at: Sequence[int]) -> int:
    """What a word is worth where its letters were found."""
    total = run = 0
    for n, place in enumerate(at):
        starts = place == 0 or not text[place - 1].isalnum()
        bonus = START if starts else 0
        if n and place == at[n - 1] + 1:
            run = max(run, bonus, NEXT)
            bonus = run
        else:
            run = bonus
            if n:
                total += GAP + FURTHER * (place - at[n - 1] - 2)
        total += MATCH + bonus * (2 if n == 0 else 1)
    return total


def _places(word: str, text: str, loose: re.Pattern[str]) -> list[list[int]]:
    """Where the word may be: whole, at the start of a word if it can, else in pieces."""
    found, whole = [], text.find(word)
    while whole >= 0:
        found.append(list(range(whole, whole + len(word))))
        if whole == 0 or not text[whole - 1].isalnum():
            return found[-1:]
        whole = text.find(word, whole + 1)
    if found:
        return found
    if len(word) < 3:  # two letters are anywhere
        return []
    start = 0
    while (match := loose.search(text, start)) and len(found) < 8:
        found.append([match.start(n + 1) for n in range(len(word))])
        start = match.start() + 1
    return found


class _Word(NamedTuple):
    text: str
    loose: re.Pattern[str]
    least: float

    def best(self, text: str) -> tuple[int, list[int]] | None:
        found = [
            (_worth(self.text, text, at), at)
            for at in _places(self.text, text, self.loose)
        ]
        best = max(found, default=None, key=lambda one: one[0])
        return best if best and best[0] >= self.least else None


def _words(query: str) -> list[_Word]:
    made = []
    for word in dict.fromkeys(fold(query).split()):
        loose = re.compile(".*?".join(f"({re.escape(c)})" for c in word))
        most = _worth(word, word, range(len(word)))
        made.append(_Word(word, loose, WEAK * most))
    return made


class Index:
    """Every track that is known, ready to be searched."""

    def __init__(self, entries: Iterable[Entry]) -> None:
        self.entries = list(entries)
        self._texts = [(fold(e.title), fold(e.artist), fold(e.album)) for e in self]
        self.by_song: dict[str, Entry] = {}
        for entry in self:
            known = self.by_song.get(entry.song)
            if known is None or _first(entry) > _first(known):
                self.by_song[entry.song] = entry

    def __iter__(self):
        return iter(self.entries)

    def search(self, query: str, count: int = 20, own: bool = False) -> list[Hit]:
        """The best tracks for what is typed, each song once."""
        words = _words(query)
        if not words:
            return []
        hits: dict[str, Hit] = {}
        for entry, texts in zip(self.entries, self._texts, strict=True):
            if own and not entry.path:
                continue
            hit = _hit(entry, texts, words)
            if hit is None:
                continue
            known = hits.get(entry.song)
            if known is None or _order(hit) > _order(known):
                hits[entry.song] = hit
        return sorted(hits.values(), key=_order, reverse=True)[:count]

    def match(self, artist: str, title: str, own: bool = False) -> Entry | None:
        """A track by its whole names, never one of somebody else."""
        who = normalize_name(artist)
        known = self.by_song.get(f"{who}/{normalize_title(title)}")
        if known and (known.path or not own):
            return known
        for hit in self.search(title, 50, own):
            other = normalize_name(hit.entry.artist)
            same = normalize_title(hit.entry.title)
            wanted = normalize_title(title)
            if (who in other or other in who) and (
                same.startswith(wanted) or wanted.startswith(same)
            ):
                return hit.entry
        return None


def matches(entry: Entry, query: str) -> Hit | None:
    texts = fold(entry.title), fold(entry.artist), fold(entry.album)
    return _hit(entry, texts, _words(query))


def _hit(entry: Entry, texts: tuple[str, str, str], words: list[_Word]) -> Hit | None:
    total, marks = 0.0, set()
    for word in words:
        most, places = 0.0, []
        for number, text in enumerate(texts):
            found = word.best(text)
            if found and found[0] * FIELDS[number] > most:
                most = found[0] * FIELDS[number]
                places = found[1] if number == 0 else []
        if not most:
            return None  # every word counts
        total += most
        marks.update(places)
    return Hit(entry, total, sorted(marks))


def _first(entry: Entry) -> tuple[bool, int]:
    return bool(entry.path), entry.heard


def _order(hit: Hit) -> tuple[float, bool, int]:
    # What is often heard comes first among names that are as near.
    liked = 6 * math.log1p(hit.entry.heard)
    return hit.score + liked, bool(hit.entry.path), -len(hit.entry.title)
