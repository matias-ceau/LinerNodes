# SPEC — Navidrome (Subsonic) source & remote playback

Status: ON HOLD. Playback will be decided with the radio (step 3, see `docs/specs/step-1-foundations.md`).

## Context

- The owner's main music library lives on the machine `kirves` and is served by **Navidrome** (already running, set up for the Symfonium Android app, used in the car).
- Navidrome is reachable two ways:
  - over **Tailscale** directly on `kirves` (default Navidrome port 4533, to be confirmed);
  - publicly at `https://navidrome.matias-ceau.fr` (VPS + nginx reverse proxy).
- LinerNodes currently has **no Navidrome/Subsonic support**. Playback is MPD only (`src/linernodes/backend/player/mpd_controller.py`), and sources are local files / cloud / S3 stubs under `src/linernodes/sources/`.
- Mopidy is NOT part of this design. It was considered (via `mopidy-subidy`) and rejected: Navidrome speaks the Subsonic API and MPD can play plain HTTP stream URLs, so a thin client is enough. Mopidy is also blocked on the Arch side (`extra` ships `4.0.0a2`, newer AUR extensions require `>=4.0.0`).

## Goals

1. Use the Navidrome server on `kirves` as the **primary** music source for LinerNodes.
2. Keep local files (`~/music`) as an **offline backup** source.
3. Play Navidrome tracks through the existing MPD backend by queueing signed stream URLs.
4. Feed Navidrome metadata (artists, albums, tracks, MusicBrainz IDs when present) into the knowledge graph like any other source.

## Proposed behavior (user-visible)

- New source type `navidrome` registered in `source_manager`, configured in the LinerNodes config (`ConfigManager`):
  - `url_primary` (Tailscale address, e.g. `http://kirves:4533`)
  - `url_fallback` (public URL)
  - `username`
  - credentials: see open question 2
- Server selection: try `url_primary` first with a short timeout, fall back to `url_fallback`. Selected URL is logged.
- CLI (names indicative):
  - `linernodes source navidrome sync` — import artists/albums/tracks into the graph DB.
  - `linernodes source navidrome status` — ping + which URL is used.
  - `linernodes play <album|track>` — if the item comes from Navidrome, queue its stream URL in MPD; if local, queue the file path as today.
- Offline behavior: if no Navidrome URL is reachable, playback of Navidrome-only items fails with a clear error; items also present locally (matched by MusicBrainz ID or artist/album/title) are played from `~/music`.

## Technical notes

- Subsonic/OpenSubsonic API, `/rest/*` endpoints: `ping`, `getArtists`, `getArtist`, `getAlbum`, `getAlbumList2`, `search3`, `stream`, `getCoverArt`.
- Auth: token + salt (`u`, `t=md5(password+salt)`, `s`, `v`, `c`, `f=json`). Never send the plain password.
- HTTP via stdlib `http.client` / `urllib` only (no new third-party dependency); tests mock `http.client`, no real network.
- Stream URLs embed the token and salt. They must be generated at queue time, never stored in the DB or in cached playlists. Store only the Navidrome track id.
- Playback: `MpdController.add_to_playlist()` already accepts a URI string; MPD must be built with HTTP input support (to verify at runtime).
- Add the new source behind the existing source abstraction; do not change the knowledge graph schema except an optional `navidrome_id` external-id field per track/album.

## Edge cases

- Tailscale down / `kirves` asleep: fallback URL, then clear error.
- Self-signed or expired TLS on the public URL: fail closed, no `verify=False`.
- Credentials leaking into logs or markdown cards: redact `t`, `s` and `p` query params in logs.
- Token auth rejected by the server: report a configuration error, not a network error.
- Large libraries: paginate `getAlbumList2` (`size`/`offset`).
- Same album present both locally and on Navidrome: one graph node, two playable locations.

## Non-goals

- No Mopidy dependency or integration.
- No transcoding management, no scrobbling, no playlist write-back to Navidrome in v1.
- No replacement of Symfonium or the Navidrome server setup.
- No change to the existing local-files import.

## Open questions (to answer before implementation)

1. Which address first: Tailscale (`http://kirves:4533`), public URL, or only one of them?
2. Where do credentials live: Proton Pass via `pass-cli` (preferred) or the LinerNodes config file?
3. Playback: queue stream URLs in the local MPD only, or also allow launching `mpv` directly?
4. Should the sync be on demand only, or also periodic (systemd user timer)?

## Tracks once approved

- Track A (tests): failing tests from this spec only (mock `http.client`).
- Track B (logic): `sources/navidrome_source.py`, config keys, CLI commands, MPD URI queueing.
- Track C (audit): README / CLAUDE.md / type hints / callers.
