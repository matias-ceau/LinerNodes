# The identity of LinerNodes

## The idea

LinerNodes is the back of a record sleeve: the notes that say who played, for whom, and what else they made. So it looks like a sleeve printed in **two inks**, petrol and pink, and everything drawn on it is made of **linked nodes, each with the hole of a record**. At night the inks change places: petrol becomes the paper.

## The logo

![The logo](identity/logo.svg)

One shape: three nodes in one link, which makes the L of LinerNodes. [`logo.svg`](identity/logo.svg) is the icon, [`sign.svg`](identity/sign.svg) the sign alone, in any one colour.

- On its own the sign is always one flat colour, and its holes are real holes: Android keeps only the outline in the status bar.
- Leave one hole's width of air around it, at least. Smallest size: 16 px.
- Never turn it, outline it or give it a shadow.
- **Never a microphone, a wave or a red dot**, here or in a notification. The status bar must never look as if the phone were recording.

## The picture of a playlist

| | Shape | Ground | Sign |
|---|---|---|---|
| The owner's own files | a sleeve, square | petrol | pink |
| Spotify | a record, round | indigo | paper |

On it, one object, place or gesture that tells this playlist, drawn as the sign of an underground line: one thick line with round ends, two or three holes. The AI chooses it and draws its strokes; `radio/cover.py` gives them all the same width (8.5 on 100), size and place. There is no list to choose from. Never a note of music, a microphone or a letter.

Until it is drawn: three or four linked nodes on a grid of three by three, in an order that its name gives. `Sleeve.java` and `_picture` of `live.py` draw the same ones. No picture is fetched.

## Colours

| Role | Light | Dark |
|---|---|---|
| Paper | `#FFEAE1` | `#08282A` |
| Card | `#FFF7F3` | `#113A3C` |
| Ink, for text | `#0C3B3D` | `#FFEAE1` |
| Soft ink, for small text | `#3D6263` | `#B4CCC9` |
| Links between nodes | `#5C7F7F` | `#6F9594` |
| Strong, the one thing to press | `#0F4A4C` | `#FFEAE1` |
| Voice, the host | `#FFB59B` | `#FFB59B` |
| Sleeve | `#0F4A4C` | `#1D5F61` |
| Record, for what comes from Spotify | `#4A4590` | `#5D57A8` |

**A pink ground means the words of the host**, where a track is shown. On the home screen their line is a card like the others, on or off: a large pink card there looked like a fault. What they write in a talk has only a pink line on its left: a ground on each answer is heavy. Pink is never a button, a warning or a link.

Contrast (WCAG asks 4.5 for text, 3 for shapes):

| Pair | Light | Dark |
|---|---|---|
| Ink on paper | 10.6 | 13.4 |
| Ink on card | 11.6 | 10.7 |
| Soft ink on paper | 5.8 | 9.2 |
| Soft ink on card | 6.4 | 7.3 |
| Words on a strong button | 8.6 | 10.6 |
| Ink on the voice | 7.2 | 7.2 |
| Sign on a sleeve | 5.9 | 4.3 |
| Sign on a record | 7.1 | 5.3 |
| Links on paper | 3.8 | 4.8 |

The graph is drawn on the dark paper, with one colour for each kind of node. An album is a square, as a sleeve is, and a genre a diamond: colour never speaks alone. Albums and artists are larger, with the hole of a record, and always named. Who recommended an album is a yellow ring, `#F2C14E`.

| Album | Artist | Track | Genre | Label | Person |
|---|---|---|---|---|---|
| `#E8795A` | `#32A8A6` | `#176DC5` | `#46A614` | `#B62325` | `#BC7BE4` |

## Type

The fonts of the system: nothing to download, and every accent is there.

| Voice | Font | Used for |
|---|---|---|
| Narrow and bold | Roboto Condensed | titles, names of playlists, buttons: the back of a sleeve |
| Serif | Noto Serif | what is told about the music, by the host or under a title |
| Plain | Roboto | everything else |

Sizes: 30 for the title of a screen, 20 for a section, 18 for a name, 17 for what is told, 16 for text, 14 at least. In `sp`, so that they follow the choice of the owner. In a talk, 15 for all. The settings make the whole app smaller or larger, from 70 to 130 %. No capitals for whole words.

## Shapes and spacing

- **Square is a thing, round is a moment.** Sleeves, cards and buttons with words have corners of 4 dp, like cardboard. Nodes and the controls of the player are discs.
- Flat colour only: no shadow, no gradient.
- 20 dp at the edges, 24 to 28 between sections, 10 between cards, 16 inside a card. On a wide screen the column stops at 600 dp.
- Whatever is pressed is at least 48 dp high. A control without words has a description.
- What plays comes on a **thread**: a line, a node for each track, a pink one for the host, a record with its hole for now, an empty one for a track that is only proposed.

## Order of a screen

The home screen: one line for the host, the two stations as drawings with only what is on, then the playlists to go on with. The whole list, its filters and its order have their own tab.

Elsewhere: what plays, then the music, then what is hardly ever of use. A step of the first time comes on top while it has to be done, and disappears afterwards.

## The words

- French, « vous », with every accent and French quotation marks with their spaces.
- The host is **Verso**, the back of the sleeve, where the notes are. The app speaks of them by their name: « Parlera avant « Footprints » », « Parler à Verso ». They say « je » only in what they truly say: aloud, or in a talk. Never both on one screen for the same thing.
- A button says the act.
- What is on or off, as the host, is a switch beside its title, never a button whose word changes.
- When something fails, say what to do: « Tailscale est-il activé ? »
- No exclamation mark, no emoji, no technical word.

## Where it lives

- Android: `res/values`, `res/values-night`, and `Look.java`, whose helpers make every screen.
- Everything in Python: `src/linernodes/look.py`, for the page of the phone (`_PAGE` in `live.py`), the web interfaces and the terminal.

## What it looks like

The playlists and covers of these pictures are examples.

| | Light | Dark |
|---|---|---|
| The app | ![The app, light](identity/app-light.png) | ![The app, dark](identity/app-dark.png) |
| A playlist, and the graph | ![The page of a playlist](identity/page-light.png) | ![The graph](identity/graph.png) |
| Talking | ![About a playlist, on its page](identity/page-talk.png) | ![About what plays](identity/talk-dark.png) |
| Making one, by hand | ![Titles found while typing](identity/create-light.png) | |
| The settings | ![The settings of the host](identity/settings-light.png) | |
| The player | ![The player, light](identity/player-light.png) | ![The player, dark](identity/player-dark.png) |

![The icon on the home screen, and at 48, 24 and 16 points](identity/icon.png)
