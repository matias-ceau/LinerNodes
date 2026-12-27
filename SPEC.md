# SPEC: Step 1, foundations and data

Status: APPROVED on 2026-12-27.
Date: 2026-12-27
Amended on 2026-12-27: the first history import uses the ListenBrainz export instead of the API, as ListenBrainz requires.

## Why

LinerNodes should become a graph of links between artists, bands, genres and influences. That graph will drive a personal radio that knows what the owner likes, their mood, the classics they want and when to explore.

Today the code holds no data and part of it does not load. The data exists elsewhere: a clean beets library, about 59,500 listens on ListenBrainz, and 842 album notes in Obsidian. Step 1 brings them together in one reliable place.

Later steps, each with its own spec:

- **Step 2:** credits from MusicBrainz, influences from Wikidata, a useful graph view, AI completion of notes.
- **Step 3:** the radio, first with written facts, then with a voice.

## Goals

1. Every module loads, and all tests pass.
2. `linernodes sync` imports beets, ListenBrainz and the notes. Running it twice changes nothing the second time.
3. Listening history is complete, including music the owner does not have as files.
4. Every relation says where it came from.
5. Album notes live in the synced `brain-dump` vault in a format humans and AI can share.

## Non-goals

- No radio, playback change, Navidrome or Spotify connection.
- No AI call and no AI-written note text. Step 1 only defines and protects the format.
- No MusicBrainz or Wikidata requests.
- No redesign of the web, TUI or graph interfaces.
- No backup feature. `brain-dump` is backed up outside this project.

## Must never happen

- Listens are deleted or lost because a track, album or index is removed.
- Human text in a note is changed.
- beets files, the beets database or the original vault (`~/PKM/notes`) are modified.
- A broken module is hidden behind a silent fallback.
- The project is rewritten from scratch. Existing packages and class names stay unless this spec says otherwise.

## Approaches

| Approach | Trade-off |
|---|---|
| **Evolve the current modules (chosen by the owner)** | Keeps a familiar structure. Requires cleaning as we go. |
| New small core beside the old code | Faster start, but loses the architecture the owner wants to keep. |
| Build on an existing radio application | Fastest radio, rejected by the owner. |

## Findings that shape the design

Measured on 2026-12-27.

- 10,251 beets tracks, but only 9,343 distinct recording IDs: one recording can be on several albums. The current `tracks.mbid UNIQUE` rule would reject about 900 tracks.
- beets separates multiple values with the literal text `\␀` (backslash, then U+2400).
- Existing `playback_history` rows are deleted with their track.
- Recent ListenBrainz listens arrive through its Last.fm importer, hours after they were played. Asking only for "newer than the last one" would miss some.
- Most `personnel` links in the notes repeat the album artist. Only 219 links on 55 albums add another person. Real credits will come from MusicBrainz in step 2.
- `beets_id` values in the notes predate the September 2026 beets rebuild and must not be used.

## Design

### Two databases

| File | Content | Can be rebuilt? |
|---|---|---|
| `~/.local/share/linernodes/history.db` | listens | **No.** Add only. |
| `~/.local/share/linernodes/music.db` | artists, albums, tracks, sources, relations | Yes, from beets and notes |

- `linernodes database rebuild` recreates `music.db` only. It builds a new file and swaps it in after success.
- Neither database has a foreign key to the other.
- `music.db` stores a schema version. A mismatch asks for a rebuild. `history.db` uses numbered migrations that only add.
- `playback_history`, `track_ratings`, playlists and tags leave `music.db`. No populated copy is known: the only database found is empty. If a populated table is ever met, the program stops and says so.
- Ratings, playlists and tags return with the radio, in a file that is never rebuilt.
- `knowledge import-release` keeps working on request, with origin `musicbrainz`. A rebuild carries over relations and entities whose origin is neither `beets` nor `note`.
- The DuckDB backend goes away. `KnowledgeGraphDB` keeps its name and public import path, and stores its data in `music.db`. An in-memory SQLite database serves tests.

### Relations

One table holds typed links between entities:

- both ends, relation type, optional role (for example `bass`);
- `origin`: `beets`, `note`, later `musicbrainz`, `wikidata` or `ai`;
- `reference`: the beets album ID or note path that supports it.

The same link from two origins is two rows. Re-importing an origin replaces that origin's rows only.

**Identity:**

- Entities use a MusicBrainz ID when known, otherwise a normalized name within their type.
- Artists and people share one identity space: Herbie Hancock is one node, whether bandleader or sideman.
- A name without an ID attaches to an artist with an ID when exactly one matches. With several matches it stays separate and `notes check` reports it.
- Two artists with different MusicBrainz IDs are never merged by name.
- An album entity is a MusicBrainz release. Owned copies are separate rows: 8 releases exist twice in beets, so 856 beets albums give 848 album entities.

### Sources

- **`BeetsSource`** (a `MusicSource`) opens the beets database read-only. Track identity is the beets release-track ID, or the file path when it is missing or not unique. It fails clearly if an expected column is missing. A track or album that left beets leaves `music.db` at the next sync.
- **`ListenBrainzHistory`** implements a new `HistorySource` interface, because a listen is an event and not a playable track.
- **`ObsidianNotes`** reads and writes notes. It evolves from `markdown_cards.py`.

`sources/local_files.py` stays available but is off by default, since beets covers the same files.

### Listening history

- The past comes from the official ListenBrainz export (a ZIP the owner downloads from their settings page): `linernodes history import <zip>`. ListenBrainz asks clients not to page through a whole history.
- Recent listens come from the public API, at most one request per second. The user name comes from configuration. No token is needed.
- Identity: listen time plus ListenBrainz `recording_msid`. The full original record is kept.
- Each sync re-reads the 30 days before the last one. Without a first export, or after 90 days without a sync, it asks for a new export instead.
- `sync` compares its count with the one ListenBrainz gives and reports missing listens.
- A listen deleted on ListenBrainz stays local.
- An export is imported completely or not at all. An interrupted sync is done again.
- Requests respect the rate-limit headers and retry on temporary errors.
- Matching to owned tracks uses the recording ID, then normalized artist and title. The match is stored in `music.db`, so it can be recalculated. If several albums hold the recording, all are linked.

### Notes

Location: `~/Sync/brain-dump/music/albums/` and `music/people/`, configurable.

**First import** (`linernodes notes import`):

- Copies the 842 notes with `ntype: album`, wherever they are in `~/PKM/notes`.
- Copies notes of `ntype: person` only when an album links to them as artist or contributor. People linked only by `recommended_by` are not copied: they are friends and family, and `brain-dump` is pushed to GitHub.
- Does not copy covers (447 MB). Cover lines stay as they are, so covers will not display in `brain-dump` for now.
- Keeps the body text exactly, including `recommended_by` names (kept on purpose: "recommended by" is a link worth having).
- Changes only the header: adds the fields below, and drops the `latitude`, `longitude` and `altitude` values. An existing destination file is never overwritten.
- After import, the `brain-dump` copy is the one in use. The original is an archive. `notes check` reports originals edited since the import, but does not merge them.
- Shows the plan and writes only with `--apply`.

**Added header fields:**

```yaml
origin: human        # human | ai | mixed
mb_albumid: f5a10bd9-3080-42c8-a88b-967d785607e9   # only when known
```

**AI blocks**, defined now and written from step 2:

```markdown
%% ai:begin id=credits sources=musicbrainz hash=3f2a… %%
Text the AI may update.
%% ai:end %%
```

- AI may write only inside its own blocks.
- `hash` covers the block text. If it no longer matches, a human edited the block: it is now human text and AI never touches it again.
- A malformed or unclosed block makes the whole note read-only for the program, with a warning.
- Writes are atomic. If the file changed since it was read, the write is abandoned.
- Syncthing conflict files are ignored and reported.

**Reading:** fields are accepted in the header and as `field:: value` lines, as in the current notes. Albums match beets by album ID, then release group, then artist and title. Unmatched albums stay in the graph as not owned.

### Repairs

- Fix the mutable defaults that stop `knowledge_graph/models.py` from loading.
- Remove import fallbacks and stubs that hide errors in project modules. Streamlit loads only when an interface starts.
- Register the existing MCP tools for real, and test that the server lists them. Since they control playback without a password, the server listens on `127.0.0.1` by default instead of `0.0.0.0`. One existing test expects the old address: approving this spec approves changing that test.
- Graph reads from the relations table, so genres, labels and people appear in the current explorer.
- Update outdated tests to the current command names (`player play` instead of `play`). No test is deleted or weakened. Tests of the DuckDB backend run on its replacement.
- Remove unused dependencies, including `duckdb` and `vit`.
- Correct README commands that do not exist.

### Commands

```text
linernodes sync                 beets, ListenBrainz, then notes
linernodes sources sync beets
linernodes history import listenbrainz_<user>_<time>.zip
linernodes history sync
linernodes history stats
linernodes notes import [--apply]
linernodes notes check          malformed blocks, conflicts, unmatched albums
linernodes database rebuild
linernodes knowledge related "Herbie Hancock"
```

`sync` continues if one source is unavailable, reports it, and exits with an error code.

## Done when

On the owner's real data:

- all beets tracks and album copies are imported (10,251 and 856 on 2026-12-27);
- local listens are at least the count ListenBrainz reports;
- a second `sync` adds no row and changes no note;
- `database rebuild` leaves `history.db` unchanged;
- all 842 album notes are copied, and originals have identical checksums before and after;
- about 760 album notes match a beets album;
- `knowledge related "Herbie Hancock"` lists links with their origin;
- `ruff`, `pyright` and `pytest` pass. Tests make no network request.

## Order of work

1. Repairs and green tests.
2. Databases and relations.
3. beets.
4. ListenBrainz.
5. Notes.
6. Documentation and real-data check.

Work happens on `dev/foundations`, with a commit at each green state.

## Left to the builder

Table and column names, name normalization, hash format, retry timing, internal module split.
