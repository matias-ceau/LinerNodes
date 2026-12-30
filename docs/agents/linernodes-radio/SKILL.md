---
name: linernodes-radio
description: Make playlists from the owner's own music and habits with the LinerNodes command, into Navidrome (phone, web page) or Spotify, explain why each track is there, and record likes and bans.
---

# LinerNodes radio

`linernodes radio` chooses music the owner owns or heard, each track following from the one before: a shared musician, tune, writer, band or genre. The command is installed. Every reason it gives comes from MusicBrainz credits or the listening history: repeat it as it is, and never invent another.

## Which command

| Asked for | Command |
| --- | --- |
| Music on the phone (Symfonium) or the Navidrome page | `linernodes radio navidrome --json` |
| Something calm, or lively | add `--mood calm` or `--mood lively` |
| Around an artist, an album or a title | add `--from "Herbie Hancock"` |
| One genre | add `--genre jazz` |
| Its own playlist, beside the usual ones | add `--name "Sunday"` |
| Music never heard, on Spotify | `linernodes radio spotify --discover 50 --json` |
| Ideas only, nothing written | `linernodes radio plan --tracks 10 --json` |
| What the computer is playing, and who plays on it | `linernodes radio now --json` |
| "I love this one" / "never again" | `linernodes radio like --track ID` / `ban --track ID` |

`linernodes radio play` plays aloud on the computer until it is stopped: only when asked to play there, and in the background.

## What to know

- With `--json`, the standard output is one object: `playlist` and `tracks`, each with `id`, `title`, `artist`, `album`, `year`, `why`, `about`, `genres`, `times_heard`, `owned`. Without `--json` it is text for a person. Logs are on the error output.
- A failure ends with a code other than 0, and one line that says what to do.
- Writing a playlist replaces the one of the same name. Navidrome shows it within a minute; the app of the phone, at its next synchronization.
- A track put in a playlist is not given again for 14 days: use `plan` to try things.
- `--discover` is for `spotify` only. Navidrome holds only what is owned.
- `like` and `ban` without `--track` are about what MPD plays now, and `ban` skips it.
