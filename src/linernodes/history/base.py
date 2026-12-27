"""What a source of listening history must provide, and how it is synchronized."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .store import HistoryStore

DAY = 24 * 3600
OVERLAP_SECONDS = 30 * DAY  # some listens reach the source long after they were played
LONGEST_GAP_SECONDS = 90 * DAY


class HistoryError(RuntimeError):
    """The history could not be read completely."""


class ExportNeededError(HistoryError):
    """The missing part is too long to be read page by page."""


@dataclass(frozen=True)
class Listen:
    listened_at: int
    recording_msid: str
    artist: str
    title: str
    release: str | None = None
    recording_mbid: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class HistoryPage:
    listens: list[Listen]
    oldest_available: (
        int  # time of the first listen the source knows, 0 when it has none
    )


class HistorySource(ABC):
    """A listen is an event, not a playable track: this is not a MusicSource."""

    def __init__(self, user: str) -> None:
        self.user = user

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    def account(self) -> str:
        return f"{self.name}:{self.user.casefold()}"

    @abstractmethod
    def fetch(self, before: int | None) -> HistoryPage:
        """Return the most recent listens strictly older than `before`, newest first."""

    @abstractmethod
    def count(self) -> int:
        """Return how many listens the source holds."""

    def sync(self, store: HistoryStore, now: int | None = None) -> int:
        """Add the recent listens to the store and return how many were new.

        Sources ask not to page through a whole history: the past comes from an export.
        """
        now = now or int(time.time())
        last_sync = store.get_state(self.account, "last_sync")
        if last_sync is None:
            raise ExportNeededError(f"no {self.name} export has been imported yet")
        if now - last_sync > LONGEST_GAP_SECONDS:
            raise ExportNeededError(
                f"the last {self.name} sync is over {LONGEST_GAP_SECONDS // DAY} days old"
            )

        before_count = store.count(self.account)
        stop = last_sync - OVERLAP_SECONDS
        before: int | None = None
        while True:
            page = self.fetch(before)
            if not page.listens:
                if page.oldest_available and (
                    before is None or page.oldest_available < before
                ):
                    raise HistoryError(
                        f"{self.name} returned an empty page before the end of the history"
                    )
                break
            store.add(self.account, page.listens)
            oldest = min(listen.listened_at for listen in page.listens)
            if oldest <= page.oldest_available or oldest < stop:
                break
            # A page may end in the middle of a second: read that second again,
            # unless it filled the whole page.
            before = (
                oldest if before is not None and oldest + 1 >= before else oldest + 1
            )
        store.set_state(self.account, last_sync=max(now, last_sync))
        return store.count(self.account) - before_count
