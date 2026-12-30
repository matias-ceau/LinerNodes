"""Write what the radio would play as an M3U playlist, for a phone or another player."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .chooser import Choice

MARK = "#LINERNODES-RADIO"


@dataclass(frozen=True)
class Spoken:
    """A piece of the host, in a file beside the playlist."""

    file: str  # from the folder of the playlist
    title: str
    seconds: int


def check_owned(path: Path) -> None:
    """Raise when the file is there and the radio did not write it."""
    if path.exists() or path.is_symlink():
        with path.open("rb") as known:
            head = known.read(200).splitlines()
        if MARK.encode() not in head[:2]:
            raise FileExistsError(f"{path} was not written by the radio: left alone")


def write_playlist(
    path: Path,
    choices: Iterable[Choice],
    music: Path,
    name: str = "",
    served: str = "",
    spoken: Mapping[int, Spoken] | None = None,
) -> None:
    """Write a playlist, never over a file the radio did not write itself.

    `served` is the music folder as the server that reads the playlist sees it.
    `spoken` says what the host says before a track, by its number from 0.
    """
    path, music = path.expanduser().absolute(), music.expanduser().absolute()
    check_owned(path)
    lines = ["#EXTM3U", MARK]
    if name:
        lines.append(f"#PLAYLIST:{' '.join(name.split())}")
    for number, choice in enumerate(choices):
        piece = (spoken or {}).get(number)
        if piece:
            title = " ".join(piece.title.split())
            lines += [f"#EXTINF:{piece.seconds},{title}", f"./{piece.file}"]
        track = choice.track
        place = music / track.path
        # Inside the music folder a name holds on every machine that serves it.
        if served:
            place = f"{served.rstrip('/')}/{track.path}"
        elif path.is_relative_to(music):
            place = Path(os.path.relpath(place, path.parent))
        title = " ".join(f"{track.artist} - {track.title}".split())
        said = " ".join(choice.why.split())
        # A file name may start as a comment does.
        named = f"./{place}" if str(place).startswith("#") else str(place)
        lines += [f"#EXTINF:{track.seconds},{title}", f"# {said}", named]
    new = path.with_name(f".{path.name}.new")
    new.write_text("\n".join(lines) + "\n", encoding="utf-8")
    new.replace(path)
