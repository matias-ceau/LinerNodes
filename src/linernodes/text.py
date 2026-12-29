"""Name comparison shared by every source."""

import re
import unicodedata
from functools import lru_cache

_VERSION_WORDS = (
    r"feat\.?|ft\.?|featuring|with|avec|"
    r"(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?|mono|stereo|bonus track|explicit|album version"
)
_BRACKETED = re.compile(
    rf"\s*[\(\[]\s*(?:{_VERSION_WORDS})\b[^\)\]]*[\)\]]", re.IGNORECASE
)
_DASHED = re.compile(
    r"\s+-\s+(?:(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?|mono|stereo|bonus track|album version)\b.*$",
    re.IGNORECASE,
)


def is_utf8(name: str) -> bool:
    """Whether a name is text. Python keeps the bytes that are not as surrogates."""
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


def text_or_none(value: object) -> str | None:
    """A title or a name, if that is what it is and it can be stored."""
    if not isinstance(value, str) or not value.strip() or not is_utf8(value):
        return None
    return value


# The same few names come back thousands of times in one sync.
@lru_cache(maxsize=1 << 16)
def normalize_name(name: str) -> str:
    """Return a comparison key without case, accents or punctuation.

    Names made only of punctuation, such as "!!!", keep their characters
    so that they never collapse into one another.
    """
    decomposed = unicodedata.normalize("NFKD", name).casefold()
    key = "".join(c for c in decomposed if c.isalnum())
    return key or re.sub(r"\s+", "", name.casefold())


def same_name_key(name: str) -> str:
    """Return a comparison key without case nor Unicode form: accents and punctuation count."""
    folded = unicodedata.normalize("NFC", name).casefold()
    return unicodedata.normalize("NFC", folded)


def is_latin(name: str) -> bool:
    """Whether a name can be read by somebody who reads the Latin alphabet."""
    return name.isascii() or all(
        unicodedata.name(c, "").startswith("LATIN") for c in name if c.isalpha()
    )


def turned_sort_name(sort_name: str) -> str:
    """Read a sort name the way it is said: "Takada, Midori" is Midori Takada."""
    parts = sort_name.split(", ")
    return f"{parts[1]} {parts[0]}".strip() if len(parts) == 2 else sort_name.strip()


def normalize_title(title: str) -> str:
    """Like normalize_name, ignoring guest credits and remaster mentions."""
    stripped = _DASHED.sub("", _BRACKETED.sub("", title))
    return normalize_name(stripped if stripped.strip() else title)
