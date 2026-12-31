# SPEC: Step 9, talk to the radio

Status: DONE, 2026-12-31.

## Why

The owner could like, ban and advise, and the next playlist would change. They want to steer the playlist that plays, question why it is made so, agree with it or take it apart, and ask for something precise: in the app, or through an agent (Hermes).

## What it does

- `linernodes radio talk "TEXT"`: say anything about a playlist on Spotify. The radio answers from what it knows, and does what is asked. The app of the phone has the same, in a screen and in the notification.
- `linernodes radio show [LINK] --json`: the playlist as it is, numbered, with why each track follows the one before and what the host says of it, and the track that plays.
- `linernodes radio do ACTIONS`: the same actions as JSON, without any AI between, for an agent that already understood.

| Action | What it does |
| --- | --- |
| `remove`, `move`, `add`, `order` | change the playlist on Spotify |
| `like`, `ban` | the opinion of a track; `ban` also takes it off |
| `judge` | `good` or `bad`, about the passage from one track to the next, or the whole playlist |
| `advise`, `host` | the lasting advice, as `radio advise` |
| `queue` | play a track right after this one, without changing the playlist |
| `make` | make the radio's own playlist again, from an artist, a genre, a mood |
| `create` | a new playlist with the tracks named, presented by the host |
| `undo` | put back the playlist as it was before the last change |
| `know` | learn for good: names of one person (`same`), a tie of two artists, the true genres of one, or a `note` |
| `forget` | take back something learned |
| `retell` | correct the reason of a passage, and have the host say it again |
| `speak`, `silence` | the host comes into this playlist, or says nothing more there |
| `set` | how often and how long the host speaks, their tone, name, voice and language; never what they may cost |

## Design

- **The AI only chooses among the actions.** What it answers is checked: a track number that does not exist, or an unknown action, is refused and said so. A track to add must be found on Spotify.
- **The host knows more than the playlist.** They get the library and the listens in short, a sheet on each name they were told, and may ask for more sheets before they answer (at most 3 rounds). A sheet holds the graph around a name, the listens, the article and the owner's own words, never who recommended an album. They use what they know of music as well, and say when they are not sure.
- **The host decides.** A criticism is repaired at once, not discussed: everything can be undone.
- **What the owner teaches comes before every source.** It is kept in `radio.db`, makes links and genres like the rest, and is given to who writes the pieces. The pieces themselves still say only what their material holds.
- **Every change can be undone**: the order before each change is kept in `radio.db`.
- **A changed playlist keeps its dates**: tracks are taken off, put in and moved one by one, never all written again. A playlist that holds podcasts or files is left alone, as their places cannot be told.
- **A comment follows its track, a link does not.** On Spotify, what the host says has two voices. The comment is about the track alone: it goes with it when the order changes, is said in shuffle as well, and is shared with the other playlists (at most two are paid for, then only links are). The link ties two tracks, or opens a playlist, and is said just before the comment only when the track before is the right one. Among several comments, the app says the one of the playlist first, then the one not heard for the longest.
- **The host follows.** In the owner's own files, and for what was made before, one piece holds both: where the order changed, it is dropped at once and a new one is made in the background, under the limit of the month. Changes made by hand in Spotify are followed at the next word.
- **A verdict teaches.** A passage judged bad is never made again, and its reason is not told. The kinds of links judged good come more often, the others less, between half and twice.
- **What was asked of the host outlives a restart.** It is noted in `radio.db` before it begins, each piece goes into the playlist as soon as it is made, and the service goes on with what is missing when it starts. The app says when pieces are on their way, or could not be made.
- What was asked, answered, judged and changed is never deleted.

## Since

The playlists of the owner's own files are changed in place too: see [step 11](step-11-playlists.md).
