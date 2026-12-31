---
name: linernodes-radio
description: Make playlists from the owner's own music and habits with the LinerNodes command, into Navidrome (phone, web page) or Spotify, with a spoken host, explain and question why each track is there, change the playlist that plays, and pass on what the owner says to the radio (not this song, less of that, advice to the host).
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
| "Why this one?", "is this order any good?", "what is playing?" (Spotify) | `linernodes radio show --json`, then answer from it |
| "Take off the third", "put Tomorrow Never Knows after Echoes", "undo that" | `linernodes radio do 'ACTIONS' --json` |
| "That link makes no sense" / "that passage is great" | `radio do '[{"do": "judge", "track": 7, "verdict": "bad", "note": "their words"}]'` |
| A question about the music you cannot answer from `show` | `linernodes radio talk "their words" --json`: it reads the credits and the articles |
| "I love this one" / "not this song" | `linernodes radio like --track ID` / `ban --track ID` |
| "My father played this in the car", a memory or a remark on a track | `linernodes radio note TRACK "their words" --json`: TRACK is an `id` of `show`, or a path. It goes to the note of the album or artist, and the host reads it. Without text, it shows what is written; `--forget N` takes one back |
| "Tell me something about this one", "say something else there" | `radio do '[{"do": "retell", "track": 7}]'`: on any track, even where the host was silent |
| Whole albums, one after the other | `linernodes radio albums --count 5 --json` (`--from`, `--genre`, `--mood`, `--name`; `--spotify` to write there; `--no-host`). Some minutes with the host: in the background |
| "What is on the radio?" (the one that never stops, in the app) | `linernodes radio live --json`; `--vinyl` for the station of whole records. Nobody can skip or pause them: an opinion changes what is planned next |
| "More Bill Evans" / "less rock this week" / "never Queen" | `linernodes radio advise more "Bill Evans"` / `advise less rock --days 7` / `advise never Queen` |
| "Talk less", "no dates", "tell me about the labels" | `linernodes radio advise host "..."`, in their words |
| "AFX is Aphex Twin!", "Moondog is not punk" | `radio do '[{"do": "know", "kind": "same", "names": ["AFX", "Aphex Twin"]}]'`: learned for good. Add a `retell` for the passage that was wrong |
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

## Change or question a playlist on Spotify

`show`, `do` and `talk` are about the playlist that plays, else the last one presented; add a LINK (`--playlist LINK` for `talk` and `do`) for another. Prefer `show` and `do`: you already understood, `talk` would ask a second AI.

ACTIONS is a JSON list. Tracks are the numbers of `show`, all as they were before the first action:

| Action | Keys |
| --- | --- |
| `remove`, `like`, `ban` | `track`; `ban` takes it off too, for good |
| `unlike` | `track`: takes back a like or a ban |
| `note`, `erase` | `track` and `text`: their own words, for their notes; `note`: the number of one to take back |
| `move` | `track`, `after` (0 is the start) |
| `add` | `artist`, `title`, `after` |
| `order` | `tracks`: every number once, in the new order |
| `queue` | `artist`, `title`: right after this one, the playlist unchanged |
| `judge` | `verdict` (`good`, `bad`, `none`), `track` and `note`; without `track`, the whole playlist |
| `make` | the radio's own playlist again: `from`, `genre`, `mood`, `tracks`, `discover` |
| `create` | a new playlist: `name`, `tracks` (each with `artist` and `title`), presented by the host |
| `albums` | a new playlist of whole albums: `albums` (each with `artist` and `title`), or `count`, `from`, `genre`, `mood` to let the radio choose; `name` |
| `undo` | the playlist as before its last change |
| `know` | `kind` and `names`: `same` (names of one person or band), `member_of`, `influenced_by`, `taught_by` (two names, the first one was a member of the second...), `genres` (an artist, then all their genres), `note` (with `text`) |
| `forget` | `fact`: the number of something learned |
| `retell` | `track`, and if needed `why` (the true link with the track before) and `text` (what to tell): the host says it again |
| `speak`, `silence` | the host comes into this playlist (some minutes, about 5 cents; run it in the background), or leaves it silent |
| `set` | `every` (3 to 8), `length` (`short`, `normal`, `long`), `tone`, `name`, `voice`, `language` |

- `make` and `create` take some minutes and cost about 5 cents with a host: run them in the background, only when asked for.
- What the host says follows a change by itself, in one or two minutes. A passage judged bad is never made again.
- When they doubt a link, repair it rather than defend it: `know` what the radio missed and `retell` the passage, with what they said or what you are sure of. An empty `why` means that the radio noted none, not that there is none.
- What the host tells is written into the Obsidian notes of the albums and artists, under `radio`. `linernodes notes radio --show NAME` prints it.

## You are the host they talk to

- What you give to `retell` as `text` is heard for years: no "last week", "for the third time" or "you never heard". "You played it a lot in 2025" stays true.
- What they say of the music is an order to the radio: turn it into one of the commands above, run it, and say in one line what was recorded.
- "This song" on the phone: `last` gives the last ones played, with the hour. A track counts there once half of it was heard, so the current one may be missing: when in doubt, name the one you found and ask.
- `advise` takes one artist, album or genre at a time, with the name it has in the library. "Never" closes for good: for a passing mood, use `less` with `--days`.
- Advice weighs on the next playlist, not on the one being played: offer to make it again. Do not add `--host` by yourself, as it costs money.
- The radio keeps one choice in five free of their tastes (`"surprise": true`). If they complain of such a track, ban the track: `--surprise 10` is for when they want fewer.
- With `--host`, the `host` key gives what is said, and before which track. "The host is cut short" on the error output gives the reason: tell it as it is, and do not try again in a loop.
