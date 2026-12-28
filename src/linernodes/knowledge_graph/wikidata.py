"""Influences and teachers from Wikidata, for artists known by their MusicBrainz ID.

One query answers for a whole batch of artists. Nothing here asks the network:
the functions build the query and read its answer.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Protocol

from .graph_db import GraphData, entity_id, make_relationship
from .models import EntityFactory, EntityType, RelationshipType

ORIGIN = "wikidata"
HOST = "query.wikidata.org"
PATH = "/sparql"

_QUERY = """SELECT ?mbid ?artist ?artistLabel ?link ?other ?otherLabel ?otherMbid ?person WHERE {
  VALUES ?mbid { %s }
  ?artist wdt:P434 ?mbid .
  OPTIONAL {
    VALUES ?link { wdt:P737 wdt:P1066 }
    ?artist ?link ?other .
    OPTIONAL { ?other wdt:P434 ?otherMbid }
    BIND(EXISTS { ?other wdt:P31 wd:Q5 } AS ?person)
  }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}"""
_LINKS = {
    "P737": RelationshipType.INFLUENCED_BY,
    "P1066": RelationshipType.TAUGHT_BY,
}
_MBID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_NO_LABEL = re.compile(
    r"Q\d+"
)  # Wikidata gives the item number when it has no English name


class Names(Protocol):
    """What the graph already knows about artist names and identifiers."""

    def only_id(self, name: str) -> str | None: ...

    def knows(self, mbid: str) -> bool: ...


def is_mbid(value: str) -> bool:
    return bool(_MBID.fullmatch(value))


def query_form(mbids: list[str]) -> dict[str, str]:
    """The form to post for a batch of artists."""
    wanted = sorted(set(mbids))
    for mbid in wanted:
        if not is_mbid(mbid):
            raise ValueError(f"not a MusicBrainz identifier: {mbid!r}")
    return {"query": _QUERY % " ".join(f'"{m}"' for m in wanted), "format": "json"}


def split_answer(
    answer: dict[str, Any], asked: list[str]
) -> dict[str, list[dict[str, Any]]]:
    """Rows of the answer for each artist asked. An artist Wikidata does not know has none."""
    found: dict[str, list[dict[str, Any]]] = {mbid: [] for mbid in asked}
    for row in answer["results"]["bindings"]:
        mbid = _value(row, "mbid")
        if mbid in found:
            found[mbid].append(row)
    return found


def _value(row: dict[str, Any], key: str) -> str:
    return (row.get(key) or {}).get("value") or ""


def _item(row: dict[str, Any], key: str) -> str:
    return _value(row, key).rsplit("/", 1)[-1]


def wikidata_graph(
    mbid: str, rows: list[dict[str, Any]], names: Names, data: GraphData
) -> None:
    """Add the influences and teachers of one artist."""
    targets: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {"mbids": set(), "label": "", "person": False}
    )
    label, item = "", ""
    for row in rows:
        label, item = _value(row, "artistLabel") or label, _item(row, "artist") or item
        kind, other = _item(row, "link"), _item(row, "other")
        if kind in _LINKS and other:
            target = targets[kind, other]
            target["label"] = _value(row, "otherLabel")
            target["person"] = target["person"] or _value(row, "person") == "true"
            if _value(row, "otherMbid"):
                target["mbids"].add(_value(row, "otherMbid"))

    source = entity_id(EntityType.ARTIST, label, mbid)
    for (kind, other), target in sorted(targets.items()):
        name = target["label"]
        if not name or _NO_LABEL.fullmatch(name):
            continue
        # Wikidata may give several identifiers: prefer the one the library uses.
        candidates = sorted(target["mbids"])
        known = [m for m in candidates if names.knows(m)]
        other_mbid = (known or candidates or [None])[0]
        if not other_mbid:
            if not target["person"]:
                continue  # a movement, a genre or a carpet
            other_mbid = names.only_id(name)
        if other_mbid == mbid:
            continue
        data.add_entity(
            EntityFactory.create_artist(label or item, id=source, mbid=mbid)
        )
        influence = data.add_entity(
            EntityFactory.create_artist(
                name,
                id=entity_id(EntityType.ARTIST, name, other_mbid),
                mbid=other_mbid,
                metadata={"wikidata": other},
            )
        )
        data.link(make_relationship(source, influence, _LINKS[kind], ORIGIN, item))
