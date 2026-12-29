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

from ..knowledge_graph.note_credits import NO_CREDITS
from ..knowledge_graph.note_people import SEVERAL_ARTISTS, UNCLEAR_ID
from ..services.sync_service import SyncService


@contextmanager
def _clear_errors() -> Iterator[None]:
    """Show expected failures as one line and exit with an error code."""
    try:
        yield
    except (RuntimeError, OSError, sqlite3.Error) as error:
        raise click.ClickException(str(error)) from error


def _date(at: int, pattern: str) -> str:
    """A time of the history, which cannot be corrected when it is none."""
    try:
        return datetime.fromtimestamp(at).strftime(pattern)
    except (ValueError, OverflowError, OSError):
        return "?"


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
    from ..history.heard import heard

    console = Console()
    with _clear_errors(), HistoryStore() as store:
        library = SyncService().library.db
        counts = match_listens(store, library)
        if not counts["listens"]:
            click.echo("No listens yet: see linernodes history import")
            return
        first, last = store.conn.execute(
            "SELECT MIN(listened_at), MAX(listened_at) FROM listens"
        ).fetchone()
        top = store.conn.execute(
            "SELECT artist, COUNT(*) AS plays FROM listens GROUP BY artist ORDER BY plays DESC, artist LIMIT 10"
        ).fetchall()
        not_placed = heard(store, library).not_placed
    share = 100 * counts["owned_listens"] / counts["listens"]
    console.print(
        f"{counts['listens']:,} listens of {counts['recordings']:,} recordings, "
        f"from {_date(first, '%Y-%m-%d')} to {_date(last, '%Y-%m-%d')}"
    )
    console.print(
        f"{counts['owned_listens']:,} listens ({share:.0f}%) are of tracks in the library"
    )
    console.print(
        f"{not_placed:,} listens not placed (no ListenBrainz match, no owned track)",
        soft_wrap=True,
    )
    table = Table("Artist", "Listens")
    for row in top:
        table.add_row(escape(row["artist"]), f"{row['plays']:,}")
    console.print(table)


@history.command("top")
@click.option("--albums", is_flag=True, help="Show albums instead of artists.")
@click.option(
    "--editions",
    is_flag=True,
    help="With --albums, show each edition of an album on its own line.",
)
@click.option("--not-owned", is_flag=True, help="Only what the library does not hold.")
@click.option(
    "--limit",
    type=click.IntRange(min=1),
    default=20,
    show_default=True,
    help="Lines shown.",
)
def history_top(albums: bool, editions: bool, not_owned: bool, limit: int) -> None:
    """Show the most heard artists, or albums."""
    from ..history.heard import owned_ids

    if editions and not albums:
        raise click.UsageError("--editions only goes with --albums")
    kinds = ("artist", "person")
    if albums:
        kinds = ("album", "album" if editions else "release_group")
    with _clear_errors(), SyncService().library.db.connection() as conn:
        rows = conn.execute(
            "SELECT e.id, e.name, l.listens, l.first_at, l.last_at "
            "FROM entity_listens l JOIN entities e ON e.id = l.entity_id "
            "WHERE e.entity_type IN (?, ?) AND (? OR NOT EXISTS (SELECT 1 "
            # An album that has a release group is shown through it.
            "FROM relationships WHERE source_id = e.id AND relationship_type = 'edition_of')) "
            "ORDER BY l.listens DESC, e.name, e.id",
            (*kinds, editions),
        ).fetchall()
        owned = owned_ids(conn)
    if not rows:
        click.echo("Nothing heard yet.")
        return
    shown = [row for row in rows if not (not_owned and row["id"] in owned)]
    if not shown:
        click.echo("Everything heard is in the library.")
    for rank, row in enumerate(shown[:limit], 1):
        first, last = (_date(row[at], "%Y") for at in ("first_at", "last_at"))
        click.echo(
            f"{rank:>3}. {' '.join(row['name'].split())}: "
            f"{row['listens']:,} {'listen' if row['listens'] == 1 else 'listens'}, "
            f"{first if first == last else f'{first}-{last}'}, "
            f"{'owned' if row['id'] in owned else 'not owned'}"
        )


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


@notes.command("credits")
@click.option("--apply", "write", is_flag=True, help="Write the blocks.")
@click.option("--album", default="", help="Only the notes whose name contains this.")
@click.option(
    "--show",
    default=None,
    help="Print the block of the notes whose name contains this.",
)
def notes_credits(write: bool, album: str, show: str | None) -> None:
    """Write who is on each record into its note, from what MusicBrainz says.

    Without --apply, only says what would be written.
    """
    with _clear_errors():
        credits = SyncService().note_credits
        plan = credits.plan(album if show is None else show)
        if show is not None:
            for place, block in plan.blocks.items():
                click.echo(f"{place}\n\n{block}\n")
            return
        new = sum(change.new for change in plan.changes)
        click.echo(
            f"To write: {len(plan.changes)} notes ({new} new, {len(plan.changes) - new} updated)"
        )
        click.echo(f"Up to date: {plan.same}")
        written = credits.apply(plan) if write else None
    _tell_skipped(plan.skipped)
    if written is not None:
        click.echo(f"Written: {written} notes")
        if written != len(plan.changes):
            raise click.exceptions.Exit(1)
    elif plan.changes:
        click.echo("Nothing written. Add --apply to write.")


@notes.command("people")
@click.option(
    "--apply", "write", is_flag=True, help="Write the blocks, and the notes to create."
)
@click.option(
    "--create", is_flag=True, help="Also add a note for the artists who have none."
)
@click.option(
    "--least",
    type=click.IntRange(min=1),
    default=5,
    show_default=True,
    help="The number of noted albums that earns a note.",
)
@click.option("--name", default="", help="Only the notes whose name contains this.")
@click.option(
    "--show",
    default=None,
    help="Print the block of the notes whose name contains this.",
)
def notes_people(
    write: bool, create: bool, least: int, name: str, show: str | None
) -> None:
    """Write into each people note its albums here, bands, teachers and influences.

    Without --apply, only says what would be written.
    """
    with _clear_errors():
        people = SyncService().note_people
        plan = people.plan(name if show is None else show, create, least)
        if show is not None:
            for place, block in plan.blocks.items():
                click.echo(f"{place}\n\n{block}\n")
            return
        updates = [change for change in plan.changes if not change.created]
        new = sum(change.new for change in updates)
        click.echo(
            f"To write: {len(updates)} notes ({new} new, {len(updates) - new} updated)"
        )
        if create:
            click.echo(f"To create: {len(plan.changes) - len(updates)} notes")
        click.echo(f"Up to date: {plan.same}")
        written = people.apply(plan) if write else None
    _tell_skipped(plan.skipped)
    if written is not None:
        created = sum(change.created for change in plan.done)
        click.echo(f"Written: {written - created} notes")
        if create:
            click.echo(f"Created: {created} notes")
        if written != len(plan.changes):
            raise click.exceptions.Exit(1)
    elif plan.changes:
        click.echo("Nothing written. Add --apply to write.")


def _tell_skipped(skipped: dict[str, list[str]]) -> None:
    for kind, found in skipped.items():
        click.echo(f"Skipped, {kind} ({len(found)})")
        for item in found:
            click.echo(f"  {item}")


@notes.command("check")
def notes_check() -> None:
    """List malformed notes, conflicts and albums missing from the library."""
    with _clear_errors():
        service = SyncService()
        problems = service.notes.check(service.library.db)
        credits = service.note_credits
        left = credits.plan().skipped.get(NO_CREDITS, [])
        if left:
            problems["blocks whose album has no credits any more"] = left
        unlinked = credits.names_without_link()
        if unlinked:
            problems["names without a link"] = unlinked
        people = service.note_people.plan().skipped
        for kind in (SEVERAL_ARTISTS, UNCLEAR_ID):
            if kind in people:
                problems[kind] = people[kind]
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
@click.option(
    "--credited",
    is_flag=True,
    help="Also ask about the musicians found in the credits.",
)
@click.option(
    "--heard",
    is_flag=True,
    help="Also ask about the albums and artists heard but not owned.",
)
@click.option(
    "--limit", type=click.IntRange(min=1), help="Stop after this many requests."
)
@click.option("--refresh", is_flag=True, help="Ask again for what is already kept.")
@click.option(
    "--status",
    "only_status",
    is_flag=True,
    help="Show what is kept and what is missing, without any request.",
)
def enrich(
    credited: bool, heard: bool, limit: int | None, refresh: bool, only_status: bool
) -> None:
    """Ask MusicBrainz and Wikidata for credits and artist links, and keep their answers.

    One request per second: the first run takes about an hour. It can be stopped
    at any time and continues where it was.
    """
    from rich.progress import BarColumn, Progress, TextColumn, TimeRemainingColumn

    console = Console()
    failed = False
    with _clear_errors():
        service = SyncService().enrichment()
        if not only_status:
            waiting = service.pending(credited, refresh, heard).requests
            columns = (
                TextColumn("{task.description}"),
                BarColumn(),
                TextColumn("{task.completed}/{task.total}"),
                TimeRemainingColumn(),
            )
            with Progress(*columns, console=console, transient=True) as progress:
                task = progress.add_task("Asking", total=min(waiting, limit or waiting))
                done = 0

                def step(kind: str, key: str, outcome: str, left: int) -> None:
                    nonlocal done
                    done += 1
                    # Credits name more musicians to ask about: the end moves as the run learns.
                    total = done + left if limit is None else max(done, limit)
                    progress.update(
                        task,
                        completed=done,
                        total=min(done + left, total),
                        description=f"{kind}: {outcome}",
                    )

                result = service.run(limit, credited, refresh, step, heard)
            failed = bool(result.gave_up)
            console.print(
                f"{result.requests} requests: {result.kept} answers kept, "
                f"{result.not_found} not found, {result.gave_up} without answer"
            )
            for origin, links in result.links.items():
                console.print(
                    f"{origin}: {links['added']} links added, {links['removed']} removed"
                )
            if result.stopped:
                console.print(f"Stopped: {escape(result.stopped)}", soft_wrap=True)
        table = Table("", "Concerned", "Kept", "Not found", "To ask")
        for name, counts in service.status(credited, heard).items():
            table.add_row(name, *(f"{n:,}" for n in counts.values()))
        console.print(table)
        for title, items in service.report().items():
            console.print(f"{title} ({len(items)})")
            shown = items if only_status else items[:10]
            for item in shown:
                console.print(f"  {escape(item)}", soft_wrap=True)
            if len(items) > len(shown):
                console.print(
                    f"  {len(items) - len(shown)} more: linernodes enrich --status"
                )
    if failed:
        raise click.exceptions.Exit(1)


@click.command()
@click.argument("name")
@click.option(
    "--limit", default=50, show_default=True, help="Links shown for each entity."
)
@click.option("--role", help="Only links whose role contains this word, as in 'bass'.")
def related(name: str, limit: int, role: str | None) -> None:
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
                if role and role.casefold() not in link.role.casefold():
                    continue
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
