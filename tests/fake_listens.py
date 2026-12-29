"""Listens as ListenBrainz gives them, and a ListenBrainz that has nothing new to say."""

from collections.abc import Callable
from typing import Any

import pytest

from linernodes.history import HistoryStore, Listen, ListenBrainzHistory
from linernodes.history.base import HistoryPage
from linernodes.history.listenbrainz import _to_listen
from linernodes.services.sync_service import SyncService

ACCOUNT = "listenbrainz:me"
IN_2019, IN_2020, IN_2023 = 1_560_000_000, 1_600_000_000, 1_700_000_000


def mbid(number: int) -> str:
    return f"{number:08x}-0000-4000-8000-000000000000"


def match(
    release: str | None, *artists: tuple[str | None, str], recording: str = mbid(999)
) -> dict[str, Any]:
    """What ListenBrainz says a listen is: a release, and artists as (ID, credited name)."""
    return {
        "recording_mbid": recording,
        "release_mbid": release,
        "artist_mbids": [identifier for identifier, _ in artists],
        "artists": [
            {"artist_credit_name": name, "artist_mbid": identifier, "join_phrase": ""}
            for identifier, name in artists
        ],
    }


def play(
    at: int,
    matched: dict[str, Any] | None = None,
    release: str | None = None,
    title: str = "Some Tune",
    artist: str = "Some Player",
) -> Listen:
    """One listen. `release` is the title of the album the player sent."""
    return _to_listen(
        {
            "listened_at": at,
            "recording_msid": f"{artist}/{title}/{release}",
            "track_metadata": {
                "track_name": title,
                "artist_name": artist,
                "release_name": release,
                "mbid_mapping": matched,
            },
        }
    )


def plays(times: int, start: int, *args: Any, **values: Any) -> list[Listen]:
    """The same thing heard several times, one second apart."""
    return [play(start + i, *args, **values) for i in range(times)]


Hear = Callable[..., str]


@pytest.fixture
def hear(monkeypatch: pytest.MonkeyPatch) -> Hear:
    """Put listens in the history, then run the history step. ListenBrainz adds nothing."""
    monkeypatch.setattr(
        ListenBrainzHistory, "fetch", lambda self, before: HistoryPage([], 0)
    )
    monkeypatch.setattr(ListenBrainzHistory, "count", lambda self: 0)
    monkeypatch.setattr("linernodes.history.base.time.time", lambda: IN_2023 + 1000)

    def heard_now(*listens: Listen) -> str:
        remember(*listens)
        return SyncService().sync_history()

    return heard_now


def remember(*listens: Listen) -> None:
    """Put listens in the history, as an export would, and compute nothing."""
    with HistoryStore() as store:
        store.add(ACCOUNT, listens)
        store.set_state(ACCOUNT, last_sync=IN_2023)
