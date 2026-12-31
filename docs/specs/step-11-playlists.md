# SPEC: Step 11, one list of playlists, and a host with a name

Status: approved, all steps are done.

![The first drawing of the screens: creation by hand, creation by talk, page, settings](step-11-playlists.png)

## Why

The owner wants one list for the playlists of Spotify and of their own files, told apart at a glance, each with a picture that says what it is, a few words, and a page where it is read, changed and discussed. The host needs a name, and their settings a place.

## What it does

### The list

- One list for all. **What the owner owns is a square sleeve, petrol. What comes from Spotify is a round record, indigo**: "square is a thing, round is a moment", as the identity says. The source is also written ("Spotify", "Vos fichiers"). No logo nor green of Spotify.
- A row: picture, name, source and number of tracks, an arrow, a play button. The arrow unfolds the summary in place: one or two sentences, why it exists and its mood. The rest of the row opens its page. Play plays, as a press on the row does today.
- Filter: all, Spotify, own files. Sort: last changed (default), created, last played, name, length. The phone remembers both.

- As the list may be long, the card of the host moves above it, in a few lines.
- Three places at the bottom of the app: Playlists, Créer, Graphe. Each appears when it is of use.

### The pictures

- **No bank of pictures: each playlist gets a drawing of its own.** The AI that writes the summary finds the one object, place or gesture that tells the playlist (a volcano for Pompeii, a palm tree for Bahia, a steering wheel for cold wave at night) and draws it in strokes.
- **The code holds the style, not the AI.** `radio/cover.py` takes only lines and curves, then gives every drawing the same width of line, size, place, colours and holes. It knows the ideas already taken, so that two playlists do not look the same.
- Without an answer, or with one that cannot be drawn, the sleeve of today, made from the name, stays.
- The owner may ask for another one: `radio covers --again NAME`, later on the page.

### The page of a playlist

- Picture, name, play, and a longer description: why it exists, how it goes from one end to the other, what ties it. It is written from the tracks and their known links only, like the pieces of the host.
- The tracks on their thread, with the host between them. A press on a track unfolds why it is there.
- "Modifier" changes it by hand, on the screen where a playlist is made: take off, move, add while typing, rename. Nothing changes before "Enregistrer", which gives the whole list at once. It is refused when the playlist changed meanwhile, elsewhere.
- The talk with the radio about this playlist is at the bottom of the page, and unfolds over it. What is asked there is done at once. It takes a photo or a file, as when making a playlist. `TalkActivity` stays for what plays now, whatever the playlist.
- A track, once unfolded, has "Ça tient" and "Ça ne tient pas" for its passage, "En parler", "Retirer" and, in the owner's files, "Écouter à partir d'ici".
- "Annuler le dernier changement" puts back the tracks and their order, whether they were changed by hand or by talk. It leaves the name.
- When a track is to be replaced and what replaces it is not found, it stays.

### The host

- They have a name, **Verso**: the back of the sleeve, where the notes are. It is shown everywhere "l'animateur" is, given to the writer so that they may say it, and can be changed.
- "Essayer la voix" leaves the main screen for a small link in the settings.

### Making a playlist

One playlist being made, and two ways to fill it, under the same list of tracks. A switch goes from one to the other, and nothing is lost. When the phone lies on its side, the list is on the left.

- **Ajouter**: a field that suggests while one types. The library is searched as fzf does: letters in their order, words in any order, from the title, the artist or the album, without accents; "spknoevl" finds Speak No Evil. What was heard on Spotify is searched with it, at once. After a third of a second without a letter, Spotify itself is asked, which forgives wrong letters, and its results come below. A suggestion says where the track is, with the square and the round. One press adds it, or the key of the keyboard for the first one. Tracks are dragged by their handle, or moved and taken off from their menu: a drag is never the only way.
- **Demander**: the talk of step 9, about this playlist. What it adds comes with an empty node until the owner keeps it, and says where it comes from.
- **Joindre**: a photo, a picture, a PDF or a text file, for instance the list of a shop or of a magazine. The phone makes a photo smaller. The radio has it read by the writer, matches each line to a real track, and tells those it did not find. The file is read once and not kept. It counts in the budget. It is chosen in the picker of Android, or taken with the camera app, which need no permission. The writer is an AI outside of the house: the picture goes there.
- It goes to Spotify, or to the owner's files. The choice may change: tracks that are not there turn grey, and nothing is lost.
- A playlist being made is kept on the phone until it is saved or thrown away. It is saved with the host or without: their pieces come some minutes after. In the owner's files it is a new M3U, and never takes the place of another.

### The graph

- The notes of the library in space: a finger turns them, two bring them nearer, a press chooses one and lights its links. A card at the bottom tells the note and leads to the next ones.
- **Albums and artists have the place of honour**: larger, with the hole of a record, always named. People, genres and labels are smaller, and named when they are near what is chosen. The legend shows and hides each kind.
- The radio gives the library a part at a time, 60 notes at most, as thousands at once are a cloud and not a map. It begins around the album heard last. "Centrer ici" goes on from a note, a search goes anywhere, and Back returns.
- It is read from `music.db`, where the owner's notes are already imported, and an album says when it is "Dans vos notes". Who recommended it is there too, as a ring: the graph is for the owner only. An AI is not told: "En faire une playlist" from a friend names the albums, not them.
- **The notes of the phone come first.** When the owner chose their folder (`music`, or one that holds it), the app reads them there, without any network: all once, then only those that changed. It only reads, with the picker of Android and no permission on the rest. The rules are those of the radio, the listens apart. Without that folder, or when it is gone, the radio gives the graph as before.
- From a note: the playlists it is in, and "En faire une playlist", which opens the talk with the wish written.
- Without the radio, the last part seen is shown; without a link to a radio, an example.

### The settings

Behind a gear at the top of the main screen.

| Setting | Notes |
| --- | --- |
| Voice | a short list, each with a sample to hear; for the next pieces only |
| Name of the host | |
| How often they speak | every 3 to 8 tracks |
| Length of a piece | short, normal, long |
| Tone | free text, of one or two sentences |
| Budget of the month | with what is spent |
| Language | of the host |
| Size of the app | from 70 to 130 %, words and pictures together; on this phone |
| This phone | the radio it is linked to, the access to the player, try the voice |

## Design

- **Nothing already recorded is made again.** A new voice, name or tone holds for the next pieces.
- **Summary, description and picture are made once**, in one call, and again only when a third of the tracks changed. They count in the budget. The service makes the missing ones by itself, whoever made the playlist: the ones that exist get theirs when it starts.
- **The radio keeps it all** in `radio.db`: texts, picture, dates. The date of creation of a playlist that exists already is the oldest one known.
- **Settings are a closed list**, each value checked by the radio, written in its configuration: `GET` and `POST /settings`, with the same protection as `/say`. No key nor path can be read or changed.
- **The sample of a voice is paid once**, when it is first asked for, then kept. It counts in the budget.
- **A voice speaks one language.** When the language changes, the first voice of the new one takes over.
- **Own files are changed in their M3U**, which stays the only source. They get `remove`, `move`, `add` (from the library only) and `undo`, which step 9 left out. A piece of the host that no longer holds goes, as on Spotify. It is put aside, not deleted, and comes back with an undo. A playlist with files that are missing is not written.
- An older app still reads the program and `radios.json`: fields are added, none changes.

## Order of the work

1. Done: the list, its two identities, sort and filter; the page, to read; the graph, as an example.
2. Done: summaries, descriptions, pictures.
3. Done: changes and talk in the page of a playlist, for Spotify and for the owner's own files.
4. Done: making a playlist, by hand and by talk, with files.
5. Done: the settings of the host, their name, the samples of voices.
6. Done: the graph of the real library.

## Not here

Pictures made by an image AI, several hosts, changing what was already recorded.
