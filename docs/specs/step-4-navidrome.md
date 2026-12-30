# SPEC: Step 4, the radio in Navidrome, and for an agent

Status: DONE, 2026-12-30.

## Why

The owner listens on the phone with Symfonium, and on the computer with the page of Navidrome. On the computer, their agent (Hermes) is the one who will run LinerNodes. So the radio must be where they listen, and its commands readable by a program.

Measured on 2026-12-30: Navidrome and MPD serve the same 10,251 files. Navidrome imports the `.m3u` files of its playlists folder every minute, without any password. 129 of its 134 plays are already in ListenBrainz: they are not counted again.

This replaces `navidrome-playback.md`: Navidrome is where the radio goes, not a source to import.

## What it does

```text
linernodes radio navidrome [--tracks 40] [--name NAME] [options of `plan`]
linernodes radio plan|playlist|navidrome|spotify|now --json
linernodes radio like|ban|forget [--track ID]
```

- `navidrome` writes one playlist per name, replaced at each run: "LinerNodes radio", "LinerNodes radio, calm"... The apps get it within a minute, or at their next synchronization.
- From the phone: a heart, 4 or 5 stars mean "more often"; one star means "never again". They are read at each run, for every command of the radio.
- `--json` prints one object, and nothing else, on the standard output. Each track has an `id`, which `like`, `ban` and `forget` take: also for a track that is not playing, or only on Spotify.

## Design

- **Settings.** `navidrome.playlists`: the playlists folder, as this machine sees it. `navidrome.music`: the music folder, as Navidrome sees it. `navidrome.database`: its database, for the hearts; without it they are not read.
- The database is opened read-only. When it cannot be read, the radio says so on the error output, and goes on without the hearts.
- What was given is not given again for 14 days, as for Spotify.
- An opinion given to LinerNodes and one given in Navidrome: the ban wins.

## Must never happen

- A playlist the radio did not write replaced.
- Anything written in Navidrome's database.

## Not here

The reasons shown in the app: an imported playlist carries none. A regular run: the agent has its own schedule.
