# SPEC: Step 3b, the radio on Spotify

Status: DONE, 2026-12-30. The owner asked for it after step 3a.

## Why

Most of what the owner listens to is on Spotify, and not owned. Measured on 2026-12-29: 7,717 heard recordings carry their Spotify track ID (ListenBrainz keeps it), 6,369 of them not owned, 1,895 of these heard 3 times or more. So the tracks to play are known exactly, without any search.

## What it does

`linernodes radio spotify` writes one playlist, `LinerNodes radio`, on the owner's account: the choices of the radio, among all they heard on Spotify. It is replaced at each run, and is played wherever they listen, the phone included.

It is a playlist, and not tracks played between the owned files, because Spotify's developer policy forbids to run its tracks together with other audio.

```text
linernodes radio login --client-id ID       the address to open to give access
linernodes radio login ADDRESS              the address the browser ends on
linernodes radio spotify [--tracks 40] [--new] [options of `plan`]
linernodes radio plan --spotify             the same choices, written nowhere; needs no login
```

## Design

- **The tracks.** Every recording of the history with a Spotify ID, from 1 to `--longest` minutes. An owned one is the track of the library, with its credits. Another takes its artists, release and recording from ListenBrainz's match; its place on the release from the MusicBrainz answer already kept, and by it who plays, which tune and who wrote it; its genres from the album, else from the artist; its year from the release group. Nothing is asked of MusicBrainz.
- **The links, weights and rules** are those of step 3a. All this music was heard at least once: "new" means heard once or twice. What is only heard counts here, for links and reasons, and still not for the notes nor for `radio play`.
- **What was already given.** `radio.db` gains `offered`: what each playlist held, which is not given again for 14 days.
- **Likes.** The newest 1,000 of the owner's Liked Songs count as likes: a heart on the phone is enough. A ban still wins.
- **Who can see it.** The playlist is asked to be private, but Spotify accepts this without following it (seen on 2026-12-30, at the creation and with a later change). So its real state is read after each run, and the command says when anyone with the link can open it. The owner makes it private in the Spotify app, once.
- **Access.** The owner's own Spotify app, by the PKCE flow, without its secret. Two rights only: change private playlists, read Liked Songs. The tokens are in `spotify.json` beside `radio.db`, readable by the owner alone. Spotify ends an access after 180 days: the command then says to log in again.

## Must never happen

- A playlist the radio did not create read or changed; the playlist made public.
- A token shown, logged, or sent anywhere but to `accounts.spotify.com` (refresh) and `api.spotify.com` (access).
- `offered` filled when the playlist could not be written.
- What `radio play` chooses, or the notes, changed by music that is only heard.

## Not here

Music never heard, playing or skipping from the command line, reasons shown on the phone.
