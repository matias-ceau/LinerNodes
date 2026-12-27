# Credits and artist links: implementation plan

**Goal:** bring MusicBrainz credits and artist links, and Wikidata influences, into the graph, keeping every answer locally.

**Architecture:** a paced HTTP client asks MusicBrainz and Wikidata; each answer is stored as received in `lookups.db`; pure functions turn kept answers into `GraphData`; `EnrichService` decides what to ask and replaces the `musicbrainz` and `wikidata` origins in `music.db`. `sync` and `rebuild` only read kept answers.

**Tech stack:** Python 3.12+, stdlib `http.client`, `sqlite3`, `zlib`; click and rich for the command. No new dependency.

**Spec:** `SPEC.md`. **Execution:** in one session, commit at each green state, then one fresh review of the branch.

## Global constraints

- At most one request per second to MusicBrainz; every request carries `User-Agent: LinerNodes/1.0 ( <contact> )`.
- Tests make no network request: `http.client` is replaced by a fake, clocks and sleeps are injected.
- No existing test is deleted, skipped or weakened.
- `lookups.db` rows are never deleted; a kept answer is replaced only by a complete newer one.
- Notes, beets and `history.db` are not written.
- Type hints on public signatures; `ruff check`, `ruff format`, `pyright` and `pytest -q` pass before each commit.

## Review focus

1. A 200 answer that is not JSON (an HTML page), or a body cut short: nothing is kept, the item stays to ask.
2. A release MusicBrainz merged into another (answer `id` differs from the one asked): links attach to the owned album.
3. One artist link seen in both artists' answers (forward and backward): one link in the graph.
4. `--refresh` while the service refuses or says "not found": the kept answer stays.
5. A run interrupted in the middle: kept answers survive and the next run asks only for the rest.

Each has a test in the task that owns the code.

## Files

| File | Responsibility |
|---|---|
| `src/linernodes/knowledge_graph/lookups.py` (new) | `LookupStore`: kept answers and hand-picked releases |
| `src/linernodes/knowledge_graph/polite_client.py` (new) | `PoliteClient`: pacing, contact, waiting on refusals |
| `src/linernodes/knowledge_graph/musicbrainz_credits.py` (new) | kept MusicBrainz answers → `GraphData` |
| `src/linernodes/knowledge_graph/wikidata.py` (new) | Wikidata query, answer splitting, → `GraphData` |
| `src/linernodes/knowledge_graph/models.py` | `INCLUDES_WORK`, `TAUGHT_BY` |
| `src/linernodes/knowledge_graph/graph_db.py` | `replace_origin` rewrites a link whose attributes changed |
| `src/linernodes/knowledge_graph/musicbrainz_integration.py` | `search_and_import_release` goes through kept answers |
| `src/linernodes/services/enrich_service.py` (new) | `EnrichService`: what to ask, run, apply, status, report |
| `src/linernodes/services/sync_service.py` | `credits` step in `sync`; `rebuild` reads kept answers |
| `src/linernodes/cli/sync_commands.py`, `cli/commands.py` | `enrich`, `knowledge related --role` |
| `src/linernodes/config/config_manager.py` | `services.contact` |

## Tasks

- [x] **1. Kept answers and the polite client.**
  - `LookupStore(path: Path | None = None)`; `put(service, kind, key, body: bytes, url: str, now: int | None = None) -> None` (raises `ValueError` if `body` is not JSON); `put_missing(service, kind, key, url, now=None) -> None` (never replaces a found answer); `get(service, kind, key) -> Answer | None`; `keys(service, kind, found: bool | None = None) -> set[str]`; `answers(service, kind) -> Iterator[Answer]`; `want(kind, key)`, `wanted(kind) -> set[str]`; `counts() -> dict[tuple[str, str], dict[str, int]]`. `Answer(service, kind, key, found, url, fetched_at, body)` with `.json()`.
  - `default_lookups_path()` beside `default_db_path()`. A trigger refuses `DELETE` on answers.
  - `PoliteClient(host, contact, interval=1.0, attempts=5, clock=time.monotonic, sleep=time.sleep)`; `get(path) -> bytes | None` and `post(path, form: dict[str, str]) -> bytes | None` (`None` for 404). `ServiceError` for a refusal that will not change, `ServiceBusy(ServiceError)` after the attempts are used. An empty contact raises `ServiceError` naming `services.contact`.
  - Tests: pacing with a fake clock, including a clock going backwards; `Retry-After` honoured; 503 then 200; attempts exhausted; HTML with status 200 raises and keeps nothing; `put_missing` after `put` keeps the answer; `DELETE` refused; a compressed body reads back identical.
- [x] **2. Albums.** `release_path(mbid) -> str`; `release_graph(asked: str, answer: dict, data: GraphData) -> None`; `credited_artists(answer) -> list[tuple[str, set[str]]]`.
  - Roles: `instrument` and `vocal` links take their instrument or voice attributes as roles; other links take MusicBrainz's link name, with `recording` → `recording engineer` and `mix` → `mixing`. Qualifiers (`guest`, `solo`, `additional`, `assistant`, `co`, `executive`, `associate`) go to `attributes["qualifiers"]`.
  - `attributes["tracks"]` lists `"<disc>.<track>"`; a credit on the release lists every track.
  - Tests on a trimmed real answer (*Head Hunters*): Bennie Maupin `bass clarinet` with his tracks; composer through the work; two releases sharing a work give one work node; merged release; Various Artists ignored; same person twice on a track gives one link.
- [x] **3. Artists.** `artist_path(mbid) -> str`; `artist_graph(asked: str, answer: dict, data: GraphData) -> None`.
  - `member of band` → `member_of` (member → band, `attributes["periods"]`); `teacher` → `taught_by` (student → teacher); `collaboration` → `collaborated_with`; any other artist link → `related_to` with MusicBrainz's name as role. The link is written from MusicBrainz's first entity, whatever side was asked, with that entity's ID as reference.
  - Tests: forward and backward answers give the same link id; two membership periods on one link.
- [x] **4. Wikidata.** `query_form(mbids: list[str]) -> dict[str, str]`; `split_answer(answer: dict, asked: list[str]) -> dict[str, list[dict]]`; `wikidata_graph(mbid: str, rows: list[dict], names: Names, data: GraphData) -> None`.
  - Kept per artist; an artist without a row is kept as not found.
  - A target without a MusicBrainz ID is kept only if Wikidata says it is a person, and joins an existing artist only when exactly one bears the name. A target with no English label is skipped.
  - Tests: duplicate rows give one link; a movement or a genre as influence is ignored; ambiguous name stays separate.
- [x] **5. `EnrichService`, `sync`, `rebuild`, commands.**
  - `EnrichService(config=None, db_path=None, lookups_path=None)`; `pending(credited=False) -> Pending`; `run(limit=None, credited=False, refresh=False, on_step=None) -> RunResult`; `apply() -> dict[str, dict[str, int]]`; `status() -> dict[str, dict[str, int]]`; `report() -> dict[str, list[str]]`.
  - The run stops after three items in a row given up, and says so.
  - `SyncService.sync` gains a `credits` step: applies kept answers, tells how many albums wait. `rebuild` applies kept answers after the notes; with no kept answer for an origin, that origin is carried over as before.
  - `linernodes enrich [--credited] [--limit N] [--refresh] [--status]`; `knowledge related NAME --role ROLE`.
  - Tests: second run makes no request; interrupted run resumes; `--refresh` under refusal keeps answers; rebuild with a client that raises on any request gives the same links; report lists a mis-tagged album; no contact refuses to start.
- [ ] **6. Real data and documentation.** Run every "Done when" check of the spec, update `README.md`, then a fresh review of the branch.
