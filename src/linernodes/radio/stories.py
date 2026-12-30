"""What Wikipedia tells of the albums and artists, for the host to draw from.

Wikidata says which article is about which MusicBrainz ID, so that nobody is taken for a
namesake. The answers are kept: nothing is asked twice.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterable
from urllib.parse import quote, unquote, urlsplit

from ..knowledge_graph import wikidata
from ..knowledge_graph.lookups import LookupStore
from ..knowledge_graph.polite_client import PoliteClient, ServiceError

SERVICE, KIND = "wikipedia", "article"
SITES = ("en.wikipedia.org", "fr.wikipedia.org")  # the first one tells more of music
AT_ONCE = 50

_QUERY = """SELECT ?id ?article WHERE {
  VALUES ?id { %s }
  { ?item wdt:P434 ?id } UNION { ?item wdt:P436 ?id }
  VALUES ?site { %s }
  ?article schema:about ?item ; schema:isPartOf ?site .
}"""


def ask(
    lookups: LookupStore, wanted: Iterable[str], client: Callable[[str], PoliteClient]
) -> None:
    """Keep the article of each MusicBrainz ID, of an artist or a release group."""
    left = sorted(set(filter(wikidata.is_mbid, wanted)) - lookups.keys(SERVICE, KIND))
    if not left:
        return
    places: dict[str, dict[str, str]] = defaultdict(dict)
    asked = client(wikidata.HOST)
    try:
        for start in range(0, len(left), AT_ONCE):
            for mbid, address in _articles(asked, left[start : start + AT_ONCE]):
                places[mbid][urlsplit(address).netloc] = address
    finally:
        asked.close()
    clients = {site: client(site) for site in SITES}
    try:
        for mbid in left:
            site = next((s for s in SITES if s in places[mbid]), None)
            if site is None:
                lookups.put_missing(SERVICE, KIND, mbid, f"https://{wikidata.HOST}")
                continue
            address = places[mbid][site]
            title = quote(unquote(urlsplit(address).path.removeprefix("/wiki/")), "")
            answer = clients[site].get(
                "/w/api.php?action=query&prop=extracts&explaintext=1&redirects=1"
                f"&format=json&formatversion=2&titles={title}"
            )
            if answer is not None:
                lookups.put(SERVICE, KIND, mbid, answer, address)
    finally:
        for one in clients.values():
            one.close()


def _articles(client: PoliteClient, mbids: list[str]) -> list[tuple[str, str]]:
    query = _QUERY % (
        " ".join(f'"{m}"' for m in mbids),
        " ".join(f"<https://{site}/>" for site in SITES),
    )
    answer = client.post(wikidata.PATH, {"query": query, "format": "json"})
    try:
        rows = json.loads(answer or b"")["results"]["bindings"]
        return [(row["id"]["value"], row["article"]["value"]) for row in rows]
    except (ValueError, KeyError, TypeError) as error:
        raise ServiceError(f"{client.host} answered something unexpected") from error


def text(lookups: LookupStore, mbid: str) -> str:
    """The article kept for an ID, empty without one."""
    answer = lookups.get(SERVICE, KIND, mbid)
    if answer is None or not answer.found:
        return ""
    try:
        return answer.json()["query"]["pages"][0].get("extract") or ""
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
