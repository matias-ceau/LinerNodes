"""MCP server exposing playback tools to AI clients."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ..backend.player.mpd_controller import MpdController
from ..config.config_manager import ConfigManager

_TOOLS: list[Callable[..., Any]] = []


def tool[F: Callable[..., Any]](function: F) -> F:
    """Mark a function as an MCP tool while keeping it directly callable."""
    _TOOLS.append(function)
    return function


def create_server() -> Any:
    from fastmcp import FastMCP  # slow import, only needed by the server

    server = FastMCP("LinerNodes")
    for function in _TOOLS:
        server.tool(function)
    return server


def create_app() -> Any:
    """Return the ASGI application served by `linernodes interface mcp`."""
    return create_server().http_app()


class TrackInfo(BaseModel):
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    duration: str | None = None
    file: str | None = None


class PlayerStatus(BaseModel):
    state: str  # "play", "pause", "stop"
    volume: int | None = None
    current_track: TrackInfo | None = None
    position: str | None = None


@tool
def get_player_status() -> PlayerStatus:
    """Get current MPD player status using LinerNodes controller"""
    try:
        controller = MpdController()
        current_song = controller.get_current_song()

        if not current_song:
            return PlayerStatus(state="stop")

        track = TrackInfo(
            title=current_song.get("title"),
            artist=current_song.get("artist"),
            album=current_song.get("album"),
            duration=current_song.get("time"),
            file=current_song.get("file"),
        )

        # Get player state from MPD status
        status = controller.client.status()
        state = status.get("state", "stop")
        volume = int(status.get("volume", 0))
        position = status.get("time", "0:00")

        return PlayerStatus(
            state=state, volume=volume, current_track=track, position=position
        )

    except Exception:
        return PlayerStatus(state="error")


@tool
def player_play() -> str:
    """Start or resume playback"""
    try:
        controller = MpdController()
        controller.play()
        return "Playback started"
    except Exception as e:
        return f"Error: {e}"


@tool
def player_pause() -> str:
    """Pause playback"""
    try:
        controller = MpdController()
        controller.pause()
        return "Playback paused"
    except Exception as e:
        return f"Error: {e}"


@tool
def player_stop() -> str:
    """Stop playback"""
    try:
        controller = MpdController()
        controller.client.stop()
        return "Playback stopped"
    except Exception as e:
        return f"Error: {e}"


@tool
def player_next() -> str:
    """Skip to next track"""
    try:
        controller = MpdController()
        controller.client.next()
        return "Skipped to next track"
    except Exception as e:
        return f"Error: {e}"


@tool
def player_previous() -> str:
    """Skip to previous track"""
    try:
        controller = MpdController()
        controller.client.previous()
        return "Skipped to previous track"
    except Exception as e:
        return f"Error: {e}"


@tool
def set_volume(volume: int) -> str:
    """Set playback volume (0-100)"""
    if not 0 <= volume <= 100:
        return "Volume must be between 0 and 100"

    try:
        controller = MpdController()
        controller.client.setvol(volume)
        return f"Volume set to {volume}%"
    except Exception as e:
        return f"Error: {e}"


@tool
def update_database() -> str:
    """Update the MPD music database"""
    try:
        controller = MpdController()
        controller.client.update()
        return "Database update initiated"
    except Exception as e:
        return f"Error: {e}"


@tool
def get_playlist() -> list[str]:
    """Get current playlist"""
    try:
        controller = MpdController()
        playlist = controller.client.playlistinfo()
        return [
            f"{song.get('title', 'Unknown')} - {song.get('artist', 'Unknown')}"
            for song in playlist
        ]
    except Exception:
        return []


@tool
def search_music(query: str, search_type: str = "any") -> list[str]:
    """Search music library. search_type can be: title, artist, album, filename, any"""
    try:
        controller = MpdController()
        results = controller.client.search(search_type, query)
        return [
            f"{song.get('title', 'Unknown')} - {song.get('artist', 'Unknown')} ({song.get('file', '')})"
            for song in results[:50]
        ]  # Limit to first 50 results
    except Exception:
        return []


@tool
def add_to_queue(file_path: str) -> str:
    """Add a track to the current queue"""
    try:
        controller = MpdController()
        controller.add_to_playlist(file_path)  # type: ignore
        return f"Added {file_path} to queue"
    except Exception as e:
        return f"Error: {e}"


@tool
def clear_queue() -> str:
    """Clear the current queue"""
    try:
        controller = MpdController()
        controller.clear_playlist()  # type: ignore
        return "Queue cleared"
    except Exception as e:
        return f"Error: {e}"


@tool
def get_music_library_info() -> dict:
    """Get information about the music library location and status"""
    config = ConfigManager()
    music_dir = config.get("mpd", "music_dir", "~/music")
    music_path = Path(music_dir).expanduser()

    return {
        "music_directory": str(music_path),
        "exists": music_path.exists(),
        "is_directory": music_path.is_dir() if music_path.exists() else False,
        "file_count": len(list(music_path.rglob("*.mp3")))
        + len(list(music_path.rglob("*.flac")))
        + len(list(music_path.rglob("*.ogg")))
        if music_path.exists()
        else 0,
    }
