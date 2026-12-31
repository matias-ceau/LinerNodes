"""What the owner heard on Spotify, owned or not, as tracks the radio can choose."""

from __future__ import annotations

import json
import re
from collections import defaultdict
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
from ..text import normalize_name, normalize_title
from .shelf import SHORTEST, VARIOUS, Shelf, Track

_TRACK = re.compile(r"(?:https?://open\.spotify\.com/track/|spotify:track:)(\w{22})\b")
_NO_MUSIC = re.compile(r"^\[|\b(?:interview|skit)\b", re.IGNORECASE)  # [silence]
_ARTIST = re.compile(r"https?://open\.spotify\.com/artist/(\w{22})\b")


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
        unheard: bool = False,  # also what the kept answers name and was never heard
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
        self.longest = longest
        self.spotify_ids: dict[str, str] = {}  # artist -> their page
        self._heard_names: set[str] = set()
        self.uris = {one.uri for one in heard}
        if unheard and lookups:
            self._read_unheard(history, lookups)
        self._index()

    def _read_unheard(self, history: HistoryStore, lookups: LookupStore) -> None:
        by_title: dict[str, set[str]] = defaultdict(set)
        recordings = set(self.by_recording)
        for artist, title, recording in history.conn.execute(
            "SELECT DISTINCT artist, title, recording_mbid FROM listens"
        ):
            by_title[normalize_title(title)].add(normalize_name(artist))
            recordings.add(recording)
        for track in self.by_recording.values():
            by_title[track.song[1]].add(track.song[0])
        names = self._heard_names = set().union(*by_title.values())
        heard_ids = {a for t in self.by_recording.values() for a in t.artists}
        for answer in lookups.answers("musicbrainz", "release"):
            said = answer.json()
            for _, found in tracks_of(said):
                one = _unheard(answer.key, said.get("title") or "", found)
                if not one or not one.recording or one.recording in recordings:
                    continue
                recordings.add(one.recording)
                who = normalize_name(one.artist)
                main = normalize_name(min(next(iter(one.artists.values()))))
                # "The Game feat. 50 Cent", "The Game, 50 Cent", "50 Cent": one song.
                if not any(
                    main in other or other in who
                    for other in by_title.get(normalize_title(one.title), ())
                ):
                    track = self._heard_track(one, one.recording)
                    if track.seconds <= self.longest and VARIOUS not in track.artists:
                        self.tracks.append(track)
        for answer in lookups.answers("musicbrainz", "artist"):
            said = answer.json()
            page = next(filter(None, map(_page, said.get("relations") or ())), None)
            if not page:
                continue
            artist = entity_id(EntityType.ARTIST, "", answer.key)
            self.spotify_ids[artist] = page
            name = self.graph.names.setdefault(artist, said.get("name") or "?")
            if artist not in heard_ids and normalize_name(name) not in names:
                self.tracks.append(self._any_track(artist, name))

    def _any_track(self, artist: str, name: str) -> Track:
        """A track of an artist never heard. Which one is not known before it is chosen."""
        return Track(
            path=artist,
            recording=artist,
            title="",
            artist=name,
            album_id="",
            album="",
            year=None,
            seconds=0,
            artists=frozenset({artist}),
            genres=frozenset(self.genres.get(artist, ())),
            owned=False,
        )

    def about(self, track: Track) -> list[str]:
        said = super().about(track)
        if track.new:
            # As a guest counts too: better say less than something false.
            who = [track.artist, *map(self.name, track.artists)]
            other = any(
                name in heard
                for name in map(normalize_name, who)
                for heard in self._heard_names
            )
            said[0] = (
                "Never heard." if other else "Never heard, nor anything else by them."
            )
        return said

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
        if not ids and (who := self.called(one.artist)):
            ids = [who]
        genres = self.genres.get(album) or (self.genres.get(ids[0]) if ids else None)
        return Track(
            path=one.uri or key,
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
            labels=frozenset(self.labels.get(album, ())),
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


def _unheard(release: str, album: str, found: dict[str, Any]) -> _Heard | None:
    """A track of a kept release, None when it is no music or its length is not known."""
    title, length = found.get("title") or "", found.get("length") or 0
    credit = found.get("artist-credit") or []
    recording = found.get("id")
    if (
        not recording
        or found.get("video")
        or _NO_MUSIC.search(title)
        or length < SHORTEST * 1000
        or not title
        or not credit
    ):
        return None
    return _Heard(
        "",
        "",
        "".join(f"{c.get('name') or ''}{c.get('joinphrase') or ''}" for c in credit),
        title,
        album,
        round(length / 1000),
        recording,
        release,
        {c["artist"]["id"]: {c.get("name") or c["artist"]["name"]} for c in credit},
    )


def _page(relation: dict[str, Any]) -> str | None:
    found = _ARTIST.match((relation.get("url") or {}).get("resource") or "")
    return found[1] if found else None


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
