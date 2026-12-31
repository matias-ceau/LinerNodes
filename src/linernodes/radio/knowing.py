"""What the host knows beyond the playlist: the library, the listens and the notes.

They get the whole in short, and a sheet on whatever they ask about before they answer.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from typing import Any, NamedTuple

from ..text import normalize_name
from .atlas import NEAR, Atlas, Note
from .store import Fact

RECENT = 90 * 86_400
EACH = 25  # names of one kind on a sheet
SHORTEST = 3  # letters of a name looked for in what they say
_TIES = {
    "member_of": "{0} was a member of {1}.",
    "influenced_by": "{1} influenced {0}.",
    "taught_by": "{1} taught {0}.",
    "collaborated_with": "{0} worked with {1}.",
}


class Heard(NamedTuple):
    artist: str
    title: str
    times: int
    last_at: int
    recent: int  # times, in the last months


def said(fact: Fact) -> str:
    """What the owner corrected, as a sentence."""
    if fact.kind == "same":
        return f"{', '.join(fact.names)} are the same person or band."
    if fact.kind == "genres":
        return f"The genres of {fact.names[0]} are {', '.join(fact.names[1:])}."
    if fact.kind in _TIES:
        return _TIES[fact.kind].format(*fact.names)
    return f"{', '.join(fact.names)}: {fact.text}" if fact.names else fact.text


def touching(facts: Iterable[Fact], names: Iterable[str]) -> list[str]:
    """The corrections about any of these names."""
    wanted = {normalize_name(name) for name in names if name}
    return [
        said(one)
        for one in facts
        if not one.names or wanted & set(map(normalize_name, one.names))
    ]


class Knowing:
    def __init__(
        self,
        atlas: Atlas,
        heard: Sequence[Heard],
        facts: Sequence[Fact] = (),
        article: Callable[[Note], str] = lambda note: "",
        words: Callable[[Note], str] = lambda note: "",
    ) -> None:
        self.atlas, self.heard, self.facts = atlas, heard, facts
        self._article, self._words = article, words
        self._by_artist: dict[str, list[Heard]] = defaultdict(list)
        for one in heard:
            self._by_artist[normalize_name(one.artist)].append(one)

    def whole(self) -> dict[str, Any]:
        """The library and the listens, in short."""
        kinds = Counter(note.kind for note in self.atlas.notes.values())
        ever: Counter[str] = Counter()
        now: Counter[str] = Counter()
        for one in self.heard:
            ever[one.artist] += one.times
            now[one.artist] += one.recent
        genres = [n for n in self.atlas.notes.values() if n.kind == "genre"]
        genres.sort(key=lambda n: (-len(n.links), n.name))
        return {
            "albums_they_own": kinds["album"],
            "artists_they_own": kinds["artist"],
            "listens_known": sum(ever.values()),
            "most_heard_artists": dict(ever.most_common(50)),
            "most_heard_in_the_last_3_months": dict((+now).most_common(25)),
            "genres_of_their_albums": [n.name for n in genres[:30]],
        }

    def named_in(self, text: str, most: int = 6) -> list[str]:
        """The artists, albums and genres that a sentence names, the longest names first."""
        words = [normalize_name(one) for one in re.split(r"[\s,;:!?=()«»\"]+", text)]
        words = [one for one in words if one]
        runs = {
            "".join(words[start : start + size])
            for size in range(1, 7)
            for start in range(len(words) - size + 1)
        }
        found: dict[str, Note] = {}
        for note in self.atlas.notes.values():
            key = normalize_name(note.name)
            if note.kind in ("person", "label") or len(key) < SHORTEST:
                continue
            if key in runs:
                other = found.get(key)
                if other is None or note.listens > other.listens:
                    found[key] = note
        # "Air" inside "Fresh Air": the whole name is meant.
        names = [k for k in found if not any(k != o and k in o for o in found)]
        names.sort(key=lambda k: (-found[k].listens, -len(k)))
        return [found[k].name for k in names[:most]]

    def sheet(self, name: str) -> dict[str, Any]:
        """All that is known under a name."""
        key = normalize_name(name)
        found = self.atlas.find(name)
        same = [n for n in found if normalize_name(n.name) == key]
        made: dict[str, Any] = {"asked": name}
        if about := touching(self.facts, [name]):
            made["they_corrected"] = about
        for note in (same or found)[:3]:
            made.setdefault("in_the_library", []).append(self._of(note))
        if others := [n.name for n in found if n not in same][: 10 if same else 0]:
            made["names_like_it"] = others
        tracks = sorted(self._by_artist.get(key, ()), key=lambda h: -h.times)
        if tracks:
            made["heard_by_them"] = {
                "listens": sum(h.times for h in tracks),
                "in_the_last_3_months": sum(h.recent for h in tracks),
                "most_heard": {h.title: h.times for h in tracks[:20]},
            }
        elif titles := [h for h in self.heard if normalize_name(h.title) == key][:5]:
            made["titles_heard"] = [
                {"artist": h.artist, "title": h.title, "times": h.times} for h in titles
            ]
        if len(made) == 1:
            made["nothing_is_known_here"] = True
        return made

    def _of(self, note: Note) -> dict[str, Any]:
        near: dict[str, list[str]] = {}
        for kind in NEAR:
            some = [self.atlas.notes[i] for i in note.links]
            some = [n for n in some if n.kind == kind]
            some.sort(key=lambda n: (-n.listens, -len(n.links), n.name))
            if some:
                near[f"{kind}s"] = [n.name for n in some[:EACH]]
        made = {"name": note.name, "is": note.says, "listens": note.listens, **near}
        if same := [self.atlas.notes[i].name for i in sorted(note.same)]:
            made["the_same_person_as"] = same
        if article := self._article(note):
            made["article"] = article
        if words := self._words(note):
            made["they_wrote"] = words
        return made
