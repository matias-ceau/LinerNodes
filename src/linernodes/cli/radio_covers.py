"""Give each playlist a few words and a picture of its own, once, and when it changed a lot."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import suppress
from typing import Any, NamedTuple

import click

from ..config.config_manager import ConfigManager
from ..radio import live
from ..radio.cover import CoverError, prompt, stale, understood
from ..radio.host import HostError
from ..radio.local import Local
from ..radio.openrouter import OpenRouterError
from ..radio.store import RadioStore
from .radio_commands import Purse, _clear_errors, _local, radio

LOOKS, AGAIN = 30, 3600  # seconds between two looks, and before it is tried again


class Known(NamedTuple):
    key: str  # its address on Spotify, or its ID for the own files
    name: str
    at: int  # when it was made, as far as its files tell
    ids: list[str]
    tracks: list[dict[str, str]]


def playlists(local: Local | None) -> list[Known]:
    """All those that the app shows."""
    program, found = live.read(live.default_folder()), []
    for one in program["playlists"]:
        tracks = [t for t in program["tracks"] if t.get("playlist") == one["address"]]
        if one["address"] and tracks:
            ids = [t["uri"] or t["id"] for t in tracks]
            at = program["made_at"]
            found.append(_known(one["address"], one["name"], at, ids, tracks))
    for one in local.catalog()["radios"] if local else ():
        tracks = [t for t in one["items"] if not t["host"]]
        if tracks:
            ids = [t["id"] for t in tracks]
            found.append(_known(one["id"], one["name"], one["made_at"], ids, tracks))
    return found


def _known(
    key: str, name: str, at: int, ids: list[str], tracks: list[dict[str, Any]]
) -> Known:
    keys = ("title", "artist", "why")
    given = [{k: str(t[k]) for k in keys if t.get(k)} for t in tracks]
    return Known(key, name, at, ids, given)


def make(store: RadioStore, found: list[Known], again: str = "") -> list[str]:
    """Make the covers that are missing, or no longer true. Returns the names done.

    Raises HostError when nobody can write: the next ones would fail too.
    """
    config, done = ConfigManager(), []
    language = config.get("host", "language", "French")
    for one in found:
        store.see(one.at, one.key, one.name, one.ids)
    for one in found:
        covers = store.covers()
        ids, before = covers.get(one.key, ([], None))
        if before and one.name != again and not stale(ids, one.ids):
            continue
        shown = {k.key for k in found}
        ideas = [
            c.picture.idea for k, (_, c) in covers.items() if c.picture and k in shown
        ]
        asked = prompt(one.name, one.tracks, language, ideas)
        answer = Purse(store, config, one.name).write(asked)
        try:
            cover = understood(answer)
        except CoverError as error:
            click.echo(f"{one.name}: {error}", err=True)
            continue
        store.cover(int(time.time()), one.key, one.ids, cover)
        done.append(one.name)
    return done


def shown() -> dict[str, dict[str, Any]]:
    """What the app shows of each playlist, beside its tracks."""
    try:
        with RadioStore() as store:
            covers, dates = store.covers(), store.dates()
            presence = store.presence()
    except (sqlite3.Error, RuntimeError) as error:  # the playlists are given without
        print(f"covers: {error}", flush=True)
        return {}
    found: dict[str, dict[str, Any]] = {
        key: {"created_at": first, "changed_at": last}
        for key, (first, last) in dates.items()
    }
    for key, (_, cover) in covers.items():
        picture = cover.picture._asdict() if cover.picture else None
        found.setdefault(key, {}).update(cover._asdict() | {"picture": picture})
    for key, (state, trouble) in presence.items():
        if state == "awaited":
            found.setdefault(key, {})["speaking"] = "cut" if trouble else "soon"
    return found


def watch(local: Local | None) -> threading.Thread:
    """Look now and then, whoever changed a playlist: a command, a talk or the owner."""

    def looks() -> None:
        last: object = None
        tried = 0.0
        while True:
            now = _signature(local)
            if now != last or time.monotonic() - tried > AGAIN:
                last, tried = now, time.monotonic()
                try:
                    with RadioStore() as store:
                        make(store, playlists(local))
                except Exception as error:  # noqa: BLE001 - the radio plays on without covers
                    print(f"covers: {type(error).__name__}: {error}", flush=True)
            time.sleep(LOOKS)

    thread = threading.Thread(target=looks, name="covers", daemon=True)
    thread.start()
    return thread


def _signature(local: Local | None) -> list[tuple[str, int]]:
    files = [live.default_folder() / live.PROGRAM]
    files += sorted(local.folder.glob("*.m3u")) if local else []
    found = []
    for file in files:
        with suppress(OSError):
            found.append((file.name, file.stat().st_mtime_ns))
    return found


@radio.command("covers")
@click.option("--again", default="", help="The name of a playlist to do once more.")
def radio_covers(again: str) -> None:
    """Give a summary, a description and a picture to the playlists that have none.

    `radio serve` does it by itself. They count in the budget of the month.
    """
    with _clear_errors(), RadioStore() as store:
        found = playlists(_local(ConfigManager()))
        if again and again not in {one.name for one in found}:
            raise click.ClickException(f"No playlist is named {again!r}.")
        try:
            done = make(store, found, again)
        except (HostError, OpenRouterError) as error:
            raise click.ClickException(str(error)) from error
        for name in done:
            click.echo(name)
        click.echo(f"{len(done)} covers made, {len(found)} playlists")
