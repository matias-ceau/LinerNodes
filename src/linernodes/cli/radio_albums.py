"""Playlists made of whole albums, each played from its first track to its last."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from typing import Any

import click

from ..backend.database.database import LinerDatabase
from ..config.config_manager import ConfigManager
from ..radio.chooser import Chooser, NothingToPlay
from ..radio.find import Entry
from ..radio.making import Piece
from ..radio.shelf import Shelf, Track, _in_folder
from ..radio.spotify import Spotify
from ..radio.talk import TalkError
from ..text import normalize_name
from . import radio_commands
from .radio_commands import _clear_errors, _json, radio
from .radio_maker import LONGEST, Maker, _entry, _of, finish

NAME = "Suite d'albums"
LEAST, MOST = 4, 40  # tracks: a single is no album, and a box holds several
TRIES = 12  # tracks looked at for each album wanted


def of_file(shelf: Shelf, track: Track) -> list[Track]:
    """All that the owner has of the album of a track, in its order."""
    with LinerDatabase().connection() as conn:
        rows = conn.execute(
            "SELECT s.source_url FROM tracks t JOIN albums a ON a.id = t.album_id "
            "JOIN sources s ON s.track_id = t.id AND s.availability = 'available' "
            "WHERE a.entity_id = ? ORDER BY t.disc_number, t.track_number, s.source_url",
            (track.album_id,),
        ).fetchall()
    paths = (_in_folder(url, shelf.music) for (url,) in rows)
    return list(dict.fromkeys(shelf.by_path[p] for p in paths if p in shelf.by_path))


def chosen(
    chooser: Chooser,
    start: list[Track] | None,
    count: int,
    whole: Callable[[Track], Sequence[Entry]],
) -> list[Sequence[Entry]]:
    """Albums that follow one another by the links of the radio."""
    found: list[Sequence[Entry]] = []
    seen: set[tuple[str, str]] = set()
    names: set[tuple[Entry, ...]] = set()  # a compilation has one name for each artist
    try:
        track = chooser.first(start).track
        for _ in range(count * TRIES):
            key = normalize_name(track.artist), normalize_name(track.album)
            if track.album and key not in seen:
                seen.add(key)
                tracks = whole(track)
                if LEAST <= len(tracks) <= MOST and tuple(tracks) not in names:
                    names.add(tuple(tracks))
                    found.append(tracks)
                if len(found) == count:
                    break
            track = chooser.after(track).track
    except NothingToPlay:
        pass
    if not found:
        raise TalkError("aucun album entier ne correspond")
    return found


def make(
    own: bool,
    count: int = 6,
    start: str | None = None,
    genre: str | None = None,
    mood: str = "any",
    name: str = "",
    host: bool = True,
    named: Sequence[dict[str, Any]] = (),
    maker: Maker | None = None,
) -> dict[str, Any]:
    """Make the playlist, of the albums named, else of those the radio chooses."""
    missing: list[str] = []
    albums: list[Sequence[Entry]] = []
    if named:
        shelf = radio_commands._shelf(LONGEST) if own else None
        for one in named:
            tracks = (
                _owned(shelf, one["artist"], one["title"])
                if shelf
                else [
                    _of(f) for f in Spotify().named_album(one["artist"], one["title"])
                ]
            )
            if tracks:
                albums.append(tracks)
            else:
                missing.append(f"{one['title']}, {one['artist']}")
        if not albums:
            raise TalkError("aucun de ces albums n'a été trouvé")
    else:
        spotify = None if own else Spotify()
        with radio_commands._chooser(
            start, genre, mood, 40, 15, None, surprise=20, spotify=not own
        ) as (shelf, chooser, _, first):

            def whole(track: Track) -> list[Entry]:
                if spotify:
                    return [_of(found) for found in spotify.album(track.uri)]
                return [_entry(one, one.path) for one in of_file(shelf, track)]

            albums = chosen(chooser, first, count, whole)
    pieces = [Piece(entry) for album in albums for entry in album]
    maker = maker or Maker()
    said = maker.save(_free(name or NAME) if own else name or NAME, own, pieces, host)
    names = [f"« {a[0].album} », {a[0].artist}" for a in albums]
    return {
        **said,
        "answer": f"{said['answer']} : {' ; '.join(names)}",
        "missing": [*missing, *said["missing"]],
    }


def _owned(shelf: Shelf, artist: str, title: str) -> list[Entry]:
    who, what = normalize_name(artist), normalize_name(title)
    same = [
        t
        for t in shelf.tracks
        if normalize_name(t.album) == what and who in normalize_name(t.artist)
    ]
    return [_entry(one, one.path) for one in of_file(shelf, same[0])] if same else []


def _free(name: str) -> str:
    """A name that no playlist of the files has: the radio never writes over one."""
    local = radio_commands._local(ConfigManager())
    taken = {p.stem.casefold() for p in local.folder.glob("*.m3u")} if local else set()
    number, free = 1, name
    while re.sub(r"[^\w ,.-]", "_", free).strip(" .").casefold() in taken:
        number += 1
        free = f"{name} {number}"
    return free


def by_talk(one: dict[str, Any], own: bool) -> list[str]:
    """What the host was asked to do, and the lines that tell it."""
    keys = "count", "genre", "mood", "name"
    asked = {key: one[key] for key in keys}
    said = make(own, start=one["from"], named=one["albums"], **asked)
    return [said["answer"], *(f"Introuvable : {name}" for name in said["missing"])]


@radio.command("albums")
@click.option("--count", default=6, show_default=True, type=click.IntRange(1, 30))
@click.option("--from", "start", help="Start from this artist, album or title.")
@click.option("--genre", help="Keep to the albums of this genre.")
@click.option(
    "--mood",
    default="any",
    show_default=True,
    type=click.Choice(["any", "calm", "lively"]),
)
@click.option("--name", default="", help="Of the playlist.")
@click.option(
    "--spotify", is_flag=True, help="In Spotify, else of your files, for the app."
)
@click.option("--host/--no-host", default=True, show_default=True)
@_json
def radio_albums(
    count: int,
    start: str | None,
    genre: str | None,
    mood: str,
    name: str,
    spotify: bool,
    host: bool,
    as_json: bool,
) -> None:
    """Make a new playlist of whole albums. The host presents each album as it opens."""
    with _clear_errors():
        try:
            said = make(not spotify, count, start, genre, mood, name, host)
            finish()  # or the host would be cut with this command
        except TalkError as error:
            raise click.ClickException(str(error)) from error
    if as_json:
        click.echo(json.dumps(said, ensure_ascii=False))
        return
    click.echo(said["answer"])
    for missing in said["missing"]:
        click.echo(f"Not found: {missing}")
