# SPEC: Step 2d, the music heard but not owned

Status: DONE on 2026-12-29, merged into `main`. Written under the owner's standing go-ahead of that day (work on without asking where their input is not needed); no decision in it spends money or opens a new service.

Result on the real data: 1,799 albums and 1,497 artists heard but not owned entered the graph (3,819 entities of the origin `listenbrainz`), 4,691 albums and artists have their listens counted, 5,944 listens are not placed. Two syncs give the same graph, a rebuilt database equals one brought up to date, the notes are byte for byte what they were, and `notes credits`, `notes people --create` and `enrich` without `--heard` say what they said before, also after a trial `enrich --heard` of 30 requests on a copy. `enrich --heard` was not run on the real data: it would ask about 1,787 albums and 1,541 artists.
Date: 2026-12-29
Previous step: `docs/specs/step-2c-people-notes.md` (done, merged into `main`).

## Why

The history holds 59,581 listens since 2020. A third of them are of tracks of the library. The other two thirds are music the owner listens to elsewhere and does not own: the graph knows nothing of it, although ListenBrainz already says, for most of these listens, which MusicBrainz release and which artists they are.

A radio that knows only the shelf would never play, nor reason about, most of what its owner actually listens to. This step puts the heard music in the graph, and says how much each album and artist was heard.

## Findings that shape the design

Measured on 2026-12-29, reading only.

- 59,581 listens of 16,595 recordings; 19,677 listens are linked to an owned track.
- 52,355 listens carry ListenBrainz's own match (`track_metadata.mbid_mapping`): a recording ID, a release ID and the artists with their IDs and credited names. 7,108 listens have no match at all.
- The matches name 5,514 releases, 4,032 artists and 11,193 recordings. 3,336 recordings were heard three times or more.
- The match has no release title. The title is what the player sent (`track_metadata.release_name`), when it sent one.
- The match's artists are those of the recording: the track's performers and guests, not the album's artist.

## Goals

1. Each `sync` puts in the graph the albums and artists heard at least 3 times that the library does not hold, under an origin of their own, `listenbrainz`.
2. The graph database says how many times each album and each artist was heard, owned or not, and when first and last.
3. `enrich --heard` asks MusicBrainz and Wikidata about the heard albums and artists, the most heard first. Without that option, enrichment asks exactly what it asked before.
4. `history top` shows the most heard artists or albums.

## Non-goals

- No note is written or created for heard music.
- No request to any service during `sync` beyond what it already made. Only `enrich --heard` asks more.
- No Spotify import, no likes (the export holds 16), no listens matched by guessing: a listen without ListenBrainz's match stays in the history and is counted as not placed.
- No recording in the graph: tunes stay in the history, the graph stays at the level of albums and artists.
- No merging of the editions of one album.

## Must never happen

- A listen deleted or changed. `history.db` only ever gains listens.
- An album of the library doubled by a heard copy of itself: a listen linked to an owned track never makes an album.
- `enrich` without `--heard` asking about anything it did not ask before this step.
- A note written, created or changed.
- What a note says, what `notes credits` or `notes people` would write, or the artist a people note belongs to, changed by music that is only heard: neither by a `sync`, nor after `enrich --heard`.
- A command stopped for good by one stored listen: a listen cannot be deleted or corrected, so whatever it holds must be read or passed over.
- A link in the graph that claims more than the listens say: a heard artist is linked to a heard album as somebody who is on it, never as its artist.

## Design

### Which listens count for what

For each listen:

- **Album.** When its recording is linked to an owned track (the link `sync` already computes), the listen counts for the album of that track. When it is linked to several owned tracks (two copies of one album), it counts once, for the album of the track with the smallest ID. Otherwise, when the listen carries a match with a release ID, it counts for that release: for the owned album when the library holds that very release, even though no owned track was matched. Otherwise it counts for no album.
- **Artists.** When the listen carries a match with at least one well-formed artist ID, it counts once for each such artist. Otherwise, when its recording is linked to an owned track, it counts for the artist the library credits that track to: the artist of the track's artist ID when the library has one, else the artist of the graph that bears the credit exactly as written. A joint credit that is no artist of the graph (`Herbie Hancock & Ron Carter`) counts for no artist. Otherwise the listen counts for no artist.
- A match gives artists by `artists` (ID and credited name) and by `artist_mbids` (IDs alone). Both are read; an ID found only in `artist_mbids` counts, and brings no name.

A listen that counts for neither is "not placed".

### What enters the graph

Under the origin `listenbrainz`, rebuilt at each `sync` from the history alone, like every origin that can be computed again:

- **An album** for each release that is not owned, has a title, and was heard at least 3 times in all (every listen that counts for it). Its identity is the release ID, the same identity MusicBrainz's answers use, so that the credits `enrich` brings are links of the same node. The title the listens give is the weakest description there is: beets and the notes describe the album instead, whenever they name it, before or after the listens did, so that a database brought up to date and one built again describe it alike. Among the listens and the services, the node keeps the title the listens gave: the first that named it describes it. (Since 2026-12-29 every other entity is described by its strongest origin, whoever came first: see `_may_describe` in `graph_db.py`.) "Not owned" means that the library holds no such release; an album only a note knows can enter. Its title is the `release_name` its listens give most often; among equals, the first in alphabetical order. A release whose listens give no title is not an album of the graph; its listens still count for their artists.
- **An artist** for each artist of the matches heard at least 3 times in all, and for each artist on an album that enters, owned or not by other origins. Identity: the MusicBrainz ID. The credited names the listens give are recorded as names of the weakest kind (step 2b: how one record credited somebody), each with the number of listens that give it. An artist known only from listens bears the credited name given most often; an artist another origin also knows keeps the name they had without the listens, however often the listens give another one, and also when that name is itself of the weakest kind (a library name in another script). An artist of whom the listens give no name and no other origin knows does not enter the graph.
- **A link** from each album that enters to each artist of the listens that count for it: the graph's `contributor` relationship, with an empty role, the release ID as reference. It says the artist is on the album, nothing more. MusicBrainz's answer says who the album is by.

The threshold is the setting `listenbrainz.min_listens` (default 3; 1 takes everything).

The same history always gives the same graph, whatever the order the listens were imported in.

### The collection, and what is only heard

Since this step the graph holds two kinds of things, and several readers must tell them apart. One definition, written once in the code (a function of `knowledge_graph/graph_db.py`) and used by every reader below:

- An entity is **of the collection** when beets, a note or `manual` holds it, or when the answers kept from the services say it without `--heard`: the answers `enrich` asks for without that option (about an owned or noted album, about an artist of the collection), read alone.
- Everything else is **only heard**: what `listenbrainz` alone holds, what only the answers `--heard` brought say, or both.

What is only heard exists in the graph, is counted, is shown by `history top` and can be asked about with `--heard`. For everything that concerns the notes and the default enrichment, it is as if it were not there:

- **Reading the notes.** A name in a note never means somebody only heard, with or without an ID, alone of that name or not. The name means the artist of the collection it meant before, or the artist without ID the note itself makes.
- **`notes credits`, `notes people`, `notes check`.** Somebody only heard bears no name: they own no people note, make nobody a homonym, earn no note, and no sentence of a block names them. The plans are the same as with a graph without them.
- **`enrich` without `--heard`** asks, counts and reports as if they were not there (below).

The same person may therefore be twice in the graph for a while: once from a note, without ID, once from the listens, with their ID. Only the owner joins them, by writing the ID in the note. Joining by name alone is a guess the listens are too many for.

### How much was heard

A table of the graph database, computed again at each `sync`:

```sql
CREATE TABLE entity_listens (
    entity_id TEXT PRIMARY KEY,
    listens INTEGER NOT NULL,
    first_at INTEGER NOT NULL,   -- Unix time of the first listen
    last_at INTEGER NOT NULL
)
```

- One row for each album and each artist of the graph that at least one listen counts for, owned or not, whatever the threshold decided for the graph: an album or artist heard once and not in the graph has no entity, hence no row.
- The table can always be computed again: `database rebuild` gives the same rows.
- One `sync` is enough: the table is computed after the last step that can add entities (the credits name artists the listens count for), so that a second `sync` without new listens changes no row. `database rebuild` writes the heard music before it applies the kept credits, so that they reach the heard albums, and counts after.
- A file made before this step gains the table without a rebuild.

### Enrichment

- `linernodes enrich --heard` adds, to the questions `enrich` already asks, the releases and the artists that the graph only knows from listens. They are asked after the others, the most heard first, then by ID. `--limit` and `--refresh` keep their meaning.
- `linernodes enrich --status --heard` counts them too.
- "Only knows from listens" means: no origin but `listenbrainz` and the services holds it. A heard artist stays one once MusicBrainz or Wikidata has answered about them.
- "After the others" holds within each kind of question (releases, artists, Wikidata), as for `--credited`. With `--refresh`, heard music that was never asked comes first, like anything never asked.
- Without `--heard`, `enrich`, `enrich --status`, `enrich --credited` and what they ask and report are exactly as before, also once heard albums were answered: the musicians the credits of a heard album name are asked about only with `--heard`. What only the listens know is left out, as what only the services know already is. This holds whatever the notes contain: a note naming a musician that only the credits of a heard album know adds nothing to ask, at the next `sync` or later.
- An artist `--heard` asked about, whom `--credited` or plain `enrich` would ask about too, is theirs: `enrich --status --credited` shows the same numbers whether `--heard` ran before or not.
- `enrich` does not count the listens again: an artist the credits of a heard album have just named has a row in `entity_listens`, and a line in `history top`, from the next `sync` on.
- `sync` applies the kept answers as before: once MusicBrainz was asked about a heard release, its credits are in the graph like those of an owned album.

### Commands

```text
linernodes sync                       history line: "… , 1,234 albums and 987 artists heard but not owned"
linernodes history top                the 20 most heard artists
linernodes history top --albums       the 20 most heard albums
linernodes history top --not-owned    only what the library does not hold
linernodes history top --limit 50
linernodes history stats              also: listens not placed
linernodes enrich --heard             also ask about the heard albums and artists
```

- `history top` prints one line per entity, exactly:

```text
  1. Elliott Smith: 5,144 listens, 2020-2026, owned
  2. Damso: 4,569 listens, 2021-2026, not owned
 10. Népal: 1 listen, 2024, not owned
```

  The rank is right-aligned on three characters and counts the lines shown, so it starts at 1 also with `--not-owned`; thousands are separated by commas; one year is written once. Entities are ordered by listens, then name, then ID. `--limit` counts the lines shown, after `--not-owned`; it must be at least 1. An artist is owned when the library has an album or a track of theirs. The command reads the graph database and makes no request. Without anything heard it prints `Nothing heard yet.`
- `history stats` gains one line: `7,108 listens not placed (no ListenBrainz match, no owned track)`, with its own number, also when it is 0.
- The line `sync` prints for the history ends with the number of albums and of artists of the origin `listenbrainz` that the library does not hold. Asking MusicBrainz about them does not change these numbers.
- `history import` computes the origin and the table as `sync` does; what it prints does not change.
- The history step of `sync` computes the origin and the table even when ListenBrainz cannot be reached: the history kept here is enough.

### For the builder

- New module `src/linernodes/history/heard.py`. Public surface, so that tests can be written from this document:

```python
ORIGIN = "listenbrainz"
MIN_LISTENS = 3

@dataclass(frozen=True)
class Heard:
    graph: GraphData                          # what the origin `listenbrainz` says
    listens: dict[str, tuple[int, int, int]]  # entity ID -> (listens, first_at, last_at)
    not_placed: int                           # listens that count for nothing

def heard(store: HistoryStore, library: LinerDatabase, min_listens: int = MIN_LISTENS) -> Heard: ...
```

- `heard` only reads. `SyncService` writes its result: `replace_origin(ORIGIN, …)` and the table, right after the listens are matched to the owned tracks, in `sync_history` and in `import_history`.
- `Heard.listens` only holds entities that exist in the graph once the origin is written: those of other origins, and those `Heard.graph` adds.
- `EnrichService.pending`, `status` and `run` gain `heard: bool = False`.
- Evolve the existing modules (`history/`, `services/sync_service.py`, `services/enrich_service.py`, `cli/sync_commands.py`); no new dependency.

## Edge cases

- A listen whose match has a release ID but no artist with an ID: counts for the album only.
- A release heard on tracks the owner has and on tracks they have not (another edition, a bonus track): the listens of the owned tracks count for the owned album, the others for the heard release. Two albums, as two editions are everywhere else in the graph.
- An album bought after it was heard: at the next `sync` its listens are linked to the owned tracks, and the heard album leaves the graph when nothing counts for it any more. The answers kept about it stay.
- The same artist credited under two names in the listens: one artist, two names recorded.
- `Various Artists` in a match: an artist like any other here; enrichment already never asks about it.
- A match whose IDs are not well-formed MusicBrainz IDs: ignored, the listen is not placed by it.
- A match, or a part of one, that is not what it should be (`artists` that is no list, an artist that is no object, an ID or a name that is no text, a match that is no object): that part is passed over as a malformed ID is, the rest of the listen is read. A stored listen that cannot be read at all counts as a listen without match. A title or a name made of spaces is no title and no name. None of this stops `sync`, `history stats`, `history top` or `database rebuild`.
- An album a note knows by its release ID, heard under another title (`Moon Safari [Remastered] FLAC`): the node keeps the note's title, artist and year, in a database brought up to date as in one built again, and `enrich`'s report names it as before.
- A note that names somebody the listens know with an ID and the notes without: two artists, the note's links and the people note stay with the one the notes knew (measured on the real data: 2 people notes, plus 1 that a heard homonym would have made ambiguous).
- An empty history: the origin is empty, the table is empty, `history top` says there is nothing yet.
- `listenbrainz.min_listens` below 1, or not a number: refused with a message that names `listenbrainz.min_listens`, by `sync` (on its history line) and by `history sync`. `heard()` called with a threshold below 1 raises `ValueError`.
- A tune on two owned albums: after a `database rebuild`, which numbers the tracks again, its listens may count for the other album. Known limit.
- Editions. ListenBrainz matches each recording to a release of its own choosing, so one album played through may count for several releases. Measured on the real data: 96 titles are split over 228 heard albums (`2016 - 2018` over 4, with 1,078 listens in all), and 32 heard albums are another edition of an owned one. Known limit of this step (non-goal above); MusicBrainz's release groups, which `enrich --heard` brings, are the way to join them in a later step.
- Going back to the code of before this step with a database of this step: that code takes `listenbrainz` for an origin of the library and would ask the services about everything heard. Run `linernodes database rebuild` with the old code's own file kept aside, or do not go back.

## Done when

1. `uv run pytest -q` passes, ruff and pyright are clean, and no test of the earlier steps was removed or weakened.
2. On a copy of the real databases: `sync` twice gives the same graph; the origin holds the albums and artists the measures above lead to expect; `history top` and `history top --not-owned` read sensibly; `enrich --status` without `--heard` shows the same numbers as before this step.
3. On a copy of the real notes with that graph: `notes credits` and `notes people --create` have nothing to write and skip nothing they did not skip before this step (617 and 219 notes up to date, `people/Anthony Davis.md` skipped). The first trial, on 2026-12-29, failed this: three people notes changed hands or became ambiguous, which is why the section on the collection exists.
4. Then `sync` on the real databases.
