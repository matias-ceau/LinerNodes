"""Talk about the playlists of the owner's own files, and change them in their M3U."""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..config.config_manager import ConfigManager
from ..radio import live, picked
from ..radio.chooser import Choice
from ..radio.find import Index
from ..radio.local import Item, Local, file_id
from ..radio.playlist import Spoken, write_playlist
from ..radio.shelf import Shelf, Track
from ..radio.spotify import Found, SpotifyError
from ..radio.store import RadioStore
from ..radio.talk import TalkError
from . import radio_commands
from .radio_commands import every
from .radio_talk import Again, Later, Place, _in_turn, attended, attending, sent_away

PIECES = "own pieces.json"  # what the voices put aside came between
# The tracks around a piece of the host: it holds only there.
Passage = tuple[str, str]


class InFiles:
    """A playlist in the folder of Navidrome. Its M3U is the only source."""

    def __init__(self, store: RadioStore, known: InFiles | None = None) -> None:
        from .radio_maker import LONGEST, entries  # it is made of the talks, too

        local = radio_commands._local(ConfigManager())
        if local is None:
            raise TalkError("le dossier des playlists de Navidrome n'est pas réglé")
        self.store, self.local = store, local
        # To read the library takes some seconds: once is enough.
        self.shelf: Shelf = known.shelf if known else radio_commands._shelf(LONGEST)
        self.index = known.index if known else Index(entries(self.shelf, None))
        self.items: list[Item] = []  # its tracks, as the phone names them
        self.pieces: dict[Passage, Spoken] = {}
        self.path = Path()

    # --- What it holds

    def look(self, link: str, uri: str = "") -> Place:
        for path, name, items in self.local.radios():
            if file_id(path) == link:
                return self._place(path, link, name, items)
        raise TalkError("cette playlist n'est plus là")

    def _place(self, path: Path, link: str, name: str, items: list[Item]) -> Place:
        self.path, self.items, self.pieces = path, [i for i in items if i.path], {}
        before, piece = "", None
        reasons = []
        for item in items:
            if not item.path:
                file = f"{item.file.parent.name}/{item.file.name}"
                piece = Spoken(file, item.name, item.seconds)
                continue
            if piece:
                self.pieces[item.path, before] = piece
            reasons.append(item.why or None)
            before, piece = item.path, None
        state = self.store.presence().get(link, ("", ""))[0]
        # One word asked for on a track does not bring the host to all the others.
        hosted = state != "silent" and (bool(self.pieces) or state == "awaited")
        place = Place(name, link, [], [], None, hosted, True)
        tracks = [self._track(item.path, item) for item in self.items]
        self._fill(place, tracks, reasons)
        return place

    def _track(self, path: str, item: Item | None = None) -> Track:
        known = self.shelf.by_path.get(path)
        if known:
            return known
        if item is None:
            raise TalkError("ce titre n'est pas dans vos fichiers")
        artist, _, title = item.name.partition(" - ")
        none: frozenset[str] = frozenset()
        return Track(path, path, title, artist, "", "", None, item.seconds, none, none)

    def _fill(
        self, place: Place, tracks: Sequence[Track], reasons: Sequence[str | None]
    ) -> None:
        """Give the place these tracks. A reason not known, None, is looked for."""
        verdicts, said = self.store.verdicts(), self.store.said_in(place.name)
        self.choices: list[Choice] = []
        place.found, place.tracks = [], []
        for number, track in enumerate(tracks):
            last = tracks[number - 1] if number else None
            kind, tie = picked.tie(self.shelf, last, track) if last else ("start", "")
            why = reasons[number]
            why = tie if why is None else why
            passage = track.path, last.path if last else ""
            judged = verdicts.get((last.recording if last else "", track.recording))
            if judged and judged.verdict == "bad":
                # Refused after it was said: what was said may lean on it.
                kind, why = "", ""
                self.pieces.pop(passage, None)
            elif why != tie:
                kind = self.store.reason(track.recording)[0]
            self.choices.append(Choice(track, kind, why))
            piece = self.pieces.get(passage)
            artists = (("", track.artist),)
            place.found.append(
                Found(
                    track.path,
                    track.title,
                    artists,
                    track.album,
                    track.year,
                    track.seconds,
                )
            )
            place.tracks.append(
                {
                    "id": track.recording,
                    "uri": track.path,
                    "why": why,
                    "kind": kind,
                    "voice": Path(piece.file).name if piece else None,
                    "text": said.get(track.recording, "") if piece else "",
                }
            )
        about = radio_commands._stories_of(self.shelf, self.choices)
        for one, ids in zip(place.tracks, about, strict=True):
            one["about"] = ids

    def number(self, place: Place, uri: str) -> int | None:
        """The place of a track, from 1, by the ID that the phone has of its file."""
        ids = [item.id for item in self.items]
        return ids.index(uri) + 1 if uri in ids else None

    def again(self, place: Place) -> Place:
        return place

    def find(self, artist: str, title: str) -> Found | None:
        one = self.index.match(artist, title, own=True)
        if one is None:
            return None
        artists = (("", one.artist),)
        return Found(one.path, one.title, artists, one.album, one.year, one.seconds)

    def told(self, asked: str) -> dict[str, Any]:
        """What the AI must know to choose among their files."""
        from .radio_maker import _artists, _named

        return {
            "only_what_they_own_can_be_added": True,
            "artists_they_own": _artists(self.index, True),
            "tracks_they_own": _named(self.index, asked),
        }

    def queue(self, uri: str) -> None:
        raise SpotifyError("cela ne se fait que pour une playlist de Spotify")

    def skip(self) -> None:
        """The phone plays them itself."""

    # --- Changing it

    def put(self, place: Place, wanted: list[str], name: str = "") -> None:
        """Write the playlist with these tracks. What the host says stays where it holds."""
        self._whole()
        old = {self._passage(n): c.why for n, c in enumerate(self.choices)}
        by_path = {c.track.path: c.track for c in self.choices}
        tracks = [by_path.get(path) or self._track(path) for path in wanted]
        passages = [(p, wanted[n - 1] if n else "") for n, p in enumerate(wanted)]
        dropped = {k: v for k, v in self.pieces.items() if k not in passages}
        self._remember(dropped)
        kept = {k: v for k, v in self.pieces.items() if k in passages}
        if place.hosted:
            kept = {k: v for k, v in self._before().items() if k in passages} | kept
        self.pieces = kept
        place.name = name or place.name
        self._fill(place, tracks, [old.get(passage) for passage in passages])
        self._write(place)

    def _passage(self, number: int) -> Passage:
        last = self.choices[number - 1].track.path if number else ""
        return self.choices[number].track.path, last

    def _whole(self) -> None:
        """Never write a playlist with fewer tracks because a disk is not there."""
        served = self.local.served.rstrip("/") + "/"
        lines = self.path.read_text(encoding="utf-8").splitlines()
        if sum(line.startswith(served) for line in lines) != len(self.items):
            raise TalkError(
                "des fichiers de cette playlist sont introuvables : rien n'est changé"
            )

    def add(self, link: str, new: Mapping[Passage, Spoken]) -> None:
        """Put pieces in a playlist as it is now, where they still hold."""
        with _in_turn():
            now = InFiles(self.store, self)
            place = now.look(link)
            ways = {now._passage(n) for n in range(len(now.choices))}
            now.pieces |= {k: v for k, v in new.items() if k in ways}
            now._write(place)

    def _write(self, place: Place) -> None:
        self._whole()
        spoken = {
            n: self.pieces[self._passage(n)]
            for n in range(len(self.choices))
            if self._passage(n) in self.pieces
        }
        aside = live.default_folder() / live.KEPT
        for piece in spoken.values():  # said before, and said again
            file = self.path.parent / piece.file
            if not file.exists() and (aside / file.name).exists():
                file.parent.mkdir(exist_ok=True)
                shutil.move(aside / file.name, file)
        write_playlist(
            self.path,
            self.choices,
            self.shelf.music,
            place.name,
            self.local.served,
            spoken,
        )
        names = {Path(piece.file).name for piece in spoken.values()}
        live.put_aside(self._voices, names, aside)
        self.items = [i for i in self.local.items(self.path) if i.path]

    @property
    def _voices(self) -> Path:
        return self.path.with_name(f"{self.path.stem} voices")

    def follow(
        self, place: Place, again: Again | None = None, host: bool | None = None
    ) -> Later | None:
        """Drop what is refused now, and return what makes the missing voices."""
        dropped, now_ = dict(self.pieces), int(time.time())
        if host is not None:
            place.hosted = host
            ways_ = {self._passage(n) for n in range(len(self.choices))}
            before = {k: v for k, v in self._before().items() if k in ways_}
            self.pieces = before | self.pieces if host else {}
        reasons = [c.why or None for c in self.choices]
        anew: dict[Passage, str] = {}  # to say again, with what to tell
        for number in range(len(self.choices)):
            if fix := (again or {}).get(place.pair(number + 1)):
                anew[self._passage(number)] = fix.text
                self.pieces.pop(self._passage(number), None)
                if fix.why is not None:
                    reasons[number] = fix.why
        self._fill(place, [c.track for c in self.choices], reasons)
        self._remember({k: v for k, v in dropped.items() if k not in self.pieces})
        self._write(place)
        if host is False:
            self.store.attend(now_, place.address, "silent")
        alone = not place.hosted
        if alone and not anew:
            return None
        self.store.attend(now_, place.address, "silent" if alone else "awaited")
        link, name = place.address, place.name

        def later() -> list[str]:
            with attending(link) as store:  # another thread may do it
                there = InFiles(store, self)
                there.look(link)

                def ready(
                    made: Mapping[int, Spoken],
                    said: Mapping[int, str],
                    more: bool,
                    trouble: str,
                ) -> None:
                    if not more:
                        attended(store, link, trouble)
                    if sent_away(store, link) and not alone:
                        return
                    new = {self._passage(n): piece for n, piece in made.items()}
                    there.add(link, new)

                count = range(len(self.choices))
                radio_commands._present(
                    self.shelf,
                    self.choices,
                    store,
                    self._voices,
                    name,
                    every(),
                    beside={
                        n for n in count if alone or self._passage(n) in there.pieces
                    },
                    again={
                        n: anew[self._passage(n)]
                        for n in count
                        if self._passage(n) in anew
                    },
                    ready=ready,
                )
            return []

        return later

    # --- The voices put aside

    def _before(self) -> dict[Passage, Spoken]:
        aside = live.default_folder() / live.KEPT
        try:
            rows = json.loads((aside / PIECES).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {
            (path, before): Spoken(
                f"{self._voices.name}/{Path(file).name}", title, seconds
            )
            for path, before, file, title, seconds in rows
            if (aside / Path(file).name).exists()
        }

    def _remember(self, dropped: dict[Passage, Spoken]) -> None:
        if not dropped:
            return
        aside = live.default_folder() / live.KEPT
        aside.mkdir(parents=True, exist_ok=True)
        rows = [
            [*passage, piece.file, piece.title, piece.seconds]
            for passage, piece in (self._before() | dropped).items()
        ]
        new = aside / f".{PIECES}.new"
        new.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        new.replace(aside / PIECES)


def entries_of(local: Local, link: str) -> tuple[str, list[Item]]:
    """The name and tracks of a playlist, without reading the library."""
    for path, name, items in local.radios():
        if file_id(path) == link:
            return name, [item for item in items if item.path]
    raise TalkError("cette playlist n'est plus là")
