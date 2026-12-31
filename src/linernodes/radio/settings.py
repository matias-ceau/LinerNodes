"""What the owner may set of the host: a closed list, each value checked."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

NAME = "Verso"
EVERY = 4  # tracks between two words of the host, about
MONTH = 2.0  # dollars
MODEL = "microsoft/mai-voice-2.1-flash"
MODELS = {
    MODEL: "MAI-Voice-2.1-Flash",
    "microsoft/mai-voice-2.1": "MAI-Voice-2.1",
}
LENGTHS = {"short": (20, 40), "normal": (35, 75), "long": (60, 110)}  # words
# How each language calls itself, its voices, and what they say to be heard.
LANGUAGES = {
    "French": (
        "Français",
        ("fr-FR-Marc", "fr-FR-Soleil", "fr-FR-Grant", "fr-FR-Harper"),
        (
            "Ici {name}. Entre deux morceaux, je raconte ce qui les relie : "
            "un musicien, un studio, une histoire."
        ),
    ),
    "English": (
        "English",
        ("en-GB-Emily", "en-GB-Harry", "en-US-Iris", "en-US-Jasper", "en-AU-Isla"),
        (
            "This is {name}. Between two tracks, I tell what ties them: "
            "a musician, a studio, a story."
        ),
    ),
    "German": (
        "Deutsch",
        ("de-DE-Klaus", "de-DE-Mia", "de-DE-Grant", "de-DE-Harper"),
        (
            "Hier ist {name}. Zwischen zwei Stücken erzähle ich, was sie verbindet: "
            "ein Musiker, ein Studio, eine Geschichte."
        ),
    ),
    "Spanish": (
        "Español",
        ("es-ES-Marta", "es-MX-Alejo", "es-MX-Valeria"),
        (
            "Aquí {name}. Entre dos canciones, cuento lo que las une: "
            "un músico, un estudio, una historia."
        ),
    ),
    "Italian": (
        "Italiano",
        ("it-IT-Luca", "it-IT-Rosa", "it-IT-Grant", "it-IT-Harper"),
        (
            "Qui {name}. Tra due brani racconto ciò che li lega: "
            "un musicista, uno studio, una storia."
        ),
    ),
    "Portuguese": (
        "Português",
        ("pt-BR-Caio", "pt-BR-Luana", "pt-PT-Rui"),
        (
            "Aqui é {name}. Entre duas músicas, conto o que as une: "
            "um músico, um estúdio, uma história."
        ),
    ),
}
# It goes into what the writer is told: letters, and little else.
_NAME = re.compile(r"[^\W\d_](?:[^\W_]|[ '’.-]){0,29}")


def shown(known: Mapping[str, Any]) -> dict[str, Any]:
    """The settings as they hold, with what may be chosen."""
    language = str(known.get("language") or "French")
    voice = str(known.get("voice") or _voices(known, "French")[0])
    every, length = known.get("every"), known.get("length")
    choice = _voices(known, language)
    return {
        "voice": voice,
        "voices": [
            {"id": one, "name": _called(one)}
            # One set by hand is not taken away.
            for one in ([] if voice in choice else [voice]) + choice
        ],
        "name": str(known.get("name") or NAME),
        "every": every if isinstance(every, int) and 2 <= every <= 20 else EVERY,
        "length": length if length in LENGTHS else "normal",
        "tone": str(known.get("tone") or ""),
        "month": float(known.get("month", MONTH)),
        "language": language,
        "languages": [{"id": one, "name": told[0]} for one, told in LANGUAGES.items()],
    }


def checked(asked: Mapping[str, Any], known: Mapping[str, Any]) -> dict[str, Any]:
    """What to write down of what is asked. Raises ValueError when any of it may not be."""
    new = {key: _check(key, value) for key, value in asked.items()}
    voices = _voices(known, new.get("language") or shown(known)["language"])
    if "voice" in new and new["voice"] not in voices:
        raise ValueError("no such voice")
    # A voice speaks one language: the first one of the new language takes over.
    speaks = new.get("voice") or shown(known)["voice"]
    if "language" in new and voices and speaks not in voices:
        new["voice"] = voices[0]
    return new


def sample(language: str, name: str) -> str:
    """What a voice says to be heard."""
    return LANGUAGES.get(language, LANGUAGES["French"])[2].format(name=name)


def _check(key: str, value: Any) -> Any:
    match key:
        case "voice" if isinstance(value, str):
            return value
        case "name" if isinstance(value, str) and _NAME.fullmatch(value.strip()):
            return value.strip()
        case "every" if type(value) is int and 3 <= value <= 8:
            return value
        case "length" if isinstance(value, str) and value in LENGTHS:
            return value
        case "tone" if isinstance(value, str) and len(value) <= 300:
            return " ".join(
                "".join(c if c.isprintable() else " " for c in value).split()
            )
        case "month" if _is_number(value) and 0 <= float(value) <= 50:
            return float(value)
        case "language" if isinstance(value, str) and value in LANGUAGES:
            return value
    raise ValueError(f"not a setting, or not a value for it: {key}")


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _voices(known: Mapping[str, Any], language: str) -> list[str]:
    """Those that the voice model in use has, best ones first."""
    suffix = MODELS.get(str(known.get("model") or MODEL))
    if suffix is None or language not in LANGUAGES:
        return []
    return [f"{one}:{suffix}" for one in LANGUAGES[language][1]]


def _called(voice: str) -> str:
    return voice.partition(":")[0].rpartition("-")[2]
