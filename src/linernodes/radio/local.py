"""The radio's own files for the app of the phone: its playlists, their sound and covers.

The playlists are the ones written for Navidrome. Nothing else can be asked for: a sound has
an ID only when one of them names it.
"""

from __future__ import annotations

import hashlib
import subprocess
import threading
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .french import french
from .playlist import MARK

COVERS = ("cover.jpg", "cover.png", "cover.jpeg", "folder.jpg")
# Android reads these: the phone gets the very file of the owner.
READ = {
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
}
SLOWEST = 300  # seconds to put one in another box


@dataclass(frozen=True)
class Item:
    id: str
    file: Path
    path: str  # from the music folder; empty for the host
    name: str
    why: str
    seconds: int


@dataclass
class Local:
    folder: Path  # of the playlists
    served: str  # the music folder as Navidrome sees it
    music: Sequence[Path]  # where that folder may be here
    cache: Path
    # What else may be asked for: the tracks on the air, and what the host says there.
    more: Callable[[], list[Item]] = list
    album: Callable[[str], str] = lambda path: ""  # the name of the album of a file
    words: Callable[[], dict[str, str]] = (
        dict  # what a file of the host says, by its name
    )
    _locks: dict[str, threading.Lock] = field(
        default_factory=lambda: defaultdict(threading.Lock)
    )

    def radios(self) -> list[tuple[Path, str, list[Item]]]:
        """Each playlist of the radio, with its name and what it holds, in order."""
        found = []
        for path in sorted(self.folder.glob("*.m3u"), key=lambda p: p.stem):
            lines = path.read_text(encoding="utf-8").splitlines()
            if MARK in lines[:2]:
                found.append((path, *self._read(path, lines)))
        return found

    def items(self, playlist: Path) -> list[Item]:
        lines = playlist.read_text(encoding="utf-8").splitlines()
        return self._read(playlist, lines)[1]

    def changed_at(self) -> int:
        """When one of the playlists was last written."""
        return max(
            (int(p.stat().st_mtime) for p in self.folder.glob("*.m3u")), default=0
        )

    def catalog(self) -> dict[str, Any]:
        radios, words = [], self.words()
        for path, name, items in self.radios():
            tracks: list[dict[str, Any]] = []
            for item in items:
                artist, _, title = item.name.partition(" - ")
                tracks.append(
                    {
                        "id": item.id,
                        "host": not item.path,
                        "title": title or artist,
                        "artist": artist if title else "",
                        "why": item.why,
                        "shown": french(item.why),
                        "seconds": item.seconds,
                        "album": self.album(item.path) if item.path else "",
                    }
                )
                if not item.path and item.file.stem in words:
                    tracks[-1]["text"] = words[item.file.stem]
            made = int(path.stat().st_mtime)
            radios.append(
                {"id": file_id(path), "name": name, "made_at": made, "items": tracks}
            )
        return {"radios": radios}

    def find(self, identity: str) -> Item | None:
        for _, _, items in self.radios():
            for item in items:
                if item.id == identity:
                    return item
        return next((item for item in self.more() if item.id == identity), None)

    def sound(self, item: Item) -> tuple[Path, str]:
        """The file as it is. What Android cannot read becomes FLAC, which loses nothing."""
        ending = item.file.suffix.lower()
        if ending in READ:
            return item.file, READ[ending]
        if ending == ".m4a" and _codec(item.file) == "aac":
            return item.file, "audio/mp4"
        return self._make(item, item.file, "flac", *_FLAC), "audio/flac"

    def cover(self, item: Item) -> Path | None:
        """The one of the folder, else the one inside the file."""
        if not item.path:
            return None
        beside = (item.file.with_name(name) for name in COVERS)
        there = next((c for c in beside if c.is_file()), item.file)
        try:
            return self._make(item, there, "jpg", *_SMALL)
        except (OSError, subprocess.SubprocessError):
            return None

    def _make(self, item: Item, source: Path, kind: str, *how: str) -> Path:
        place = self.cache / f"{item.id}-{source.stat().st_mtime_ns}.{kind}"
        with self._locks[place.name]:
            if not place.exists():
                self.cache.mkdir(parents=True, exist_ok=True)
                part = place.with_name(f".{place.name}")
                # The absolute path never looks like an option.
                call = [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-y",
                    "-i",
                    f"file:{source}",
                ]
                subprocess.run(
                    [*call, *how, f"file:{part}"],
                    check=True,
                    capture_output=True,
                    timeout=SLOWEST,
                )
                part.replace(place)
                self._tidy()
        return place

    def _tidy(self) -> None:
        """Copies are made again when needed: keep those of the current playlists."""
        wanted = {item.id for _, _, items in self.radios() for item in items}
        wanted |= {item.id for item in self.more()}
        for old in self.cache.glob("[0-9a-f]*-*.*"):
            if old.name.partition("-")[0] not in wanted:
                old.unlink(missing_ok=True)

    def _read(self, playlist: Path, lines: list[str]) -> tuple[str, list[Item]]:
        name, items = playlist.stem, []
        title, why, seconds = "", "", 0
        for line in lines:
            if line.startswith("#PLAYLIST:"):
                name = line.partition(":")[2]
            elif line.startswith("#EXTINF:"):
                length, _, title = line.partition(":")[2].partition(",")
                seconds, why = int(length), ""
            elif line.startswith("# "):
                why = line[2:]
            elif line and not line.startswith("#"):
                file, path = self._place(playlist, line)
                if file:
                    items.append(Item(file_id(file), file, path, title, why, seconds))
        return name, items

    def _place(self, playlist: Path, line: str) -> tuple[Path | None, str]:
        served = self.served.rstrip("/") + "/"
        if line.startswith(served):
            path = line.removeprefix(served)
            roots = [(root, root / path) for root in self.music]
        else:
            path = ""
            voices = playlist.with_name(f"{playlist.stem} voices")
            roots = [(voices, playlist.parent / line)]
        for root, file in roots:
            if ".." not in file.parts and file.is_relative_to(root) and file.is_file():
                return file, path
        return None, ""


_FLAC = ("-map", "0:a:0", "-c:a", "flac", "-f", "flac")
_SMALL = (
    "-map",
    "0:v:0",
    "-frames:v",
    "1",
    "-vf",
    "scale='min(640,iw)':-2",
    "-f",
    "mjpeg",
)


def _codec(file: Path) -> str:
    """An M4A holds AAC, or ALAC that Android does not read."""
    call = ["ffprobe", "-v", "error", "-select_streams", "a:0"]
    call += ["-show_entries", "stream=codec_name", "-of", "csv=p=0", f"file:{file}"]
    done = subprocess.run(
        call, check=True, capture_output=True, text=True, timeout=SLOWEST
    )
    return done.stdout.strip()


def file_id(file: Path) -> str:
    return hashlib.sha256(str(file).encode()).hexdigest()[:16]
