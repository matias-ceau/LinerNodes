# SPEC: Step 10, what the host tells goes into the notes

Status: DONE, 2026-12-31.

## Why

The host tells stories of the records, and they were kept only in `radio.db` and in sound files. The owner wants them in their Obsidian notes, where they can be read, linked and completed, by them or by an AI.

## What it does

- After each program with a host, every story told goes into the notes, without being asked. `linernodes notes radio` shows what would be written, `--show NAME` one block, `--apply` writes it.
- A story goes into the note of its album when exactly one note is about that album, else into the note of the artist. An artist without a note gets a short one, marked `origin: ai`.
- One block per note, `radio`, with one line per story: the title, the story, links to the articles it comes from, and the date.
- What only makes sense on the air is taken out first: greetings, the link with the track before, how often the listener heard it, the announcement of the title. When nothing is left, nothing is written.
- The host reads the notes too: what the owner wrote about an album or an artist is given to them with the articles.

## Design

- **The words of the owner never change.** The block follows the rules of the other ones: made the same way each time, and left alone once a human edited it.
- **Nobody is taken for a namesake.** Notes are matched by MusicBrainz ID first. By name alone, only when no other artist of the library bears it. A note is created only with an ID and a free name.
- **No new fact while cleaning.** A story with a number that the host did not say is refused.
- **Told first, cleaned later.** What a story is about is saved in `radio.db` when it is spoken. If the writer fails, the next program or `notes radio --apply` catches up.
- **A radio without its notes is still a radio**: what fails is told on the error output.
- Only plain paragraphs of the owner are read, not lists, tables or fields, and the host is told to leave out private life. They go to the service that writes for the host.
