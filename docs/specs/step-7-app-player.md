# SPEC: Step 7, the radio's own files in the app

Status: DONE, 2026-12-30.

## Why

The owner has one app for the host on Spotify. Their own files needed another one, through Navidrome. Both now play from the same screen.

## What it does

- A button opens the playlist in Spotify, in the app and on the page of the radio.
- The app lists the playlists that `linernodes radio navidrome` wrote, and plays them itself, the host included. Lock screen, headphones and Bluetooth work, as with any player.
- "J'aime" and "Plus jamais" go to the store of the radio. So does each track heard, with its skips: they teach the tastes, as those of `radio play` do.

## Design

- **The M3U files are the only source.** `radio serve` reads them at each request: there is nothing else to keep in step, and Navidrome still plays them.
- **Only what they name can be asked for.** A sound has an ID, never a path.
- **The owner's files, untouched.** FLAC, MP3 and AAC reach the phone byte for byte. What Android cannot read (ALAC, APE, WavPack, AIFF) becomes FLAC, with no loss, kept in `~/.cache/linernodes/sounds` while a playlist names it. Nothing is ever made lighter.
- **Three tracks ahead.** They are on the phone before their turn. What is said or heard without network waits there, and goes home later.
- A banned track stays in the playlist until the next one is written: the app passes over it.

## Not here

Browsing the whole library: the apps for Navidrome do it.
