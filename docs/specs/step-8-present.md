# SPEC: Step 8, the host on any playlist

Status: DONE, 2026-12-30.

## Why

The owner makes playlists by hand, or asks an agent for one. The host only knew the playlist the radio chose itself.

## What it does

- `linernodes radio present LINK` writes and records what the host says in a playlist of the owner on Spotify. The playlist is not changed.
- The app of the phone holds several playlists, each with its button and its host. `radio spotify` replaces its own only. `--stop` takes the host off one.
- When no voice could be made, nothing changes.

## Design

- **Wikidata says who is who.** It knows the artists by their page on Spotify, so nobody is taken for a namesake. An artist without a page is found by name only when nobody shares it. One question for each artist gives all their albums and songs.
- **The song has its own story.** Its article is given to the writer, beside those of the album and the artist. The French article is asked for too, and the longest one is told.
- **They speak where there is the most to tell**, and never between the two parts of one piece.
- **One program for all playlists.** Each track names its playlist, and an app of before still reads it. A track in two playlists is told apart by the one before it.
- What was never heard is said to be chosen by the listener: the history does not hold their whole life.
