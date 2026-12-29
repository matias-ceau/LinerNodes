"""What the commands that write blocks into the notes share: names, links, updates, writing."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path

from .notes import (
    AiBlock,
    Note,
    NoteError,
    block_hash,
    is_utf8,
    with_ai_block,
    with_header_value,
    write_note,
)

EDITED = "edited by a human, left alone"
UNREADABLE = "unreadable"
CANNOT_BE_WRITTEN = "cannot be written"
NOT_WRITTEN = "not written"

# What the shown part of a link, its place, and the name of a file cannot hold.
_NOT_SHOWN = r"\[\]|"
_NOT_A_PLACE = _NOT_SHOWN + "#^"
_NOT_A_FILE = _NOT_A_PLACE + r'\\/:*"<>?'
_BREAKS_A_LINK = re.compile(f"[{_NOT_SHOWN}]")
_NO_PLACE = re.compile(f"[{_NOT_A_PLACE}]")
_REFUSED = re.compile(f"[{_NOT_A_FILE}]")
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])", re.IGNORECASE)
_LONGEST_FILE_NAME = 200  # bytes


def can_be_shown(text: str) -> bool:
    """Whether a link can show this text."""
    return not _BREAKS_A_LINK.search(text)


def can_be_linked(name: str) -> bool:
    """Whether a link can lead to a note of this name."""
    return is_utf8(name) and not _NO_PLACE.search(name)


def link_to(target: str, shown: str) -> str:
    return f"[[{target}]]" if target == shown else f"[[{target}|{shown}]]"


def file_name(name: str) -> str:
    """A name a file could bear, the way the owner already writes them."""
    return _REFUSED.sub("_", name).strip()


def fits_every_device(name: str) -> bool:
    """Whether a new note can bear this name, on every device and in a link."""
    return not (
        not name
        or _REFUSED.search(name)
        # Controls, line separators, and what is not text.
        or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in name)
        or name != name.strip()
        or name.startswith(".")
        or name.endswith(".")
        # For Windows, "NUL.anything" is NUL too.
        or _RESERVED.fullmatch(name.split(".")[0].rstrip())
        or len(f"{name}.md".encode()) > _LONGEST_FILE_NAME
    )


def known_block(note: Note, block_id: str) -> AiBlock | None:
    return next((block for block in note.blocks if block.id == block_id), None)


def updated_note(
    note: Note, block_id: str, sources: str, block: str, before: str | None = None
) -> str | None:
    """The note with this block, or None when the block is already right."""
    known = known_block(note, block_id)
    if known and known.hash == block_hash(block):
        return None
    if note.path.is_symlink():
        raise NoteError("symbolic link")
    text = with_ai_block(note, block_id, sources, block, before)
    # With its first generated block, the note is no longer the owner's alone.
    return text if note.blocks else with_header_value(text, "origin", "human", "mixed")


def write_notes[T](
    planned: Iterable[tuple[T, Path, str, bytes | None]], skipped: dict[str, list[str]]
) -> list[T]:
    """Write each note only if it is still as expected, and return what was written.

    No refusal stops the others: it is told in `skipped`.
    """
    written = []
    for change, path, text, expected in planned:
        try:
            write_note(path, text, expected)
        # ValueError: a name the system cannot even be asked about.
        except (NoteError, OSError, ValueError) as error:
            skipped.setdefault(NOT_WRITTEN, []).append(str(error))
        else:
            written.append(change)
    return written
