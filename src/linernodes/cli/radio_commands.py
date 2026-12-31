"""The radio: play, plan, write a playlist, and say what one thinks of a track."""

from __future__ import annotations

import json
import math
import os
import random
import re
import signal
import sqlite3
import time
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager, nullcontext, suppress
from pathlib import Path
from typing import Any, cast

import click
from rich.console import Console
from rich.markup import escape

from ..backend.database.database import LinerDatabase
from ..config.config_manager import ConfigManager
from ..history import HistoryStore
from ..history.store import default_history_path
from ..knowledge_graph import wikidata
from ..knowledge_graph.lookups import LookupStore, default_lookups_path
from ..knowledge_graph.note_people import NotePeople
from ..knowledge_graph.notes import NoteError, ObsidianNotes
from ..knowledge_graph.polite_client import PoliteClient, ServiceError
from ..radio import journal, live, picked, settings, sound, stories
from ..radio.chooser import Choice, Chooser, NothingToPlay
from ..radio.host import (
    HostError,
    Piece,
    articles,
    by_agy,
    gaps,
    material,
    openings,
    places,
    record,
    subjects,
    told,
    write,
)
from ..radio.knowing import touching
from ..radio.local import Item, Local, file_id
from ..radio.locate import Locator
from ..radio.navidrome import last_played, opinions
from ..radio.openrouter import OpenRouter, OpenRouterError, find_key
from ..radio.player import Radio, connect
from ..radio.playlist import Spoken, check_owned, write_playlist
from ..radio.shelf import Shelf, Track
from ..radio.spotify import NAME, Found, Spotify
from ..radio.spotify_shelf import SpotifyShelf
from ..radio.store import Advice, Comment, Opinion, RadioStore, Told
from ..radio.talk import TIES
from ..radio.taste import Taste, by_song, kind_of, votes
from ..sources.beets_source import BeetsSource
from ..text import normalize_name, normalize_title
from .sync_commands import _clear_errors, _tell_skipped, notes

AT_ONCE = 4  # voices asked for together
DEAREST = 0.05  # dollars: more than any piece costs


def _folders() -> Iterator[Path]:
    """Where the music MPD plays may be: its own setting, else what beets fills."""
    config = ConfigManager()
    yield Path(config.get("mpd", "music_dir", "~/Music")).expanduser().absolute()
    for name, beets in (config.get_all().get("sources", {}).get("beets") or {}).items():
        yield BeetsSource(name, beets).directory


def _shelf(longest: int = 15) -> Shelf:
    library, path = LinerDatabase(), default_history_path()
    with HistoryStore(path) if path.exists() else nullcontext() as history:
        for music in _folders():
            shelf = Shelf(library, history, music, longest * 60)
            if shelf.by_path:
                return _taught(shelf)
    raise click.ClickException(
        "No track of the library is in the music folder. Run `linernodes sync`, or name "
        "the folder MPD plays: linernodes config set mpd music_dir FOLDER"
    )


def _spotify_shelf(
    longest: int, unheard: bool = False, made: type[SpotifyShelf] = SpotifyShelf
) -> SpotifyShelf:
    library, path = LinerDatabase(), default_history_path()
    if not path.exists():
        raise click.ClickException("No listen is known yet: linernodes sync")
    kept = default_lookups_path()
    with (
        HistoryStore(path) as history,
        LookupStore(kept, create=False) if kept.exists() else nullcontext() as lookups,
    ):
        for music in _folders():
            shelf = made(library, history, lookups, music, longest * 60, unheard)
            if any(track.owned for track in shelf.tracks):
                break
    if not shelf.tracks:
        raise click.ClickException("No listen says which Spotify track it was.")
    return _taught(shelf)


def _taught[S: Shelf](shelf: S) -> S:
    """The same, with what the owner corrected."""
    with RadioStore() as store:
        facts = store.facts()
    shelf.learn(
        [one.names for one in facts if one.kind == "same"],
        [(one.kind, *one.names) for one in facts if one.kind in TIES],  # type: ignore[misc]
        [one.names for one in facts if one.kind == "genres"],
    )
    return shelf


def _player() -> Any:
    config = ConfigManager()
    return connect(
        str(config.get("mpd", "host", "localhost")),
        int(config.get("mpd", "port", 6600)),
    )


def _options(command: Callable[..., None]) -> Callable[..., None]:
    for option in reversed(
        (
            click.option(
                "--from", "start", help="Start from this artist, album or title."
            ),
            click.option(
                "--mood",
                default="any",
                show_default=True,
                type=click.Choice(["any", "calm", "lively"]),
                help="Keep to the calm or the lively third of your music.",
            ),
            click.option("--genre", help="Keep to the albums of this genre."),
            click.option(
                "--explore",
                default=40,
                show_default=True,
                type=click.IntRange(0, 100),
                help="How much of what you never or hardly heard, in percent.",
            ),
            click.option(
                "--surprise",
                default=20,
                show_default=True,
                type=click.IntRange(0, 100),
                help="How often to forget your tastes, in percent.",
            ),
            click.option(
                "--longest",
                default=15,
                show_default=True,
                type=click.IntRange(1),
                help="No track longer than this, in minutes.",
            ),
            click.option("--seed", type=int, help="The same seed, the same choices."),
        )
    ):
        command = option(command)
    return command


def every(default: int = settings.EVERY) -> int:
    """How many tracks go between two words of the host, about."""
    known = ConfigManager().config.get("host") or {}
    return settings.shown(known)["every"] if known.get("every") else default


def every_option(default: int) -> Any:
    return click.option(
        "--every",
        default=lambda: every(default),
        show_default=f"{default}, or the setting `every` of the host",
        type=click.IntRange(2),
        help="How many tracks between two words of the host, about.",
    )


def _hosted(command: Callable[..., None]) -> Callable[..., None]:
    every = every_option(4)
    host = click.option(
        "--host", is_flag=True, help="With a host, who tells what ties the tracks."
    )
    return host(every(command))


_json = click.option("--json", "as_json", is_flag=True, help="For a program to read.")


def _said_in_navidrome() -> tuple[set[str], set[str]]:
    """The files liked and banned from the phone or the page of Navidrome."""
    config = ConfigManager()
    database = config.get("navidrome", "database")
    if not database:
        return set(), set()
    try:
        return opinions(Path(database), str(config.get("navidrome", "music", "")))
    except sqlite3.Error as error:
        click.echo(f"The hearts of Navidrome cannot be read: {error}", err=True)
        return set(), set()


@contextmanager
def _chooser(
    start: str | None,
    genre: str | None,
    mood: str,
    explore: int,
    longest: int,
    seed: int | None,
    surprise: int = 0,
    spotify: bool = False,
    liked: Iterable[str] = (),
    discover: int = 0,
    account: Spotify | None = None,  # where to find what was never heard
) -> Iterator[tuple[Shelf, Chooser, RadioStore, list[Track] | None]]:
    with _clear_errors(), RadioStore() as store:
        hearts, found = set(liked), {}
        if spotify:
            shelf = _spotify_shelf(longest, discover > 0)
            if account:
                known = hearts | store.last_given().keys()
                found = {
                    "discover": discover / 100,
                    "locate": Locator(account, shelf, known),
                }
        else:
            shelf = _shelf(longest)
        among = shelf.genre(genre) if genre else None
        if among == []:
            raise click.ClickException(f"No track of the genre {genre!r}.")
        if mood in ("calm", "lively"):
            suited = _at_one_end(shelf, mood == "lively")
            among = [t for t in suited if among is None or t in set(among)]
            if not among:
                raise click.ClickException(f"No {mood} track of the genre {genre!r}.")
        first = shelf.find(start) if start else None
        if first == []:
            raise click.ClickException(f"Nothing named {start!r} can be played.")
        yield (
            shelf,
            _choosing(
                shelf,
                store,
                hearts,
                explore=explore / 100,
                surprise=surprise / 100,
                among=among,
                rng=random.Random(seed),
                **found,
            ),
            store,
            first,
        )


def _choosing(
    shelf: Shelf, store: RadioStore, hearts: Iterable[str] = (), **how: Any
) -> Chooser:
    """A chooser that knows the hearts given elsewhere, too."""
    liked, banned = _said_in_navidrome()
    liked |= set(hearts)
    by_path = shelf.by_path
    return Chooser(
        shelf,
        store,
        liked=[t.recording for t in shelf.tracks if liked & {t.uri, t.path}],
        banned=[by_path[file].recording for file in banned if file in by_path],
        **how,
    )


def _at_one_end(shelf: Shelf, lively: bool) -> list[Track]:
    kept = default_lookups_path()
    if kept.exists():
        with LookupStore(kept, create=False) as lookups:
            found = sound.third(shelf, sound.scale(lookups), lively)
        if found:
            return found
    raise click.ClickException(
        "How your music sounds is not known yet: linernodes radio sound"
    )


def _several(chooser: Chooser, start: list[Track] | None, count: int) -> list[Choice]:
    """As many choices as asked for, or as there are."""
    choices = [chooser.first(start)]
    try:
        while len(choices) < count:
            choices.append(chooser.after(choices[-1].track))
    except NothingToPlay:
        pass
    return choices


def _tell(console: Console, shelf: Shelf, track: Track, why: str = "") -> None:
    year = f", {track.year}" if track.year else ""
    console.print(
        f"[bold]{escape(track.title)}[/bold] – {escape(track.artist)} "
        f"[dim]({escape(track.album)}{year})[/dim]",
        soft_wrap=True,
    )
    for said in filter(None, (why, *shelf.about(track))):
        console.print(f"  {escape(said)}", soft_wrap=True)


def _facts(shelf: Shelf, track: Track, why: str = "") -> dict[str, Any]:
    """What `_tell` shows, for a program."""
    return {
        "id": track.recording,
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "year": track.year,
        "seconds": track.seconds,
        "why": why,
        "labels": sorted(map(shelf.name, track.labels)),
        "about": shelf.about(track),
        "genres": sorted(map(shelf.name, track.genres)),
        "times_heard": track.heard,
        "owned": track.owned,
        "file": track.path if track.owned else None,
        "spotify": track.uri or None,
    }


def _print(
    shelf: Shelf, choices: list[Choice], as_json: bool, last: str = "", **more: Any
) -> None:
    if as_json:
        tracks = [
            {**_facts(shelf, c.track, c.why), "surprise": c.surprise} for c in choices
        ]
        click.echo(json.dumps({**more, "tracks": tracks}, ensure_ascii=False))
        return
    console = Console(highlight=False)
    for choice in choices:
        _tell(console, shelf, choice.track, choice.why)
    if last:
        console.print(escape(last), soft_wrap=True)


def _remember(store: RadioStore, choices: list[Choice]) -> None:
    store.offered(
        int(time.time()),
        [
            (c.track.recording, c.track.artist, c.track.title, c.kind, c.why)
            for c in choices
        ],
    )


@click.group()
def radio() -> None:
    """A radio of your own music, where each track follows from the one before."""


@radio.command("play")
@_options
def radio_play(**options: Any) -> None:
    """Play through MPD until you stop it (Ctrl-C) or play something else."""
    console = Console(highlight=False)
    # A closed terminal ends the radio as Ctrl-C does.
    for ending in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(ending, signal.default_int_handler)
    with (
        _chooser(**options) as (shelf, chooser, store, start),
        closing(_player()) as mpd,
    ):

        def announce(choice: Choice) -> None:
            console.print(f"[dim]{time.strftime('%H:%M')}[/dim]", end=" ")
            _tell(console, shelf, choice.track, choice.why)

        try:
            ended = Radio(mpd, chooser, store, announce).run(start)
        except KeyboardInterrupt:
            ended = "what plays goes on to its end"
        console.print(f"The radio is over: {escape(ended)}.")


@radio.command("plan")
@click.option(
    "--tracks", default=10, show_default=True, type=click.IntRange(1), help="How many."
)
@click.option("--spotify", is_flag=True, help="Among what you heard on Spotify.")
@_json
@_options
def radio_plan(tracks: int, as_json: bool, **options: Any) -> None:
    """Show what the radio would play, and why. Plays nothing."""
    with _chooser(**options) as (shelf, chooser, _, start):
        _print(shelf, _several(chooser, start, tracks), as_json)


@radio.command("playlist")
@click.argument("file", type=click.Path(dir_okay=False, path_type=Path))
@click.option(
    "--tracks", default=40, show_default=True, type=click.IntRange(1), help="How many."
)
@_json
@_options
def radio_playlist(file: Path, tracks: int, as_json: bool, **options: Any) -> None:
    """Write what the radio would play to FILE, as an M3U playlist."""
    with _chooser(**options) as (shelf, chooser, _, start):
        choices = _several(chooser, start, tracks)
        write_playlist(file, choices, shelf.music)
        if as_json:
            _print(shelf, choices, True, playlist=str(file))
            return
        minutes = sum(choice.track.seconds for choice in choices) // 60
        click.echo(
            f"{len(choices)} tracks, {minutes // 60} h {minutes % 60:02}: {file}"
        )


@radio.command("navidrome")
@click.option(
    "--tracks", default=40, show_default=True, type=click.IntRange(1), help="How many."
)
@click.option("--name", help="Of the playlist. Another name is another playlist.")
@_hosted
@_json
@_options
def radio_navidrome(
    tracks: int,
    name: str | None,
    host: bool,
    every: int,
    as_json: bool,
    **options: Any,
) -> None:
    """Write a playlist into Navidrome, for its page and the apps of the phone.

    From there, a heart or 4 stars bring a track back more often, and one star never again.
    """
    config = ConfigManager()
    folder, music = (config.get("navidrome", key) for key in ("playlists", "music"))
    if not folder or not music:
        raise click.ClickException(
            "Where Navidrome reads is not known. Its playlists folder, as seen here: "
            "linernodes config set navidrome playlists FOLDER. The music folder, as "
            "Navidrome sees it: linernodes config set navidrome music FOLDER"
        )
    place = Path(folder).expanduser()
    if not place.is_dir():
        raise click.ClickException(f"There is no folder {place}")
    mood = options["mood"]
    name = name or "LinerNodes radio" + (f", {mood}" if mood != "any" else "")
    file = re.sub(r"[^\w ,.-]", "_", name).strip(" .") or "radio"
    with _chooser(**options) as (shelf, chooser, store, start):
        choices = _several(chooser, start, tracks)
        path = place / "linernodes" / f"{file}.m3u"
        path.parent.mkdir(exist_ok=True)
        check_owned(path)
        voices = path.parent / f"{path.stem} voices"
        pieces, said = (
            _present(shelf, choices, store, voices, name, every) if host else ({}, [])
        )
        write_playlist(path, choices, shelf.music, name, music, pieces)
        store.attend(int(time.time()), file_id(path), "there")
        _remember(store, choices)
        # What was said stays in the store, and its sound out of sight of Navidrome.
        kept = {Path(piece.file).name for piece in pieces.values()}
        live.put_aside(voices, kept, live.default_folder() / live.KEPT)
        _print_said(said, as_json)
        last = f'{len(choices)} tracks in Navidrome, playlist "{name}"'
        _print(shelf, choices, as_json, last, playlist=name, host=said)


def _print_said(said: list[dict[str, str]], as_json: bool) -> None:
    for one in () if as_json else said:
        click.echo(f"Before {one['before']}: {one['text']}\n")


class Purse:
    """What the host may cost, and who writes: the subscription first, else what is paid."""

    def __init__(self, store: RadioStore, config: ConfigManager, playlist: str) -> None:
        self.store, self.config, self.playlist = store, config, playlist
        self.month = float(config.get("host", "month", settings.MONTH))
        year, month = time.localtime()[:2]
        self.first = int(time.mktime((year, month, 1, 0, 0, 0, 0, 0, -1)))
        self.paid: OpenRouter | None = None
        self.mind = ""  # who writes for free, when it is not the usual one

    def spent(self) -> float:
        return self.store.spent(self.first)

    def check(self) -> None:
        spent = self.spent()
        if spent >= self.month:
            raise HostError(f"{spent:.2f} dollars this month, {self.month:.2f} allowed")

    def open(self) -> OpenRouter:
        if self.paid is None:
            file = self.config.get("host", "key_file")
            paid = OpenRouter(find_key(Path(file) if file else None))
            self.check()
            reserve = float(self.config.get("host", "reserve", 3.0))
            if paid.left() < reserve:
                raise HostError(
                    f"less than {reserve:.2f} dollars are left on OpenRouter"
                )
            self.paid = paid
        return self.paid

    def write(self, prompt: str, pictures: Sequence[bytes] = ()) -> str:
        seen = (pictures,) if pictures else ()
        try:
            usual = self.config.get("host", "agy", "gemini-4-neon-low")
            ask = by_agy(self.mind or usual)
            return ask(prompt, *seen)
        except HostError as error:
            click.echo(f"{error}: writing with OpenRouter", err=True)
        paid = self.open()
        self.check()
        model = self.config.get("host", "writer", "google/gemini-3.8-flash")
        text, cost = paid.write(model, prompt, *seen)
        self.store.spoke(int(time.time()), self.playlist, "", "", cost)
        return text


# The new pieces and their texts by place, whether more come, and what stopped the host.
Ready = Callable[[Mapping[int, Spoken], Mapping[int, str], bool, str], None]


PLACES = ("voices", live.KEPT)  # where the sound of a comment may be
ENOUGH = 2  # comments of a track, made for other playlists: no more are paid for


def _present(
    shelf: Shelf,
    choices: list[Choice],
    store: RadioStore,
    folder: Path,
    playlist: str,
    every: int,
    stories_first: bool = False,  # to speak where there is the most to tell
    beside: Collection[int]
    | None = None,  # speak only where they are missed around these
    again: Mapping[int, str]
    | None = None,  # and here, whatever is around: what to tell
    ready: Ready | None = None,
    home: str = "",  # the address of a playlist that may be played in any order
    opens: Collection[int] = (),  # albums to present there, at length
) -> tuple[dict[int, Spoken], list[dict[str, str]]]:
    """What the host says, by the number of the track it comes before.

    A radio without its host is still a radio: what fails is told, and left out.
    `ready` gets the pieces as they are made, and is always called at the end.
    With `home`, what ties two tracks has a voice of its own, and what is said of a track
    is attached to it. Without, all is one piece.
    """
    config, now = ConfigManager(), int(time.time())
    fresh: dict[int, Spoken] = {}
    texts: dict[int, str] = {}
    trouble = ""
    spoken: dict[int, Spoken] = {}
    said: list[dict[str, str]] = []
    purse = Purse(store, config, playlist)
    try:
        paid = purse.open()
        writer, check = purse.write, purse.check
        where = openings(choices) or places(choices, every)
        some = choices if stories_first else [choices[n] for n in where]
        _ask_stories(shelf, some, config)
        with LookupStore(default_lookups_path()) as lookups:

            def story(mbid: str) -> str:
                return stories.text(lookups, mbid)

            if beside is not None:
                some_ = set(again or ())
                missed = gaps(choices, some_.union(beside), every, told(shelf, story))
                where = sorted(some_.union(missed))
            elif stories_first:
                where = places(choices, every, told(shelf, story))
            if whole := openings(choices):  # they present the albums, not the tracks
                missed = set(whole) - set(beside or ())
                where = sorted(missed | set(again or ()))
            if not where:
                if ready:
                    ready({}, {}, False, "")
                return spoken, said
            book, facts = _notebook(config), store.facts()
            noted: dict[tuple[str, str], list[str]] = {}
            for remark in store.remarks():
                noted.setdefault(remark.song, []).append(remark.text)

            def corrected(place: int) -> list[str]:
                near = [one.track for one in choices[max(0, place - 1) : place + 1]]
                names = [n for t in near for n in (t.artist, t.title, t.album)]
                names += [shelf.name(a) for t in near for a in t.artists]
                asked = (again or {}).get(place)
                return [*touching(facts, names), *([asked] if asked else [])]

            given = material(
                shelf,
                choices,
                where,
                story,
                lambda one: _words(book, shelf, one),
                corrected,
                _years(),
                lambda one: noted.get(one.track.song, []),
                opens,
            )
        advice = [a.name for a in store.advice(now) if a.kind == "host"]
        held = settings.shown(config.config.get("host") or {})
        pieces = write(
            writer,
            given,
            held["language"],
            [*filter(None, [held["tone"]]), *advice],
            # Not what they had said of it, when it is to be said again.
            [
                *(
                    one.text
                    for place in again or ()
                    for one in store.comments().get(choices[place].track.recording, ())
                ),
                *store.last_said(30),
            ],
            held["name"],
            settings.LENGTHS["long" if opens else held["length"]],
        )
        model = config.get("host", "model", settings.MODEL)
        voice = held["voice"]
        ready_made: dict[int, Comment] = {}
        if home:
            attached = store.comments()
            for piece in pieces:
                recording = choices[piece.place].track.recording
                some_c = [
                    one
                    for one in attached.get(recording, [])
                    if any((folder.parent / at / one.voice).exists() for at in PLACES)
                ]
                mine = [one for one in some_c if one.playlist == home]
                if piece.place in (again or ()) or piece.link is None:
                    continue
                if mine or len(some_c) >= ENOUGH:
                    ready_made[piece.place] = (mine or some_c)[0]
        else:
            pieces = [Piece(p.place, p.whole) for p in pieces]

        def speaks(text: str) -> Future[tuple[bytes, float]] | None:
            return pool.submit(paid.speak, model, voice, text) if text else None

        with ThreadPoolExecutor(AT_ONCE) as pool:
            while pieces:
                check()
                # One at a time near the limit of the month, to stop right at it.
                far = purse.spent() + AT_ONCE * DEAREST < purse.month
                some, pieces = (
                    pieces[: AT_ONCE if far else 1],
                    pieces[AT_ONCE if far else 1 :],
                )
                calls = [
                    (
                        speaks(p.link or ""),
                        speaks("" if p.place in ready_made else p.text),
                    )
                    for p in some
                ]
                wait([call for two in calls for call in two if call])
                # What was paid is written down first, whatever failed beside it.
                for piece, (tie, call) in zip(some, calls, strict=True):
                    recording = choices[piece.place].track.recording
                    if tie and not tie.exception():
                        cost = tie.result()[1]
                        store.spoke(now, playlist, recording, piece.link or "", cost)
                    if call and not call.exception():
                        cost = call.result()[1]
                        store.spoke(now, playlist, recording, piece.text, cost)
                        store.tell(_telling(shelf, choices[piece.place], piece.text))
                for piece, (tie, call) in zip(some, calls, strict=True):
                    track = choices[piece.place].track
                    title = f"Radio: {track.artist}, {track.title}"
                    old, text = ready_made.get(piece.place), piece.text
                    if call:
                        made = record(call.result()[0], text, title, folder)
                    else:
                        assert old
                        made, text = (
                            Spoken(f"{folder.name}/{old.voice}", title, 0),
                            old.text,
                        )
                    if home and piece.link is not None:
                        if call:
                            one = Comment(Path(made.file).name, text, home)
                            instead = piece.place in (again or ())
                            store.comment(now, track.recording, one, instead)
                        file = ""
                        if tie:
                            sound = tie.result()[0]
                            file = Path(
                                record(sound, piece.link, title, folder).file
                            ).name
                        place = piece.place
                        before = choices[place - 1].track.recording if place else ""
                        store.link(now, home, before, track.recording, file, piece.link)
                    spoken[piece.place] = fresh[piece.place] = made
                    texts[piece.place] = text
                    said.append(
                        {
                            "before": track.title,
                            "id": track.recording,
                            "text": text,
                        }
                    )
                if ready and pieces:
                    ready(fresh, texts, True, "")
                    fresh = {}
    except (HostError, OpenRouterError, ServiceError) as error:
        click.echo(f"The host is cut short: {error}", err=True)
        trouble = str(error) or type(error).__name__
    if ready:
        ready(fresh, texts, False, trouble)
    if said:
        _write_down(store, config, purse)
    return spoken, said


def _years() -> Callable[[Choice], dict[str, int]]:
    """How often each track was heard in the years that are over: this no longer changes."""
    if not default_history_path().exists():
        return lambda choice: {}
    found: dict[tuple[str, str], dict[str, int]] = {}
    with HistoryStore(default_history_path()) as history:
        rows = history.conn.execute(
            "SELECT artist, title, strftime('%Y', listened_at, 'unixepoch', 'localtime') "
            "AS year, COUNT(*) FROM listens GROUP BY 1, 2, 3 ORDER BY 3"
        ).fetchall()
    for artist, title, year, times in rows:
        if year < time.strftime("%Y"):
            song = normalize_name(artist), normalize_title(title)
            known = found.setdefault(song, {})
            known[year] = known.get(year, 0) + times
    return lambda choice: found.get(choice.track.song, {})


def _notebook(config: ConfigManager) -> journal.Notebook | None:
    """The notes of the owner, if they keep some."""
    folder = Path(config.get("notes", "dir")).expanduser()
    if not folder.is_dir():
        return None
    return journal.Notebook(ObsidianNotes(folder), LinerDatabase())


def _about(shelf: Shelf, track: Track) -> tuple[str, str]:
    """The MusicBrainz IDs of its album and of its artist, when they are sure."""
    artists = sorted(track.artists)
    named = [
        a
        for a in artists
        if normalize_name(shelf.name(a)) == normalize_name(track.artist)
    ]
    sure = named if len(named) == 1 else artists if len(artists) == 1 else [""]
    return shelf.groups.get(track.album_id, ""), sure[0].removeprefix("artist:")


def _words(book: journal.Notebook | None, shelf: Shelf, choice: Choice) -> str:
    if book is None:
        return ""
    track = choice.track
    group, artist = _about(shelf, track)
    return book.words(group, track.artist, artist, track.album)


def _telling(shelf: Shelf, choice: Choice, text: str, at: int | None = None) -> Told:
    """A story with all it takes to find its note later."""
    track = choice.track
    group, artist = _about(shelf, track)
    with LookupStore(default_lookups_path()) as lookups:
        found = [stories.address(lookups, one) for one in articles(shelf, choice)]
    return Told(
        int(time.time()) if at is None else at,
        track.recording,
        # "Hamza, Damso" is a credit: the note is the one of Hamza.
        shelf.name(f"artist:{artist}") if artist else track.artist,
        artist,
        track.album,
        group,
        track.year,
        track.title,
        text,
        list(dict.fromkeys(filter(None, found))),
    )


def _write_down(store: RadioStore, config: ConfigManager, purse: Purse) -> None:
    """Put what was told into the notes. A radio without its notes is still a radio."""
    try:
        if _notebook(config) is None:
            return
        journal.distill(store, purse.write)
        book = _notebook(config)  # read again: the writer took its time
        assert book is not None
        plan = journal.plan(book, store.told().values())
        NotePeople(book.notes, LinerDatabase()).apply(plan)
        for why in plan.skipped:
            click.echo(f"Not in the notes, {why}: {len(plan.skipped[why])}", err=True)
    except (HostError, OpenRouterError, NoteError, OSError, sqlite3.Error) as error:
        click.echo(f"The notes are left as they are: {error}", err=True)


@notes.command("radio")
@click.option("--apply", "write_", is_flag=True, help="Write the blocks and notes.")
@click.option(
    "--show",
    default=None,
    help="Print the block of the notes whose name contains this.",
)
def notes_radio(write_: bool, show: str | None) -> None:
    """Write what the host told into the album and people notes.

    It is done after each program with a host. Without --apply, only says what would be.
    """
    with _clear_errors(), RadioStore() as store:
        config = ConfigManager()
        if _notebook(config) is None:
            raise click.ClickException("There is no folder of notes.")
        try:
            journal.distill(store, Purse(store, config, "").write)
        except (HostError, OpenRouterError) as error:
            click.echo(f"The last stories will wait: {error}", err=True)
        book = _notebook(config)
        assert book is not None
        plan = journal.plan(book, store.told().values(), show or "")
        if show is not None:
            for place, block in plan.blocks.items():
                click.echo(f"{place}\n\n{block}\n")
            return
        created = sum(change.created for change in plan.changes)
        click.echo(
            f"To write: {len(plan.changes) - created} notes, and {created} to create"
        )
        click.echo(f"Up to date: {plan.same}")
        people = NotePeople(book.notes, LinerDatabase())
        written = people.apply(plan) if write_ else None
    _tell_skipped(plan.skipped)
    if written is not None:
        click.echo(f"Written: {written} notes")
        if written != len(plan.changes):
            raise click.exceptions.Exit(1)
    elif plan.changes:
        click.echo("Nothing written. Add --apply to write.")


def _stories_of(shelf: Shelf, choices: list[Choice]) -> list[list[str]]:
    """What each track has its articles under, to answer about it later."""
    return [sorted(subjects(shelf, [choice])) for choice in choices]


def _ask_stories(shelf: Shelf, choices: list[Choice], config: ConfigManager) -> None:
    contact = config.get("services", "contact") or config.get("listenbrainz", "contact")
    try:
        with LookupStore() as lookups:
            for kind in stories.KINDS:
                stories.ask(
                    lookups,
                    subjects(shelf, choices),
                    lambda place: PoliteClient(place, contact, 0.5, attempts=3),
                    kind,
                )
    except ServiceError as error:
        click.echo(f"No new story: {error}", err=True)


@radio.command("sound")
def radio_sound() -> None:
    """Ask AcousticBrainz how your music sounds, for --mood calm and lively.

    It takes some minutes the first time, and can be stopped and started again.
    """
    config, path = ConfigManager(), default_history_path()
    contact = config.get("services", "contact") or config.get("listenbrainz", "contact")
    with (
        _clear_errors(),
        LookupStore() as lookups,
        HistoryStore(path) if path.exists() else nullcontext() as history,
        closing(PoliteClient(sound.HOST, contact, sound.INTERVAL)) as client,
    ):
        wanted = sound.recordings(LinerDatabase(), history, lookups)
        left = wanted - lookups.keys(sound.SERVICE, sound.KIND)
        with click.progressbar(length=len(left), label="Asking") as bar:
            known = sound.ask(client, lookups, left, bar.update)
    click.echo(f"{len(left)} recordings asked about, {known} known.")


@radio.command("login")
@click.argument("address", required=False)
@click.option("--client-id", help="Of your own Spotify app, the first time.")
def radio_login(address: str | None, client_id: str | None) -> None:
    """Give access to one playlist on Spotify, and to your Liked Songs.

    Without ADDRESS: show the page to open. The browser then ends on an address that does
    not load: give it back as ADDRESS, between quotes.
    """
    with _clear_errors():
        spotify = Spotify()
        if address:
            spotify.answer(address)
            click.echo("Access given: linernodes radio spotify")
        else:
            click.echo(spotify.ask(client_id))


@radio.command("spotify")
@click.option(
    "--tracks", default=40, show_default=True, type=click.IntRange(1), help="How many."
)
@click.option(
    "--discover",
    default=25,
    show_default=True,
    type=click.IntRange(0, 100),
    help="How much of what you never heard at all, in percent.",
)
@click.option("--new", is_flag=True, help="Make another playlist, if you deleted it.")
@_hosted
@_json
@_options
def radio_spotify(
    tracks: int, new: bool, host: bool, every: int, as_json: bool, **options: Any
) -> None:
    """Write a playlist on Spotify, from what you heard there and what it leads to.

    With --host, the app of the phone pauses Spotify, lets the host speak, and goes on.
    """
    with _clear_errors():
        spotify = Spotify()
        liked = spotify.liked()
        with _chooser(**options, spotify=True, liked=liked, account=spotify) as (
            shelf,
            chooser,
            store,
            start,
        ):
            choices = _several(chooser, start, tracks)
            address = spotify.write([c.track.uri for c in choices], new)
            _remember(store, choices)
            folder = live.default_folder()
            voices = folder / "voices"
            pieces, said = (
                _present(shelf, choices, store, voices, "Spotify", every, home=address)
                if host
                else ({}, [])
            )
            texts = dict(zip(pieces, (one["text"] for one in said), strict=True))
            now = int(time.time())
            about = _stories_of(shelf, choices)
            live.save(folder, choices, pieces, texts, now, address, NAME, about)
            store.attend(now, address, "there")
            _print_said(said, as_json)
            last = f"{len(choices)} tracks: {address}"
            _print(shelf, choices, as_json, last, playlist=address, host=said)
        if spotify.is_public():
            click.echo(
                "Anyone with this link can open it: Spotify lets only its app make a "
                "playlist private (the ... menu of the playlist, once).",
                err=as_json,
            )


def _current(shelf: Shelf, mpd: Any) -> Track:
    path = mpd.currentsong().get("file")
    if not path:
        raise click.ClickException("Nothing is playing.")
    track = shelf.by_path.get(path)
    if track is None:
        raise click.ClickException(f"The library does not know {path}: linernodes sync")
    return track


@radio.command("now")
@_json
def radio_now(as_json: bool) -> None:
    """Show what MPD is playing and what is known of it."""
    with _clear_errors(), closing(_player()) as mpd:
        shelf = _shelf()
        track = _current(shelf, mpd)
        if as_json:
            click.echo(json.dumps(_facts(shelf, track), ensure_ascii=False))
        else:
            _tell(Console(highlight=False), shelf, track)


_track = click.option(
    "--track", "wanted", metavar="ID", help="Not the current one: an id of --json."
)


def _say(opinion: Opinion, message: str, wanted: str | None) -> None:
    with _clear_errors(), RadioStore() as store:
        if wanted:
            shelf = _shelf()
            track = shelf.by_recording.get(wanted) or shelf.by_path.get(wanted)
            known = (track.artist, track.title) if track else store.given(wanted)
            if not known:
                raise click.ClickException(f"No track has the id {wanted}")
            recording = track.recording if track else wanted
            store.say(int(time.time()), recording, *known, opinion)
        else:
            with closing(_player()) as mpd:
                track = _current(_shelf(), mpd)
                known = track.artist, track.title
                store.say(int(time.time()), track.recording, *known, opinion)
                if opinion == "ban":
                    mpd.next()
    click.echo(f"{message}: {known[1]} – {known[0]}")


@radio.command("like")
@_track
def radio_like(wanted: str | None) -> None:
    """Play the current track more often."""
    _say("like", "Liked", wanted)


@radio.command("ban")
@_track
def radio_ban(wanted: str | None) -> None:
    """Never play the current track again, and go to the next one."""
    _say("ban", "Never again", wanted)


@radio.command("forget")
@_track
def radio_forget(wanted: str | None) -> None:
    """Take back the like or the ban of the current track."""
    _say("none", "Forgotten", wanted)


@radio.command("last")
@click.option("--tracks", default=5, show_default=True, type=click.IntRange(1))
@_json
def radio_last(tracks: int, as_json: bool) -> None:
    """Show the last tracks played from Navidrome, on its page or the phone."""
    config = ConfigManager()
    database, music = (config.get("navidrome", key) for key in ("database", "music"))
    if not database or not music:
        raise click.ClickException(
            "The database of Navidrome is not known: "
            "linernodes config set navidrome database FILE"
        )
    with _clear_errors():
        shelf = _shelf()
        played = [
            (shelf.by_path[file], at)
            for file, at in last_played(Path(database), str(music), tracks)
            if file in shelf.by_path
        ]
    if as_json:
        found = [{**_facts(shelf, t), "played_at": _moment(at)} for t, at in played]
        click.echo(json.dumps({"tracks": found}, ensure_ascii=False))
        return
    for track, at in played:
        click.echo(f"{_moment(at)}  {track.title} – {track.artist}")


def _moment(at: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(at))


@radio.command("advise")
@click.argument("says", type=click.Choice(["more", "less", "never", "forget", "host"]))
@click.argument("name")
@click.option(
    "--kind",
    type=click.Choice(["artist", "album", "genre", "host"]),
    help="What NAME is, when it could be several things.",
)
@click.option("--days", type=click.IntRange(1), help="For so many days only.")
def radio_advise(says: str, name: str, kind: str | None, days: int | None) -> None:
    """Tell the radio what to play more, less or never, or tell the host how to speak.

    NAME is an artist, an album or a genre. For one track: like and ban.
    """
    now = int(time.time())
    name = " ".join(name.split())
    if not name:
        raise click.ClickException("NAME is empty.")
    with _clear_errors(), RadioStore() as store:
        if says == "host":
            kind, says = "host", "so"
        elif kind == "host" and says != "forget":
            raise click.ClickException(
                "For the host: linernodes radio advise host TEXT"
            )
        elif says == "forget":
            same = [
                a
                for a in store.advice(now)
                if normalize_name(a.name) == normalize_name(name)
                and kind in (None, a.kind)
            ]
            if not same:
                raise click.ClickException(
                    f"Nothing was said of {name!r}: linernodes radio taste"
                )
            for one in same:
                # Also what holds for some days, and what it paused.
                store.advise(Advice(one.kind, one.name, "none", None, now))
            click.echo(f"Forgotten: {name}")
            return
        elif kind is None:
            kind = kind_of(_shelf(), name) or _kind_elsewhere(name)
            if kind is None:
                raise click.ClickException(
                    f"No artist, album or genre is named {name!r}. For one track: "
                    "linernodes radio ban --track ID"
                )
        until = now + days * 86_400 if days else None
        store.advise(Advice(kind, name, says, until, now))
    how = {"so": "The host is told", "more": "More of", "less": "Less of"}
    during = f", for {days} days" if days else ""
    click.echo(f"{how.get(says, 'Never again')} ({kind}): {name}{during}")


def _kind_elsewhere(name: str) -> str | None:
    """What a name is in the music heard and not owned."""
    if not default_history_path().exists():
        return None
    try:
        return kind_of(_spotify_shelf(15, True), name)
    except click.ClickException:
        return None


@radio.command("taste")
@_json
def radio_taste(as_json: bool) -> None:
    """Show what you said to the radio, and what it learned from your likes and bans."""
    now = int(time.time())
    with _clear_errors(), RadioStore() as store:
        shelf = _shelf()
        liked, banned = (
            {shelf.by_path[f].recording for f in files if f in shelf.by_path}
            for files in _said_in_navidrome()
        )
        advice = store.advice(now)
        opinions, people = by_song(shelf, store.named_opinions())
        given = votes(opinions, store.skips(), liked, banned)
        taste = Taste(shelf, advice, given, people)
    said = [
        {
            "says": a.says,
            "kind": a.kind,
            "name": a.name,
            "days_left": math.ceil((a.until - now) / 86_400) if a.until else None,
        }
        for a in advice
    ]
    learned = {
        kind: [
            {"name": shelf.name(key), "score": round(score, 1)}
            for key, score in sorted(scores.items(), key=lambda s: (-s[1], s[0]))
            if round(score, 1)
        ]
        for kind, scores in (("artists", taste.artists), ("genres", taste.genres))
    }
    if as_json:
        click.echo(json.dumps({"said": said, "learned": learned}, ensure_ascii=False))
        return
    for one in said:
        left = f" ({one['days_left']} days left)" if one["days_left"] else ""
        says = (
            "to the host" if one["kind"] == "host" else f"{one['says']} {one['kind']}"
        )
        click.echo(f"You said, {says}: {one['name']}{left}")
    for kind, found in learned.items():
        for word, some in (
            ("liked", [f for f in found if f["score"] > 0][:10]),
            ("disliked", [f for f in found if f["score"] < 0][::-1][:10]),
        ):
            if some:
                names = ", ".join(f"{f['name']} ({f['score']:+})" for f in some)
                click.echo(f"Learned, {kind} {word}: {names}")
    if not said and not any(learned.values()):
        click.echo("Nothing yet: linernodes radio like, ban or advise")


def _picked(found: list[Found]) -> tuple[Shelf, list[Choice]]:
    """The tracks of a playlist, with what is known of them."""
    config = ConfigManager()
    contact = config.get("services", "contact") or config.get("listenbrainz", "contact")
    with (
        LookupStore() as lookups,
        closing(PoliteClient(wikidata.HOST, contact)) as client,
    ):
        known = picked.identify(lookups, found, client)
    shelf = _spotify_shelf(24 * 60, made=picked.PickedShelf)
    return shelf, picked.choices(shelf, found, known)


@radio.command("present")
@click.argument("playlist")
@every_option(3)
@click.option("--stop", is_flag=True, help="The host leaves this playlist.")
@_json
def radio_present(playlist: str, every: int, stop: bool, as_json: bool) -> None:
    """Put the host on a playlist you made on Spotify, given by its link.

    The playlist itself is not changed. The app of the phone lets the host speak when it
    is played in its order, beside the other playlists they present.
    """
    with _clear_errors():
        name, address, found = Spotify().playlist(playlist)
        folder, now = live.default_folder(), int(time.time())
        if stop:
            live.save(folder, [], {}, {}, now, address)
            with RadioStore() as store:
                store.attend(now, address, "silent")
            click.echo(f"The host left {name}.")
            return
        if not found:
            raise click.ClickException("This playlist holds no track.")
        shelf, choices = _picked(found)
        with RadioStore() as store:
            pieces, said = _present(
                shelf,
                choices,
                store,
                folder / "voices",
                name,
                every,
                True,
                home=address,
            )
            if not pieces:
                raise click.ClickException("The host said nothing: nothing changed.")
            _remember(store, choices)
            store.attend(now, address, "there")
        texts = dict(zip(pieces, (one["text"] for one in said), strict=True))
        about = _stories_of(shelf, choices)
        live.save(folder, choices, pieces, texts, now, address, name, about)
        _print_said(said, as_json)
        last = f"{len(said)} pieces for {len(choices)} tracks: {address}"
        _print(shelf, choices, as_json, last, playlist=address, host=said)


def _local(config: ConfigManager) -> Local | None:
    """The radio's own files, when Navidrome is set up."""
    playlists, served = (config.get("navidrome", key) for key in ("playlists", "music"))
    if not playlists or not served:
        return None
    folder = Path(playlists).expanduser() / "linernodes"
    cache = Path(os.environ.get("XDG_CACHE_HOME") or "~/.cache").expanduser()
    return Local(folder, served, list(_folders()), cache / "linernodes" / "sounds")


@radio.command("serve")
@click.option("--port", default=8379, show_default=True, type=click.IntRange(1, 65535))
def radio_serve(port: int) -> None:
    """Give the host and the radio's files to the app of the phone, until Ctrl-C.

    Listens to this machine only.
    """

    local = _local(ConfigManager())

    def say(identity: str, says: str) -> str:
        known = radio_notes.known(identity)
        if known is None:
            raise LookupError(identity)
        with RadioStore() as store:
            opinion = cast(Opinion, says)
            now, names = int(time.time()), (known.artist, known.title)
            store.say(now, known.recording, *names, opinion)
        for station in stations.values():
            station.think_again()
        tell(f"{says}: {known.title} / {known.artist}")
        return radio_notes.outcome(says, known)

    def heard(item: Item, at: int, seconds: int, skipped: bool) -> None:
        track = _shelf().by_path.get(item.path)
        if track:
            named = track.recording, track.artist, track.title
            with RadioStore() as store:
                store.played(at, *named, "app", item.why, seconds, skipped)

    def tell(line: str) -> None:
        print(f"phone {line}", flush=True)

    from . import (
        radio_atlas,
        radio_covers,
        radio_live,
        radio_maker,
        radio_notes,
        radio_settings,
    )  # they are made of the commands of this file
    from .radio_talk import Desk, dress

    desk, folder = Desk(), live.default_folder()
    stations = radio_live.stations(tell)
    if local:
        local.more = lambda: [i for s in stations.values() for i in s.items()]
        local.album = radio_live.album_of
        local.words = radio_live.words
    with (
        _clear_errors(),
        live.server(folder, port, say, tell, local, heard) as server,
    ):
        server.talk, server.talks = desk.talk, desk.talks
        server.dress = dress
        desk.resume()
        server.covers = radio_covers.shown
        server.settings = radio_settings.Settings()
        server.atlas = radio_atlas.Atlases(local)
        server.stations = stations
        server.note = radio_notes.Notes(tell).note
        server.mark = radio_notes.mark
        server.play = radio_live.play
        server.maker = maker = radio_maker.Maker()
        maker.prepare()
        radio_covers.watch(local)
        click.echo(f"http://127.0.0.1:{port}")
        with suppress(KeyboardInterrupt):
            server.serve_forever()
