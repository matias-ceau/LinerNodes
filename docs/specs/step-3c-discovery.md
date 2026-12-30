# SPEC: Step 3c, music never heard

Status: DONE, 2026-12-30. The owner asked to go on after step 3b.

## Why

`linernodes radio spotify` only gave what was heard at least once. What is already kept says much more. Measured on 2026-12-30: 22,880 tracks never heard are on the 2,649 releases whose credits are kept, and about 600 artists never heard play on the owner's music or are tied to its artists, with their exact Spotify ID.

## What it does

`linernodes radio spotify --discover 25` (the default): about one track in four was never heard. It follows from the one before by the same links as the others, and says so: "Never heard." or "Never heard, nor anything else by them." `--discover 0` gives the playlist of step 3b.

## Design

- **Tracks of known releases.** From the kept MusicBrainz answers, with their players, tunes, writers and genres. One is left out when its recording, or its title by the same artist, is in the history, whatever the service it was heard on.
- **Artists never heard.** Those whose kept MusicBrainz answer names their Spotify page, and of whom no listen exists. Each gives one track at most per playlist.
- **From the choice to Spotify.** Only a chosen track is searched for. A track of a release must have the same title, the same artist (by Spotify ID when it is known, else by name) and the same length within 10 seconds. An artist gives the first track Spotify answers of which they are the main artist, by ID. Without a match another choice is made, up to 6 times; then the playlist goes on with music that was heard.
- **Links before kinships.** A shared musician, band, tune or writer is preferred to a shared genre.
- **Nothing is kept of what Spotify answers**, but the tracks given (`offered`), as before. What is then listened to comes back through ListenBrainz, and is no longer new.

## Must never happen

- A track given as never heard that is in the history or in the Liked Songs.
- A namesake taken for the artist whose Spotify ID is known.
- `radio play`, `radio plan` or the notes changed.

## Not here

Artists without a kept Spotify ID, `radio plan` with music never heard (it needs no access), moods.
