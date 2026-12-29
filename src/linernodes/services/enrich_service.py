"""Ask MusicBrainz and Wikidata what the library lacks, and put the answers in the graph.

Asking is slow and rationed: every answer is kept in `lookups.db`. Reading the kept
answers into `music.db` is quick and needs no network, so `sync` and `rebuild` do it too.
"""

from __future__ import annotations

import gc
import json
import logging
import re
import sqlite3
import time
import unicodedata
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from functools import cached_property
from itertools import chain
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from ..backend.database.database import default_db_path
from ..backend.database.models import DatabaseManager
from ..config.config_manager import ConfigManager
from ..knowledge_graph import wikidata
from ..knowledge_graph.graph_db import (
    LISTENS_ORIGIN,
    OUTSIDE,
    SERVICES,
    GraphData,
    KnowledgeGraphDB,
    check_storable,
    held_in_collection,
    in_collection,
)
from ..knowledge_graph.lookups import Answer, LookupStore, default_lookups_path
from ..knowledge_graph.models import Album, EntityType, RelationshipType
from ..knowledge_graph.musicbrainz_credits import (
    ORIGIN as MUSICBRAINZ,
)
from ..knowledge_graph.musicbrainz_credits import (
    VARIOUS_ARTISTS,
    artist_graph,
    artist_path,
    credited_artists,
    has_credits,
    release_graph,
    release_path,
)
from ..knowledge_graph.polite_client import PoliteClient, ServiceError
from ..knowledge_graph.wikidata import is_mbid
from ..text import normalize_name

logger = logging.getLogger(__name__)

WIKIDATA = wikidata.ORIGIN
MUSICBRAINZ_HOST = "musicbrainz.org"
# Marks, among what was wanted by hand, the artists only `--heard` asked about, and those
# of them a run without it came to want since.
HEARD_ARTIST = "heard artist"
CLAIMED_ARTIST = "heard artist claimed"
WIKIDATA_BATCH = 150  # artists in one query: well under Wikidata's 60 seconds
GIVE_UP_AFTER = 3  # items refused in a row before the run stops

# kind, key, outcome, and how many things are left to ask as far as known
Step = Callable[[str, str, str, int], None]
# Reads what was asked under a key into a graph.
_Build = Callable[[str, Any, GraphData], None]
# What reading an answer of an unexpected shape, or a damaged one, may raise.
_UNREADABLE = (AttributeError, KeyError, TypeError, ValueError, zlib.error)


@dataclass
class Pending:
    """What is still to ask, in the order it will be asked."""

    releases: list[str] = field(default_factory=list)
    artists: list[str] = field(default_factory=list)
    wikidata: list[str] = field(default_factory=list)

    @property
    def requests(self) -> int:
        """Requests needed when each is answered at once."""
        batches = -(-len(self.wikidata) // WIKIDATA_BATCH)
        return len(self.releases) + len(self.artists) + batches


@dataclass
class RunResult:
    requests: int = 0  # every request sent, attempts refused included
    kept: int = 0
    not_found: int = 0
    gave_up: int = 0
    stopped: str = ""  # why the run ended before the end, if it did
    links: dict[str, dict[str, int]] = field(default_factory=dict)


class _Stop(Exception):
    """The run must end now; what was answered is kept."""


class EnrichService:
    def __init__(
        self,
        config: ConfigManager | None = None,
        db_path: Path | None = None,
        lookups_path: Path | None = None,
    ) -> None:
        self.config = config or ConfigManager()
        self.db_path = db_path or default_db_path()
        self.lookups_path = lookups_path or (
            default_lookups_path()
            if db_path is None
            else db_path.with_name("lookups.db")
        )
        self.clock: Callable[[], float] = time.monotonic
        self.sleep: Callable[[float], None] = time.sleep
        self._clients: dict[str, PoliteClient] = {}

    # What is concerned

    @property
    def contact(self) -> str | None:
        return self.config.get("services", "contact") or self.config.get(
            "listenbrainz", "contact"
        )

    def _client(self, host: str) -> PoliteClient:
        if host not in self._clients:
            self._clients[host] = PoliteClient(
                host, self.contact, clock=self.clock, sleep=self.sleep
            )
        return self._clients[host]

    def _made(self) -> int:
        return sum(client.requests for client in self._clients.values())

    def _close(self) -> None:
        for client in self._clients.values():
            client.close()
        self._clients = {}

    def _album_ids(self, conn: sqlite3.Connection, lookups: LookupStore) -> set[str]:
        """IDs, as written, of the releases the owner has or noted and of those picked by hand."""
        rows = conn.execute(
            "SELECT DISTINCT mbid FROM entities WHERE entity_type = 'album' AND mbid != '' "
            "AND id IN (SELECT entity_id FROM entity_origins WHERE origin NOT IN (?, ?, ?))",
            OUTSIDE,
        )
        return {row[0] for row in rows} | lookups.wanted("release")

    def _albums(self, conn: sqlite3.Connection, lookups: LookupStore) -> set[str]:
        """Releases MusicBrainz can be asked about: an ID that is not one of its own never is."""
        return {mbid for mbid in self._album_ids(conn, lookups) if is_mbid(mbid)}

    def _heard_albums(
        self, conn: sqlite3.Connection, lookups: LookupStore
    ) -> list[str]:
        """Releases only the listens know, the most heard first."""
        known = self._album_ids(conn, lookups)
        return [mbid for mbid in _only_heard(conn, "album") if mbid not in known]

    def _artists(
        self, conn: sqlite3.Connection, credited: bool, heard: bool = False
    ) -> list[str]:
        """Main artists of albums and tracks; with `credited`, then musicians of the credits.

        With `heard`, then the artists only heard, and the musicians of the heard albums.
        """
        found = sorted(mbid for _, mbid in _artist_ids(conn) if is_mbid(mbid))
        rest: list[str] = []
        if credited:
            links = conn.execute(
                "SELECT r.id, e.mbid FROM relationships r "
                "JOIN entities e ON e.id = r.target_id "
                "WHERE r.origin = ? AND r.relationship_type = 'contributor' AND e.mbid != ''",
                (MUSICBRAINZ,),
            )
            only_heard = in_collection(conn).heard_links
            ours: Counter[str] = Counter()
            theirs: Counter[str] = Counter()
            for link, mbid in links:
                (theirs if link in only_heard else ours)[mbid] += 1
            found += _most_first(ours)
            rest = _most_first(theirs)
        if heard:
            found += [m for m in _only_heard(conn, "artist") if m != VARIOUS_ARTISTS]
            found += rest
        return [mbid for mbid in dict.fromkeys(found) if is_mbid(mbid)]

    def _wikidata_artists(
        self, conn: sqlite3.Connection, credited: bool, heard: bool = False
    ) -> list[str]:
        """Every artist of the graph with an identifier Wikidata can be asked about."""
        ours = _askable(_known_artists(conn, credited))
        if not heard:
            return sorted(ours)
        return sorted(ours) + [m for m in self._everybody(conn) if m not in ours]

    def _everybody(self, conn: sqlite3.Connection) -> list[str]:
        """Who Wikidata can be asked about, only heard or not, the most heard first."""
        rows = conn.execute(
            "SELECT e.mbid FROM entities e LEFT JOIN entity_listens l ON l.entity_id = e.id "
            "WHERE e.entity_type IN ('artist', 'person') AND e.mbid != '' AND e.mbid != ? "
            "AND e.id IN (SELECT entity_id FROM entity_origins WHERE origin != ?) "
            "ORDER BY COALESCE(l.listens, 0) DESC, e.mbid",
            (VARIOUS_ARTISTS, WIKIDATA),
        )
        return list(dict.fromkeys(row[0] for row in rows if is_mbid(row[0])))

    def pending(
        self, credited: bool = False, refresh: bool = False, heard: bool = False
    ) -> Pending:
        """What a run would ask. Makes no request and creates no file."""
        with (
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            return self._pending(graph.conn, lookups, credited, refresh, heard)

    def _pending(
        self,
        conn: sqlite3.Connection,
        lookups: LookupStore,
        credited: bool,
        refresh: bool,
        heard: bool,
    ) -> Pending:
        def missing(wanted: list[str], service: str, kind: str) -> list[str]:
            if refresh:
                # Longest ago first, so that a limited refresh moves through everything.
                asked_at = lookups.asked_at(service, kind)
                return sorted(wanted, key=lambda key: asked_at.get(key, 0))
            asked = lookups.keys(service, kind)
            return [key for key in wanted if key not in asked]

        albums = sorted(self._albums(conn, lookups))
        if heard:
            albums += self._heard_albums(conn, lookups)
        wikidata_artists = self._wikidata_artists(conn, credited, heard)
        return Pending(
            missing(albums, MUSICBRAINZ, "release"),
            missing(self._artists(conn, credited, heard), MUSICBRAINZ, "artist"),
            missing(wikidata_artists, WIKIDATA, "artist"),
        )

    def waiting_releases(self) -> int:
        """How many releases a run would ask about: `len(pending().releases)`."""
        with (
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            albums = self._albums(graph.conn, lookups)
            return len(albums - lookups.keys(MUSICBRAINZ, "release"))

    def status(
        self, credited: bool = False, heard: bool = False
    ) -> dict[str, dict[str, int]]:
        """For each kind of question: how many concerned, kept, not found, still to ask."""
        with (
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            albums = self._albums(graph.conn, lookups)
            if heard:
                albums.update(self._heard_albums(graph.conn, lookups))
            concerned = {
                "albums": (
                    albums,
                    MUSICBRAINZ,
                    "release",
                ),
                "artists": (
                    set(self._artists(graph.conn, credited, heard)),
                    MUSICBRAINZ,
                    "artist",
                ),
                "artists on Wikidata": (
                    set(self._wikidata_artists(graph.conn, credited, heard)),
                    WIKIDATA,
                    "artist",
                ),
            }
            found = {}
            for name, (wanted, service, kind) in concerned.items():
                kept = wanted & lookups.keys(service, kind, found=True)
                unknown = wanted & lookups.keys(service, kind, found=False)
                found[name] = {
                    "concerned": len(wanted),
                    "kept": len(kept),
                    "not found": len(unknown),
                    "to ask": len(wanted) - len(kept) - len(unknown),
                }
            return found

    # Asking

    def run(
        self,
        limit: int | None = None,
        credited: bool = False,
        refresh: bool = False,
        on_step: Step | None = None,
        heard: bool = False,
    ) -> RunResult:
        """Ask for what is missing, at the pace the services allow, then update the graph.

        Every answer is kept as soon as it arrives: a run can be stopped at any time.
        """
        result = RunResult()
        budget = _Budget(limit, result, on_step or (lambda *_: None), self._made)
        self._client(MUSICBRAINZ_HOST)  # fails now if there is no contact to give

        plan: Pending | None = None

        def wanted(lookups: LookupStore) -> Pending:
            if plan is not None:
                return plan
            with closing(KnowledgeGraphDB(self.db_path)) as graph:
                return self._pending(graph.conn, lookups, credited, refresh, heard)

        def applied() -> None:
            for origin, links in self.apply().items():
                total = result.links.setdefault(origin, {"added": 0, "removed": 0})
                for change, count in links.items():
                    total[change] += count

        try:
            with LookupStore(self.lookups_path) as lookups:
                if refresh:
                    # A refresh asks again about what is known now, oldest answers first.
                    plan = _oldest_first(wanted(lookups), lookups, limit)
                found = wanted(lookups)
                budget.expect(found.requests)
                self._ask_musicbrainz(
                    "release", found.releases, release_path, lookups, budget
                )
                # Credits name musicians: the next questions depend on them.
                applied()
                found = wanted(lookups)
                budget.expect(Pending([], found.artists, found.wikidata).requests)
                self._ask_musicbrainz(
                    "artist",
                    found.artists,
                    artist_path,
                    lookups,
                    budget,
                    self._asked_as_heard(found.artists, lookups, credited),
                )
                applied()
                found = wanted(lookups)
                budget.expect(Pending(wikidata=found.wikidata).requests)
                self._ask_wikidata(found.wikidata, lookups, budget)
        except _Stop as stop:
            result.stopped = str(stop)
        except KeyboardInterrupt:
            result.stopped = "stopped by hand"
        finally:
            result.requests = self._made()
            self._close()
        applied()
        return result

    def _asked_as_heard(
        self, artists: list[str], lookups: LookupStore, credited: bool
    ) -> frozenset[str]:
        """Of the artists about to be asked, those only `--heard` asks about.

        Without it, their answers bring no question. An artist `--heard` asked about
        before, whom this run would ask about without it, is of the others from now on.
        """
        with closing(KnowledgeGraphDB(self.db_path)) as graph:
            ours = set(self._artists(graph.conn, credited))
        asked = lookups.keys(MUSICBRAINZ, "artist")
        for mbid in sorted(ours & asked & lookups.wanted(HEARD_ARTIST)):
            lookups.want(CLAIMED_ARTIST, mbid)
        return frozenset(artists) - ours - asked

    def _ask_musicbrainz(
        self,
        kind: str,
        keys: list[str],
        path_of: Callable[[str], str],
        lookups: LookupStore,
        budget: _Budget,
        as_heard: frozenset[str] = frozenset(),
    ) -> None:
        client = self._client(MUSICBRAINZ_HOST)
        for key in keys:
            budget.spend()
            path = path_of(quote(key, safe=""))
            url = f"https://{MUSICBRAINZ_HOST}{path}"
            try:
                body = client.get(path)
                if body is not None and not _is_entity(body):
                    raise ServiceError(
                        f"MusicBrainz gave something else than the {kind} asked for"
                    )
            except ServiceError as error:
                budget.refused(kind, key, error)
                continue
            if key in as_heard:
                lookups.want(HEARD_ARTIST, key)
            if body is None:
                lookups.put_missing(MUSICBRAINZ, kind, key, url)
            else:
                lookups.put(MUSICBRAINZ, kind, key, body, url)
            budget.answered(kind, key, found=body is not None)

    def _ask_wikidata(
        self, keys: list[str], lookups: LookupStore, budget: _Budget
    ) -> None:
        if not keys:
            return
        client = self._client(wikidata.HOST)
        url = f"https://{wikidata.HOST}{wikidata.PATH}"
        for start in range(0, len(keys), WIKIDATA_BATCH):
            batch = keys[start : start + WIKIDATA_BATCH]
            budget.spend()
            try:
                body = client.post(wikidata.PATH, wikidata.query_form(batch))
                rows = wikidata.split_answer(json.loads(body or b"{}"), batch)
            except (ServiceError, *_UNREADABLE) as error:
                budget.refused("wikidata", f"{len(batch)} artists", error)
                continue
            for mbid, found in rows.items():
                if found:
                    kept = json.dumps(found, ensure_ascii=False).encode()
                    lookups.put(WIKIDATA, "artist", mbid, kept, url)
                else:
                    lookups.put_missing(WIKIDATA, "artist", mbid, url)
            known = sum(1 for found in rows.values() if found)
            budget.answered(
                "wikidata", f"{len(batch)} artists", True, known, len(batch) - known
            )

    def import_releases(self, query: str, limit: int = 10) -> list[Album]:
        """Search MusicBrainz, then keep and add the releases found, owned or not."""
        client = self._client(MUSICBRAINZ_HOST)
        try:
            path = f"/ws/2/release?{urlencode({'query': query, 'limit': limit, 'fmt': 'json'})}"
            found = json.loads(client.get(path) or b"{}")
            found = found.get("releases") if isinstance(found, dict) else None
            ids = [
                release["id"]
                for release in found or []
                if isinstance(release, dict) and is_mbid(release.get("id") or "")
            ]
            with LookupStore(self.lookups_path) as lookups:
                for mbid in ids:
                    lookups.want("release", mbid)
                    if mbid not in lookups.keys(MUSICBRAINZ, "release", found=True):
                        path = release_path(quote(mbid, safe=""))
                        body = client.get(path)
                        if body is not None and _is_entity(body):
                            url = f"https://{MUSICBRAINZ_HOST}{path}"
                            lookups.put(MUSICBRAINZ, "release", mbid, body, url)
        finally:
            self._close()
        self.apply()
        with closing(KnowledgeGraphDB(self.db_path)) as graph:
            albums = (graph.get_entity(f"album:{mbid}") for mbid in ids)
            return [album for album in albums if isinstance(album, Album)]

    # Reading the kept answers

    def rebuildable(self) -> tuple[str, ...]:
        """Origins the kept answers can give again, so that a rebuild need not carry them."""
        with LookupStore(self.lookups_path, create=False) as lookups:
            return tuple(
                service
                for service in SERVICES
                if any(
                    counts["found"]
                    for (s, _), counts in lookups.counts().items()
                    if s == service
                )
            )

    def apply(self) -> dict[str, dict[str, int]]:
        """Replace the links of each service by what its kept answers say. No request is made.

        A service without any kept answer is left alone, and so are the links written
        without one: they were made before answers were kept and cannot be made again.
        An answer that cannot be read adds nothing; `report` names it.
        """
        results: dict[str, dict[str, int]] = {}
        services = self.rebuildable()
        if not services:
            return results
        with (
            uncollected(),
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            for service in services:
                data = self._gather(service, graph.conn, lookups)
                unanswered = graph.unreferenced(service)
                for entity in unanswered.entities.values():
                    data.heard.pop((data.add_entity(entity), ""), None)
                for link in unanswered.relationships.values():
                    data.link(link)
                results[service] = graph.replace_origin(service, data)
        DatabaseManager(self.db_path).invalidate_graph_cache()
        return results

    def _gather(
        self, service: str, conn: sqlite3.Connection, lookups: LookupStore
    ) -> GraphData:
        """All a service says, with a mark on what only the answers about heard music say."""
        data, known = GraphData(), _Known(conn)
        answers = self._library_answers(service, conn, lookups, data, known)
        for answer, build in answers:
            _read(answer, build, data)
        data.dated.clear()  # what is only heard does not describe the collection anew
        for credited, answers in self._heard_answers(
            service, conn, lookups, data, known
        ):
            first = next(answers, None)
            if first is None:
                continue
            known = data.entities.keys() | data.relationships.keys()
            names = {key: list(found) for key, found in data.names.items()}
            for answer, build in chain((first,), answers):
                _read(answer, build, data)
            said = data.entities.keys() | data.relationships.keys()
            data.heard |= {(thing, ""): credited for thing in said - known}
            data.heard |= {key: credited for key in data.names.keys() - names.keys()}
            data.names |= names  # heard music does not make a name more usual
        return data

    def _library_answers(
        self,
        service: str,
        conn: sqlite3.Connection,
        lookups: LookupStore,
        data: GraphData,
        known: _Known,
    ) -> Iterator[tuple[Answer, _Build]]:
        """The kept answers of a service, leaving out those only `--heard` asks for.

        Each comes with what reads it. `data` is what the caller has read so far.
        """
        if service == MUSICBRAINZ:
            artists = set(self._artists(conn, credited=False))
            left_out = _marked(lookups) - artists
            albums = self._albums(conn, lookups)
            for answer, build in _musicbrainz_answers(lookups, data, albums, artists):
                if answer.kind != "artist" or answer.key not in left_out:
                    yield answer, build
        elif service == WIKIDATA:
            yield from _wikidata_answers(known, lookups, known.askable)

    def _heard_answers(
        self,
        service: str,
        conn: sqlite3.Connection,
        lookups: LookupStore,
        data: GraphData,
        known: _Known,
    ) -> Iterator[tuple[bool, Iterator[tuple[Answer, _Build]]]]:
        """The other answers: first those `--credited` would ask for too, then the rest.

        `data` is what the caller has read so far, the answers of `_library_answers` first.
        """
        if service == MUSICBRAINZ:
            marked = _marked(lookups) - set(self._artists(conn, credited=False))
            credited = marked & _contributors(conn, data)
            yield True, _artist_answers(lookups, credited)
            albums = set(self._heard_albums(conn, lookups))
            heard = set(_only_heard(conn, "artist"))
            yield (
                False,
                _music_heard(lookups, data, albums, heard, marked - credited),
            )
        elif service == WIKIDATA:
            others = set(self._everybody(conn)) - known.askable
            yield False, _wikidata_answers(known, lookups, others)

    def report(self) -> dict[str, list[str]]:
        """What the owner may want to correct, in beets or in MusicBrainz. Nothing is changed."""
        found: dict[str, list[str]] = {}
        with (
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            conn = graph.conn
            # The title of an album picked by hand is not what a player called it.
            only_heard = set(_only_heard(conn, "album"))
            albums = {
                row["mbid"]: _label(row["name"], json.loads(row["attributes"]))
                for row in conn.execute(
                    "SELECT name, mbid, attributes FROM entities WHERE entity_type = 'album' AND mbid != ''"
                )
                if row["mbid"] not in only_heard
            }
            found["albums without a MusicBrainz ID"] = sorted(
                _label(row["name"], json.loads(row["attributes"]))
                for row in conn.execute(
                    "SELECT name, attributes FROM entities WHERE entity_type = 'album' "
                    "AND (mbid IS NULL OR mbid = '') AND id IN "
                    "(SELECT entity_id FROM entity_origins WHERE origin NOT IN (?, ?, ?))",
                    OUTSIDE,
                )
            )
            found["albums whose ID is not a MusicBrainz ID"] = sorted(
                f"{albums.get(mbid, mbid)} ({mbid})"
                for mbid in self._album_ids(conn, lookups)
                if not is_mbid(mbid)
            )
            found["artists whose ID is not a MusicBrainz ID"] = sorted(
                f"{name} ({mbid})"
                for name, mbid in _artist_ids(conn)
                if not is_mbid(mbid)
            )
            wanted = self._albums(conn, lookups)
            found["albums MusicBrainz does not know"] = sorted(
                f"{albums.get(mbid, mbid)} ({mbid})"
                for mbid in wanted & lookups.keys(MUSICBRAINZ, "release", found=False)
            )
            unreadable = set()
            known = _Known(conn)
            for service in SERVICES:
                data = GraphData()
                for answer, build in self._library_answers(
                    service, conn, lookups, data, known
                ):
                    if not _read(answer, build, data):
                        unreadable.add((answer.service, answer.kind, answer.key))
            found["answers that could not be read"] = sorted(map(" ".join, unreadable))
            written = _artists_in_beets(conn)
            names = known.names
            different, bare = set(), []
            for answer in lookups.answers(MUSICBRAINZ, "release"):
                if (
                    answer.key not in wanted
                    or (MUSICBRAINZ, "release", answer.key) in unreadable
                ):
                    continue
                release = answer.json()
                name = albums.get(answer.key) or _label(
                    release.get("title") or answer.key,
                    {"artist_credit": "".join(_credit_phrase(release))},
                )
                if not has_credits(release):
                    bare.append(name)
                for copy in written.get(answer.key, []):
                    problem = _artist_differs(copy, release, names)
                    if problem:
                        different.add(f"{name}: {problem}")
            found["albums whose artist differs from MusicBrainz"] = sorted(different)
            found["albums without any credit in MusicBrainz"] = sorted(bare)
        return {title: items for title, items in found.items() if items}


class _Budget:
    """Counts what a run spends, and ends it when it must."""

    def __init__(
        self,
        limit: int | None,
        result: RunResult,
        on_step: Step,
        made: Callable[[], int],
    ) -> None:
        self.limit, self.result, self.on_step = limit, result, on_step
        self.made = (
            made  # how many requests left this machine, refused attempts included
        )
        self.refusals = 0
        self.left = 0

    def expect(self, things: int) -> None:
        """Say how many things are still to ask, now that it is known better."""
        self.left = things

    def spend(self) -> None:
        if self.limit is not None and self.made() >= self.limit:
            raise _Stop(
                f"stopped after {self.made()} requests, the limit being {self.limit}"
            )
        self.left = max(0, self.left - 1)

    def answered(
        self,
        kind: str,
        key: str,
        found: bool,
        kept: int | None = None,
        missing: int = 0,
    ) -> None:
        self.refusals = 0
        if kept is None:
            kept, missing = (1, 0) if found else (0, 1)
        self.result.kept += kept
        self.result.not_found += missing
        self.result.requests = self.made()
        self.on_step(kind, key, "kept" if found else "not found", self.left)

    def refused(self, kind: str, key: str, error: Exception) -> None:
        logger.info("%s %s: %s", kind, key, error)
        self.result.gave_up += 1
        self.refusals += 1
        self.result.requests = self.made()
        self.on_step(kind, key, "no answer", self.left)
        if self.refusals >= GIVE_UP_AFTER:
            raise _Stop(f"{error}. Try again later: what was answered is kept")


class _Names:
    """Names and identifiers of the artists of the collection known without Wikidata."""

    def __init__(self, artists: list[tuple[str, str]]) -> None:
        self._ids: dict[str, set[str]] = {}
        self._known: set[str] = set()
        for name, mbid in artists:
            self._ids.setdefault(normalize_name(name), set()).add(mbid)
            self._known.add(mbid)

    def only_id(self, name: str) -> str | None:
        found = self.ids(name)
        return next(iter(found)) if len(found) == 1 else None

    def ids(self, name: str) -> set[str]:
        """Identifiers of the artists bearing that name."""
        return self._ids.get(normalize_name(name), set())

    def knows(self, mbid: str) -> bool:
        return mbid in self._known


@contextmanager
def uncollected() -> Iterator[None]:
    """Hold off the cyclic garbage collector while large graphs are read or built.

    They hold no cycle, but it would go through all of them again and again.
    """
    was_on = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_on:
            gc.enable()


class _Known:
    """The artists of the collection known without Wikidata, read when first asked for."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @cached_property
    def _artists(self) -> list[tuple[str, str]]:
        return _known_artists(self._conn)

    @cached_property
    def askable(self) -> set[str]:
        return _askable(self._artists)

    @cached_property
    def names(self) -> _Names:
        return _Names(self._artists)


def _is_entity(body: bytes) -> bool:
    """Whether MusicBrainz answered with a release or an artist, and not with something else."""
    try:
        found = json.loads(body)
    except ValueError:
        return False
    return isinstance(found, dict) and bool(found.get("id"))


def _read(answer: Answer, build: _Build, data: GraphData) -> bool:
    """Read a kept answer into `data`, all of it or nothing. Say whether it could be read."""
    try:
        found = answer.json()
        trial = GraphData()  # so that nothing is half read
        build(answer.key, found, trial)
        check_storable(trial)
        # The answers describe a group each in passing: the one fetched last is right.
        trial.dated = {
            identity: (answer.fetched_at, answer.key)
            for identity, entity in trial.entities.items()
            if entity.entity_type is EntityType.RELEASE_GROUP
        }
    except _UNREADABLE as error:
        logger.info(
            "kept answer %s %s %s cannot be read: %r",
            answer.service,
            answer.kind,
            answer.key,
            error,
        )
        return False
    data.absorb(trial)
    return True


def _oldest_first(wanted: Pending, lookups: LookupStore, limit: int | None) -> Pending:
    """Of all a refresh would ask, what was answered longest ago, as far as the limit goes.

    Albums, artists and Wikidata batches are weighed together: otherwise a limited
    refresh would ask about the same albums at every run and never reach the artists.
    """
    kinds = (
        (wanted.releases, lookups.asked_at(MUSICBRAINZ, "release"), 1),
        (wanted.artists, lookups.asked_at(MUSICBRAINZ, "artist"), 1),
        (wanted.wikidata, lookups.asked_at(WIKIDATA, "artist"), WIKIDATA_BATCH),
    )
    requests: list[tuple[int, int, list[str]]] = []
    for kind, (keys, asked_at, size) in enumerate(kinds):
        for start in range(0, len(keys), size):
            together = keys[start : start + size]
            oldest = min(asked_at.get(key, 0) for key in together)
            requests.append((oldest, kind, together))
    requests.sort(key=lambda request: request[:2])
    chosen: tuple[list[str], list[str], list[str]] = ([], [], [])
    for _, kind, together in requests if limit is None else requests[:limit]:
        chosen[kind].extend(together)
    return Pending(*chosen)


def _musicbrainz_answers(
    lookups: LookupStore, data: GraphData, albums: set[str], artists: set[str]
) -> Iterator[tuple[Answer, _Build]]:
    for answer in lookups.answers(MUSICBRAINZ, "release"):
        if answer.key in albums:
            yield answer, release_graph
    for answer in lookups.answers(MUSICBRAINZ, "artist"):
        # A musician asked about with --credited counts while an album credits them.
        if answer.key in artists or f"artist:{answer.key}" in data.entities:
            yield answer, artist_graph


def _artist_answers(
    lookups: LookupStore, artists: set[str]
) -> Iterator[tuple[Answer, _Build]]:
    for answer in lookups.answers(MUSICBRAINZ, "artist") if artists else ():
        if answer.key in artists:
            yield answer, artist_graph


def _music_heard(
    lookups: LookupStore,
    data: GraphData,
    albums: set[str],
    artists: set[str],
    marked: set[str],
) -> Iterator[tuple[Answer, _Build]]:
    """The answers about the music only heard, after all the others are in `data`."""
    if not (albums or artists or marked):
        return
    before = set(data.entities)
    for answer in lookups.answers(MUSICBRAINZ, "release"):
        if answer.key in albums:
            yield answer, release_graph
    for answer in lookups.answers(MUSICBRAINZ, "artist"):
        identity = f"artist:{answer.key}"
        named = identity in data.entities
        if answer.key in artists or (
            named and (answer.key in marked or identity not in before)
        ):
            yield answer, artist_graph


def _wikidata_answers(
    known: _Known, lookups: LookupStore, artists: set[str]
) -> Iterator[tuple[Answer, _Build]]:
    if not artists:
        return
    # Somebody only heard does not make a name ambiguous for the others.
    names = known.names

    def influences(key: str, rows: Any, into: GraphData) -> None:
        wikidata.wikidata_graph(key, rows, names, into)

    for answer in lookups.answers(WIKIDATA, "artist"):
        if answer.key in artists:
            yield answer, influences


def _marked(lookups: LookupStore) -> set[str]:
    """The artists only `--heard` asked about, as far as the runs tell."""
    return lookups.wanted(HEARD_ARTIST) - lookups.wanted(CLAIMED_ARTIST)


def _contributors(conn: sqlite3.Connection, data: GraphData) -> set[str]:
    """The musicians `--credited` asks about, given what the answers without `--heard` say."""
    ends = {
        link.target_id
        for link in data.relationships.values()
        if link.relationship_type is RelationshipType.CONTRIBUTOR
    }
    ends.update(
        row[0]
        for row in conn.execute(
            # Written before answers were kept.
            "SELECT target_id FROM relationships WHERE origin = ? "
            "AND relationship_type = 'contributor' AND COALESCE(reference, '') = ''",
            (MUSICBRAINZ,),
        )
    )
    return {end.removeprefix("artist:") for end in ends}


def _most_first(counts: Counter[str]) -> list[str]:
    return sorted(counts, key=lambda mbid: (-counts[mbid], mbid))


def _only_heard(conn: sqlite3.Connection, kind: str) -> list[str]:
    """IDs of what the listens know and nothing else but the services, the most heard first."""
    rows = conn.execute(
        "SELECT e.mbid FROM entities e "
        "JOIN entity_origins o ON o.entity_id = e.id AND o.origin = ? "
        "LEFT JOIN entity_listens l ON l.entity_id = e.id "
        "WHERE e.entity_type = ? AND e.id NOT IN "
        "(SELECT entity_id FROM entity_origins WHERE origin NOT IN (?, ?, ?)) "
        "ORDER BY COALESCE(l.listens, 0) DESC, e.mbid",
        (LISTENS_ORIGIN, kind, *OUTSIDE),
    )
    return [row[0] for row in rows]


def _known_artists(
    conn: sqlite3.Connection, credited: bool = False
) -> list[tuple[str, str]]:
    """Name and ID of the artists of the collection known without Wikidata.

    With `credited`, the answers `--credited` would ask for count too.
    """
    held_by = held_in_collection(conn, credited)
    return [
        (name, mbid)
        for identity, name, mbid in conn.execute(
            "SELECT id, name, mbid FROM entities "
            "WHERE entity_type IN ('artist', 'person') AND mbid != ''"
        )
        if held_by.get(identity, set()) - {WIKIDATA}
    ]


def _askable(artists: list[tuple[str, str]]) -> set[str]:
    """Of these artists, the IDs Wikidata can be asked about."""
    return {mbid for _, mbid in artists if mbid != VARIOUS_ARTISTS and is_mbid(mbid)}


def _artist_ids(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Name and ID, as written, of the main artists of albums and tracks."""
    rows = conn.execute(
        "SELECT DISTINCT name, mbid FROM entities WHERE entity_type IN ('artist', 'person') "
        "AND mbid != '' AND mbid != ? AND id IN "
        "(SELECT entity_id FROM entity_origins WHERE origin NOT IN (?, ?, ?))",
        (VARIOUS_ARTISTS, *OUTSIDE),
    )
    return [(name, mbid) for name, mbid in rows]


def _label(title: str, attributes: dict[str, Any]) -> str:
    artist = attributes.get("artist_credit")
    return f"{artist} – {title}" if artist else title


def _artists_in_beets(
    conn: sqlite3.Connection,
) -> dict[str, list[tuple[str, set[str]]]]:
    """For each owned release, each of its copies: the artist as written in beets, and its IDs."""
    found: dict[str, list[tuple[str, set[str]]]] = {}
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "albums" not in tables:
        return found
    for mbid, written, entity in conn.execute(
        "SELECT mbid, artist_credit, entity_id FROM albums WHERE mbid != '' AND copy_key IS NOT NULL"
    ):
        ids = {
            row[0]
            for row in conn.execute(
                "SELECT e.mbid FROM relationships r JOIN entities e ON e.id = r.target_id "
                "WHERE r.source_id = ? AND r.origin = 'beets' AND r.relationship_type = 'performed_by' "
                "AND e.mbid != ''",
                (entity,),
            )
        }
        found.setdefault(mbid, []).append((written or "", ids))
    return found


def _words(text: str) -> list[str]:
    """The words of a name, without case or accents."""
    folded = unicodedata.normalize("NFKD", text).casefold()
    return re.findall(
        r"\w+", "".join(c for c in folded if not unicodedata.combining(c))
    )


def _known_names(credit: dict[str, Any]) -> set[str]:
    """Every way MusicBrainz writes a credited artist, the sort name read both ways."""
    artist = credit.get("artist") or {}
    sort_name = artist.get("sort-name") or ""
    names = {credit.get("name"), artist.get("name"), sort_name}
    if (
        ", " in sort_name
    ):  # "Yoshimura, Hiroshi" is how 吉村弘 is written in Latin letters
        last, first = sort_name.split(", ", 1)
        names.add(f"{first} {last}")
    return {name for name in names if name}


def _artist_differs(
    written: tuple[str, set[str]], release: dict[str, Any], names: _Names
) -> str:
    """Say how the artist in beets and the one MusicBrainz credits disagree, if they do.

    The same artist written in another script, in another order or among others
    is no disagreement.
    """
    credited = {mbid for mbid, _ in credited_artists(release)}
    name, ids = written
    if not credited:
        return ""
    theirs = "".join(_credit_phrase(release))
    if ids and not ids & credited:
        return f"beets gives another artist ID than MusicBrainz ({theirs})"
    if not name or normalize_name(name) == normalize_name(theirs):
        return ""
    # A band is not its leader: a name borne by somebody else only is another artist.
    homonyms = names.ids(name)
    if homonyms and not homonyms & credited:
        return f"beets says {name!r}, another artist than MusicBrainz's {theirs!r}"
    words, whole = _words(name), normalize_name(name)
    for credit in release.get("artist-credit") or []:
        for known in _known_names(credit):
            sought = _words(known)
            starts = range(len(words) - len(sought) + 1)
            if normalize_name(known) == whole or (
                sought and any(words[i : i + len(sought)] == sought for i in starts)
            ):
                return ""
    return f"beets says {name!r}, MusicBrainz says {theirs!r}"


def _credit_phrase(release: dict[str, Any]) -> Iterator[str]:
    for credit in release.get("artist-credit") or []:
        yield f"{credit.get('name') or ''}{credit.get('joinphrase') or ''}"
