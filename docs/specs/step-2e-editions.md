# SPEC: Step 2e, the editions of one album

Status: DONE on 2026-12-29, merged into `main`. Written under the owner's standing go-ahead of that day (work on without asking where their input is not needed); no decision in it spends money or opens a new service.

Result on the real data, after `enrich --heard` had asked about every heard album (2,649 release answers kept): 2,564 release groups, 74 of them with several editions in the graph, 41 joining an owned edition and a heard one. The groups' listens equal those of their editions (49,447 on both sides). `history top --albums` has 2,210 lines where `--editions` has 2,278. Two syncs give the same graph, the notes are byte for byte what they were, and `notes credits` has nothing to write. MusicBrainz joins fewer editions than titles suggested (96 titles looked split): releases the listens name often belong to different groups, such as a single and its album, or a compilation played on a streaming service whose tracks ListenBrainz files under the original records.
Date: 2026-12-29
Previous step: `docs/specs/step-2d-heard.md` (done, merged into `main`).

## Why

An album of the graph is one MusicBrainz release: one edition. That is right for the shelf, where the owner has one edition and tagged it. It is wrong for what was heard: ListenBrainz matches each recording to a release of its own choosing, so one album played through counts for several releases.

Measured on the real data on 2026-12-29: 96 titles are split over 228 heard albums (`2016 - 2018` over 4 releases, 1,078 listens in all, which no line of `history top --albums` shows), and 32 heard albums are another edition of an album the owner has, shown as "not owned".

MusicBrainz already says which releases are editions of one album: each release belongs to a release group. Every kept release answer carries its group (`release-group`: ID, title, first release date, types): all 850 answers about owned albums do, for 840 groups, 8 of them with several owned editions. The graph's model has had a `release_group` entity type from the start, unused so far.

## Goals

1. Each `sync` puts in the graph the release group of every album MusicBrainz was asked about, and links the album to it. No request is made: the kept answers are enough.
2. The graph database says how much each release group was heard: the listens of all its editions together.
3. `history top --albums` shows one line per album as the owner thinks of it: the release group when the album has one, with every edition's listens, and "owned" when one edition is owned.

## Non-goals

- No album is merged, renamed or removed: an edition stays the node it is, with its own credits, listens and notes.
- No guessing: two albums are editions of one only when kept MusicBrainz answers give both the same release group. Same title and same artist are not enough.
- No request beyond what `enrich` and `enrich --heard` already make. The heard albums get their group once `enrich --heard` asked about them.
- No note is written, created or changed; no sentence of a generated block changes.
- What `sync` prints for the history does not change ("N albums and M artists heard but not owned" still counts releases).

## Must never happen

- A listen counted twice in a group: each listen counts for one album at most (step 2d), and a group's number is the sum over its editions.
- An album joined to a group that no kept answer about that very release names.
- `enrich` without `--heard` asking about anything it did not ask before this step, or reporting otherwise.
- What a note says, what `notes credits` or `notes people` would write, or the artist a people note belongs to, changed by this step.
- A database brought up to date differing from one built again.
- A release group taken for an album or an artist by a command that lists albums or artists.

## Design

### What enters the graph

Under the origin `musicbrainz`, read from the kept release answers by `sync` as the credits are:

- **A release group** for each kept answer about a release whose `release-group` has a well-formed ID and a title. Entity type `release_group`, identity the group's MusicBrainz ID (the ID the graph's own `entity_id` gives for that type and that ID), name the group's title. In the entity's metadata, where an album has its year: `first_release_date` as MusicBrainz gives it (`"1997"`, `"1997-02-25"`; no such key when MusicBrainz gives none, an empty one, or something that is no text), `primary_type` (`"Album"`, `"EP"`, …; no such key when none or no text), `secondary_types` (a list of texts, possibly empty; anything else in the answer gives an empty list). A date or a type that is not what it should be never keeps the group out.
- **A link** from the album to its group: a new relationship type `edition_of` (`RelationshipType.EDITION_OF = "edition_of"`), origin `musicbrainz`, empty role. It starts from the album the question was about and bears the reference the credits of that answer bear (the release ID the answer gives, which differs from the one asked about when MusicBrainz merged two releases).
- An album has at most one group. When the answers about several editions describe their group differently (a title edited between two requests), the group is described, wholly, by one answer: the one fetched last; among answers fetched at the same second, the one about the release with the greatest ID. What is only heard does not describe the collection (step 2d): a group that an answer read without `--heard` names is described by the last of those answers, however recent the answers `--heard` brought.
- The group enters with the answer, whether the album itself is in the graph or not is decided as for the credits of that answer: where the credits of a release are read, its group is read; where they are not, it is not.

A group is **of the collection** when an answer read without `--heard` names it, **only heard** otherwise: the definition of step 2d, unchanged (`in_collection` in `knowledge_graph/graph_db.py`). A group with one owned edition and one heard edition is of the collection.

### How much was heard

`entity_listens` gains one row for each release group of which at least one edition has a row: `listens` is the sum over the editions that have a row, `first_at` the earliest, `last_at` the latest. An edition heard too rarely to be in the graph has no row and adds nothing: nothing in the graph says it is an edition of the group.

The rows of the groups need no listen to be read again: they follow from the rows of the albums and from the links. They are computed again, by one function of the graph database, each time either is written: by `sync`, `history sync`, `history import`, `database rebuild`, and by `enrich` when it writes the links of the answers it has just kept. So the rows of the groups are never out of date: right after `enrich --heard`, without a `sync`, each group has the sum of its editions' rows, and the lines of `history top --albums` add up to the same listens as those of `history top --albums --editions`. (The rows of albums and artists are still counted by `sync` alone, as in step 2d.)

### Commands

```text
linernodes history top --albums              one line per album as the owner thinks of it
linernodes history top --albums --editions   one line per release, as before this step
```

- Without `--editions`, an album that has a release group is shown through it: one line for the group, named by the group's title, with the group's listens and years. It is "owned" when the library holds one of its editions at least. An album without a group (MusicBrainz was not asked about it, or it has no release ID) keeps its own line, as before.
- `--not-owned` leaves out a group with an owned edition, and its heard editions with it.
- Order, rank, numbers, `--limit` and the empty message are as in step 2d. Ties are broken by name, then by the graph's ID of what the line shows, the group's when the line is a group (so an album comes before a group of the same name and listens).
- `--limit` counts lines, after grouping.
- With `--editions`, the lines are exactly those of before this step, also for albums that have a group.
- `--editions` without `--albums` is refused with a message naming both options, exit code 2.
- `history top` without `--albums` (artists) does not change.

### For the builder

- Evolve the existing modules: the reading of release answers (`knowledge_graph/musicbrainz_credits.py`, `services/enrich_service.py`), the counting (`history/heard.py`, `services/sync_service.py`), the command (`cli/sync_commands.py`). No new module is needed, no new dependency.
- `NoteCredits`, `NotePeople`, the reading of notes, and `enrich`'s `pending`, `status` and `report` must give what they gave before, with groups in the graph: test it on a small world, before and after.
- Release groups must not appear where albums or artists are listed today: `history top` for artists, `history stats`, the album counts `sync` and `database rebuild` print, the numbers of albums and artists heard but not owned, the lists of `enrich --status`. The numbers of links that `sync` and `database rebuild` print do rise, by the new links: that is meant.
- The groups belong to the origin `musicbrainz`, not to `listenbrainz`: what the listens say (`history/heard.py`) does not change. Mind that the listens are not weighed again when neither the library nor the names changed: the rows of the groups must not depend on that.

## Edge cases

- An answer without `release-group`, with one that is no object, whose ID is not a well-formed MusicBrainz ID or no text, or whose title is no text, empty, made of spaces or impossible to store (half a Unicode character): no group for that album; nothing else of the answer is lost, and no command stops. Today a `release-group` that is no object makes the whole answer unreadable, and `enrich --status` lists it as such: from this step on the answer is read and that line goes. This is the one change in what `enrich` reports; for answers that are what they should be, nothing changes.
- An album MusicBrainz does not know (the kept answer is "not found"): no group.
- Two owned editions of one album: one group, both editions linked; `history top --albums` shows one line, owned, with the listens of both.
- An edition owned and another heard: one line, owned, with the listens of both. With `--not-owned` neither is shown.
- A heard album bought later: its node leaves the graph when no listen counts for it (step 2d); the group stays while a kept answer read by `sync` names it.
- A group none of whose editions has a row in `entity_listens`: no row, and no line in `history top --albums`.
- A group and an album with the same title: nothing tells the line of a group from the line of an album; none is needed.
- Going back to the code of before this step with a database of this step: its `sync` removes the groups, their links and their rows, and the database is then as that code would have made it. Run that `sync` before any `database rebuild`: the old code cannot rebuild a file in which a grouped album also has a link written by hand.
- A link `edition_of` written by hand (`add_relationship`): the groups' rows are summed again at once, as for every other writer.
- A release group whose title differs from the title of the owned edition (`Kind of Blue` and `Kind of Blue (Legacy Edition)`): the line bears the group's title.

## Done when

1. `uv run pytest -q` passes, ruff and pyright are clean, and no test of the earlier steps was removed or weakened.
2. On a copy of the real databases: `sync` twice gives the same graph; a rebuilt copy equals the one brought up to date; a group enters for each kept release answer that names one; every table but the groups, their links and their rows in `entity_listens` is what it was; `enrich --status` and the plans of `notes credits` and `notes people --create` are what they were.
3. On that copy, which holds answers about heard albums: the editions of an album heard under several releases show as one line of `history top --albums`, and as before with `--editions`.
4. Then `sync` on the real databases.
