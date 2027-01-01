# Step 12: opinions that count, notes, albums, a radio that never stops, the car

## What the owner sees

- **A like does something, and shows it.** The heart is full in the lists, the player, the notification and the car, and says what it changes. The same press takes it back. It holds for the song: liked on Spotify, it counts for the file at home too.
- **Notes on a track**: a few words, from its line in a playlist or from the player. They go to the note of the album, else of the artist, in Markdown, under "mes notes". The host reads them before speaking of the track. They can be changed and taken back.
- **What the host says is under its track**, in the pink of the host, folded to two lines. Unfolded, it can be heard again, or renewed. Where the host is silent, one press asks for a word.
- **What the host says stays true.** "You played it a lot in 2025", never "last week", "for the third time" or "you never heard it". A sentence that breaks this is left out before it is recorded.
- **Playlists of whole albums.** Three tracks in a row or more from the same album make one object: played, moved, taken off as a whole. Two arrows go from album to album, in the player, the notification and the car. The host speaks at the opening of each album only. "Albums" in the Créer screen lets the radio choose them, "+ Album" adds one that was looked for.
- **Radio en continu**, made of the owner's files, joined in the middle of a track, as a radio.
- **In the car**, LinerNodes is one of the music apps of Android Auto, with the playlists, the albums, the live radio, what comes next, and the voice search.

## Design

- **An opinion was lost** when the track had not been given by the radio itself: half of those of the presented playlists. `/say` now looks in the program and the library, and answers 400 for what it does not know, instead of accepting all.
- **The live radio is a list of hours, not a process.** `aired` keeps each track with the hour it begins. Nothing runs while nobody listens: the tracks that would have played meanwhile are chosen when somebody asks. A listener who skips or pauses moves the clock (`POST /live`; no longer since step 13). The host is recorded for the next tracks only once somebody listens, and one time.
- **Remarks are never deleted**: taken back, they are only marked.
- **Albums are not a kind of playlist**, they are seen in any of them from the order of its tracks. Two whole albums at least make the arrows appear.
- **The player is a `MediaBrowserService`.** Only Android, its car, assistant and watch, and apps signed with our key may browse it.
- **The next sound is opened before the end of the current one**, so that an album has no holes. Three tracks are fetched ahead, ten on a network that is not metered: the first half hour of a drive is on the phone before it leaves.
- **Without network** the player goes on with what is on the phone, else it waits and starts again by itself, where it was.
- `android/fake-car` does what Android Auto does, for tests on an emulator.
- In a real car, Android did not tell that a track was over, and its clock went on for minutes, in silence. So the player looks at the clock itself: past the end of a track it goes on, and it writes in the journal of the service where the sound went.

## Not here

Going from album to album in Spotify asks its own service to move, which needs Premium and Spotify open. The app is not in the Play Store: Android Auto shows it only once "Unknown sources" is on in its developer settings.
