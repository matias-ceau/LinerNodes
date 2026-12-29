# SPEC: Step 2c, people notes

Status: APPROVED in outline by the owner on 2026-12-29 (complete the existing people notes without AI, create notes for artists on at least 5 noted albums, AI-written text in a later step).
Date: 2026-12-29
Previous step: `docs/specs/step-2b-note-credits.md` (done, merged into `main`).

## Why

Step 2b made the album notes link their musicians. The links point to 1,324 artists and 1,259 of them have no note: in Obsidian they are dots without a page. The 105 people notes the owner wrote are mostly stubs: 49 are empty, 33 hold less than a line.

Step 2c gives a person a page that says where they are in the collection and who they are tied to: their albums here with what they play on each, their bands, their teachers, their influences. All of it is already in the graph.

## Goals

1. Each people note that stands for one artist gets one generated block: the albums of the collection the artist is on, then their bands, teachers and influences.
2. The artists who matter most here get a note when they have none: by default those on at least 5 noted albums (155 on 2026-12-29).
3. Human text stays byte for byte as it is.
4. The block follows the data, and is left alone for good once a human has edited it. Same rules as step 2b.
5. Nothing is written without being asked: `--apply` to write blocks, `--create` to add notes.

## Non-goals

- No AI call, no network request. Text written by an AI, with sources, is a later step: it needs an AI provider and a source of text.
- No listening figures in the notes. They change every day: each sync would rewrite notes that Syncthing then sends to every device.
- No note for labels, genres or tunes.
- No change to the album notes, nor to which names are links in them.
- No renaming, moving or deleting of any note.
- No note is created for an artist the credits do not link (homonyms, names another note bears): step 2b already decided their name leads nowhere safe.

## Must never happen

- A byte changed outside the generated block, the line end and blank line that separate it, and the value of the `origin` field.
- A block edited by a human is overwritten or removed.
- A note is written when it changed since it was read, when it has a malformed block, or when it is a Syncthing conflict file.
- A note is created over a file that exists, or under a name another note of the vault bears, whatever the case of the letters.
- A note is created without `--create`, or anything written without `--apply`.
- A block in the note of somebody else: two artists behind one note.
- A file other than a `.md` note created in the vault, or any file deleted.
- A network request.
- The archive `~/PKM/notes`, the beets library, `history.db` or `lookups.db` modified.
- What the notes tell the graph changes because a block was written or a note created.

## Design

### Whose note it is

A people note is a note whose header says `ntype: person`. Its artist is, in this order:

1. the artist whose MusicBrainz ID is in its `mb_artistid` header field;
2. the artist the credits blocks link to this note (step 2b's rule, which already settles homonyms: the one on the most albums);
3. the only artist of the graph known under the note's name, by one of their usual names (step 2b: MusicBrainz's name, the library's usual name, the sort name turned around), whatever the case, accents and punctuation.

When several artists are known under the name and nothing above chooses, the note gets no block and is reported as `several artists bear this name`. When nobody is, the note is simply not concerned.

### The block

Block id `collection`, sources `musicbrainz,wikidata`, with the markers of step 1.

```markdown
%% ai:begin id=collection sources=musicbrainz,wikidata hash=… %%
# in the collection

- [[Maiden Voyage (Blue Note, 1965)|Maiden Voyage]] (1965): piano, writer
- [[Head Hunters (Columbia, 1973)|Head Hunters]] (1973): Rhodes piano, clavinet, synthesizer, writer
- [[Sextant (Columbia, 1973)|Sextant]] (1973)

Member of [[Miles Davis Quintet]], [[The Headhunters]].
Taught by Vittorio Giannini.
Influenced by [[Bill Evans]].
%% ai:end %%
```

**Albums.** One line per album note of the collection on which the artist is an artist of the album, plays, sings, arranges or conducts, or wrote a tune. The notes concerned are the readable album notes that stand for an album (the same as in step 2b).

- The line is `- [[<note name>|<title>]] (<year>): <roles>`.
- `<title>` is the `title` of the note's header, written on one line like any outside text in step 2b (no line break, `%%`, `[[` and `]]` written apart). Without a title, or when the title equals the note name, the link is `[[<note name>]]`. When the title holds `[`, `]` or `|`, the link is `[[<note name>]]` too.
- `(<year>)` is the `year` of the note's header when it is four digits other than `0000`. Otherwise it is left out.
- `<roles>` are the artist's musical roles on that album as step 2b words them (`guest`, `co-` and the like included), without track numbers, the role on the most tracks first, then by alphabet. `writer` comes last, once, when the artist wrote a tune of the album or is credited as a writer of it. Production roles (producer, engineer, mixing…) and what step 2b leaves out of the notes (photography, design…) are not said. Without any role the line ends after the year: no colon.
- Lines are ordered by year, then title, then note name; the notes without a year come last.
- Two notes of one album give two lines.
- A note whose name holds `[`, `]`, `|`, `#` or `^` cannot be linked: its line starts with the plain title instead (`- <title> (<year>): <roles>`).

**Ties.** After a blank line, one sentence per kind, each on its own line, in this order, each only when it has somebody to name:

```text
Member of A, B.
Members: A, B.
Taught by A, B.
Taught A, B.
Influenced by A, B.
Influenced A, B.
```

- The graph's `member_of`, `taught_by` and `influenced_by` links, read in both directions, whatever their origin. Somebody named by two origins is said once.
- Only artists who are in the collection are named: on a noted album (artist of the album, musician or writer), or artist of an album of the library. A band the owner has no record of is not named.
- Each name is written as step 2b writes it in the credits: a link when the credits link that artist, plain text otherwise, the same link place and the same shown name.
- Names are in alphabetical order of the shown name, then by ID.
- A sentence ends with one full stop, also after a name ending with its own.

A block with no album line has no blank line before its sentences. An artist with neither album nor tie gets no block.

The same graph and the same notes always give the same text.

### Where it goes

At the end of the note, after a blank line: people notes have no heading convention. Once written, the block stays where it is.

The first generated block of a note turns `origin: human` into `origin: mixed`, in the field the reader sees, as in step 2b.

### New notes

With `--create`, an artist gets a note when all of these hold:

- the credits blocks link them (step 2b's rule), and the link place holds none of `[ ] | # ^`;
- they are on at least `--least` noted albums (default 5), counted as step 2b counts them: artist of the album, musician or writer;
- they have a MusicBrainz ID;
- no people note is theirs yet (see "Whose note it is");
- no note of the vault bears the name, in or out of the notes folder, whatever the case of the letters;
- they have a block to write.

The note is `people/<link place>.md` in the notes folder: the name the credits already link, so the dots of Obsidian's graph become pages and no album note changes. Its text is exactly:

```markdown
---
ntype: person
origin: ai
mb_artistid: <MusicBrainz ID>
---

%% ai:begin id=collection sources=musicbrainz,wikidata hash=… %%
…
%% ai:end %%
```

with Unix line ends and one line end after the last marker.

A created note is then a people note like the others: its block is updated by `--apply`. If the owner deletes it, it comes back only when `--create` is asked again.

### Updates

- A second run changes nothing and writes nothing.
- When the data changes, the block is replaced, as long as its hash still matches.
- A block edited by a human is never touched again; it is reported as `edited by a human, left alone`.
- When an artist has nothing to say any more, the block stays and is reported as `nothing to say any more, block left as it is`. The program never removes a block.
- A note that cannot be written (changed meanwhile, malformed, conflict, a text that would break the block) is skipped and reported; the others are written.
- A note that appeared between the plan and the writing is never overwritten: that creation is reported as not written.

### Commands

```text
linernodes notes people                     what would be written, and why some notes are skipped
linernodes notes people --apply             write the blocks of the existing people notes
linernodes notes people --create            also plan the notes that would be created
linernodes notes people --create --apply    create them and write every block
linernodes notes people --least 3           the number of noted albums that earns a note (default 5)
linernodes notes people --name "Hancock"    only the notes whose name contains this
linernodes notes people --show "Hancock"    print the block of the notes whose name contains this
```

Output, in the words of `notes credits`:

```text
To write: 70 notes (65 new, 5 updated)
To create: 155 notes
Up to date: 0
Skipped, several artists bear this name (2)
  people/Bill Evans.md
Nothing written. Add --apply to write.
```

- `To create:` is shown only with `--create`. With `--apply`, the last line is `Written: N notes` (blocks written into existing notes) and, with `--create`, `Created: N notes`.
- The exit code is 1 when a planned note could not be written or created, 0 otherwise.
- `linernodes sync` writes no note. Its credits line ends with `N people notes wait for linernodes notes people` when existing people notes would be written (creations are not counted).
- `linernodes notes check` also lists the people notes several artists could own, and the people blocks edited by a human.

### For the builder

- Module `src/linernodes/knowledge_graph/note_people.py`, beside `note_credits.py`, built on the same pieces (`with_ai_block`, `with_header_value`, `write_note`, the graph and link reading of `note_credits`, which may be made importable). No new dependency.
- Public surface, so that tests can be written from this document:

```python
BLOCK = "collection"
SOURCES = "musicbrainz,wikidata"

@dataclass(frozen=True)
class PersonChange:
    place: str      # the note, from the notes folder: "people/Herbie Hancock.md"
    block: str      # the block text, without markers
    text: str       # the whole note once written
    new: bool       # the note had no such block (always True for a created note)
    created: bool   # the note itself does not exist yet

@dataclass
class PeoplePlan:
    changes: list[PersonChange]      # ordered by place
    same: int                        # notes whose block is already right
    skipped: dict[str, list[str]]    # reason -> places
    blocks: dict[str, str]           # place -> block text, for every note with something to say

class NotePeople:
    def __init__(self, notes: ObsidianNotes, library: LinerDatabase) -> None: ...
    def plan(self, only: str = "", create: bool = False, least: int = 5) -> PeoplePlan: ...
    def apply(self, plan: PeoplePlan) -> int: ...   # notes written or created; failures go to plan.skipped["not written"]
```

- `SyncService.note_people` gives a `NotePeople`, as `note_credits` does.
- Reasons used in `skipped`: `several artists bear this name`, `edited by a human, left alone`, `nothing to say any more, block left as it is`, `unreadable`, `cannot be written`, `not written`.

## Edge cases

- A people note without header, or not valid UTF-8: skipped, reported as `unreadable`, as in step 2b.
- A people note named after a band: bands are artists, the block says `Members:`.
- Two people notes for one artist (one named, one with `mb_artistid`): both get the block.
- The owner renames a people note: it stays the artist's note only if the credits or the name still lead to it, or if it holds `mb_artistid`. Created notes hold it, so they can be renamed freely.
- An artist renamed by MusicBrainz: the shown name changes in the album notes; the note keeps its name and its place in the links.
- A name that differs from a note outside the notes folder only by case: no note is created.
- Windows line ends in an existing note: the block uses them too.
- `--least 0` or a negative number: refused by the command.

## Done when

On the real data, with a copy of `music/` taken outside the vault first:

1. `uv run pytest -q` passes, ruff and pyright are clean, and no test of the earlier steps was removed or weakened.
2. On a copy of the notes: `notes people --create --apply` writes the blocks and creates the notes; a second run writes nothing; outside the blocks no byte of an existing note changed except `origin`; no existing file was replaced; what the notes tell the graph is the same before and after; `notes credits` still finds every album note up to date.
3. Then the same on the real notes.
