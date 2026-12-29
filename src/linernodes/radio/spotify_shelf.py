"""What the owner heard on Spotify, owned or not, as tracks the radio can choose."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..backend.database.database import LinerDatabase
from ..history.heard import read_match
from ..history.store import HistoryStore
from ..knowledge_graph.graph_db import entity_id
from ..knowledge_graph.lookups import LookupStore
from ..knowledge_graph.models import EntityType
from ..knowledge_graph.musicbrainz_credits import tracks_of
from ..text import normalize_title
from .shelf import SHORTEST, Shelf, Track

_TRACK = re.compile(r"(?:https?://open\.spotify\.com/track/|spotify:track:)(\w{22})\b")


@dataclass(frozen=True)
class _Heard:
    msid: str
    uri: str
    artist: str
    title: str
    album: str
    seconds: int
    recording: str | None
    release: str | None
    artists: dict[str, set[str]]


class SpotifyShelf(Shelf):
    def __init__(
        self,
        library: LinerDatabase,
        history: HistoryStore,
        lookups: LookupStore | None,
        music: Path,
        longest: int = 900,
    ) -> None:
        super().__init__(library, history, music, longest, heard=True)
        self._years = _years(library)
        self._lookups = lookups
        self._places: dict[str, dict[str, str]] = {}
        heard = sorted(_read(history), key=lambda h: (self.listens[h.msid][0], h.msid))
        for one in heard:  # the version heard most comes last: its ID is kept
            track = self.by_msid.get(one.msid)
            if track is None:
                key = one.recording or one.uri
                track = self.by_recording.get(key)
                if track is None:
                    track = self.by_recording[key] = self._heard_track(one, key)
                times, last = self.listens[one.msid]
                track.heard += times
                track.last_at = max(track.last_at, last)
            track.uri = one.uri
        self.tracks = [
            t
            for t in self.by_recording.values()
            if t.uri and SHORTEST <= t.seconds <= longest
        ]
        self._index()

    def _heard_track(self, one: _Heard, key: str) -> Track:
        ids = [entity_id(EntityType.ARTIST, "", mbid) for mbid in one.artists]
        for identity, names in zip(ids, one.artists.values(), strict=True):
            self.graph.names.setdefault(identity, min(names, default=one.artist))
            self.graph.known[identity].update(names)
        album = entity_id(EntityType.ALBUM, "", one.release) if one.release else ""
        place = self._place(one) if one.release else None
        players, tunes, writers = (
            self.credits(album, place) if place else ({}, frozenset(), frozenset())
        )
        for guest in ids[1:]:
            players.setdefault(guest, ["performer"])
        genres = self.genres.get(album) or (self.genres.get(ids[0]) if ids else None)
        return Track(
            path=one.uri,
            recording=key,
            title=one.title,
            artist=one.artist,
            album_id=album,
            album=one.album,
            year=self._years.get(album),
            seconds=one.seconds,
            artists=frozenset(ids[:1]),
            genres=frozenset(genres or ()),
            players=players,
            tunes=tunes,
            writers=writers,
            owned=False,
        )

    def _place(self, one: _Heard) -> str | None:
        """Where the recording is on its release, by its ID, else by its title."""
        release = one.release or ""
        if release not in self._places:
            answer = self._lookups and self._lookups.get(
                "musicbrainz", "release", release
            )
            places: dict[str, str] = {}
            if answer and answer.found:
                for place, recording in tracks_of(answer.json()):
                    title = f"title:{normalize_title(recording.get('title') or '')}"
                    places.setdefault(title, place)
                    places[recording.get("id") or ""] = place
            self._places[release] = places
        places = self._places[release]
        return places.get(one.recording or "?") or places.get(
            f"title:{normalize_title(one.title)}"
        )


def _read(history: HistoryStore) -> Iterator[_Heard]:
    """The last listen on Spotify of each recording. A listen that makes no sense is passed."""
    rows = history.conn.execute(
        # SQLite takes the other columns from the row of the MAX.
        "SELECT recording_msid, artist, title, release, recording_mbid, raw, "
        "MAX(listened_at) FROM listens WHERE raw LIKE '%\"spotify_id\"%' "
        "AND json_valid(raw) GROUP BY recording_msid"
    )
    for msid, artist, title, release, recording, raw, _ in rows:
        said: Any = json.loads(raw).get("track_metadata")
        info = said.get("additional_info") if isinstance(said, dict) else None
        if not isinstance(info, dict):
            continue
        found = _TRACK.match(str(info.get("spotify_id")))
        length = info.get("duration_ms")
        if not found or not isinstance(length, int | float) or not length > 0:
            continue
        matched, artists = read_match(said.get("mbid_mapping"))
        yield _Heard(
            msid,
            f"spotify:track:{found[1]}",
            artist,
            title,
            release or "",
            round(length / 1000),
            recording,
            matched,
            artists,
        )


def _years(library: LinerDatabase) -> dict[str, int]:
    """The year each album first came out, from its release group."""
    with library.connection() as conn:
        rows = conn.execute(
            "SELECT r.source_id, json_extract(e.attributes, '$.metadata.first_release_date') "
            "FROM relationships r JOIN entities e ON e.id = r.target_id "
            "WHERE r.relationship_type = 'edition_of'"
        ).fetchall()
    return {album: int(date[:4]) for album, date in rows if (date or "")[:4].isdigit()}
