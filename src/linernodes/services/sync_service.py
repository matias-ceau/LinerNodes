"""Bring beets, the listening history and the notes together."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..backend.database.database import SCHEMA_VERSION, USER_TABLES, default_db_path
from ..backend.database.models import DatabaseManager
from ..config.config_manager import ConfigManager
from ..history import HistoryError, HistoryStore, ListenBrainzHistory, match_listens
from ..history.heard import MIN_LISTENS, Heard, Plays, owned_ids, read_plays, weigh
from ..history.heard import ORIGIN as HEARD
from ..history.store import default_history_path
from ..knowledge_graph.graph_db import GraphData, KnowledgeGraphDB
from ..knowledge_graph.lookups import default_lookups_path
from ..knowledge_graph.note_credits import NoteCredits, read_collection
from ..knowledge_graph.note_people import NotePeople
from ..knowledge_graph.notes import ORIGIN as NOTE_ORIGIN
from ..knowledge_graph.notes import Note, ObsidianNotes
from ..sources.source_manager import SourceManager
from .enrich_service import EnrichService, uncollected

logger = logging.getLogger(__name__)


class SyncError(RuntimeError):
    """A source could not be read, or a rebuild would lose something."""


@dataclass(frozen=True)
class StepResult:
    name: str
    ok: bool
    message: str


class SyncService:
    def __init__(
        self,
        config: ConfigManager | None = None,
        db_path: Path | None = None,
        history_path: Path | None = None,
        lookups_path: Path | None = None,
    ) -> None:
        self.config = config or ConfigManager()
        self.db_path = db_path or default_db_path()
        self.history_path = history_path
        self.lookups_path = lookups_path or default_lookups_path()
        self._library: DatabaseManager | None = None
        # Read by the history step, for the credits step of the same run.
        self._plays: list[Plays] | None = None
        self._heard: tuple[int, Heard] | None = (
            None  # what they gave, at which threshold
        )
        # Every note read so far: one whose content is the same is not parsed again.
        self._parsed: dict[Path, Note] = {}

    @property
    def library(self) -> DatabaseManager:
        # Opened on first use: a rebuild must work when the current file cannot be opened.
        if self._library is None:
            self._library = DatabaseManager(self.db_path)
        return self._library

    @property
    def notes(self) -> ObsidianNotes:
        return ObsidianNotes(
            Path(self.config.get("notes", "dir")),
            Path(self.config.get("notes", "import_from")),
            record=self.db_path.with_name("notes-import.json"),
            parsed=self._parsed,
        )

    @property
    def note_credits(self) -> NoteCredits:
        return NoteCredits(self.notes, self.library.db)

    @property
    def note_people(self) -> NotePeople:
        return NotePeople(self.notes, self.library.db)

    def listenbrainz(self) -> ListenBrainzHistory:
        user = self.config.get("listenbrainz", "username")
        if not user:
            raise SyncError(
                "no user name: linernodes config set listenbrainz username <name>"
            )
        contact = self.config.get("services", "contact") or self.config.get(
            "listenbrainz", "contact"
        )
        return ListenBrainzHistory(user, contact=contact)

    # Steps

    def sync(self) -> list[StepResult]:
        """Run every step. One that fails does not stop the others."""
        steps: tuple[tuple[str, Callable[[], str]], ...] = (
            ("library", self.sync_library),
            ("history", self.sync_history),
            ("notes", self.sync_notes),
            ("credits", self.sync_credits),
        )
        results = []
        for name, step in steps:
            try:
                results.append(StepResult(name, True, step()))
            except (RuntimeError, OSError, sqlite3.Error, ValueError) as error:
                logger.debug("%s failed", name, exc_info=True)
                results.append(StepResult(name, False, str(error)))
        return results

    @uncollected()
    def sync_library(self) -> str:
        manager = SourceManager(self.config, self.library)
        if not manager.sources:
            raise SyncError("no music source is configured")
        messages = []
        for name in manager.sources:
            result = manager.sync_source(name)
            if result["status"] != "success":
                raise SyncError(f"{name}: {result['error']}")
            messages.append(
                f"{name}: {result['tracks_added']} tracks added, {result['tracks_updated']} updated, "
                f"{result['tracks_removed']} removed; "
                f"{result['links_added']} links added, {result['links_removed']} removed"
            )
        return "; ".join(messages)

    @property
    def min_listens(self) -> int:
        """How often an album or an artist must have been heard to enter the graph."""
        value = self.config.get("listenbrainz", "min_listens", MIN_LISTENS)
        try:
            # LINERNODES_LISTENBRAINZ_MIN_LISTENS=1 is read as true.
            least = int(value)
            if least < 1 or least != float(value):
                raise ValueError
        except (TypeError, ValueError, OverflowError) as error:
            raise SyncError(
                f"listenbrainz.min_listens must be a whole number, 1 or more, not {value!r}"
            ) from error
        return least

    def _write_heard(
        self, plays: list[Plays], least: int, last: Heard | None = None
    ) -> Heard:
        """Put in the graph what was heard, and how much."""
        found = weigh(plays, self.library.db, least, last)
        with closing(KnowledgeGraphDB(self.db_path)) as graph:
            graph.replace_origin(HEARD, found.graph)
            graph.replace_listens(found.listens)
        self.library.invalidate_graph_cache()
        return found

    @uncollected()
    def _match_history(self, store: HistoryStore, least: int) -> dict[str, int]:
        """Link the listens to the owned tracks, then put in the graph what was heard."""
        counts = match_listens(store, self.library.db)
        self._plays = read_plays(store)
        found = self._write_heard(self._plays, least)
        self._heard = least, found
        with self.library.db.connection() as conn:
            foreign = found.graph.entities.keys() - owned_ids(conn)
        albums = sum(identity.startswith("album:") for identity in foreign)
        return counts | {"albums": albums, "artists": len(foreign) - albums}

    def _count_again(self) -> None:
        """The credits and the notes may have named artists the listens count for."""
        plays, self._plays = self._plays, None
        heard, self._heard = self._heard, None
        try:
            least = self.min_listens
        except SyncError:
            return  # the history step says so
        if plays is None:
            path = self.history_path or default_history_path()
            if not path.exists():
                return
            with HistoryStore(path) as store:
                plays = read_plays(store)
            heard = None
        last = heard[1] if heard and heard[0] == least else None
        self._write_heard(plays, least, last)

    def sync_history(self) -> str:
        least = self.min_listens
        source = self.listenbrainz()
        with closing(source), HistoryStore(self.history_path) as store:
            try:
                added = source.sync(store)
                local, remote = store.count(source.account), source.count()
            finally:
                # The library may have changed even when ListenBrainz does not answer.
                heard = self._match_history(store, least)
        if local < remote:
            raise HistoryError(
                f"{added} listens added, but {remote - local} are missing: import a new ListenBrainz export"
            )
        return (
            f"{added} listens added, {local} in total, {heard['albums']:,} albums "
            f"and {heard['artists']:,} artists heard but not owned"
        )

    def import_history(self, export: Path) -> str:
        least = self.min_listens
        source = self.listenbrainz()
        with HistoryStore(self.history_path) as store:
            added = source.import_export(export, store)
            counts = self._match_history(store, least)
        return f"{added} listens added, {counts['listens']} in total, {counts['owned_listens']} of owned tracks"

    @uncollected()
    def sync_notes(self) -> str:
        notes = self.notes
        if not notes.notes_dir.is_dir():
            raise SyncError(
                f"no notes in {notes.notes_dir}: see linernodes notes import"
            )
        with closing(KnowledgeGraphDB(self.db_path)) as graph:
            links = graph.replace_origin(NOTE_ORIGIN, notes.graph_data(self.library.db))
        self.library.invalidate_graph_cache()
        return f"{links['added']} links added, {links['removed']} removed"

    def enrichment(self, db_path: Path | None = None) -> EnrichService:
        return EnrichService(self.config, db_path or self.db_path, self.lookups_path)

    @uncollected()
    def sync_credits(self) -> str:
        """Read the kept MusicBrainz and Wikidata answers into the graph. No request is made."""
        service = self.enrichment()
        parts = [
            f"{origin}: {links['added']} links added, {links['removed']} removed"
            for origin, links in service.apply().items()
        ]
        waiting = service.waiting_releases()
        if waiting:
            parts.append(f"{waiting} albums wait for linernodes enrich")
        # The notes were read before the credits: somebody they name may only be known now.
        if self.notes.notes_dir.is_dir():
            with closing(KnowledgeGraphDB(self.db_path)) as graph:
                moved = graph.replace_origin(
                    NOTE_ORIGIN, self.notes.graph_data(self.library.db)
                )
            if moved["added"] or moved["removed"]:
                # The notes may now hold an artist whose answer only `--heard` asked for.
                service.apply()
                self.sync_notes()
                parts.append(
                    f"notes read again: {moved['added']} links added, {moved['removed']} removed"
                )
        self._count_again()
        if self.notes.notes_dir.is_dir():
            # Nothing is written between the two plans: they can share what they read.
            found = read_collection(self.notes, self.library.db)
            waiting = len(self.note_credits.plan(found=found).changes)
            if waiting:
                parts.append(f"{waiting} notes wait for linernodes notes credits")
            waiting = len(self.note_people.plan(found=found).changes)
            if waiting:
                parts.append(f"{waiting} people notes wait for linernodes notes people")
        return "; ".join(parts) or "nothing to add"

    # Rebuild

    def rebuild(self) -> str:
        """Build a new library database and put it in place once complete.

        Everything comes again from beets, the listens, the notes and the kept MusicBrainz
        and Wikidata answers. Links from other origins are carried over.
        """
        again = (HEARD, *self.enrichment().rebuildable())
        carried, had_notes, version = _read_before_rebuild(self.db_path, again)
        building = self.db_path.with_name(f"{self.db_path.name}.new")
        _remove_database(building)
        try:
            new = SyncService(
                self.config, building, self.history_path, self.lookups_path
            )
            # Carried entities come first: they may hold details beets does not have.
            with closing(KnowledgeGraphDB(building)) as graph:
                for origin, data in carried.items():
                    graph.replace_origin(origin, data)
            new.sync_library()
            # Before the credits, which also concern the heard albums.
            with HistoryStore(self.history_path) as store:
                new._match_history(store, new.min_listens)
            if had_notes or self.notes.notes_dir.is_dir():
                new.sync_notes()
            new.sync_credits()
            stats = new.library.get_stats()
            _close_journal(building)
        except BaseException:
            _remove_database(building)
            raise
        if self.db_path.exists():
            _close_journal(self.db_path)
            self.db_path.replace(self._place_for_previous(version))
        building.replace(self.db_path)
        self._library = None
        return f"{stats['tracks']} tracks, {stats['albums']} albums, {stats['relationships']} links"

    def _place_for_previous(self, version: int) -> Path:
        """One earlier copy is enough, but a file from another version is always kept."""
        suffix = "previous"
        if version != SCHEMA_VERSION:
            suffix = f"version-{version}-{datetime.now():%Y%m%d-%H%M%S}"
        return self.db_path.with_name(f"{self.db_path.name}.{suffix}")


def _read_before_rebuild(
    path: Path, again: tuple[str, ...] = ()
) -> tuple[dict[str, GraphData], bool, int]:
    """Return what a rebuild must carry over, whether notes were in the graph, and the version.

    Origins listed in `again` will be made again from kept answers: of them, only the
    links written without an answer are carried.
    """
    if not path.exists():
        return {}, False, SCHEMA_VERSION
    with closing(sqlite3.connect(path)) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        filled = [
            t
            for t in USER_TABLES
            if t in tables and conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()
        ]
        if filled:
            raise SyncError(
                f"{path} holds data that cannot be rebuilt: {', '.join(filled)}. Nothing was changed."
            )
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION and "entity_origins" in tables:
            others = conn.execute(
                "SELECT DISTINCT origin FROM entity_origins WHERE origin NOT IN ('beets', ?)",
                (NOTE_ORIGIN,),
            ).fetchall()
            others = [
                row
                for row in others
                if row[0] not in again or _unanswered(conn, row[0])
            ]
            if others:
                raise SyncError(
                    f"{path} is from another version and holds links this one cannot carry over: "
                    f"{', '.join(row[0] for row in others)}. Nothing was changed."
                )
    if version != SCHEMA_VERSION:
        return {}, False, version
    with closing(KnowledgeGraphDB(path)) as graph:
        carried = graph.export_origins(excluded=("beets", NOTE_ORIGIN, *again))
        for origin in again:
            unanswered = graph.unreferenced(origin)
            if unanswered.relationships:
                carried[origin] = unanswered
        had_notes = graph.conn.execute(
            "SELECT 1 FROM entity_origins WHERE origin = ? LIMIT 1", (NOTE_ORIGIN,)
        ).fetchone()
    return carried, had_notes is not None, version


def _unanswered(conn: sqlite3.Connection, origin: str) -> bool:
    """Whether `origin` holds links no kept answer can give again. When in doubt, it does."""
    try:
        row = conn.execute(
            "SELECT 1 FROM relationships WHERE origin = ? AND COALESCE(reference, '') = '' LIMIT 1",
            (origin,),
        ).fetchone()
    except sqlite3.OperationalError:
        return True
    return row is not None


def _close_journal(path: Path) -> None:
    """Fold the write-ahead log into the file, so that it can be moved on its own."""
    with closing(sqlite3.connect(path, timeout=30.0)) as conn:
        mode = conn.execute("PRAGMA journal_mode = DELETE").fetchone()[0]
    if mode != "delete":
        raise SyncError(f"{path} is in use by another program")


def _remove_database(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)
