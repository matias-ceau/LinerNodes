"""Defects found while cleaning older modules."""

from datetime import datetime

import pytest

from linernodes.knowledge_graph.graph_db import GraphData, KnowledgeGraphDB
from linernodes.knowledge_graph.models import EntityFactory
from linernodes.knowledge_graph.musicbrainz_integration import (
    MusicBrainzIntegration,
    _parse_date,
)
from linernodes.services.ingestion_service import IngestionService

RELEASE = {
    "id": "rel",
    "title": "Maiden Voyage",
    "date": "1965-05",
    "artist-credit": [{"artist": {"id": "hh", "name": "Herbie Hancock"}}],
}


def test_ingestion_service_can_sync():
    assert IngestionService().sync("missing")["status"] == "error"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1965", datetime(1965, 1, 1)),
        ("1965-05", datetime(1965, 5, 1)),
        ("????", None),
        (None, None),
    ],
)
def test_partial_dates(value, expected):
    assert _parse_date(value) == expected


def test_musicbrainz_completes_an_album_known_from_beets(monkeypatch):
    graph = KnowledgeGraphDB(":memory:")
    known = GraphData()
    known.add_entity(
        EntityFactory.create_album("Maiden Voyage", id="album:rel", mbid="rel")
    )
    known.add_entity(
        EntityFactory.create_artist("Herbie Hancock", id="artist:hh", mbid="hh")
    )
    graph.replace_origin("beets", known)
    monkeypatch.setattr(
        "linernodes.knowledge_graph.musicbrainz_integration.mb.get_release_by_id",
        lambda *_, **__: {"release": RELEASE},
    )
    for _ in range(2):
        assert MusicBrainzIntegration(graph).import_release_by_mbid("rel") is not None
    graph.replace_origin("beets", GraphData())
    links = graph.get_relationships("album:rel")
    assert [(r.target_id, r.origin) for r in links] == [("artist:hh", "musicbrainz")]
