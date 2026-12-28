# SPEC: Step 2b, credits in the album notes

Status: DRAFT, waiting for approval.
Date: 2026-12-28
Previous step: `docs/specs/step-2a-enrichment.md` (done, merged into `main`).

## Why

Step 2a put the credits in the graph: who plays what on which album, who wrote which tune. They are only visible through `linernodes knowledge related`. The owner looks at their music in Obsidian, where an album note links to its main artist and little else.

Step 2b writes the credits into the album notes, as links. Obsidian's graph then joins two albums through the musicians and the tunes they share, and each note says who is on the record.

This is the first time the program writes inside the owner's notes.

## Goals

1. Each album note with credits in the graph gets one generated block: musicians and their instruments, writers, production, shared tunes.
2. A name is a link only when it leads somewhere. The graph in Obsidian gains connections, not clutter.
3. Human text stays byte for byte as it is.
4. The block follows the data: it is updated when the credits change, and left alone for good once a human has edited it.
5. Each artist is written under one name: the owner's when they wrote one, else MusicBrainz's.

## Non-goals

- No new note. Musicians without a note are links to notes that do not exist yet, which Obsidian shows in its graph.
- No block in the people notes. Bands, teachers and influences of an artist come with step 2c, with text and sources. Measured: only 54 of the 105 people notes point to exactly one artist, and their links are mostly a list of line-ups.
- No AI call. The block is built from the kept MusicBrainz answers, the same way at each run.
- No change to LinerNodes' own graph explorer. The graph view of this step is Obsidian's.
- No change to Obsidian's settings.
- No correction of the fields a human wrote (`personnel::`, `composer::`).

## Must never happen

- A byte changed outside the generated block, the blank line that separates it, and the value of the `origin` field.
- A block edited by a human is overwritten or removed.
- A note is written when it changed since it was read, when it has a malformed block, or when it is a Syncthing conflict file.
- A link that points to someone else: two people with the same name behind one link.
- A file created or deleted in the vault.
- A network request.
- The archive `~/PKM/notes`, the beets library, `history.db` or `lookups.db` modified.
- Notes written without `--apply`.

## Approaches

| Approach | Trade-off |
|---|---|
| **Links only for names that lead somewhere (recommended)** | Every link in the graph is a real connection: about 1,240 names, nearly all on two notes or more. A name can become a link in an older note when a new album arrives. |
| A link for every credited person | Each note depends only on its own album. About 3,100 musicians credited once become isolated dots around their album. |
| A note created for each musician | Lets Obsidian hide what has no note. Adds about 1,200 files to a vault that also holds unrelated notes. |

A link to someone credited on one album carries nothing the plain name does not: it has one backlink, the note it is in.

## Findings that shape the design

Measured on 2026-12-28, reading only.

- 842 album notes, 762 match an album of the library, 614 would get a block. 80 notes describe albums that are not in the library, 148 albums have no usable credit.
- A block has 9 lines at the median, 97 at most (a compilation).
- 3,860 people are credited on these albums. 753 of them on two albums or more.
- The hubs are technical: Rudy van Gelder is on 48 albums, Alfred Lion on 25. As links they would tie half the jazz shelf together for no musical reason.
- 267 tunes are played on two noted albums or more.
- 17 names are borne by several artists (Bill Evans the pianist and the saxophonist, three Tony Williams).
- 24 names hold characters a file name refuses (`?uestlove`, `Richard "Pistol" Allen`).
- 104 artists do not have the name MusicBrainz gives them. Some are right for the owner (`Midori Takada`, where MusicBrainz says `高田みどり`). Others are how one record credited them: Richard D. James is called `Rich` on 35 albums, most of them by Aphex Twin, because one album is signed "Mike & Rich".
- 834 of the 842 notes have a `# notes` heading, after `# data` and `# tracklist`.
- No note has a generated block yet, none is malformed, all use Unix line ends.
- Obsidian's graph is on its default settings in `brain-dump`: links to notes that do not exist are shown.

## Design

### The block

Built from real data for *Head Hunters*:

```markdown
%% ai:begin id=credits sources=musicbrainz hash=0b95250972f7ab07 %%
# credits

- [[Herbie Hancock]]: Rhodes piano, clavinet, synthesizer
- [[Bill Summers]]: congas, shekere, balafon, agogô, cabasa, whistle, tambourine, percussion, surdo, gankogui
- [[Bennie Maupin]]: soprano saxophone, tenor saxophone, bass clarinet, alto flute
- [[Paul Jackson]]: marímbula, electric bass guitar, bass (1)
- [[Harvey Mason]]: drums (drum set), arranger (2)

Written by [[Herbie Hancock]], [[Paul Jackson]], [[Harvey Mason]], [[Bennie Maupin]].
Producer: Herbie Hancock, David Rubinson.
Also played on other albums here: [[Chameleon]].
%% ai:end %%
```

- The markers are the ones step 1 defined. Obsidian hides them in reading view.
- **Musicians:** one line per person, the album's own artists first. Roles are MusicBrainz's words. Track numbers follow a role only when it does not cover the whole album.
- **Written by:** the writers of the album's tunes.
- **Production:** producers, engineers, mixing, mastering, remixers, programming. Always plain text, never links.
- **Shared tunes:** only the tunes also played on another noted album.
- Photography, design, liner notes and legal credits stay in the graph and out of the note.
- A part with nothing to say is left out. A note whose album has no credit gets no block.

### Where it goes

Just before the `# notes` heading, so the owner's own text stays last. In the 8 notes without that heading, at the end. Once written, the block stays where it is, even if the owner moves it.

### When a name is a link

A musician or a writer is a link when one of these holds:

- a people note bears their name;
- they are an artist of an album of the library;
- they play, arrange or write on at least two noted albums.

Otherwise the name is plain text.

When several artists bear the same name, the one with a people note, or else the one on the most albums, keeps the link. The others are plain text. A tie gives no link to anybody. `notes check` lists these names.

A tune is a link when it is on two noted albums or more, and its title is not also another tune, a person or a note.

A name with characters a file name refuses is linked under a cleaned name and shown as it is: `[[Richard 'Pistol' Allen|Richard "Pistol" Allen]]`.

### One name per artist

The graph keeps every name an artist is known under, with where it comes from. The name written is, in this order:

1. the name the owner writes in their notes;
2. MusicBrainz's own name, when it is in Latin script;
3. the name the library uses most;
4. MusicBrainz's sort name turned around (`Takada, Midori` gives `Midori Takada`).

A name used on one record (`Rich`, `Mr. Lif on a MiniDisc mic`) is the artist's name only when nothing else is known. A link in a note finds its artist under any of these names. `knowledge related` and the notes show the same name.

### Reading

The notes reader ignores generated blocks. What MusicBrainz said must not come back into the graph as if the owner had written it.

### Updates

- Writing happens only with `linernodes notes credits --apply`. `sync` writes no note and says how many notes wait.
- A second run changes nothing.
- When the credits of an album change, its block is replaced, as long as its hash still matches.
- A block edited by a human becomes human text. It is never touched again, and `notes check` lists it.
- When an album loses its credits or leaves the library, its block stays and is reported. The program never removes a block.
- The first block in a note turns `origin: human` into `origin: mixed`. Any other value is left as it is.
- A note that cannot be written (changed meanwhile, malformed, conflict) is skipped and reported. The others are written.

### Commands

```text
linernodes notes credits                    what would be written, and why some notes are skipped
linernodes notes credits --apply            write the blocks
linernodes notes credits --album "Head"     only the notes whose name contains this
linernodes notes credits --show "Head"      print the block of one note
linernodes notes check                      also: edited blocks, names without a link, blocks without credits
```

## Edge cases

- Two notes for the same album (two pressings): each gets the block.
- A note without header, or not valid UTF-8: skipped, reported.
- A person credited under two names on one album: one line, by ID.
- A person who is both musician and producer: linked in the musicians' line, plain in the production line.
- The owner deletes the block: it is written again at the next `--apply`. To keep a note without block, the owner leaves the markers with their own text inside.
- The owner renames a people note: the links of the blocks follow, Obsidian updates them, and each such block now counts as edited by a human. This is reported, not undone.
- A name becomes a link in 30 notes because a new album arrives: 30 notes are updated at the next `--apply`, and the plan says so first.
- Syncthing delivers a newer version of a note between reading and writing: the write is abandoned for that note.
- Windows line ends in a note: the block uses them too.

## Done when

On the owner's real data:

- `notes credits` lists about 614 notes and changes no file (checksums of all notes identical);
- a copy of `music/` is taken outside the vault before the first real write, and its place is told to the owner;
- after `--apply`, each written note, with its block and the `origin` value put back, is identical to its copy;
- the notes without block are byte for byte identical to their copy, and no file was added or removed;
- *Head Hunters* shows Bennie Maupin with `bass clarinet` as a link, and Rudy van Gelder is a link nowhere;
- the notes that credit Richard D. James say his name, not `Rich`;
- a second `--apply` writes nothing;
- `sync` and `database rebuild` give the same links as before, apart from the names corrected by this step;
- `ruff`, `pyright` and `pytest` pass. Tests write only in temporary folders and make no network request.

## Order of work

1. One name per artist, in the graph.
2. The block text for one album, from the graph.
3. Which names are links.
4. Placing, updating and skipping in a note, the reader ignoring blocks.
5. Commands, `sync` and `notes check`.
6. Real-data run and documentation.

Work happens on `dev/note-credits`, with a commit at each green state.

## Left to the builder

How roles are sorted between musicians, production and left out; the order of people and roles in a line; the wording of the plan and of the reports; module split.
