"""What the owner thinks and writes of a track, from the app or a command.

It is kept at once, and goes to their notes in Markdown a moment later: to know which note
it belongs to, the library has to be read.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple

import click

from ..backend.database.database import LinerDatabase
from ..config.config_manager import ConfigManager
from ..knowledge_graph.note_people import NotePeople
from ..knowledge_graph.notes import NoteError
from ..radio import journal, live
from ..radio.shelf import Track
from ..radio.spotify import Found
from ..radio.store import RadioStore, Remark
from ..text import normalize_name, normalize_title
from . import radio_commands
from .radio_commands import _clear_errors, _json, radio
from .radio_live import owned

Tell = Callable[[str], None]


class Known(NamedTuple):
    """A track by what it was shown as."""

    recording: str
    artist: str
    title: str
    album: str = ""
    uri: str = ""  # on Spotify


def known(identity: str) -> Known | None:
    """A track by its file, else by its recording or address in what was presented."""
    for one in live.read(live.default_folder())["tracks"]:
        if identity in (one["id"], one["uri"]):
            names = one["artist"], one["title"], one.get("album") or ""
            return Known(one["id"], *names, one["uri"])
    if file := owned(identity):
        return Known(file.recording, file.artist, file.title, file.album)
    with RadioStore() as store:
        given = store.given(identity)
    return Known(identity, *given) if given else None


def _own(identity: str) -> Track | None:
    try:
        shelf = radio_commands._shelf()
    except click.ClickException:  # nothing at home
        return None
    return shelf.by_path.get(identity) or shelf.by_recording.get(identity)


def outcome(says: str, one: Known) -> str:
    """What an opinion changes, for who gave it."""
    title = f"« {one.title} »"
    if says == "like":
        return (
            f"Aimé : {title}. Il reviendra plus souvent, et ce qui lui ressemble aussi."
        )
    if says == "ban":
        return f"Plus jamais : {title}. La radio ne le choisira plus."
    return f"Avis retiré : {title}"


def mark(tracks: Sequence[dict[str, Any]]) -> None:
    """Add to the tracks of a playlist what the owner thinks and wrote of them.

    By the song: the same one has an ID at home, and another on Spotify.
    """
    with RadioStore() as store:
        named, remarks = store.named_opinions(), store.remarks()
    said = {_song(artist, title): says for says, artist, title in named.values()}
    notes: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for one in remarks:
        shown = {"id": one.number, "text": one.text, "at": one.at}
        notes.setdefault(one.song, []).append(shown)
    for track in tracks:
        song = _song(track.get("artist") or "", track.get("title") or "")
        opinion = said.get(song, "none")
        track["opinion"] = "" if opinion == "none" else opinion
        track["notes"] = notes.get(song, [])


def _song(artist: str, title: str) -> tuple[str, str]:
    return normalize_name(artist), normalize_title(title)


def keep(store: RadioStore, one: Known, text: str) -> Remark:
    now = int(time.time())
    names = one.artist, "", one.album, "", None, one.title
    return store.remark(Remark(0, now, one.recording, *names, text))


class Notes:
    """Takes what the app writes, and puts it in the notes afterwards."""

    def __init__(self, tell: Tell) -> None:
        self._tell, self._work = tell, ThreadPoolExecutor(1)

    def note(
        self, identity: str, text: str, forget: int | None = None
    ) -> dict[str, Any]:
        """Keep a remark, or take one back. Raises LookupError for an unknown track."""
        one = known(identity)
        with RadioStore() as store:
            gone = None
            if forget is not None:
                gone = store.unremark(int(time.time()), forget)
                if gone is None:
                    raise LookupError(f"no remark {forget}")
            if text:
                if one is None:
                    raise LookupError(identity)
                keep(store, one, text)
        self._work.submit(self._write, [gone] if gone else [])
        track = {"artist": one.artist, "title": one.title} if one else {}
        mark([track])
        told = "Note enregistrée" if text else "Note retirée"
        return {"told": told, "notes": track["notes"]}

    def _write(self, gone: list[Remark]) -> None:
        try:
            for line in write(gone):
                self._tell(line)
        except Exception as error:  # noqa: BLE001 - it is kept, and tried with the next one
            self._tell(f"not in the notes: {type(error).__name__}: {error}")


def write(gone: Sequence[Remark] = ()) -> list[str]:
    """Bring the notes in Markdown to what the owner wrote. Returns what could not go in."""
    config = ConfigManager()
    with RadioStore() as store:
        for one in store.remarks():
            if not one.artist_id and not one.album_id:
                _place(store, one)
        there = store.remarks()
    book = radio_commands._notebook(config)
    if book is None:
        return ["there is no folder of notes"]
    plan = journal.remarks(book, there, gone)
    try:
        NotePeople(book.notes, LinerDatabase()).apply(plan)
    except (NoteError, OSError, sqlite3.Error) as error:
        return [f"the notes are left as they are: {error}"]
    return [f"{why}: {', '.join(names)}" for why, names in plan.skipped.items()]


def _place(store: RadioStore, one: Remark) -> None:
    """Find whose track it is, and from which album."""
    for told in store.told().values():  # the host spoke of it: it was looked for then
        if told.recording == one.recording and (told.artist_id or told.album_id):
            album = told.album or one.album
            store.place(one.number, told.artist_id, album, told.album_id, told.year)
            return
    track = _own(one.recording)
    shelf = radio_commands._shelf() if track else None
    if track is None and one.recording.startswith("spotify:track:"):
        artists = (("", one.artist),)
        found = Found(one.recording, one.title, artists, one.album, None, 0)
        shelf, choices = radio_commands._picked([found])
        track = choices[0].track
    if track is None or shelf is None:
        return
    group, artist = radio_commands._about(shelf, track)
    if artist or group:
        store.place(one.number, artist, track.album or one.album, group, track.year)


@radio.command("note")
@click.argument("track", default="")
@click.argument("text", default="")
@click.option("--forget", type=int, help="Take back the remark of this number.")
@_json
def radio_note(track: str, text: str, forget: int | None, as_json: bool) -> None:
    """Write TEXT about TRACK, or show what was written.

    TRACK is an "id" or "uri" of `linernodes radio show --json`, or the path of a file from
    the music folder. The host reads the remarks to speak of the track, and they go to its
    note in Markdown.
    """
    with _clear_errors():
        if forget is None and not text:
            with RadioStore() as store:
                found = store.remarks()
            if track and (one := known(track)):
                found = [r for r in found if r.song == _song(one.artist, one.title)]
            if as_json:
                said = [r._asdict() for r in found]
                click.echo(json.dumps(said, ensure_ascii=False))
                return
            for r in found:
                click.echo(f"{r.number}: {r.title} – {r.artist}: {r.text}")
            return
        gone = []
        with RadioStore() as store:
            if forget is not None:
                taken = store.unremark(int(time.time()), forget)
                if taken is None:
                    raise click.ClickException(f"No remark has the number {forget}.")
                gone = [taken]
            if text:
                one = known(track)
                if one is None:
                    raise click.ClickException(f"Unknown track: {track}")
                keep(store, one, " ".join(text.split()))
        trouble = write(gone)
    for line in trouble:
        click.echo(f"Not in the notes, {line}", err=True)
    if as_json:
        click.echo(json.dumps({"done": True, "trouble": trouble}, ensure_ascii=False))
    else:
        click.echo("Kept." if text else "Taken back.")
