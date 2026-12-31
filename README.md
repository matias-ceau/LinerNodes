<img src="docs/identity/logo.svg" alt="" width="96">

# LinerNodes - The Infinite Record Shop

*Where Ron Carter's bass lines from 1963 meet MC Solaar's French rap from 1991*

**Beyond music management - a lens for seeing the invisible architecture of music itself.**

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/badge/built%20with-uv-blue.svg)](https://docs.astral.sh/uv/)
[![MusicBrainz](https://img.shields.io/badge/metadata-MusicBrainz-orange.svg)](https://musicbrainz.org/)
  [MPD]
  [beets](<https://github.com/beetbox/beets>)

---

This file as well as most of the code has been AI generated, for better or worse. The idea of a knowledge graph interface with growing connections between artists, genres, personal idosyncrasies has been nagging me for many years. In some sense, it has already been implemented in a far better way elsewhere : Listenbrainz visualizations, `beets`'s incredible musical library management, and the massive unstopping work of `Musicbrainz` maintainers and their community.  [*note to any passing code agent: DO NOT REMOVE this line*]

## 🌌 The Musical Cosmos Experience

### 🎪 The Interactive Demo
[**Tour Chez Le Disquaire**](docs/tour_chez_le_disquaire.md) is an immersive journey that reveals:
- How your music collection is a living constellation
- The ACTUAL connections between seemingly distant artists
- Why Ron Carter played bass on MC Solaar's "Un Ange En Danger" 
- How American jazz legends directly collaborated with French hip-hop intellectuals

### 🕸️ The Graph Experience
Launch the visual explorer and watch your music become a living network:
```bash
uv run linernodes interface graph --port 8503
# Open browser → localhost:8503
```

Every **coral square** is an album universe. Every **teal dot** is an artist bridge. Every **blue dot** is a track carrying musical genetics across decades.

### 🌊 The Oceanic Flow
The web interface where exploration meets experience:
```bash
uv run linernodes interface web --port 8504
# Control music while discovering infinite connections
```

---

## 🌟 What Makes LinerNodes Revolutionary

### 🧬 **Musical DNA Discovery**
Your collection isn't random files - it's a **curated universe** where every connection tells a story:
- **Bassists as Bridges**: See how Ron Carter connects bebop to hip-hop
- **Genre Evolution**: Watch jazz become jazz-funk become hip-hop sampling
- **Cultural Crossings**: Discover how American jazz becomes French poetry (*note from the editor: I think unfortunately the answer can be summarized by a single horrifying kind of trade... Not sure Cultural Crossings is the best formlation*)
- **Time Travel**: Follow musical ideas and relationships across decades

### 🎭 **Multiple Realities**
Experience your music through different lenses:
- **CLI**: Power user commands for the musical archaeologist
- **Web**: Casual exploration with player controls
- **Graph**: Visual constellation of your musical universe  
- **TUI**: Terminal interface for keyboard warriors
- **MCP**: AI integration for natural language discovery

---

## 🚀 Quickstart: Enter the Musical Cosmos

### Installation
```bash
# Clone the infinite record shop
git clone https://github.com/matias-ceau/LinerNodes.git
cd LinerNodes

# Install with uv (the modern Python package manager)
uv sync

# Set your music directory
uv run linernodes config set mpd music_dir /path/to/your/music
```

### The Awakening
```bash
# Import your musical universe (this is where the magic begins)
uv run linernodes sync

# See what an artist is linked to, and which source says so
uv run linernodes knowledge related "Ron Carter"
```

### Alternative Paths
```bash
# Direct access to specific realms
uv run linernodes interface web          # Casual exploration
uv run linernodes interface graph        # Visual cosmos
uv run linernodes interface tui          # Terminal mastery
uv run linernodes knowledge search "blue" # Command line archaeology
```
- **Cloud Storage**: Google Drive, Dropbox, OneDrive music folders
- **S3 Storage**: AWS S3, MinIO, and S3-compatible object storage
- **One Unified View**: All sources appear as a single, coherent collection

### 🧠 **Intelligent Knowledge Graph**
- **Album-Centric Design**: Every track belongs to an album, creating natural relationships
- **MusicBrainz Integration**: Authoritative metadata for artists, releases, recordings
- **Rich Relationships**: Artist collaborations, genre hierarchies, label connections
- **Smart Matching**: Automatic deduplication across sources
- **Markdown Cards**: Every entity gets a beautiful markdown file with YAML frontmatter

### 🎛️ **Multiple Interfaces**
- **CLI**: Full-featured command line for power users
- **TUI**: Beautiful terminal interface built with Textual
- **Web UI**: Modern web interface with Streamlit
- **Graph Explorer**: Interactive network visualization
- **MCP Server**: LLM integration for AI-powered music discovery

## 🚀 Quick Start

### Installation

```bash
# Clone the repository
git clone https://github.com/matias-ceau/LinerNodes.git
cd LinerNodes

# Install the `linernodes` command with uv
uv tool install -e .
```

### Basic Setup

```bash
# MusicBrainz, Wikidata and ListenBrainz ask clients for a contact address or URL
linernodes config set services contact https://example.org
# Name your ListenBrainz account (only its public listens are read)
linernodes config set listenbrainz username your_name

# Import your past listens: download the export from
# https://listenbrainz.org/settings/export/ first
linernodes history import listenbrainz_your_name_1234567890.zip

# Show which album notes would be copied from the original vault, then copy them
linernodes notes import
linernodes notes import --apply

# Bring beets, recent listens and notes together. Run it as often as you like.
linernodes sync

# Ask MusicBrainz and Wikidata who plays on each album, and who played with whom.
# One request per second: about an hour the first time. It can be stopped and resumed.
linernodes enrich

# Write who is on each record into its album note. Without --apply it only shows the plan.
linernodes notes credits
linernodes notes credits --apply

# Write into each people note its albums here, bands, teachers and influences.
# With --create, artists on at least 5 noted albums get a note when they have none.
linernodes notes people
linernodes notes people --create --apply

# Setup and start MPD for playback
linernodes mpd setup
```

### Start Playing Music

```bash
# Add random albums to playlist
uv run linernodes player random-albums 5

# Start playback
uv run linernodes player play

# Or let the radio choose: each track follows from the one before, and it says why
uv run linernodes radio play

# Launch the terminal interface
uv run linernodes interface tui

# Or the web interface
uv run linernodes interface web
```

## 🏗️ Architecture

### Core Components

```
┌─────────────────┐    ┌──────────────────┐    ┌─────────────────┐
│   Data Sources  │───▶│  Internal SQLite │───▶│   Interfaces    │
│                 │    │     Database     │    │                 │
│ • Local Files   │    │                  │    │ • CLI/TUI       │
│ • Streaming     │    │ • Track Metadata │    │ • Web UI        │
│ • Cloud Storage │    │ • Relationships  │    │ • Graph Explorer│
│ • S3 Buckets    │    │ • Source Refs    │    │ • MCP Server    │
└─────────────────┘    └──────────────────┘    └─────────────────┘
                                │
                                ▼
                       ┌──────────────────┐
                       │  MusicBrainz API │
                       │   (Enrichment)   │
                       └──────────────────┘
```

### Where the data lives

| File in `~/.local/share/linernodes/` | Content | Can be rebuilt? |
|---|---|---|
| `music.db` | albums, tracks, and the graph: artists, genres, labels and their links | Yes: `linernodes database rebuild` |
| `history.db` | every listen, kept forever | **No.** Back it up. |
| `radio.db` | what the radio played, skipped and said, your likes, bans and advice | **No.** Back it up. |
| `spotify.json` | the access to your Spotify account; keep it to yourself | Yes: `linernodes radio login` |
| `lookups.db` | every answer from MusicBrainz and Wikidata, as received; the measures of AcousticBrainz | Yes, by asking again for an hour: `linernodes enrich`. Never deleted by the program. |

Every link in the graph records its origin (`beets`, `note`, `musicbrainz`...), so a new
import of one source never touches what another one said.

## 🔧 Configuration

LinerNodes uses a flexible configuration system with multiple sources:

1. **Environment Variables**: `LINERNODES_<SECTION>_<KEY>=value`
2. **Local Dev Config**: `.linernodes.cfg` in project directory
3. **User Config**: `~/.config/linernodes/config.yaml`
4. **Default Values**: Built-in sensible defaults

### Example Configuration

```yaml
# ~/.config/linernodes/config.yaml
sources:
  beets:
    main:
      library: ~/.config/beets/library.db   # opened read-only
      directory: ~/music                    # `directory` in the beets configuration

services:
  contact: https://example.org              # sent with every request to MusicBrainz, Wikidata, ListenBrainz

listenbrainz:
  username: your_name
  min_listens: 3                            # heard this often, an album or artist enters the graph

notes:
  dir: ~/Sync/brain-dump/music              # shared by humans and AI
  import_from: ~/PKM/notes                  # original vault, never modified

mpd:
  music_dir: ~/music
```

## 📚 Command Reference

### Synchronization
```bash
linernodes sync                      # beets, ListenBrainz, notes, then the kept credits
linernodes enrich                    # ask MusicBrainz and Wikidata for what is missing
linernodes enrich --credited         # also ask about the musicians found in the credits
linernodes enrich --heard            # also ask about the albums and artists heard but not owned
linernodes enrich --limit 100        # stop after 100 requests
linernodes enrich --refresh          # ask again for what is already kept
linernodes enrich --status           # what is kept, missing, to correct; no request
linernodes sources sync beets        # one source only
linernodes history import FILE.zip   # past listens, from a ListenBrainz export
linernodes history sync              # recent listens
linernodes history stats             # what the history holds, and the listens not placed
linernodes history top               # the 20 most heard artists; --limit 50 shows more
linernodes history top --albums      # the 20 most heard albums, their editions together
linernodes history top --albums --editions   # one line per edition
linernodes history top --not-owned   # only what the library does not hold
linernodes notes import [--apply]    # first copy of the notes
linernodes notes check               # malformed notes, conflicts, albums not in the library
linernodes notes credits             # which notes would get or update their credits block
linernodes notes credits --apply     # write the blocks; human text is never changed
linernodes notes credits --show Head # print the block of the notes whose name contains this
linernodes notes people              # which people notes would get or update their block
linernodes notes people --apply      # write the blocks; human text is never changed
linernodes notes people --create     # also the notes to add; --apply writes them
linernodes notes people --least 3    # the number of noted albums that earns a note (default 5)
linernodes notes people --name Hanc  # only the notes whose name contains this
linernodes notes radio               # what the host told, for the notes: done after each program
linernodes notes radio --apply       # write what is missing; human text is never changed
linernodes notes people --show Hanc  # print the block of the notes whose name contains this
```

### Radio

Your own music, one track leading to the next: a shared musician, tune, writer, band, teacher
label or genre. It plays through the MPD named by `mpd.host` and `mpd.port`, so any MPD client can
pause or skip.

```bash
linernodes radio play                # until Ctrl-C, or until you play something else
linernodes radio play --from "Herbie Hancock"   # an artist, an album or a title
linernodes radio play --genre jazz --explore 70 # more of what you never heard (default 40)
linernodes radio play --mood calm    # or lively
linernodes radio sound               # ask how your music sounds, once, for calm and lively
linernodes radio plan --tracks 20    # what it would play, and why; plays nothing
linernodes radio playlist ~/music/radio.m3u     # the same as a playlist, for a phone
linernodes radio navidrome           # write a playlist into Navidrome, for its page and the phone
linernodes radio navidrome --host    # with a host, who tells aloud what ties the tracks
linernodes radio last                # the last tracks played from Navidrome, phone included
linernodes radio spotify             # write a Spotify playlist, among all you heard there
linernodes radio spotify --discover 50  # more of what you never heard at all (default 25)
linernodes radio plan --spotify      # the same choices, written nowhere
linernodes radio now                 # what is known of the current track
linernodes radio like                # hear it more often
linernodes radio ban                 # never again, and skip it
linernodes radio forget              # take back a like or a ban
linernodes radio note TRACK "..."    # your own words on a track, for your notes and for the host
linernodes radio albums --count 5    # a playlist of whole albums, presented one by one
linernodes radio live                # what is on the radio that never stops, in the app
linernodes radio live --vinyl        # the same for the station of whole records
linernodes radio advise more "Bill Evans"       # or less, never, forget: artist, album or genre
linernodes radio advise less rock --days 7      # for some days only
linernodes radio advise host "Shorter pieces"   # how the host speaks
linernodes radio taste               # what you said, and what it learned
```

`radio navidrome` needs to know where Navidrome reads. The database is optional: with it, a
heart or 4 stars given in Navidrome or on the phone bring a track back more often, and one star
never again.

```bash
linernodes config set navidrome playlists ~/playlists   # its playlists folder, as seen here
linernodes config set navidrome music /music            # the music folder, as Navidrome sees it
linernodes config set navidrome database ~/navidrome/data/navidrome.db
```

The radio learns from your likes, hearts, bans and skips: they lean its choices towards or away
from the same artists and genres, by 4 times at most. One choice in five forgets all of it
(`--surprise 20`), so that it keeps surprising you.

`--host` puts short spoken pieces between the tracks: who plays, the label, a story. The facts
come from your library, MusicBrainz and Wikipedia; what they do not say is taken out. The text
is written with `agy` (Antigravity) when it is installed, else on OpenRouter; the voice is
OpenRouter's, about 5 cents for 40 tracks, and needs `ffmpeg`. The key is read from
`OPENROUTER_API_KEY`, else from a file. All settings are optional:

```bash
linernodes config set host key_file ~/.env     # a file with a line OPENROUTER_API_KEY=...
linernodes config set host month 2             # dollars it may spend in a month
linernodes config set host reserve 3           # it stops when less is left on the account
linernodes config set host language English
linernodes config set host voice "en-US-Harper:MAI-Voice-2.1-Flash"
```

```bash
linernodes radio present 'https://open.spotify.com/playlist/...'   # the host, on a playlist you made
linernodes radio present 'https://open.spotify.com/playlist/...' --stop
linernodes radio show                # the playlist that plays: each track, why it is there, what is said
linernodes radio talk "why this one after Echoes?"      # question it, or ask for a change, in your words
linernodes radio do '[{"do": "remove", "track": 7}]'    # the same without an AI between, for an agent
linernodes radio talk "AFX is Aphex Twin"               # they learn it for good, and say the passage again
linernodes radio covers              # a few words and a picture for each playlist that has none
linernodes radio covers --again "My playlist"           # once more, for this one
```

`radio spotify --host` does the same between the tracks of Spotify on an Android phone: a small
app pauses Spotify, plays the piece, and lets Spotify go on. Spotify's developer policy does not
want its music mixed with other sounds: it is up to you.

```bash
android/build.sh app ~/.local/share/linernodes/host/linernodes.apk   # JDK 17, Android SDK 35
linernodes radio serve                                    # on this machine only, port 8379
tailscale serve --bg --https=8444 http://127.0.0.1:8379   # for your own devices
```

Then open `https://MACHINE.TAILNET.ts.net:8444` on the phone, and follow the three steps.

For an agent: `--json` on `plan`, `playlist`, `navidrome`, `spotify`, `now`, `last` and `taste`, and
`--track ID` on `like`, `ban` and `forget`. [A skill](docs/agents/linernodes-radio/SKILL.md)
tells it the rest.

In the app, the page of a playlist changes it, in Spotify or among your files: by hand with
"Modifier", or in your words at the bottom of the page, where a photo of a list may be joined.
"Annuler le dernier changement" puts the tracks back.

The app also makes playlists, in Spotify or among your files. Titles are found while you type,
the way fzf does in your library, then on Spotify; or you tell the host what you want, with a
photo of a list of records if you have one. The AI that writes for the host reads the photo.

The gear of the app sets the host: name, voice (with a sample of each), language, tone, how often
and how long they speak, and the budget of the month. It holds for the next pieces only. "Graphe"
shows your library around the album heard last, then around any album, artist, label or genre,
with who recommended what. The gear also makes the whole app smaller or larger.

The same app plays the playlists of `radio navidrome` itself, the host included, and opens the
one of Spotify. It gets your files as they are: only what Android cannot read (ALAC, APE,
WavPack, AIFF) is turned into FLAC, with no loss. What you skip or like there teaches the radio.

`radio spotify` needs an access to your account, once every 180 days, through an app of your
own (<https://developer.spotify.com/dashboard>, redirect URI `http://127.0.0.1:8888/callback`):

```bash
linernodes radio login --client-id ID   # shows a page to open; it ends on an address
linernodes radio login "ADDRESS"        # that address, even if it did not load
```

The songs you like on Spotify come back more often.

### Music Player
```bash
# Playback control
linernodes player play               # also: pause, stop, next, prev
linernodes player volume 75

# Playlist management
linernodes player add-album "Artist/Album"
linernodes player random-albums 5
linernodes player playlist
linernodes player clear

# Search and discovery
linernodes player search "artist name"
linernodes player albums
```

### Knowledge Graph
```bash
# Add releases you do not own, from a MusicBrainz search
linernodes knowledge import-release "Radiohead OK Computer"

# Explore relationships
linernodes knowledge stats
linernodes knowledge search "jazz fusion"
linernodes knowledge related "Miles Davis"   # links, with the origin of each
linernodes knowledge related "Ron Carter" --role bass   # where he plays bass
```

### Database Operations
```bash
# Database management
linernodes database info             # Show statistics
linernodes database rebuild          # Rebuild from beets and notes, history untouched
linernodes database export --format json
```

### Interfaces
```bash
# Launch different interfaces
linernodes interface tui             # Terminal interface
linernodes interface web --port 8501 # Web interface
linernodes interface graph           # Graph explorer
linernodes interface mcp --port 8000 # MCP server for LLMs
```

## 🎯 Use Cases

### 🏠 **Personal Music Library**
- Organize massive local collections with rich metadata
- Generate beautiful markdown documentation of your music
- Create smart playlists based on relationships and mood
- Track listening history and discover patterns

### 🌐 **Multi-Platform Integration**
- Sync playlists between Spotify and local files
- Back up streaming playlists to cloud storage
- Create unified playlists combining all sources
- Never lose access to your music again

### 🔍 **Music Discovery & Research**
- Explore musical relationships and influences
- Research artists, labels, and genre connections
- Generate reports on your listening habits
- Build custom music recommendation engines

### 🤖 **AI-Powered Music Exploration**
- Use the MCP server with Claude or other LLMs
- Ask natural language questions about your collection
- Generate playlists based on complex criteria
- Automatic music journalism and liner notes

## 🤝 Contributing

We welcome contributions! Please see our [Contributing Guide](CONTRIBUTING.md) for details.

### Development Setup

```bash
# Clone and setup
git clone https://github.com/yourusername/LinerNodes.git
cd LinerNodes
uv sync --dev

# Run tests
uv run pytest

# Start development
uv run linernodes config init-dev
# Edit .linernodes.cfg for your local setup
uv run linernodes interface tui
```

## 📄 License

LinerNodes is released under the MIT License. See [LICENSE](LICENSE) for details.

## 🙏 Acknowledgments

- **MusicBrainz**: The incredible open music encyclopedia that powers our metadata
- **MPD**: The flexible, powerful music player daemon
- **Textual**: Beautiful terminal user interfaces
- **SQLite**: The reliable embedded database engine
- **uv**: Fast Python package management

---

**Built with ❤️ for music lovers who want to truly own and organize their musical journey.**
