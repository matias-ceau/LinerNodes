"""Commands that gather the data: sync, history, notes, rebuild."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from ..services.sync_service import SyncService


@contextmanager
def _clear_errors() -> Iterator[None]:
    """Show expected failures as one line and exit with an error code."""
    try:
        yield
    except (RuntimeError, OSError, sqlite3.Error) as error:
        raise click.ClickException(str(error)) from error


@click.command()
def sync() -> None:
    """Synchronize beets, ListenBrainz, then the notes."""
    console = Console()
    with _clear_errors(), console.status("Synchronizing..."):
        results = SyncService().sync()
    for result in results:
        mark = "[green]✓[/green]" if result.ok else "[red]✗[/red]"
        console.print(f"{mark} {result.name}: {escape(result.message)}", soft_wrap=True)
    if not all(result.ok for result in results):
        raise click.exceptions.Exit(1)


@click.group()
def history() -> None:
    """Listening history."""


@history.command("import")
@click.argument("export", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def history_import(export: Path) -> None:
    """Import a ListenBrainz EXPORT (the ZIP from https://listenbrainz.org/settings/export/)."""
    with _clear_errors():
        click.echo(SyncService().import_history(export))


@history.command("sync")
def history_sync() -> None:
    """Add the recent listens from ListenBrainz."""
    with _clear_errors():
        click.echo(SyncService().sync_history())


@history.command("stats")
def history_stats() -> None:
    """Show what the history holds."""
    from ..history import HistoryStore, match_listens

    console = Console()
    with _clear_errors(), HistoryStore() as store:
        counts = match_listens(store, SyncService().library.db)
        if not counts["listens"]:
            click.echo("No listens yet: see linernodes history import")
            return
        first, last = store.conn.execute(
            "SELECT MIN(listened_at), MAX(listened_at) FROM listens"
        ).fetchone()
        top = store.conn.execute(
            "SELECT artist, COUNT(*) AS plays FROM listens GROUP BY artist ORDER BY plays DESC, artist LIMIT 10"
        ).fetchall()
    share = 100 * counts["owned_listens"] / counts["listens"]
    console.print(
        f"{counts['listens']:,} listens of {counts['recordings']:,} recordings, "
        f"from {datetime.fromtimestamp(first):%Y-%m-%d} to {datetime.fromtimestamp(last):%Y-%m-%d}"
    )
    console.print(
        f"{counts['owned_listens']:,} listens ({share:.0f}%) are of tracks in the library"
    )
    table = Table("Artist", "Listens")
    for row in top:
        table.add_row(escape(row["artist"]), f"{row['plays']:,}")
    console.print(table)


@click.group()
def notes() -> None:
    """Album and people notes in the shared vault."""


@notes.command("import")
@click.option(
    "--apply",
    "write",
    is_flag=True,
    help="Copy the notes instead of only showing the plan.",
)
def notes_import(write: bool) -> None:
    """Copy album notes from the original vault, which is never modified."""
    with _clear_errors():
        vault = SyncService().notes
        plan = vault.plan_import()
        kinds = [note.kind for note, _, _ in plan.copies]
        click.echo(
            f"To copy: {kinds.count('album')} albums and {kinds.count('person')} people"
        )
        click.echo(f"From:    {vault.archive}")
        click.echo(f"To:      {vault.notes_dir}")
        click.echo(f"Already there, left alone: {len(plan.already_there)}")
        click.echo(
            f"People not linked as musicians, not copied: {len(plan.people_left_out)}"
        )
        for path in plan.same_name_elsewhere:
            click.echo(f"Same name elsewhere in the vault: {path}")
        if write:
            click.echo(f"Copied {vault.apply_import(plan)} notes")
        elif plan.copies:
            click.echo("Nothing written. Add --apply to copy.")


@notes.command("check")
def notes_check() -> None:
    """List malformed notes, conflicts and albums missing from the library."""
    with _clear_errors():
        service = SyncService()
        problems = service.notes.check(service.library.db)
    for kind, found in problems.items():
        click.echo(f"{kind} ({len(found)})")
        for item in found:
            click.echo(f"  {item}")
    if not problems:
        click.echo("Nothing to report")


@click.command()
def rebuild() -> None:
    """Rebuild the library database from beets and the notes. The history is not touched."""
    with _clear_errors():
        click.echo(f"Rebuilt: {SyncService().rebuild()}")


@click.command()
@click.argument("name")
@click.option(
    "--limit", default=50, show_default=True, help="Links shown for each entity."
)
def related(name: str, limit: int) -> None:
    """Show what NAME is linked to, and where each link comes from."""
    from ..knowledge_graph.graph_db import KnowledgeGraphDB
    from ..text import normalize_name

    console = Console()
    with _clear_errors(), closing(KnowledgeGraphDB()) as graph:
        found = [
            e
            for e in graph.search_entities(name)
            if normalize_name(e.name) == normalize_name(name)
        ]
        if not found:
            close = [e.name for e in graph.search_entities(name)[:5]]
            hint = f" Close names: {', '.join(close)}" if close else ""
            raise click.ClickException(f"Nothing named {name!r}.{hint}")
        for entity in found:
            assert entity.id is not None
            origins: dict[tuple[str, str, str, str], set[str]] = defaultdict(set)
            for link in graph.get_relationships(entity.id):
                outgoing = link.source_id == entity.id
                other = graph.get_entity(link.target_id if outgoing else link.source_id)
                if other:
                    kind = link.relationship_type.value.replace("_", " ")
                    key = ("→" if outgoing else "←", kind, link.role, other.name)
                    origins[key].add(link.origin)
            title = f"{entity.name} ({entity.entity_type.value}): {len(origins)} links"
            table = Table(
                "",
                "Link",
                "Role",
                "With",
                "Origin",
                title=escape(title),
                title_justify="left",
            )
            for key, sources in sorted(origins.items())[:limit]:
                table.add_row(*map(escape, key), ", ".join(sorted(sources)))
            console.print(table)
            if len(origins) > limit:
                console.print(f"{len(origins) - limit} more: use --limit")
