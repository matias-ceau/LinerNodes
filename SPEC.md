# SPEC: Step 2a, credits and artist links

Status: APPROVED on 2026-12-27.
Date: 2026-12-27
Previous step: `docs/specs/step-1-foundations.md` (done, merged into `main`).

## Why

The graph knows what the owner has, but little about who made it. Today an album links to its main artist, its label and its genres. It does not say that Bennie Maupin plays bass clarinet on *Head Hunters*, that Herbie Hancock was in the Miles Davis Quintet, or that two albums share a standard.

Those links are what the radio will walk along: same sideman, same band, same tune, teacher and student. Step 2a brings them in from MusicBrainz and Wikidata.

Step 2 is split in three, each with its own spec:

- **2a (this spec):** credits and artist links, stored in the graph.
- **2b:** make them visible: a generated credits block in the album notes, so the Obsidian graph connects albums through their musicians, and a useful graph view.
- **2c:** AI completion of notes, with sources.

## Goals

1. Every album with a MusicBrainz ID gets its credits: who plays what, on which tracks, who composed, produced and recorded.
2. Every main artist gets their links to other artists: bands, teachers, collaborations, family.
3. Influences and teachers known to Wikidata are in the graph.
4. Every answer from these services is kept as received. Rebuilding `music.db` needs no network.
5. The services' rules are respected without the owner having to think about them.

## Non-goals

- No change to any note. Step 2b writes the credits block.
- No AI call.
- No credits for music that is only listened to (Spotify). It needs the ListenBrainz export first, and ListenBrainz often attaches a listen to an arbitrary release. It gets its own decision before the radio.
- No new node for each track. Track detail is kept on the links.
- No correction of beets tags. Wrong tags are reported, not fixed.

## Must never happen

- More than one request per second to MusicBrainz, or a retry loop that ignores its refusals.
- A request without a contact in the `User-Agent`.
- Two artists with different MusicBrainz IDs merged because of a name.
- A kept answer deleted or replaced by a failed or partial one.
- `database rebuild`, `sync` or a test making a network request.
- A note, the beets library or `history.db` modified.

## Approaches

| Approach | Trade-off |
|---|---|
| **MusicBrainz and Wikidata web services, with every answer kept locally (recommended)** | About an hour for the first run, in the background, resumable. Later runs only ask for new albums. |
| Download the MusicBrainz database dump | No rate limit, but tens of gigabytes to hold 850 albums. |
| Credits written by an AI from general knowledge | Fast, but unsourced and wrong often enough to spoil the graph. |

## Findings that shape the design

Measured on 2026-12-27.

- 850 albums and 1,391 artists in the graph have a MusicBrainz ID.
- One request per album returns everything needed. *Head Hunters*: 6 people with instruments for each track, the producer, the composers. *Una Mas*: 7 people, including Lerner and Loewe as writers of one tune.
- One request per artist returns their links. Herbie Hancock: 15 bands, 1 teacher, 2 students, 2 collaborations, and his Wikidata ID.
- MusicBrainz allows one request per second and requires a contact. It refused 9 times while answering 6 requests, because the whole service was busy. The import must wait and retry calmly.
- Wikidata knows 1,038 of the 1,391 artists. It gives 291 influences for only 65 of them (70 point to an artist already in the library), and 105 teacher links for 49. All of it comes back in 4 requests.
- Wikidata influences are too thin to carry the radio. The dense links are the MusicBrainz credits. Richer influences will come from sourced text in step 2c.
- The existing `MusicBrainzIntegration` imports one release by hand and keeps no copy of the answer.

## Design

### Kept answers

A third file, `~/.local/share/linernodes/lookups.db`, holds each answer from MusicBrainz and Wikidata as received, with the date and the address asked.

- It is never deleted or shortened by the program. There is no expiry.
- An answer is replaced only when a newer complete answer has arrived.
- "Not found" is kept too, so it is not asked again at every run, and it is reported.
- `music.db` is built from it. At rebuild, links of origin `musicbrainz` and `wikidata` are read again from the kept answers. An origin with no kept answer at all is carried over as before, and so are the links written without a kept answer (they name no reference), so a database from before this step loses nothing.

### What is asked

| What | From | Requests |
|---|---|---|
| Each album with a release ID | MusicBrainz, one per album | about 850 |
| Each main artist of an album or a track | MusicBrainz, one per artist | about 1,400 |
| All artists with an ID, in batches | Wikidata | about 5 |

With `--credited`, musicians found in the credits are asked too, most credited first. Without it they are in the graph with their name, ID and roles, but without their own bands and teachers.

An album whose ID MusicBrainz has merged into another is followed to the new one. The link to the owned copy stays.

### Links added

All with origin `musicbrainz` or `wikidata`, and the MusicBrainz or Wikidata ID as reference.

- **Album → person, `contributor`**, with a role (`piano`, `bass clarinet`, `producer`, `recording engineer`, …) and the tracks concerned. One link per person and role, not one per track.
- **Album → work, `includes_work`**, with the tracks. A work is a tune: two albums playing *Stella by Starlight* share one node.
- **Work → person, `contributor`**, with role `composer`, `lyricist` or `arranger`.
- **Artist → artist:** `member_of` with dates, `taught_by`, `collaborated_with`. Other MusicBrainz links between artists (family, tribute, stage name) become `related_to` with MusicBrainz's own name as role.
- **Artist → artist, `influenced_by` and `taught_by`** from Wikidata.
- **Genres** MusicBrainz gives for the album and the artist, as `has_genre`.

Rules:

- Identity follows step 1. People in credits come with their MusicBrainz ID, so they join the existing artist of the same ID.
- An artist Wikidata names without a MusicBrainz ID is added by name, under the step 1 rule: attached to an existing artist only when exactly one bears that name.
- "Various Artists" is never an artist node and never linked.
- A recording engineer credited on 300 albums is a hub. Roles are kept exactly so that the radio and the views can ignore technical roles.

### Reported, not fixed

`linernodes enrich` ends with a short report:

- albums without a MusicBrainz ID, IDs MusicBrainz does not know, and IDs that are not MusicBrainz IDs at all (never asked);
- albums whose artist in beets is not the artist MusicBrainz gives for that release (4 known today);
- albums with no credit at all in MusicBrainz, which the owner could add there;
- kept answers that could not be read: they add no link, and stay kept.

### Contact

One setting, `services.contact`, is sent to MusicBrainz, Wikidata and ListenBrainz. It is `https://github.com/matias-ceau/LinerNodes` today. `listenbrainz.contact` is still read when `services.contact` is empty. Without any contact, `enrich` refuses to start and says which setting to fill.

### Behaviour

- `enrich` can be stopped at any time. What was answered is kept, and the next run continues.
- A second run asks only for what is missing.
- On a refusal (503 or 429) it waits as long as the service asks, or longer each time, and gives up on that item after a few tries. The item stays "to ask" and the run continues.
- An answer that is not valid JSON is not kept.
- `sync` applies the kept answers and says how many albums still wait for `enrich`. It makes no request to these two services.
- `knowledge import-release` keeps working and stores its answer in `lookups.db`, so a rebuild keeps it.

### Commands

```text
linernodes enrich                    ask for what is missing, then update the graph
linernodes enrich --credited         also ask about musicians found in the credits
linernodes enrich --limit 100        stop after 100 requests
linernodes enrich --refresh          ask again for what is already kept
linernodes enrich --status           what is kept, missing, not found; no request
linernodes knowledge related "Ron Carter" [--role bass]
```

## Edge cases

- The network drops in the middle of an answer: nothing is kept for that item.
- The same person credited under two spellings on one album: one node, by ID.
- A credit on the whole release and on each track: one link, tracks listed.
- A credit with qualifiers (`guest`, `solo`, `additional`): kept beside the role.
- An album present in beets twice (8 today): asked once.
- An album that leaves beets and the notes: its answer stays in `lookups.db`, its links leave `music.db`.
- A release with 200 tracks or a very large answer: accepted, no size limit below the service's own.
- The clock moves backwards: pacing still leaves one second between requests.

## Done when

On the owner's real data:

- every album with an ID is answered or listed as not found (850 on 2026-12-27);
- *Head Hunters* lists Bennie Maupin with `bass clarinet` and its tracks, origin `musicbrainz`;
- `knowledge related "Ron Carter"` lists the albums he plays on, with his role;
- two albums that share a standard are linked through its work;
- at least 280 `influenced_by` links come from Wikidata (291 measured);
- a second `enrich` makes no request;
- `database rebuild` with the network cut gives the same number of links as before;
- the four mis-tagged albums appear in the report;
- `ruff`, `pyright` and `pytest` pass. Tests make no network request and prove the one-second pacing with a fake clock.

## Order of work

1. Kept answers (`lookups.db`) and the paced, polite client.
2. Albums: credits, works, genres.
3. Artists: bands, teachers, collaborations.
4. Wikidata.
5. `enrich`, `sync` and `rebuild` together, the report.
6. Real-data run and documentation.

Work happens on `dev/enrichment`, with a commit at each green state.

## Left to the builder

Table and column names, whether the existing `musicbrainzngs` dependency or the standard library makes the requests, how Wikidata is queried, retry timing, batch sizes, how track lists are written on a link.
