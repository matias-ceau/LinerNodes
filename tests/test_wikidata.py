import json
from pathlib import Path

import pytest

from linernodes.knowledge_graph.graph_db import GraphData, entity_id
from linernodes.knowledge_graph.models import EntityType, RelationshipType
from linernodes.knowledge_graph.wikidata import (
    ORIGIN,
    query_form,
    split_answer,
    wikidata_graph,
)

ANSWER = json.loads(
    (Path(__file__).parent / "data" / "wikidata" / "influences.json").read_text()
)
ROLLINS = "3b47247e-5b57-49b6-a0ed-bad80243802a"
FELDMAN = "af7c27c0-d1ef-4113-bbd6-63e97963f434"
SUN_RA = "c27cac8e-4c4a-48c0-a4ba-41399b9c176d"
PARKS = "4dd62d49-9868-465b-882f-733afb40eb0d"
APHEX = "f22942a1-6f70-4f48-866e-238cb2308fbd"
UNKNOWN = "00000000-0000-0000-0000-000000000000"


class Library:
    """What the graph already knows: names borne by one or several artists."""

    def __init__(self, names: dict[str, list[str]] | None = None) -> None:
        self.names = names or {}

    def only_id(self, name: str) -> str | None:
        found = self.names.get(name, [])
        return found[0] if len(found) == 1 else None

    def knows(self, mbid: str) -> bool:
        return any(mbid in ids for ids in self.names.values())


def graph_of(mbid: str, library: Library | None = None, rows=None) -> GraphData:
    data = GraphData()
    found = split_answer(ANSWER, [mbid])[mbid] if rows is None else rows
    wikidata_graph(mbid, found, library or Library(), data)
    return data


def links(data: GraphData, kind: RelationshipType) -> set[tuple[str, str]]:
    name = {i: e.name for i, e in data.entities.items()}
    return {
        (name[r.source_id], name[r.target_id])
        for r in data.relationships.values()
        if r.relationship_type is kind
    }


def row(
    mbid: str, link: str, other: str, label: str, other_mbid=None, person=True
) -> dict:
    found = {
        "mbid": {"value": mbid},
        "artist": {"value": "http://www.wikidata.org/entity/Q1"},
        "artistLabel": {"value": "Someone"},
        "link": {"value": f"http://www.wikidata.org/prop/direct/{link}"},
        "other": {"value": f"http://www.wikidata.org/entity/{other}"},
        "otherLabel": {"value": label},
        "person": {"value": "true" if person else "false"},
    }
    if other_mbid:
        found["otherMbid"] = {"value": other_mbid}
    return found


def test_the_query_names_every_artist_once():
    form = query_form([ROLLINS, FELDMAN, ROLLINS])
    assert form["format"] == "json"
    assert form["query"].count(f'"{ROLLINS}"') == 1 and f'"{FELDMAN}"' in form["query"]
    assert "wdt:P737" in form["query"] and "wdt:P1066" in form["query"]


@pytest.mark.parametrize("bad", ['" } DROP', "not-an-id", ""])
def test_only_identifiers_enter_the_query(bad):
    with pytest.raises(ValueError):
        query_form([ROLLINS, bad])


def test_the_answer_is_split_by_artist():
    found = split_answer(ANSWER, [ROLLINS, APHEX, UNKNOWN])
    assert len(found[ROLLINS]) == 3
    assert len(found[APHEX]) == 1, "known to Wikidata, without any influence"
    assert found[UNKNOWN] == []
    assert set(found) == {ROLLINS, APHEX, UNKNOWN}


def test_influences():
    data = graph_of(ROLLINS)
    assert links(data, RelationshipType.INFLUENCED_BY) == {
        ("Sonny Rollins", "Charlie Parker"),
        ("Sonny Rollins", "Thelonious Monk"),
        ("Sonny Rollins", "Coleman Hawkins"),
    }
    link = next(iter(data.relationships.values()))
    assert (
        (link.origin, link.reference) == (ORIGIN, "Q299208") == ("wikidata", "Q299208")
    )
    assert link.source_id == f"artist:{ROLLINS}"
    assert "artist:c7356af9-9ea6-4a78-a55b-c73775716312" in data.entities


def test_teachers():
    data = graph_of(FELDMAN)
    assert links(data, RelationshipType.TAUGHT_BY) == {
        ("Morton Feldman", "Stefan Wolpe"),
        ("Morton Feldman", "Wallingford Riegger"),
    }


def test_only_people_and_known_artists_are_influences():
    names = {
        target for _, target in links(graph_of(FELDMAN), RelationshipType.INFLUENCED_BY)
    }
    assert names == {"Edgard Varèse", "John Cage"}, "no Persian carpet"


def test_somebody_without_a_name_is_skipped():
    assert not graph_of(PARKS).relationships
    names = {
        target for _, target in links(graph_of(SUN_RA), RelationshipType.INFLUENCED_BY)
    }
    assert "Q109053" not in names and "Duke Ellington" in names


def test_a_person_without_identifier_joins_by_name_when_unambiguous():
    by_name = entity_id(EntityType.ARTIST, "Emmanuel Swedenborg")
    plain = graph_of(SUN_RA)
    assert by_name in plain.entities
    one = graph_of(SUN_RA, Library({"Emmanuel Swedenborg": ["sw-1"]}))
    assert "artist:sw-1" in one.entities
    two = graph_of(SUN_RA, Library({"Emmanuel Swedenborg": ["sw-1", "sw-2"]}))
    assert by_name in two.entities
    assert not {"artist:sw-1", "artist:sw-2"} & set(two.entities)


def test_repeated_rows_give_one_link():
    rows = [
        row(ROLLINS, "P737", "Q5", "Twin", "alias-b"),
        row(ROLLINS, "P737", "Q5", "Twin", "alias-a"),
        row(ROLLINS, "P737", "Q5", "Twin", "alias-b"),
    ]
    data = graph_of(ROLLINS, rows=rows)
    assert len(data.relationships) == 1
    assert "artist:alias-a" in data.entities, "the choice does not depend on the order"
    known = graph_of(ROLLINS, Library({"Twin": ["alias-b"]}), rows=rows)
    assert "artist:alias-b" in known.entities and len(known.relationships) == 1


def test_nobody_influences_themselves():
    rows = [row(ROLLINS, "P737", "Q1", "Someone", ROLLINS)]
    assert not graph_of(ROLLINS, rows=rows).relationships


def test_an_artist_without_influence_adds_nothing():
    data = graph_of(APHEX)
    assert not data.relationships and not data.entities
