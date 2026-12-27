"""Name comparison shared by every source."""

import re
import unicodedata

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


def normalize_name(name: str) -> str:
    """Return a comparison key without case, accents or punctuation.

    Names made only of punctuation, such as "!!!", keep their characters
    so that they never collapse into one another.
    """
    decomposed = unicodedata.normalize("NFKD", name).casefold()
    key = "".join(c for c in decomposed if c.isalnum())
    return key or re.sub(r"\s+", "", name.casefold())


def normalize_title(title: str) -> str:
    """Like normalize_name, ignoring guest credits and remaster mentions."""
    stripped = _DASHED.sub("", _BRACKETED.sub("", title))
    return normalize_name(stripped if stripped.strip() else title)
