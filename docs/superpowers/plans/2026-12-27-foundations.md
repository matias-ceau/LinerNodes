# Foundations and data: implementation plan

**Goal:** bring beets, ListenBrainz and the album notes into LinerNodes, on repaired foundations.

**Spec:** `docs/specs/step-1-foundations.md`. **Execution:** in one session, commit at each green state, then one fresh review of the branch.

**Architecture:** `music.db` holds the library and the graph and can be rebuilt. `history.db` holds listens and only grows. Each source produces entities and relations tagged with an origin; re-importing replaces that origin only.

## Global constraints

- Standard library first; no new dependency. Type hints on public signatures.
- Tests: no network beyond localhost, no access to the real home folder. No test deleted or weakened.
- beets and `~/PKM/notes` are opened read-only.

## Review focus

| Input | Expected | Task |
|---|---|---|
| Names that normalize to nothing (`!!!`) | stay distinct, never merged together | 2 |
| Several listens in the same second across a page border | none lost | 4 |
| No sync for months, or an interrupted first import | the gap is filled | 4 |
| A note that is malformed, CRLF, or changed during a write | left untouched and reported | 5 |
| A failure during `database rebuild` | the old `music.db` is kept | 6 |

## Tasks

- [x] **1. Repairs.** Isolate tests from the real home. Fix mutable defaults, lazy interface imports, real MCP tools on `127.0.0.1`, command-name tests, unused dependencies.
- [x] **2. Storage.** `text.py` (`normalize_name`, `normalize_title`), SQLite `KnowledgeGraphDB` with `replace_origin(origin, GraphData)`, schema version in `LinerDatabase`, `DatabaseManager.sync_source_tracks(source_type, tracks)`.
- [x] **3. beets.** `sources/beets_source.py`: `scan_tracks()` and `graph_data()`.
- [x] **4. History.** `history/store.py` (`HistoryStore`), `history/base.py` (`HistorySource`), `history/listenbrainz.py` (`ListenBrainzHistory`), matching to owned tracks.
- [x] **5. Notes.** `knowledge_graph/notes.py`: parsing, AI blocks, safe writes, import plan, graph data.
- [x] **6. Commands.** `services/sync_service.py`, `cli/sync_commands.py`, rebuild with swap.
- [ ] **7. Real data and documentation.** Run every "Done when" check of the spec.
