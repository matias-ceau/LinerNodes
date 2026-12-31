# SPEC: Step 11, one list of playlists, and a host with a name

Status: DRAFT, waits for the approval of the owner.

![A drawing of the three screens](step-11-playlists.png)

## Why

The owner wants one list for the playlists of Spotify and of their own files, told apart at a glance, each with a picture that says what it is, a few words, and a page where it is read, changed and discussed. The host needs a name, and their settings a place.

## What it does

### The list

- One list for all. **What the owner owns is a square sleeve, petrol. What comes from Spotify is a round record, indigo**: "square is a thing, round is a moment", as the identity says. The source is also written ("Spotify", "Vos fichiers"). No logo nor green of Spotify.
- A row: picture, name, source and number of tracks, an arrow, a play button. The arrow unfolds the summary in place: one or two sentences, why it exists and its mood. The rest of the row opens its page. Play plays, as a press on the row does today.
- Filter: all, Spotify, own files. Sort: last changed (default), created, last played, name, length. The phone remembers both.

- As the list may be long, the card of the host moves above it, on two lines.

### The pictures

- About 24 motifs drawn once in the style of the logo: thick links, holes, two flat colours. Instruments (double bass, piano, trumpet, guitar, drums, voice, machine), moments (moon, sun, rain, fire), places (wave, road, town, mountain), ideas (family tree, spiral, bridge, heart, dance).
- The AI that writes the summary chooses the motif from that closed list. It never draws. Without an answer, the sleeve of today, made from the name, stays.
- The owner may choose another motif on the page.

### The page of a playlist

- Picture, name, play, and a longer description: why it exists, how it goes from one end to the other, what ties it. It is written from the tracks and their known links only, like the pieces of the host.
- The tracks on their thread, with the host between them. A press on a track unfolds why it is there.
- "Modifier": take off, move up or down, add by artist and title, rename. "Annuler" puts back the last change.
- Under it, the talk with the radio about this playlist, as a thread of messages with the field at the bottom. It is the talk of step 9: `TalkActivity` becomes a part of this page. "Ça tient" and "Ça ne tient pas" go into the unfolded track.

### The host

- They have a name, **Verso** if the owner agrees: the back of the sleeve, where the notes are. It is shown everywhere "l'animateur" is, given to the writer so that they may say it, and can be changed.
- "Essayer la voix" leaves the main screen for a small link in the settings.

### The settings

Behind a gear at the top of the main screen.

| Setting | Notes |
| --- | --- |
| Voice | a short list, each with a sample to hear; for the next pieces only |
| Name of the host | |
| How often they speak | every 3 to 8 tracks |
| Length of a piece | short, normal, long |
| Tone | free text, as `radio advise host` |
| Budget of the month | with what is spent |
| Language | of the host |
| This phone | the radio it is linked to, the access to the player, try the voice |

## Design

- **Nothing already recorded is made again.** A new voice, name or tone holds for the next pieces.
- **Summary, description and motif are made once**, in one call with the program, and again only when a third of the tracks changed. They count in the budget. The playlists that exist get theirs once.
- **The radio keeps it all** in `radio.db`: texts, motif, dates. The date of creation of a playlist that exists already is the oldest one known.
- **Settings are a closed list**, each value checked by the radio, written in its configuration: `GET` and `POST /settings`, with the same protection as `/say`. No key nor path can be read or changed.
- **Own files are changed in their M3U**, which stays the only source. They get `remove`, `move`, `add` (from the library only) and `undo`, which step 9 left out. A piece of the host that no longer holds goes, as on Spotify.
- An older app still reads the program and `radios.json`: fields are added, none changes.

## Order of the work

1. The list, its two identities, sort and filter, the settings of the phone.
2. Summaries, descriptions, motifs.
3. The page with its edition and its talk.
4. Changes to the owner's own files.
5. The settings of the host, the name, the samples of voices.

## Not here

Browsing the library, pictures made by an image AI, several hosts, changing what was already recorded.
