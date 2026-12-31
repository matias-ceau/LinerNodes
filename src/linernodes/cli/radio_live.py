"""The radio that never stops, made of the owner's files.

While nobody listens it is only a list of tracks with their hours, made when somebody asks
what is on: no sound is read, and nothing is running.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from pathlib import Path
from typing import Any, NamedTuple

import click

from ..backend.database.database import LinerDatabase, default_db_path
from ..radio import live, picked
from ..radio.chooser import Choice, Chooser
from ..radio.french import french
from ..radio.host import voice_name
from ..radio.local import Item, file_id
from ..radio.onair import on_air
from ..radio.shelf import Shelf, _in_folder
from ..radio.spotify import Spotify
from ..radio.store import Aired, RadioStore
from . import radio_commands
from .radio_commands import _clear_errors, _json, every, radio

HOME = "live"  # what the host says there is attached to it
NAME = "Radio en continu"
LONGEST = 15  # minutes
STILL = 6 * 3600  # seconds a phone may be late, and still get the sound of a track
FRESH = 24 * 3600  # seconds before the library is read again without a change


class Station:
    def __init__(self, tell: Callable[[str], None] = lambda line: None) -> None:
        self._tell = tell
        self._one = threading.RLock()
        self._shelf: Shelf | None = None
        self._read_at: tuple[float, float] = (0, 0)
        self._voices = ThreadPoolExecutor(1)
        self._speaking = threading.Lock()
        self._tried: set[int] = set()  # a piece that fails is paid for once

    # --- What is on

    def shown(self) -> dict[str, Any]:
        """The track on the air, what comes after it, and what the host says between."""
        now = int(time.time())
        with self._one, RadioStore() as store:
            there = on_air(store, self._choosers(store), now)
            said = _said(store, there)
        items: list[dict[str, Any]] = []
        for one in there:
            items += [
                {
                    "id": Path(voice).stem,
                    "number": one.number,
                    "host": True,
                    "title": one.title,
                    "artist": one.artist,
                    "text": text,
                    "seconds": 0,
                }
                for voice, text in said.get(one.number, ())
            ]
            items.append(
                {
                    "id": self._id(one),
                    "number": one.number,
                    "host": False,
                    "title": one.title,
                    "artist": one.artist,
                    "album": one.album,
                    "why": one.why,
                    "shown": french(one.why),
                    "seconds": one.seconds,
                    "starts_at": one.starts_at,
                }
            )
        from .radio_notes import mark  # it is made of the commands, as this one

        mark(items)
        position = max(0, now - there[0].starts_at)
        return {"id": HOME, "name": NAME, "position": position, "items": items}

    def begins(self, number: int, position: int = 0) -> dict[str, Any]:
        """Somebody hears this track, from this second: the clock follows them."""
        with self._one, RadioStore() as store:
            one = store.reaired(number)
            if one and 0 <= position < max(1, one.seconds):
                store.begins(number, int(time.time()) - position)
        found = self.shown()
        self._voices.submit(self._speak)
        return found

    def think_again(self) -> None:
        """An opinion was given: what was planned is chosen again, but for what comes next."""
        with self._one, RadioStore() as store:
            if there := store.aired(int(time.time()), 2):
                store.unplan(there[-1].number)

    def items(self) -> list[Item]:
        """What a phone may ask the sound of."""
        with RadioStore() as store:
            there = store.aired(int(time.time()) - STILL)
            said = _said(store, there)
        found = []
        for one in there:
            file = _file(one.path)
            name = f"{one.artist} - {one.title}"
            if file:
                seconds = one.seconds
                found.append(
                    Item(file_id(file), file, one.path, name, one.why, seconds)
                )
            for voice, _ in said.get(one.number, ()):
                place = _voice(voice)
                if place:
                    found.append(Item(place.stem, place, "", name, "", 0))
        return found

    @staticmethod
    def _id(one: Aired) -> str:
        file = _file(one.path)
        return file_id(file) if file else ""

    # --- Choosing

    def _library(self) -> Shelf:
        """Read once: it takes some seconds, and the clock of the radio needs it rarely."""
        path, now = default_db_path(), time.time()
        changed = path.stat().st_mtime if path.exists() else 0
        if (
            self._shelf is None
            or changed != self._read_at[0]
            or now - self._read_at[1] > FRESH
        ):
            self._shelf = radio_commands._shelf(LONGEST)
            self._read_at = changed, now
        return self._shelf

    def _choosers(self, store: RadioStore) -> Callable[[Sequence[Aired]], Chooser]:
        def chooser(known: Sequence[Aired]) -> Chooser:
            shelf = self._library()
            made = radio_commands._choosing(shelf, store, explore=0.4, surprise=0.2)
            tracks = (shelf.by_path.get(one.path) for one in known)
            made.resume(track for track in tracks if track)
            return made

        return chooser

    # --- The host

    def _speak(self) -> None:
        """Make what is missing for the next tracks. Only when somebody listens."""
        if not self._speaking.acquire(blocking=False):
            return
        try:
            with RadioStore() as store:
                there = store.aired(int(time.time()))
                said = _said(store, there)
                shelf = self._library()
                for before, one in pairwise(there):
                    new = _speaks(one) and one.number not in self._tried
                    if new and not said.get(one.number):
                        self._tried.add(one.number)
                        self._say(shelf, store, before, one)
        except Exception as error:  # noqa: BLE001 - a radio without its host is a radio
            self._tell(
                f"the host is silent on the air: {type(error).__name__}: {error}"
            )
        finally:
            self._speaking.release()

    @staticmethod
    def _say(shelf: Shelf, store: RadioStore, before: Aired, one: Aired) -> None:
        first, second = (shelf.by_path.get(a.path) for a in (before, one))
        if not first or not second:
            return
        kind, why = picked.tie(shelf, first, second)
        choices = [Choice(first, "start", ""), Choice(second, kind, one.why or why)]
        folder = live.default_folder() / "voices"
        radio_commands._present(
            shelf,
            choices,
            store,
            folder,
            NAME,
            every(),
            beside={0},
            again={1: ""},
            home=HOME,
        )


def _speaks(one: Aired) -> bool:
    """One track in some, always the same ones: a phone that asks twice hears the same."""
    return one.number % every() == 0


def _said(
    store: RadioStore, there: Sequence[Aired]
) -> dict[int, list[tuple[str, str]]]:
    """The voices before each track, and their words: the link that holds, then a comment."""
    comments, links = store.comments(), store.links()
    found: dict[int, list[tuple[str, str]]] = {}
    before = ""
    for one in there:
        if _speaks(one):
            some = [(c.voice, c.text) for c in comments.get(one.recording, ())]
            some = [s for s in some if _voice(s[0])]
            if some:
                link = (
                    links.get((before, one.recording), ("", "")) if before else ("", "")
                )
                own = some[one.number // every() % len(some)]
                found[one.number] = [
                    *([link] if link[0] and _voice(link[0]) else []),
                    own,
                ]
        before = one.recording
    return found


def _voice(name: str) -> Path | None:
    folder = live.default_folder()
    places = (folder / where / name for where in ("voices", live.KEPT))
    return next((place for place in places if place.is_file()), None)


def _file(path: str) -> Path | None:
    places = (folder / path for folder in radio_commands._folders())
    return next((place for place in places if place.is_file()), None)


class Owned(NamedTuple):
    path: str
    recording: str
    artist: str
    title: str
    album: str


_owned: dict[str, Any] = {"at": None, "found": {}}


def owned(identity: str) -> Owned | None:
    """A file by its path from the music folder, or by its recording. The library is long to
    read whole, and this is asked at each tap: only the names are, once for each change."""
    library = default_db_path()
    at = library.stat().st_mtime_ns if library.exists() else 0
    if _owned["at"] != at:
        found: dict[str, Owned] = {}
        with LinerDatabase().connection() as conn:
            rows = conn.execute(
                "SELECT s.source_url, t.mbid, t.artist_credit, a.artist_credit, t.title, "
                "a.title FROM tracks t JOIN albums a ON a.id = t.album_id "
                "JOIN sources s ON s.track_id = t.id AND s.availability = 'available'"
            ).fetchall()
        folders = list(radio_commands._folders())
        for url, mbid, credit, leader, title, album in rows:
            path = next(filter(None, (_in_folder(url, f) for f in folders)), None)
            if path:
                artist = credit or leader or "Unknown Artist"
                one = Owned(path, mbid or path, artist, title, album)
                found[path] = one
                found.setdefault(one.recording, one)
        _owned.update(at=at, found=found)
    return _owned["found"].get(identity)


def album_of(path: str) -> str:
    one = owned(path)
    return one.album if one else ""


def words() -> dict[str, str]:
    """All that the host ever said, by the name of its file."""
    with RadioStore() as store:
        return {voice_name(text): text for text in store.texts()}


def play(playlist: str, uri: str) -> None:
    """Go to a track of a playlist in Spotify, on the device that plays."""
    Spotify().play(playlist, uri)


@radio.command("live")
@_json
def radio_live(as_json: bool) -> None:
    """Show what is on the radio that never stops, and what comes next.

    It goes on by the clock without any listener. The app of the phone tunes in to it.
    """
    with _clear_errors():
        found = Station().shown()
    if as_json:
        click.echo(json.dumps(found, ensure_ascii=False))
        return
    for one in found["items"]:
        if one["host"]:
            continue
        at = time.strftime("%H:%M", time.localtime(one["starts_at"]))
        click.echo(f"{at}  {one['title']} – {one['artist']}")
