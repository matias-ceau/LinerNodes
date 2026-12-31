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
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

import click

from ..backend.database.database import LinerDatabase, default_db_path
from ..config.config_manager import ConfigManager
from ..knowledge_graph.lookups import LookupStore, default_lookups_path
from ..radio import live, picked, settings, sound
from ..radio.chooser import Choice, Chooser
from ..radio.french import french
from ..radio.host import seconds, voice_name
from ..radio.local import Item, file_id
from ..radio.near import Near
from ..radio.onair import AGAIN, AHEAD, ALBUM, on_air, pieces, timed
from ..radio.programming import KIND, balanced, program
from ..radio.shelf import Shelf, Track, _in_folder
from ..radio.spotify import Spotify
from ..radio.store import Aired, Comment, RadioStore
from . import radio_commands
from .radio_commands import _clear_errors, _json, every, radio

HOME, VINYL = "live", "vinyl"  # what the host says there is attached to it
NAMES = {HOME: "Radio en continu", VINYL: "Vinyle"}
LONGEST = 15  # minutes of a track, but on a record played whole
STILL = 6 * 3600  # seconds a phone may be late, and still get the sound of a track
FRESH = 24 * 3600  # seconds before the library is read again without a change
RECORD = 20 * 60, 100 * 60  # seconds: neither a single nor a box
SOON = 75  # seconds: a phone knows already what begins by then
SURE = 6 * 60  # what begins by then stays as planned
FAR = 45 * 60  # what begins later may change: no voice is paid for yet
HERE = 10 * 60  # seconds: somebody who gave a sign since is still listening
AGAIN_IN = 10 * 60  # before the AI is asked again, after it failed
# Pieces the AI thinks out at once, and how few of them are left when it goes on.
THOUGHT = {HOME: (12, 3), VINYL: (3, 1)}


class Library:
    """The owner's files, read once for all the stations: it takes some seconds."""

    def __init__(self) -> None:
        self._one = threading.RLock()
        self._shelf: Shelf | None = None
        self._read_at: tuple[float, float] = (0, 0)
        self.near: Near | None = None
        self.records: dict[str, list[Track]] = {}  # whole albums, by their ID

    def shelf(self) -> Shelf:
        path, now = default_db_path(), time.time()
        changed = path.stat().st_mtime if path.exists() else 0
        with self._one:
            if (
                self._shelf is None
                or changed != self._read_at[0]
                or now - self._read_at[1] > FRESH
            ):
                shelf = radio_commands._shelf(RECORD[1] // 60)
                self.near = _near(shelf)
                self.records = _records(shelf)
                self._shelf = shelf
                self._read_at = changed, now
            return self._shelf


class Station:
    """One of the radios that never stop: tracks that follow one another, or whole records."""

    def __init__(
        self,
        tell: Callable[[str], None] = lambda line: None,
        home: str = HOME,
        library: Library | None = None,
    ) -> None:
        self._tell, self.home, self._library = tell, home, library or Library()
        self._one = threading.RLock()
        self._voices = ThreadPoolExecutor(1)
        self._busy = threading.Lock()
        self._tried: set[int] = set()  # a piece that fails is paid for once
        self._heard_at = 0.0
        self._asked_at = 0.0  # the AI, for the last time in vain

    # --- What is on

    def shown(self) -> dict[str, Any]:
        """What is on the air, what comes after it, and what the host says between."""
        now = int(time.time())
        with self._one, RadioStore() as store:
            there = self._there(store, now)
            if any(one.voices for one in there) or self.home == VINYL:
                said = {voice_name(text): text for text in store.texts()}
                for voice, text in store.links().values():
                    said[Path(voice).stem] = text
                for some in store.comments().values():
                    said |= {Path(one.voice).stem: one.text for one in some}
            else:
                said = {}
            sleeve = self._sleeve(store, there[0]) if self.home == VINYL else None
        items: list[dict[str, Any]] = []
        for one in there:
            at = one.starts_at
            for voice, lasts in _spoken(one):
                items.append(
                    {
                        "id": Path(voice).stem,
                        "number": one.number,
                        "host": True,
                        "title": one.title,
                        "artist": one.artist,
                        "text": said.get(Path(voice).stem, ""),
                        "seconds": lasts,
                        "starts_at": at,
                    }
                )
                at += lasts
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
                    "starts_at": at,
                }
            )
        from .radio_notes import mark  # it is made of the commands, as this one

        mark(items)
        found = {
            "id": self.home,
            "name": NAMES[self.home],
            "position": max(0, now - there[0].starts_at),
            "items": items,
        }
        if sleeve:
            found["presented"] = {"id": Path(sleeve.voice).stem, "text": sleeve.text}
        return found

    def begins(self, number: int) -> dict[str, Any]:
        """Somebody hears this track. The clock does not move, but the host gets to work."""
        self._heard_at = time.time()
        found = self.shown()
        self._voices.submit(self._work)
        return found

    def think_again(self) -> None:
        """An opinion was given: what was planned is chosen again, but for what comes next."""
        now = int(time.time())
        with self._one, RadioStore() as store:
            there = store.aired(now, station=self.home)
            if not there:
                return
            store.unplan(self._sure(there, now)[-1].number, self.home)
        self._asked_at = 0
        if time.time() - self._heard_at < HERE:
            self._voices.submit(self._work)

    def items(self) -> list[Item]:
        """What a phone may ask the sound of."""
        now = int(time.time())
        with RadioStore() as store:
            there = store.aired(now - STILL, station=self.home)
            sleeves = [self._sleeve(store, one) for one in there if one.kind != ALBUM]
        found = [
            Item(place.stem, place, "", "", "", 0)
            for one in sleeves
            if one and (place := _voice(one.voice))
        ]
        for one in there:
            file = _file(one.path)
            name = f"{one.artist} - {one.title}"
            if file:
                about = one.path, name, one.why, one.seconds
                found.append(Item(file_id(file), file, *about))
            for voice, lasts in _spoken(one):
                if place := _voice(voice):
                    found.append(Item(place.stem, place, "", name, "", lasts))
        return found

    def _there(self, store: RadioStore, now: int) -> list[Aired]:
        ahead = AHEAD if self.home == HOME else 1
        return on_air(store, self._choosers(store), now, ahead, self.home, self._whole)

    def _sure(self, there: Sequence[Aired], now: int) -> list[Aired]:
        """What is on, and what comes too soon to be changed."""
        first, *others = pieces(there)
        sure = list(first)
        for number, one in enumerate(others):
            if one[0].starts_at - now > SURE and (number or self.home == VINYL):
                break
            sure += one
        return sure

    @staticmethod
    def _id(one: Aired) -> str:
        file = _file(one.path)
        return file_id(file) if file else ""

    def _sleeve(self, store: RadioStore, one: Aired) -> Comment | None:
        """What the host says of the album of a track, whoever came too late to hear it."""
        first = self._opening(store, one)
        return self._comment(store, first) if first else None

    def _opening(self, store: RadioStore, one: Aired) -> Aired | None:
        before = store.last_aired(100, self.home, one.number)
        return next((a for a in reversed(before) if a.kind != ALBUM), None)

    # --- Choosing

    def _choosers(self, store: RadioStore) -> Callable[[Sequence[Aired]], Chooser]:
        def chooser(known: Sequence[Aired]) -> Chooser:
            shelf = self._library.shelf()
            near, records = self._library.near, self._library.records
            if self.home == VINYL:
                among = [track for album in records.values() for track in album]
            else:
                among = [t for t in shelf.tracks if t.seconds <= LONGEST * 60]
            made = radio_commands._choosing(
                shelf,
                store,
                explore=balanced,
                surprise=0.15,
                among=among,
                beside=near.links if near else lambda track: (),
            )
            tracks = (shelf.by_path.get(one.path) for one in known)
            made.resume(track for track in tracks if track)
            return made

        return chooser

    def _whole(self, choice: Choice) -> list[Choice]:
        if self.home != VINYL:
            return [choice]
        first, *others = self._library.records[choice.track.album_id]
        return [
            replace(choice, track=first),
            *(Choice(one, ALBUM, "") for one in others),
        ]

    def _work(self) -> None:
        """Think out what comes, then record it. Only when somebody listens."""
        if not self._busy.acquire(blocking=False):
            return
        try:
            for job, name in ((self._think, "programme"), (self._speak, "host")):
                try:
                    job()
                except Exception as error:  # noqa: BLE001 - the radio goes on without
                    self._tell(
                        f"no {name} on {self.home}: {type(error).__name__}: {error}"
                    )
        finally:
            self._busy.release()

    def _think(self) -> None:
        """Have the AI think out what comes after what is sure."""
        now, (count, few) = int(time.time()), THOUGHT[self.home]
        if now - self._asked_at < AGAIN_IN:
            return
        with RadioStore() as store:
            with self._one:
                there = self._there(store, now)
            sure = self._sure(there, now)
            thought = [p for p in pieces(there)[1:] if p[0].kind == KIND]
            if len(thought) >= few:
                return
            if thought:  # go on after what was thought out before
                last = thought[-1][-1].number
                sure = max(sure, [a for a in there if a.number <= last], key=len)
            until = sure[-1].number
            chooser = self._choosers(store)(store.last_aired(AGAIN, self.home, until))
            if not chooser.chosen:
                return
            self._asked_at = now
            config, near = ConfigManager(), self._library.near
            held = settings.shown(config.config.get("host") or {})
            model = config.get("host", "programmer", PROGRAMMER)
            noted: dict[tuple[str, str], list[str]] = {}
            for remark in store.remarks():
                noted.setdefault(remark.song, []).append(remark.text)
            said = {"like": "liked", "ban": "never again"}
            opinions = [
                f"{said[says]}: {artist}, {title}"
                for says, artist, title in store.named_opinions().values()
                if says in said
            ]
            choices = program(
                self._library.shelf(),
                chooser,
                near,
                chooser.chosen[-8:],
                count,
                # Never paid for: without the subscription, the links choose.
                radio_commands.by_agy(model),
                held["language"],
                [
                    f"{one.says} {one.name}".strip() if one.kind != "host" else one.name
                    for one in store.advice(now)
                ],
                opinions[-20:],
                lambda track: noted.get(track.song, []),
                self.home == VINYL,
            )
            with self._one:
                # Meanwhile the radio went on.
                there = store.aired(int(time.time()), station=self.home)
                still = [one for one in there if one.number == until]
                if not still:  # an opinion came meanwhile: think again at once
                    self._asked_at = 0
                    return
                store.unplan(until, self.home)
                rows = [a for c in choices for a in self._whole(c)]
                store.air(timed(rows, still[0].ends_at, self.home))
            self._asked_at = 0
        self._tell(f"{self.home}: {len(choices)} thought out")

    # --- The host

    def _speaks(self, one: Aired) -> bool:
        """Before each album, or before one track in some, always the same ones."""
        if self.home == VINYL:
            return one.kind != ALBUM
        return one.number % every() == 0

    def _comment(self, store: RadioStore, one: Aired) -> Comment | None:
        """What was said of a track already. Of an album, only what was said of it here."""
        some = [
            comment
            for comment in store.comments().get(one.recording, ())
            if (self.home != VINYL or comment.playlist == VINYL)
            and _voice(comment.voice)
        ]
        return some[one.number // every() % len(some)] if some else None

    def _speak(self) -> None:
        """Make what is missing for the next tracks, and give it its time on the air."""
        with RadioStore() as store:
            there = store.aired(int(time.time()), station=self.home)
            if not there:
                return
            if self.home == VINYL and (first := self._opening(store, there[0])):
                self._record(store, first)
            for one in there[1:]:
                if one.starts_at - time.time() > FAR:
                    break
                if self._speaks(one) and not one.voices:
                    self._record(store, one)
                    self._on_time(store, one)

    def _on_time(self, store: RadioStore, one: Aired) -> None:
        with self._one:
            there = store.aired(int(time.time()), station=self.home)
            now = next((a for a in there if a.number == one.number), None)
            comment = self._comment(store, one)
            if not now or not comment or now.starts_at - time.time() < SOON:
                return
            before = store.last_aired(2, self.home, one.number)[0]
            link, _ = store.links().get((before.recording, one.recording), ("", ""))
            voices = [
                (voice, max(1, seconds(place)))
                for voice in (link, comment.voice)
                if voice and (place := _voice(voice))
            ]
            lead = sum(lasts for _, lasts in voices)
            store.speaks(one.number, json.dumps(voices), lead, self.home)

    def _record(self, store: RadioStore, one: Aired) -> None:
        if self._comment(store, one) or one.number in self._tried:
            return
        self._tried.add(one.number)
        shelf = self._library.shelf()
        before = store.last_aired(2, self.home, one.number)[0]
        first, second = (shelf.by_path.get(a.path) for a in (before, one))
        if not first or not second:
            return
        kind, why = picked.tie(shelf, first, second) if before != one else ("", "")
        opens = {1} if self.home == VINYL else ()
        album = self._library.records.get(second.album_id, ()) if opens else ()
        choices = [
            Choice(first, "start", ""),
            Choice(second, kind, one.why or why),
            *(Choice(track, ALBUM, "") for track in album[1:]),
        ]
        radio_commands._present(
            shelf,
            choices,
            store,
            live.default_folder() / "voices",
            NAMES[self.home],
            len(choices) + every(),
            beside={0},
            again={1: ""},
            home=self.home,
            opens=opens,
        )


PROGRAMMER = "gemini-4-neon-medium"  # who thinks out the programmes: a minute or two


def stations(tell: Callable[[str], None]) -> dict[str, Station]:
    library = Library()
    return {home: Station(tell, home, library) for home in NAMES}


def _near(shelf: Shelf) -> Near | None:
    """How the files sound. Without the measures, the other links do."""
    kept = default_lookups_path()
    if not kept.exists():
        return None
    with LookupStore(kept, create=False) as lookups:
        measured = {
            one.key: one.json()
            for one in lookups.answers(sound.SERVICE, sound.KIND)
            if one.key in shelf.by_recording
        }
    return Near(shelf, measured) if measured else None


def _records(shelf: Shelf) -> dict[str, list[Track]]:
    """The albums that can be heard from end to end: no track is missing between two."""
    with LinerDatabase().connection() as conn:
        rows = conn.execute(
            "SELECT a.id, a.entity_id, COALESCE(t.disc_number, 1), "
            "COALESCE(t.track_number, 0), "
            "s.source_url FROM tracks t JOIN albums a ON a.id = t.album_id "
            "JOIN sources s ON s.track_id = t.id AND s.availability = 'available' "
            "ORDER BY a.id, 3, 4, s.source_url"
        ).fetchall()
    copies: dict[tuple[int, str], dict[tuple[int, int], Track | None]] = {}
    for copy, album, disc, number, url in rows:
        path = _in_folder(url, shelf.music)
        place = copies.setdefault((copy, album), {})
        # Several files for one place: a bag of tracks, not a record.
        if (disc, number) in place or not number:
            place[0, 0] = None
        place[disc, number] = shelf.by_path.get(path or "")
    found: dict[str, list[Track]] = {}
    for (_, album), there in copies.items():
        tracks = [one for one in there.values() if one]
        last = {disc: number for disc, number in sorted(there)}
        full = (
            len(tracks) == len(there) == sum(last.values())
            and sorted(last) == list(range(1, len(last) + 1))
            and all(track.album_id == album for track in tracks)
        )
        if full and RECORD[0] <= sum(t.seconds for t in tracks) <= RECORD[1]:
            found.setdefault(album, tracks)
    return found


def _spoken(one: Aired) -> list[tuple[str, int]]:
    said = json.loads(one.voices) if one.voices else []
    return [(voice, lasts) for voice, lasts in said if _voice(voice)]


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
@click.option("--vinyl", is_flag=True, help="The station of whole records.")
@_json
def radio_live(vinyl: bool, as_json: bool) -> None:
    """Show what is on a radio that never stops, and what comes next.

    It goes on by the clock without any listener. The app of the phone tunes in to it:
    one station mixes the tracks, the other plays whole records.
    """
    with _clear_errors():
        found = Station(home=VINYL if vinyl else HOME).shown()
    if as_json:
        click.echo(json.dumps(found, ensure_ascii=False))
        return
    for one in found["items"]:
        if one["host"]:
            continue
        at = time.strftime("%H:%M", time.localtime(one["starts_at"]))
        click.echo(f"{at}  {one['title']} – {one['artist']}")
