# SPEC: Step 5, the host of the radio, and its memory

Status: IN PROGRESS, 2026-12-30.

## Why

The owner asked for a host who presents some tracks and albums aloud, and says what ties them (same label, a story, an anecdote), who can be told "not this one" or given advice, and who learns their tastes, while a share of the radio stays random and surprising.

## What it does

```text
linernodes radio navidrome --host [--every 4]
linernodes radio advise more|less|never|forget NAME [--kind artist|album|genre|host] [--days N]
linernodes radio advise host "Shorter, and no jokes"
linernodes radio taste [--json]
linernodes radio last [--json]
... [--surprise 20]     on every command that chooses
```

- `--host` puts short spoken pieces in the playlist: one to open, then one every 4 tracks or so, where there is something to tell. They are tracks like the others: they can be skipped.
- `advise` tells the radio what to play more, less or never, for good or for some days, and tells the host how to speak. The last word on a subject wins.
- `taste` shows what was said and what was learned. What is learned can be corrected with `advise`.
- `last` gives the last tracks played from Navidrome, phone included, so that "not this one" finds its track.
- The agent of the owner (Hermes, on Telegram) is who they talk to: it turns their words into these commands.
- A shared label is a new link between two tracks.

## Design

- **Learning.** A like, a heart, a ban or a skip counts for the artist and the genres of the track. What is learned multiplies the chances by 4 at most, or divides them by 4: it leans, it never closes. Advice multiplies or divides by 3, and `never` excludes.
- **Surprise.** One choice in five (`--surprise 20`) forgets the tastes and looks among what was hardly heard. `never` and bans still hold.
- **Material.** The host gets the credits, the label, the listens, and the Wikipedia articles of the album and artist, found through Wikidata by MusicBrainz ID and kept in `lookups.db`.
- **Writing.** `agy` (subscription of the owner), else a model on OpenRouter. A second pass removes what the material does not say. A piece with a number that is not in the material is dropped.
- **Voice.** OpenRouter, then ffmpeg for the loudness. The files are beside the playlist, without artist: Navidrome never scrobbles a track of an unknown artist.
- **Money.** The account is shared with a service in real use. The host spends at most 2 dollars a month (`host.month`), and nothing when less than 3 are left (`host.reserve`). What each piece cost is kept in `radio.db`.
- Without text, voice or money, the playlist is written without the host, and the error output says why.

## Must never happen

- An anecdote from the memory of the model.
- The credit of the account emptied.
- What the owner said, or what the host said, deleted.

## Not here

The host on Spotify (its policy forbids it) or on `radio play`.
