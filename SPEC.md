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

1. the artist whose MusicBrainz ID is in its `mb_artistid` header field (the key is recognised whatever the case of its letters);
2. the only artist with a MusicBrainz ID that the graph knows under the note's name, by one of their usual names (step 2b: MusicBrainz's name, the library's usual name, the sort name turned around), whatever the case, accents and punctuation;
3. when no artist with an ID bears the name, the artist without ID of that name.

How many albums somebody is on never chooses between two artists: a note must not pass from one musician to another because a record was added. Step 2b's rule for links (the one on the most albums keeps the link) does not apply to notes.

- When several artists with an ID are known under the name and the note has no `mb_artistid`, the note gets no block and is reported as `several artists bear this name`. The owner settles it by adding `mb_artistid`. An artist without ID of the same name is not a second bearer: it is the same name, not somebody else.
- When nobody is known under the name, the note is simply not concerned.
- A well-formed `mb_artistid` that the graph does not know makes the note nobody's: the name is not tried instead, the block of somebody else is the worse mistake.
- An `mb_artistid` that is there but is not one well-formed ID (a list, a link, an ID followed by a comment) is reported as `unclear mb_artistid` and the note gets no block: the owner meant somebody, the name must not decide instead. This also holds for the YAML list form, where the field itself is empty and the next line starts with `-`. Only a field that is absent, or empty with nothing under it, lets the name decide.
- Only artists count as bearers of a name. An album, a label or a tune of the same name is nobody.
- A note named with a name that is not one of the artist's usual names (their MusicBrainz name in another script, for example) is not recognised by its name. The owner can add `mb_artistid`.
- A note that had a block and whose artist is no longer found is reported as `nothing to say any more, block left as it is`. When several artists could now own it, it is reported as `several artists bear this name` and the block stays as it is: it is never rewritten for somebody else. A block edited by a human is reported as `edited by a human, left alone` whatever else is true of a readable note.
- A people note with a malformed block but a readable header is still the artist's note: no second note is created for them.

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
- `<title>` is the `title` of the note's header (never a field of the body), written on one line like any outside text in step 2b (no line break, `%%`, `[[` and `]]` written apart). Without a title, or when the title equals the note name, the link is `[[<note name>]]`. When the title holds `[`, `]` or `|`, the link is `[[<note name>]]` too.
- `(<year>)` is the `year` of the note's header when it is four digits other than `0000` and `1000`, which is what the owner writes for an unknown year. Otherwise it is left out.
- `<roles>` are the artist's musical roles on that album as step 2b words them (`guest`, `co-` and the like included), without track numbers, the role on the most tracks first, then by alphabet of the role without its qualifier (`piano, guest trumpet`), as in step 2b. `writer` comes last, once, when the artist wrote a tune of the album or is credited as a writer of it. Production roles (producer, engineer, mixing…) and what step 2b leaves out of the notes (photography, design…) are not said. Without any role the line ends after the year: no colon.
- Lines are ordered by year, then title, then note name; the notes without a year come last. A note without a title is ordered by its name. Titles and names are compared without case nor accents (the key step 2b compares names with, which also ignores spaces and punctuation), then as written. A note is ordered by its title even when the link shows its name.
- Two notes of one album give two lines.
- A note whose name holds `[`, `]`, `|`, `#` or `^` cannot be linked: its line starts with the plain title instead (`- <title> (<year>): <roles>`), or with the note name when it has no title.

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
- Each name is written as step 2b writes it in the credits: a link when the credits link that artist, the same link place and the same shown name. An artist the credits do not link, such as an artist of the library without a noted album, is a link when exactly one people note is theirs (see "Whose note it is"): `[[<note name>|<shown name>]]`, or `[[<note name>]]` when both are equal. Otherwise the name is plain text: also when the note's name cannot be linked, or when another note of the vault bears the same name, in which case Obsidian could open either.
- Names are in alphabetical order of the shown name, compared without case nor accents, then as written, then by ID.
- A sentence ends with one full stop: none is added when the last name, linked or not, already ends with one (`[[V.S.O.P_|V.S.O.P.]]`). The credits blocks of step 2b follow the same rule from now on.

A block with no album line has one blank line between the heading and its sentences, like any block. An artist with neither album nor tie gets no block.

The same graph and the same notes always give the same text.

### Where it goes

At the end of the note, after a blank line: people notes have no heading convention. Once written, the block stays where it is.

The first generated block of a note turns `origin: human` into `origin: mixed`, in the field the reader sees, as in step 2b.

### New notes

With `--create`, an artist gets a note when all of these hold:

- the credits blocks link them (step 2b's rule);
- the link place can be the name of a file on every device and of a link: it holds none of `[ ] | # ^ \ / : * " < > ?` nor a control character, is not empty, does not start with a dot (the notes reader does not see hidden files), does not start or end with a space, does not end with a dot, is not a name Windows reserves (`CON`, `PRN`, `AUX`, `NUL`, `COM1` to `COM9`, `LPT1` to `LPT9`, whatever the case), and makes a file name of at most 200 bytes;
- nobody else on a noted album is known under a name that compares equal to the link place, without case, accents nor punctuation: a note for one of two homonyms would change which of them the album notes link;
- they are on at least `--least` noted albums (default 5), counted as step 2b counts them: artist of the album, musician or writer;
- they have a MusicBrainz ID;
- no people note is theirs yet (see "Whose note it is");
- no note of the vault bears the name, in or out of the notes folder. Names are compared whatever the case of the letters and the Unicode form (`é` as one character or as `e` with an accent), and a note is any file whose extension is `.md` in any case (`Ron Carter.MD`).

The names taken are read again just before the notes are created: a note that appeared since the plan, under the same name in any case or anywhere in the vault, cancels that creation, which is reported as not written.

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

Creating notes changes nothing in the album notes: after it, `notes credits` finds every album note up to date, and `notes check` reports the same names without a link.

### Updates

- A second run changes nothing and writes nothing.
- When the data changes, the block is replaced, as long as its hash still matches.
- A block edited by a human is never touched again; it is reported as `edited by a human, left alone`.
- When an artist has nothing to say any more, the block stays and is reported as `nothing to say any more, block left as it is`. The program never removes a block.
- A note that cannot be written (changed meanwhile, malformed, conflict, a text that would break the block) is skipped and reported; the others are written. The same holds for any refusal of the system while writing one note (rights, a name the disk refuses): it is reported as `not written` and the next notes are written. `notes credits` does the same from now on.
- A note that is a symbolic link is never written, by this command or by `notes credits`: it is reported as `cannot be written` (`<place>: symbolic link`). Writing it would replace the link by a file.
- A file whose name is not valid UTF-8 never stops `notes people`, `notes credits` or `notes check`: it is left alone and, when it is a note of the folders these commands write, reported as `unreadable`.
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

- `--name` narrows both the blocks and the creations. A note it leaves aside still counts as existing. The text is compared whatever the case and the Unicode form.
- `To create:` is shown only with `--create`. With `--apply`, the last line is `Written: N notes` (blocks written into existing notes) and, with `--create`, `Created: N notes`.
- The exit code is 1 when a planned note could not be written or created, 0 otherwise. `--least` below 1 is refused before anything is read, with the exit code of a wrong option (2).
- `linernodes sync` writes no note. Its credits line ends with `N people notes wait for linernodes notes people` when existing people notes would be written (creations are not counted).
- `linernodes notes check` also lists the people notes several artists could own, under `several artists bear this name`, and those with an unclear `mb_artistid`, under that name. The people blocks edited by a human are listed with the others, under `edited AI blocks`.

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
    blocks: dict[str, str]           # place -> block text, for every note written, created or up to date

class NotePeople:
    def __init__(self, notes: ObsidianNotes, library: LinerDatabase) -> None: ...
    def plan(self, only: str = "", create: bool = False, least: int = 5) -> PeoplePlan: ...
    def apply(self, plan: PeoplePlan) -> int: ...   # notes written or created; failures go to plan.skipped["not written"]
```

- `SyncService.note_people` gives a `NotePeople`, as `note_credits` does.
- Reasons used in `skipped`: `several artists bear this name`, `unclear mb_artistid`, `edited by a human, left alone`, `nothing to say any more, block left as it is`, `unreadable`, `cannot be written`, `not written`. The entries of `unreadable` and `cannot be written` read `<place>: <why>`; those of `not written` are the message of `write_note`.
- A note edited by a human or skipped for any reason is not in `blocks`. `blocks` is the plan: `apply` does not change it when a write fails.

## Edge cases

- A note of the `people` folder without header, not valid UTF-8 or with a malformed block: skipped, reported as `unreadable`. Elsewhere such a note is not this command's business, and unreadable album notes are reported by `notes credits`, not here.
- A people note named after a band: bands are artists, the block says `Members:`.
- Two people notes for one artist (one named, one with `mb_artistid`): both get the block.
- The owner renames a people note: it stays the artist's note only if the name still leads to them alone, or if it holds `mb_artistid`. Created notes hold it, so they can be renamed freely.
- A second artist of the same name enters the graph after a block was written: the block stays as it is and the note is reported, until the owner adds `mb_artistid`.
- Known limit: a note without `mb_artistid` whose artist leaves the graph altogether while one other artist with an ID bears the same name becomes that artist's note, and its block is rewritten for them. The block does not say for whom it was written; saying it would change the block format of step 1. Created notes hold `mb_artistid` and are not concerned.
- An artist renamed by MusicBrainz: the shown name changes in the album notes; the note keeps its name and its place in the links.
- A name that differs from a note outside the notes folder only by case: no note is created.
- Windows line ends in an existing note: the block uses them too.

## Done when

On the real data, with a copy of `music/` taken outside the vault first:

1. `uv run pytest -q` passes, ruff and pyright are clean, and no test of the earlier steps was removed or weakened.
2. On a copy of the notes: `notes people --create --apply` writes the blocks and creates the notes; a second run writes nothing; outside the blocks no byte of an existing note changed except `origin`; no existing file was replaced; what the notes tell the graph is the same before and after; `notes credits` still finds every album note up to date.
3. Then the same on the real notes.
