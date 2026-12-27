"""Ask MusicBrainz and Wikidata what the library lacks, and put the answers in the graph.

Asking is slow and rationed: every answer is kept in `lookups.db`. Reading the kept
answers into `music.db` is quick and needs no network, so `sync` and `rebuild` do it too.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from ..backend.database.database import default_db_path
from ..backend.database.models import DatabaseManager
from ..config.config_manager import ConfigManager
from ..knowledge_graph import wikidata
from ..knowledge_graph.graph_db import GraphData, KnowledgeGraphDB
from ..knowledge_graph.lookups import LookupStore, default_lookups_path
from ..knowledge_graph.models import Album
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
from ..text import normalize_name

logger = logging.getLogger(__name__)

WIKIDATA = wikidata.ORIGIN
MUSICBRAINZ_HOST = "musicbrainz.org"
SERVICES = (MUSICBRAINZ, WIKIDATA)
WIKIDATA_BATCH = 150  # artists in one query: well under Wikidata's 60 seconds
GIVE_UP_AFTER = 3  # items refused in a row before the run stops

Step = Callable[[str, str, str], None]  # kind, key, outcome


@dataclass
class Pending:
    """What is still to ask, in the order it will be asked."""

    releases: list[str] = field(default_factory=list)
    artists: list[str] = field(default_factory=list)
    wikidata: list[str] = field(default_factory=list)

    @property
    def requests(self) -> int:
        batches = -(-len(self.wikidata) // WIKIDATA_BATCH)
        return len(self.releases) + len(self.artists) + batches


@dataclass
class RunResult:
    requests: int = 0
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
            self._clients[host] = PoliteClient(host, self.contact, sleep=self.sleep)
        return self._clients[host]

    def _close(self) -> None:
        for client in self._clients.values():
            client.close()
        self._clients = {}

    def _albums(self, conn: sqlite3.Connection, lookups: LookupStore) -> set[str]:
        """Releases the owner has or noted, and those picked by hand."""
        rows = conn.execute(
            "SELECT DISTINCT mbid FROM entities WHERE entity_type = 'album' AND mbid != '' "
            "AND id IN (SELECT entity_id FROM entity_origins WHERE origin NOT IN (?, ?))",
            SERVICES,
        )
        return {row[0] for row in rows} | lookups.wanted("release")

    def _artists(self, conn: sqlite3.Connection, credited: bool) -> list[str]:
        """Main artists of albums and tracks; with `credited`, then musicians of the credits."""
        main = sorted(
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT mbid FROM entities WHERE entity_type IN ('artist', 'person') "
                "AND mbid != '' AND mbid != ? AND id IN "
                "(SELECT entity_id FROM entity_origins WHERE origin NOT IN (?, ?))",
                (VARIOUS_ARTISTS, *SERVICES),
            )
        )
        if not credited:
            return main
        known = set(main)
        others = conn.execute(
            "SELECT e.mbid FROM relationships r JOIN entities e ON e.id = r.target_id "
            "WHERE r.origin = ? AND r.relationship_type = 'contributor' AND e.mbid != '' "
            "GROUP BY e.mbid ORDER BY COUNT(*) DESC, e.mbid",
            (MUSICBRAINZ,),
        )
        return main + [row[0] for row in others if row[0] not in known]

    def _wikidata_artists(self, conn: sqlite3.Connection) -> list[str]:
        """Every artist of the graph with an identifier Wikidata can be asked about."""
        rows = conn.execute(
            "SELECT DISTINCT mbid FROM entities WHERE entity_type IN ('artist', 'person') "
            "AND mbid != '' AND mbid != ? AND id IN "
            "(SELECT entity_id FROM entity_origins WHERE origin != ?)",
            (VARIOUS_ARTISTS, WIKIDATA),
        )
        return sorted(row[0] for row in rows if wikidata.is_mbid(row[0]))

    def pending(self, credited: bool = False, refresh: bool = False) -> Pending:
        """What a run would ask. Makes no request and creates no file."""
        with (
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            return self._pending(graph.conn, lookups, credited, refresh)

    def _pending(
        self,
        conn: sqlite3.Connection,
        lookups: LookupStore,
        credited: bool,
        refresh: bool,
    ) -> Pending:
        def missing(wanted: list[str], service: str, kind: str) -> list[str]:
            asked = set() if refresh else lookups.keys(service, kind)
            return [key for key in wanted if key not in asked]

        return Pending(
            missing(sorted(self._albums(conn, lookups)), MUSICBRAINZ, "release"),
            missing(self._artists(conn, credited), MUSICBRAINZ, "artist"),
            missing(self._wikidata_artists(conn), WIKIDATA, "artist"),
        )

    def status(self, credited: bool = False) -> dict[str, dict[str, int]]:
        """For each kind of question: how many concerned, kept, not found, still to ask."""
        with (
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            concerned = {
                "albums": (
                    self._albums(graph.conn, lookups),
                    MUSICBRAINZ,
                    "release",
                ),
                "artists": (
                    set(self._artists(graph.conn, credited)),
                    MUSICBRAINZ,
                    "artist",
                ),
                "artists on Wikidata": (
                    set(self._wikidata_artists(graph.conn)),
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
    ) -> RunResult:
        """Ask for what is missing, at the pace the services allow, then update the graph.

        Every answer is kept as soon as it arrives: a run can be stopped at any time.
        """
        result = RunResult()
        budget = _Budget(limit, result, on_step or (lambda *_: None))
        self._client(MUSICBRAINZ_HOST)  # fails now if there is no contact to give
        try:
            with LookupStore(self.lookups_path) as lookups:
                for kind, path_of in (
                    ("release", release_path),
                    ("artist", artist_path),
                ):
                    with closing(KnowledgeGraphDB(self.db_path)) as graph:
                        wanted = self._pending(graph.conn, lookups, credited, refresh)
                    keys = wanted.releases if kind == "release" else wanted.artists
                    self._ask_musicbrainz(kind, keys, path_of, lookups, budget)
                    # Credits name musicians: the next questions depend on them.
                    self.apply()
                with closing(KnowledgeGraphDB(self.db_path)) as graph:
                    wanted = self._pending(graph.conn, lookups, credited, refresh)
                self._ask_wikidata(wanted.wikidata, lookups, budget)
        except _Stop as stop:
            result.stopped = str(stop)
        except KeyboardInterrupt:
            result.stopped = "stopped by hand"
        finally:
            self._close()
        result.links = self.apply()
        return result

    def _ask_musicbrainz(
        self,
        kind: str,
        keys: list[str],
        path_of: Callable[[str], str],
        lookups: LookupStore,
        budget: _Budget,
    ) -> None:
        client = self._client(MUSICBRAINZ_HOST)
        for key in keys:
            budget.spend()
            path = path_of(quote(key, safe=""))
            url = f"https://{MUSICBRAINZ_HOST}{path}"
            try:
                body = client.get(path)
            except ServiceError as error:
                budget.refused(kind, key, error)
                continue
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
            except (ServiceError, KeyError, TypeError) as error:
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
            found = json.loads(client.get(path) or b"{}").get("releases") or []
            ids = [release["id"] for release in found if release.get("id")]
            with LookupStore(self.lookups_path) as lookups:
                for mbid in ids:
                    lookups.want("release", mbid)
                    if mbid not in lookups.keys(MUSICBRAINZ, "release", found=True):
                        path = release_path(quote(mbid, safe=""))
                        body = client.get(path)
                        if body is not None:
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

        A service without any kept answer is left alone: its links, if any, were
        made before answers were kept and cannot be made again.
        """
        results: dict[str, dict[str, int]] = {}
        services = self.rebuildable()
        if not services:
            return results
        with (
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            if MUSICBRAINZ in services:
                data = GraphData()
                albums = self._albums(graph.conn, lookups)
                for answer in lookups.answers(MUSICBRAINZ, "release"):
                    if answer.key in albums:
                        release_graph(answer.key, answer.json(), data)
                artists = set(self._artists(graph.conn, credited=False))
                for answer in lookups.answers(MUSICBRAINZ, "artist"):
                    # A musician asked about with --credited counts while an album credits them.
                    if answer.key in artists or f"artist:{answer.key}" in data.entities:
                        artist_graph(answer.key, answer.json(), data)
                results[MUSICBRAINZ] = graph.replace_origin(MUSICBRAINZ, data)
            if WIKIDATA in services:
                data = GraphData()
                names = _Names(graph.conn)
                artists = set(self._wikidata_artists(graph.conn))
                for answer in lookups.answers(WIKIDATA, "artist"):
                    if answer.key in artists:
                        wikidata.wikidata_graph(answer.key, answer.json(), names, data)
                results[WIKIDATA] = graph.replace_origin(WIKIDATA, data)
        DatabaseManager(self.db_path).invalidate_graph_cache()
        return results

    def report(self) -> dict[str, list[str]]:
        """What the owner may want to correct, in beets or in MusicBrainz. Nothing is changed."""
        found: dict[str, list[str]] = {}
        with (
            closing(KnowledgeGraphDB(self.db_path)) as graph,
            LookupStore(self.lookups_path, create=False) as lookups,
        ):
            conn = graph.conn
            albums = {
                row["mbid"]: _label(row["name"], json.loads(row["attributes"]))
                for row in conn.execute(
                    "SELECT name, mbid, attributes FROM entities WHERE entity_type = 'album' AND mbid != ''"
                )
            }
            found["albums without a MusicBrainz ID"] = sorted(
                _label(row["name"], json.loads(row["attributes"]))
                for row in conn.execute(
                    "SELECT name, attributes FROM entities WHERE entity_type = 'album' "
                    "AND (mbid IS NULL OR mbid = '') AND id IN "
                    "(SELECT entity_id FROM entity_origins WHERE origin NOT IN (?, ?))",
                    SERVICES,
                )
            )
            wanted = self._albums(conn, lookups)
            found["albums MusicBrainz does not know"] = sorted(
                f"{albums.get(mbid, mbid)} ({mbid})"
                for mbid in wanted & lookups.keys(MUSICBRAINZ, "release", found=False)
            )
            written = _artists_in_beets(conn)
            different, bare = [], []
            for answer in lookups.answers(MUSICBRAINZ, "release"):
                if answer.key not in wanted:
                    continue
                release = answer.json()
                name = albums.get(answer.key, release.get("title") or answer.key)
                if not has_credits(release):
                    bare.append(name)
                problem = _artist_differs(written.get(answer.key), release)
                if problem:
                    different.append(f"{name}: {problem}")
            found["albums whose artist differs from MusicBrainz"] = sorted(different)
            found["albums without any credit in MusicBrainz"] = sorted(bare)
        return {title: items for title, items in found.items() if items}


class _Budget:
    """Counts what a run spends, and ends it when it must."""

    def __init__(self, limit: int | None, result: RunResult, on_step: Step) -> None:
        self.limit, self.result, self.on_step = limit, result, on_step
        self.refusals = 0

    def spend(self) -> None:
        if self.limit is not None and self.result.requests >= self.limit:
            raise _Stop(f"stopped after {self.limit} requests, as asked")
        self.result.requests += 1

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
        self.on_step(kind, key, "kept" if found else "not found")

    def refused(self, kind: str, key: str, error: Exception) -> None:
        logger.info("%s %s: %s", kind, key, error)
        self.result.gave_up += 1
        self.refusals += 1
        self.on_step(kind, key, "no answer")
        if self.refusals >= GIVE_UP_AFTER:
            raise _Stop(f"{error}. Try again later: what was answered is kept")


class _Names:
    """Names and identifiers of the artists the graph knows without Wikidata."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._ids: dict[str, set[str]] = {}
        self._known: set[str] = set()
        for name, mbid in conn.execute(
            "SELECT name, mbid FROM entities WHERE entity_type IN ('artist', 'person') "
            "AND mbid != '' AND id IN "
            "(SELECT entity_id FROM entity_origins WHERE origin != ?)",
            (WIKIDATA,),
        ):
            self._ids.setdefault(normalize_name(name), set()).add(mbid)
            self._known.add(mbid)

    def only_id(self, name: str) -> str | None:
        found = self._ids.get(normalize_name(name), set())
        return next(iter(found)) if len(found) == 1 else None

    def knows(self, mbid: str) -> bool:
        return mbid in self._known


def _label(title: str, attributes: dict[str, Any]) -> str:
    artist = attributes.get("artist_credit")
    return f"{artist} – {title}" if artist else title


def _artists_in_beets(conn: sqlite3.Connection) -> dict[str, tuple[str, set[str]]]:
    """For each owned release: the artist as written in beets, and the artist IDs beets gives."""
    found: dict[str, tuple[str, set[str]]] = {}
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
        found[mbid] = (written or "", ids)
    return found


def _artist_differs(
    written: tuple[str, set[str]] | None, release: dict[str, Any]
) -> str:
    """Say how the artist in beets and the one MusicBrainz credits disagree, if they do."""
    credited = credited_artists(release)
    if not written or not credited:
        return ""
    name, ids = written
    theirs = " & ".join(sorted(next(iter(sorted(names))) for _, names in credited))
    if ids and not ids & {mbid for mbid, _ in credited}:
        return f"beets gives another artist ID than MusicBrainz ({theirs})"
    known = {normalize_name(n) for _, names in credited for n in names}
    joined = normalize_name("".join(_credit_phrase(release)))
    if name and normalize_name(name) not in known | {joined}:
        return f"beets says {name!r}, MusicBrainz says {theirs!r}"
    return ""


def _credit_phrase(release: dict[str, Any]) -> Iterator[str]:
    for credit in release.get("artist-credit") or []:
        yield f"{credit.get('name') or ''}{credit.get('joinphrase') or ''}"
