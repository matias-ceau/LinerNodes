"""Find on Spotify a chosen track that was never heard."""

from __future__ import annotations

from collections.abc import Iterable

from ..text import normalize_name, normalize_title
from .shelf import SHORTEST, Track
from .spotify import Found, Spotify
from .spotify_shelf import SpotifyShelf

SAME_LENGTH = 10  # seconds


class Locator:
    def __init__(
        self, spotify: Spotify, shelf: SpotifyShelf, known: Iterable[str]
    ) -> None:
        """`known` are the tracks that would not be new: liked, or given before."""
        self.spotify, self.shelf = spotify, shelf
        self.known = shelf.uris | set(known)

    def __call__(self, track: Track) -> bool:
        """Complete the track with where it is on Spotify. False when it is not there."""
        # A track without a single artist ID is searched under the name it carries.
        artist = next(iter(track.artists), "")
        name = self.shelf.graph.names.get(artist, track.artist)
        for found in self.spotify.search(name, track.title):
            if found.uri in self.known or not self._by(found, artist, name):
                continue
            if not track.title:
                if not SHORTEST <= found.seconds <= self.shelf.longest:
                    continue
                track.title, track.album = found.title, found.album
                track.year, track.seconds = found.year, found.seconds
                track.recording = found.uri
            elif (
                normalize_title(found.title) != normalize_title(track.title)
                or abs(found.seconds - track.seconds) > SAME_LENGTH
            ):
                continue
            track.uri = found.uri
            self.known.add(found.uri)
            return True
        return False

    def _by(self, found: Found, artist: str, name: str) -> bool:
        page = self.shelf.spotify_ids.get(artist)
        if page:
            return bool(found.artists) and found.artists[0][0] == page
        names = {name, *self.shelf.graph.known.get(artist, ())}
        wanted = set(map(normalize_name, names))
        return any(normalize_name(said) in wanted for _, said in found.artists[:1])
