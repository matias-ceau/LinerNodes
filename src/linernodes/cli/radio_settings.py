"""The settings of the host, for the phone, and a sample of each voice."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

from ..config.config_manager import ConfigManager
from ..radio import live, settings
from ..radio.host import HostError, record
from ..radio.openrouter import OpenRouterError
from ..radio.store import RadioStore
from . import radio_commands

_FILE = re.compile(r"[0-9a-f]{16}\.mp3")


class Settings:
    """What `GET` and `POST /settings` give. No key nor path is read or changed here."""

    def __init__(self) -> None:
        self._one = threading.Lock()  # a sample is paid for once

    def name(self) -> str:
        return settings.shown(_known())["name"]

    def shown(self) -> dict[str, Any]:
        config = ConfigManager()
        with RadioStore() as store:
            spent = radio_commands.Purse(store, config, "").spent()
        return {
            **settings.shown(config.config.get("host") or {}),
            "spent": round(spent, 2),
        }

    def change(self, asked: dict[str, Any]) -> dict[str, Any]:
        with self._one:
            config = ConfigManager()
            config.keep(
                "host", settings.checked(asked, config.config.get("host") or {})
            )
        return self.shown()

    def sample(self, voice: str) -> str:
        """The name of the file where this voice says a few words, made the first time."""
        known = _known()
        now = settings.shown(known)
        if voice not in {one["id"] for one in now["voices"]}:
            raise ValueError("no such voice")
        text = settings.sample(now["language"], now["name"])
        folder, model = _samples(), known.get("model") or settings.MODEL
        with self._one, RadioStore() as store:
            made = folder / "made.txt"
            line = f"{model} {voice} {text}"
            for one in _lines(made):
                file, _, about = one.partition("\t")
                if about == line and (folder / file).exists():
                    return file
            purse = radio_commands.Purse(store, ConfigManager(), "")
            try:
                paid = purse.open()
                purse.check()
                sound, cost = paid.speak(str(model), voice, text)
                store.spoke(int(time.time()), "", "", "", cost)
                file = Path(record(sound, line, f"Radio: {voice}", folder).file).name
            except (HostError, OpenRouterError) as error:
                raise RuntimeError(str(error)) from error
            made.write_text(
                "".join(f"{one}\n" for one in [*_lines(made), f"{file}\t{line}"]),
                encoding="utf-8",
            )
        return file

    def file(self, name: str) -> Path | None:
        return _samples() / name if _FILE.fullmatch(name) else None


def _known() -> dict[str, Any]:
    return ConfigManager().config.get("host") or {}


def _samples() -> Path:
    return live.default_folder() / "samples"


def _lines(file: Path) -> list[str]:
    return file.read_text(encoding="utf-8").splitlines() if file.exists() else []
