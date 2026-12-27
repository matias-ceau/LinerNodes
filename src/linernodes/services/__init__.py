"""
Application services scaffolding (Phase 1).

These services are thin facades over existing backend components to decouple
interfaces from adapters. No behavior changes and no wiring in CLI/Web yet.

Stability: experimental scaffolding - safe to import, no side-effects.
"""

from .container import ServiceContainer
from .graph_service import GraphService
from .ingestion_service import IngestionService
from .library_service import LibraryService
from .playback_service import PlaybackService

__all__ = [
    "GraphService",
    "IngestionService",
    "LibraryService",
    "PlaybackService",
    "ServiceContainer",
]
