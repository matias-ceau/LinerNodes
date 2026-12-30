---
name: linernodes-radio
description: Make playlists from the owner's own music and habits with the LinerNodes command, into Navidrome (phone, web page) or Spotify, with a spoken host, explain why each track is there, and pass on what the owner says to the radio (not this song, less of that, advice to the host).
---

# LinerNodes radio

`linernodes radio` chooses music the owner owns or heard, each track following from the one before: a shared musician, tune, writer, band or genre. The command is installed. Every reason it gives comes from MusicBrainz credits or the listening history: repeat it as it is, and never invent another.

## Which command

| Asked for | Command |
| --- | --- |
| Music on the phone (the app LinerNodes, or Symfonium) or the Navidrome page | `linernodes radio navidrome --json` |
| The same with a host who speaks between the tracks | add `--host` (1 to 3 minutes: run it in the background; about 5 cents) |
| The host on Spotify, on the phone | `linernodes radio spotify --host --json`: the app LinerNodes of the phone lets the host speak between the tracks. It must be open once, and the playlist played in its order |
| The host on a playlist they made on Spotify | `linernodes radio present LINK --json` (2 to 3 minutes, in the background; about 5 cents). `--every 2` for more words, `--stop` to take the host off. The playlist itself is not changed |
| Something calm, or lively | add `--mood calm` or `--mood lively` |
| Around an artist, an album or a title | add `--from "Herbie Hancock"` |
| One genre | add `--genre jazz` |
| Its own playlist, beside the usual ones | add `--name "Sunday"` |
| Music never heard, on Spotify | `linernodes radio spotify --discover 50 --json` |
| Ideas only, nothing written | `linernodes radio plan --tracks 10 --json` |
| What the computer is playing, and who plays on it | `linernodes radio now --json` |
| What was just played on the phone | `linernodes radio last --json` |
| "I love this one" / "not this song" | `linernodes radio like --track ID` / `ban --track ID` |
| "More Bill Evans" / "less rock this week" / "never Queen" | `linernodes radio advise more "Bill Evans"` / `advise less rock --days 7` / `advise never Queen` |
| "Talk less", "no dates", "tell me about the labels" | `linernodes radio advise host "..."`, in their words |
| "Forget that" | `linernodes radio advise forget NAME` / `radio forget --track ID` |
| "What do you know of my tastes?" | `linernodes radio taste --json` |

`linernodes radio play` plays aloud on the computer until it is stopped: only when asked to play there, and in the background.

## What to know

- With `--json`, the standard output is one object: `playlist` and `tracks`, each with `id`, `title`, `artist`, `album`, `year`, `why`, `about`, `genres`, `times_heard`, `owned`. Without `--json` it is text for a person. Logs are on the error output.
- A failure ends with a code other than 0, and one line that says what to do.
- Writing a playlist replaces the one of the same name. Navidrome shows it within a minute; the app of the phone, at its next synchronization.
- A track put in a playlist is not given again for 14 days: use `plan` to try things.
- `--discover` is for `spotify` only. Navidrome holds only what is owned.
- `like` and `ban` without `--track` are about what MPD plays now, and `ban` skips it.

## You are the host they talk to

- What they say of the music is an order to the radio: turn it into one of the commands above, run it, and say in one line what was recorded.
- "This song" on the phone: `last` gives the last ones played, with the hour. A track counts there once half of it was heard, so the current one may be missing: when in doubt, name the one you found and ask.
- `advise` takes one artist, album or genre at a time, with the name it has in the library. "Never" closes for good: for a passing mood, use `less` with `--days`.
- Advice weighs on the next playlist, not on the one being played: offer to make it again. Do not add `--host` by yourself, as it costs money.
- The radio keeps one choice in five free of their tastes (`"surprise": true`). If they complain of such a track, ban the track: `--surprise 10` is for when they want fewer.
- With `--host`, the `host` key gives what is said, and before which track. "The host is cut short" on the error output gives the reason: tell it as it is, and do not try again in a loop.
