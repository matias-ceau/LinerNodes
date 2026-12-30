"""The radio: play, plan, write a playlist, and say what one thinks of a track."""

from __future__ import annotations

import random
import signal
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.markup import escape

from ..backend.database.database import LinerDatabase
from ..config.config_manager import ConfigManager
from ..history import HistoryStore
from ..history.store import default_history_path
from ..knowledge_graph.lookups import LookupStore, default_lookups_path
from ..knowledge_graph.polite_client import PoliteClient
from ..radio import sound
from ..radio.chooser import Choice, Chooser, NothingToPlay
from ..radio.locate import Locator
from ..radio.player import Radio, connect
from ..radio.playlist import write_playlist
from ..radio.shelf import Shelf, Track
from ..radio.spotify import Spotify
from ..radio.spotify_shelf import SpotifyShelf
from ..radio.store import Opinion, RadioStore
from ..sources.beets_source import BeetsSource
from .sync_commands import _clear_errors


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
                return shelf
    raise click.ClickException(
        "No track of the library is in the music folder. Run `linernodes sync`, or name "
        "the folder MPD plays: linernodes config set mpd music_dir FOLDER"
    )


def _spotify_shelf(longest: int, unheard: bool = False) -> SpotifyShelf:
    library, path = LinerDatabase(), default_history_path()
    if not path.exists():
        raise click.ClickException("No listen is known yet: linernodes sync")
    kept = default_lookups_path()
    with (
        HistoryStore(path) as history,
        LookupStore(kept, create=False) if kept.exists() else nullcontext() as lookups,
    ):
        for music in _folders():
            shelf = SpotifyShelf(
                library, history, lookups, music, longest * 60, unheard
            )
            if any(track.owned for track in shelf.tracks):
                break
    if not shelf.tracks:
        raise click.ClickException("No listen says which Spotify track it was.")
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


@contextmanager
def _chooser(
    start: str | None,
    genre: str | None,
    mood: str,
    explore: int,
    longest: int,
    seed: int | None,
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
        rng = random.Random(seed)
        yield (
            shelf,
            Chooser(
                shelf,
                store,
                explore=explore / 100,
                among=among,
                rng=rng,
                liked=[t.recording for t in shelf.tracks if t.uri in hearts],
                **found,
            ),
            store,
            first,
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
@_options
def radio_plan(tracks: int, **options: Any) -> None:
    """Show what the radio would play, and why. Plays nothing."""
    console = Console(highlight=False)
    with _chooser(**options) as (shelf, chooser, _, start):
        for choice in _several(chooser, start, tracks):
            _tell(console, shelf, choice.track, choice.why)


@radio.command("playlist")
@click.argument("file", type=click.Path(dir_okay=False, path_type=Path))
@click.option(
    "--tracks", default=40, show_default=True, type=click.IntRange(1), help="How many."
)
@_options
def radio_playlist(file: Path, tracks: int, **options: Any) -> None:
    """Write what the radio would play to FILE, as an M3U playlist."""
    with _chooser(**options) as (shelf, chooser, _, start):
        choices = _several(chooser, start, tracks)
        write_playlist(file, choices, shelf.music)
        minutes = sum(choice.track.seconds for choice in choices) // 60
        click.echo(
            f"{len(choices)} tracks, {minutes // 60} h {minutes % 60:02}: {file}"
        )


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
@_options
def radio_spotify(tracks: int, new: bool, **options: Any) -> None:
    """Write a playlist on Spotify, from what you heard there and what it leads to."""
    console = Console(highlight=False)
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
            store.offered(
                int(time.time()),
                [
                    (c.track.recording, c.track.artist, c.track.title, c.kind, c.why)
                    for c in choices
                ],
            )
            for choice in choices:
                _tell(console, shelf, choice.track, choice.why)
    console.print(f"{len(choices)} tracks: {address}", soft_wrap=True)
    with _clear_errors():
        if spotify.is_public():
            console.print(
                "Anyone with this link can open it: Spotify lets only its app make a "
                "playlist private (the ... menu of the playlist, once).",
                soft_wrap=True,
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
def radio_now() -> None:
    """Show what is playing and what is known of it."""
    with _clear_errors(), closing(_player()) as mpd:
        shelf = _shelf()
        _tell(Console(highlight=False), shelf, _current(shelf, mpd))


def _say(opinion: Opinion, message: str) -> None:
    with _clear_errors(), closing(_player()) as mpd, RadioStore() as store:
        track = _current(_shelf(), mpd)
        at = int(time.time())
        store.say(at, track.recording, track.artist, track.title, opinion)
        if opinion == "ban":
            mpd.next()
    click.echo(f"{message}: {track.title} – {track.artist}")


@radio.command("like")
def radio_like() -> None:
    """Play the current track more often."""
    _say("like", "Liked")


@radio.command("ban")
def radio_ban() -> None:
    """Never play the current track again, and go to the next one."""
    _say("ban", "Never again")


@radio.command("forget")
def radio_forget() -> None:
    """Take back the like or the ban of the current track."""
    _say("none", "Forgotten")
