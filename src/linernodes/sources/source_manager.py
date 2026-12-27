"""
Centralized source management for LinerNodes.
Handles discovery, import, and synchronization across all music sources.
"""

import logging
from datetime import datetime
from typing import Any

from ..backend.database.models import DatabaseManager
from ..config.config_manager import ConfigManager
from ..knowledge_graph.graph_db import KnowledgeGraphDB
from .base import MusicSource, SourceStatus, source_registry

logger = logging.getLogger(__name__)


class SourceManager:
    """Manages all music sources and coordinates database imports."""

    def __init__(
        self,
        config_manager: ConfigManager | None = None,
        db_manager: DatabaseManager | None = None,
    ):
        self.config_manager = config_manager or ConfigManager()
        self.db_manager = db_manager or DatabaseManager()
        self.sources: dict[str, MusicSource] = {}
        self._load_sources_from_config()

    def _load_sources_from_config(self):
        """Load and initialize sources from configuration."""
        try:
            sources_config = self.config_manager.get_all().get("sources", {})

            for source_type, type_config in sources_config.items():
                if isinstance(type_config, dict):
                    for source_name, source_config in type_config.items():
                        if isinstance(source_config, dict):
                            try:
                                self._create_source(
                                    source_type, source_name, source_config
                                )
                            except Exception as e:
                                logger.error(
                                    f"Failed to create source {source_name}: {e}"
                                )

        except Exception as e:
            logger.error(f"Error loading sources from config: {e}")

    def _create_source(
        self, source_type: str, source_name: str, config: dict[str, Any]
    ):
        """Create a source instance."""
        try:
            # Handle special case for local sources with multiple directories
            if source_type == "local" and "music_dirs" in config:
                full_name = f"{source_type}_{source_name}"
                source = source_registry.create_source(source_type, full_name, config)
                self.sources[full_name] = source
                logger.info(f"Created source: {full_name}")
            else:
                full_name = f"{source_type}_{source_name}"
                source = source_registry.create_source(source_type, full_name, config)
                self.sources[full_name] = source
                logger.info(f"Created source: {full_name}")

        except Exception as e:
            logger.error(
                f"Failed to create source {source_name} of type {source_type}: {e}"
            )

    def get_all_sources(self) -> list[MusicSource]:
        """Get all registered sources."""
        return list(self.sources.values())

    def get_source_by_name(self, name: str) -> MusicSource | None:
        """Get a specific source by name."""
        return self.sources.get(name)

    def get_sources_by_type(self, source_type: str) -> list[MusicSource]:
        """Get all sources of a specific type."""
        return [
            source
            for source in self.sources.values()
            if source.source_type == source_type
        ]

    def get_source_statuses(self) -> list[SourceStatus]:
        """Get status for all sources."""
        statuses = []
        for source in self.sources.values():
            try:
                status = source.get_status()
                statuses.append(status)
            except Exception as e:
                logger.error(f"Error getting status for source {source.name}: {e}")
                statuses.append(
                    SourceStatus(
                        name=source.name,
                        type=source.source_type,
                        available=False,
                        error_message=str(e),
                    )
                )
        return statuses

    def scan_all_sources(self) -> dict[str, Any]:
        """Scan all sources for new content without importing."""
        results = {"scanned_sources": 0, "total_tracks_found": 0, "sources": {}}

        for source_name, source in self.sources.items():
            logger.info(f"Scanning source: {source_name}")

            try:
                if not source.is_available():
                    results["sources"][source_name] = {
                        "status": "unavailable",
                        "tracks_found": 0,
                        "error": "Source not available",
                    }
                    continue

                track_count = 0
                scan_start = datetime.now()

                # Count tracks without storing them
                for track in source.scan_tracks():
                    track_count += 1

                    # Log progress every 1000 tracks
                    if track_count % 1000 == 0:
                        logger.info(f"Scanned {track_count} tracks from {source_name}")

                scan_duration = (datetime.now() - scan_start).total_seconds()

                results["sources"][source_name] = {
                    "status": "success",
                    "tracks_found": track_count,
                    "scan_duration": scan_duration,
                }

                results["scanned_sources"] += 1
                results["total_tracks_found"] += track_count

            except Exception as e:
                logger.error(f"Error scanning source {source_name}: {e}")
                results["sources"][source_name] = {
                    "status": "error",
                    "tracks_found": 0,
                    "error": str(e),
                }

        return results

    def import_all_sources(self) -> dict[str, Any]:
        """Import tracks from all sources into the database."""
        results = {
            "imported_sources": 0,
            "total_tracks_imported": 0,
            "total_tracks_skipped": 0,
            "total_errors": 0,
            "sources": {},
        }

        for source_name in self.sources:
            source_results = self.import_source(source_name)
            results["sources"][source_name] = source_results

            if source_results["status"] == "success":
                results["imported_sources"] += 1
                results["total_tracks_imported"] += source_results["tracks_imported"]
                results["total_tracks_skipped"] += source_results["tracks_skipped"]

            results["total_errors"] += source_results.get("error_count", 0)

        return results

    def import_source(self, source_name: str) -> dict[str, Any]:
        """Import tracks from a specific source."""
        if source_name not in self.sources:
            return {"status": "error", "error": f"Source {source_name} not found"}

        started = datetime.now()
        result = self.sync_source(source_name)
        if result["status"] != "success":
            return result
        return {
            "status": "success",
            "tracks_imported": result["tracks_added"],
            "tracks_skipped": result["tracks_unchanged"] + result["tracks_updated"],
            "error_count": 0,
            "import_duration": (datetime.now() - started).total_seconds(),
        }

    def sync_source(self, source_name: str) -> dict[str, Any]:
        """Synchronize a source: add new tracks, update changed ones, mark missing ones.

        The source may be named fully ("beets_main") or by its type ("beets").
        """
        source = self.sources.get(source_name)
        if source is None:
            same_type = self.get_sources_by_type(source_name)
            if len(same_type) != 1:
                return {"status": "error", "error": f"Source {source_name} not found"}
            source = same_type[0]
        if len(self.get_sources_by_type(source.source_type)) > 1:
            # Each sync replaces what its type contributed: two would erase each other.
            return {
                "status": "error",
                "error": f"only one {source.source_type} source can be configured",
            }
        logger.info(f"Syncing source: {source.name}")

        try:
            if not source.is_available():
                return {"status": "error", "error": "Source not available"}
            counts = self.db_manager.sync_source_tracks(
                source.source_type, source.scan_tracks()
            )
            links = {"added": 0, "removed": 0}
            data = source.graph_data()
            if data is not None:
                graph = KnowledgeGraphDB(self.db_manager.db.db_path)
                try:
                    links = graph.replace_origin(source.source_type, data)
                finally:
                    graph.close()
                self.db_manager.invalidate_graph_cache()
            return {
                "status": "success",
                "tracks_added": counts["added"],
                "tracks_updated": counts["updated"],
                "tracks_unchanged": counts["unchanged"],
                "tracks_removed": counts["removed"],
                "links_added": links["added"],
                "links_removed": links["removed"],
            }
        except Exception as e:
            logger.error(f"Error syncing source {source_name}: {e}")
            return {"status": "error", "error": str(e)}

    def get_summary(self) -> dict[str, Any]:
        """Get a comprehensive summary of all sources."""
        statuses = self.get_source_statuses()
        db_stats = self.db_manager.get_stats()

        available_sources = [s for s in statuses if s.available]

        return {
            "total_sources": len(statuses),
            "available_sources": len(available_sources),
            "source_types": list({s.type for s in statuses}),
            "database_stats": db_stats,
            "sources": statuses,
        }
