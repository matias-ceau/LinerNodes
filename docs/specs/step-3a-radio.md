# SPEC: Step 3a, a radio that walks the graph

Status: DONE, 2026-12-29. Written under the owner's go-ahead for step 3 and their standing one to work on where their input is not needed. Nothing here spends money, opens an account or sends anything outside.

## Why

The graph says who plays on what, who wrote it, who taught whom, and what the owner heard. The radio is what it was built for: music that follows from the music before, and says why.

## Goals

1. `linernodes radio play` plays the owned tracks one after the other, without end. Each follows from the one before by a link of the graph, and the link is said in words.
2. It mixes what the owner knows, old favourites included, with what they own and never heard, in a proportion they choose.
3. It learns: a like, a ban and a skip change what comes next, and are kept for good.
4. The same choices can be written as a playlist, for a phone.

## Non-goals (later steps)

- Music that is not owned (Spotify, YouTube). No request of any kind is made.
- Text written by an AI, a voice, moods asked in words, the hour of the day.
- Sending the radio's plays to ListenBrainz.

## Must never happen

- A track the owner put in the player's queue removed, or their player settings changed.
- A like, a ban or a play deleted, by a command or by `database rebuild`.
- A reason that is not in the graph.
- A playlist written over a file the radio did not write.
- `music.db`, `history.db`, `lookups.db` or the notes changed by the radio.

## Design

### What can be played

The tracks of the library whose file is in the music folder (`mpd.music_dir`, or the folder of beets when that one holds none of them), from 1 to 15 minutes long (`--longest` in minutes). One recording owned twice counts once. A track is **known** when it was heard at least 3 times, **new** otherwise.

### What follows a track

| Kind | Weight | The link |
|---|---|---|
| tune | 4 | another recording of the same work |
| musician | 6 | somebody plays or sings on both, by track; technical roles do not count |
| tie | 4 | one artist was in the other's band, taught or influenced them, or both share a band or a member |
| writer | 2 | the same person wrote both tunes |
| genre | 3 | two genres in common (one when the track has only one); the rarer, the likelier; within 12 years when possible |

1. Known or new is drawn first, new with the probability `--explore` (40 % by default).
2. Then the kind of link, by weight, among those that lead somewhere; then through whom, or which tune or genre; then the track. So a genre with 2,000 tracks does not drown a shared bass player.
   Half of the time a link other than a genre is preferred, even to a track of the other sort: what the owner hears most often has the fewest credits.
3. When nothing of the wanted sort is linked, the other sort is taken; when nothing is linked at all, a favourite.

Among tracks, the weight is: for a known one, how often it was heard (logarithm), three times that when it was heard at least 5 times and not for 180 days; for a new one, 1. It is divided by 10 when heard in the last 3 days; tripled by a like; halved by each skip. A ban leaves the track out.

Never chosen: a recording or a title of the same artist already chosen in this run, one the radio played in the last 14 days (unless nothing else is left), an artist of the last 5 tracks.

The first track is a favourite, or with `--from NAME` a track of the artist, album or title of that name (whatever case and accents). `--genre NAME` keeps to albums of that genre. `--seed N` makes the choices repeatable.

### What is said

- The title, artist, album and year.
- Why it follows: `Ron Carter plays double bass on both.`, `The same tune, "Footprints".`, `Miles Davis influenced Herbie Hancock.`
- What the owner did with it: `Heard 12 times, last in March 2024.`, `On your shelf, never heard.`
- Who else plays on it, 4 names at most.

### Playing

Through the MPD that `mpd.host` and `mpd.port` name (the owner's own, `localhost:6600`): the radio does not start one. Its first track is added after the owner's queue; the next one is always queued ahead, right after the current one, so that nothing is cut. Tracks it played leave the queue, but for the last one. MPD's own `next` works: any client, a phone included, can skip. The radio removes only tracks it added.

- A track left before its half was skipped, unless leaving it ended the radio.
- When something else is played or the player is stopped, the radio ends. Ctrl-C or closing the terminal ends it too: the current track plays on, the one queued ahead is removed.
- `random` or `single` on in MPD: the radio says so and does not start, as these are the owner's settings.
- A file MPD does not have is passed over; after 20 in a row the radio stops and advises `mpc update`.

### Commands

```text
linernodes radio play [--from NAME] [--genre NAME] [--explore 0-100] [--longest MIN] [--seed N]
linernodes radio plan [--tracks 10] [same options]            what it would play, and why; plays nothing
linernodes radio playlist FILE [--tracks 40] [same options]   the same as an M3U playlist
linernodes radio now        what is playing, and what is known of it
linernodes radio like       remember that the current track is liked
linernodes radio ban        never again, and go to the next one
linernodes radio forget     take back a like or a ban of the current track
```

A playlist inside the music folder names its files relatively, so that Navidrome and any other machine can read it; elsewhere, by their full path. It starts with `#EXTM3U` and `#LINERNODES-RADIO`: a file without that mark is never written over.

### What is kept

`radio.db`, beside `history.db`: it can never be rebuilt, tables are only added to, and deleting is refused by the database. `plays` (when, which recording, why, for how long, skipped or not) and `opinions` (the last one counts). Tracks are known by their MusicBrainz recording, or their path without one, as the numbers of `music.db` change at each rebuild.

## Done when

Tests, ruff and pyright are clean; on the real library a plan of 200 tracks repeats nothing, names a reason for each, and takes a few seconds; the radio has played, skipped and ended against a real MPD of its own, without sound.
