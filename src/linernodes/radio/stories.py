"""What Wikipedia tells of the albums and artists, for the host to draw from.

Wikidata says which article is about which MusicBrainz ID, so that nobody is taken for a
namesake. The answers are kept: nothing is asked twice.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from urllib.parse import quote, unquote, urlsplit

from ..knowledge_graph import wikidata
from ..knowledge_graph.lookups import LookupStore
from ..knowledge_graph.polite_client import PoliteClient, ServiceError

SERVICE, KIND = "wikipedia", "article"
SITES = ("en.wikipedia.org", "fr.wikipedia.org")  # the first one tells more of music
# Many French artists have a longer article at home. The longest is the one told.
KINDS = {KIND: SITES, "article-fr": SITES[1:]}
AT_ONCE = 50
_ITEM = re.compile(r"Q\d+")

_QUERY = """SELECT ?id ?article WHERE {
  VALUES ?id { %s }
  { ?item wdt:P434 ?id } UNION { ?item wdt:P436 ?id } UNION {
    VALUES (?id ?item) { %s }
  }
  VALUES ?site { %s }
  ?article schema:about ?item ; schema:isPartOf ?site .
}"""


def ask(
    lookups: LookupStore,
    wanted: Iterable[str],
    client: Callable[[str], PoliteClient],
    kind: str = KIND,
) -> None:
    """Keep the article of each ID: MusicBrainz for a person or an album, else Wikidata."""
    kept, sites = lookups.keys(SERVICE, kind), KINDS[kind]
    left = sorted(
        {w for w in wanted if wikidata.is_mbid(w) or _ITEM.fullmatch(w)} - kept
    )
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
    clients = {site: client(site) for site in sites}
    try:
        for mbid in left:
            site = next((s for s in sites if s in places[mbid]), None)
            if site is None:
                lookups.put_missing(SERVICE, kind, mbid, f"https://{wikidata.HOST}")
                continue
            address = places[mbid][site]
            title = quote(unquote(urlsplit(address).path.removeprefix("/wiki/")), "")
            answer = clients[site].get(
                "/w/api.php?action=query&prop=extracts&explaintext=1&redirects=1"
                f"&format=json&formatversion=2&titles={title}"
            )
            if answer is not None:
                lookups.put(SERVICE, kind, mbid, answer, address)
    finally:
        for one in clients.values():
            one.close()


def _articles(client: PoliteClient, mbids: list[str]) -> list[tuple[str, str]]:
    query = _QUERY % (
        " ".join(f'"{m}"' for m in mbids),
        " ".join(f'("{m}" wd:{m})' for m in mbids if _ITEM.fullmatch(m)),
        " ".join(f"<https://{site}/>" for site in SITES),
    )
    answer = client.post(wikidata.PATH, {"query": query, "format": "json"})
    try:
        rows = json.loads(answer or b"")["results"]["bindings"]
        return [(row["id"]["value"], row["article"]["value"]) for row in rows]
    except (ValueError, KeyError, TypeError) as error:
        raise ServiceError(f"{client.host} answered something unexpected") from error


def text(lookups: LookupStore, mbid: str) -> str:
    """The longest article kept for an ID, empty without one."""
    return max((_extract(lookups, kind, mbid) for kind in KINDS), key=len)


def address(lookups: LookupStore, mbid: str) -> str:
    """Where the article of `text` is, empty without one."""
    kind = max(KINDS, key=lambda k: len(_extract(lookups, k, mbid)))
    answer = lookups.get(SERVICE, kind, mbid)
    return answer.url if answer and _extract(lookups, kind, mbid) else ""


def _extract(lookups: LookupStore, kind: str, mbid: str) -> str:
    answer = lookups.get(SERVICE, kind, mbid)
    if answer is None or not answer.found:
        return ""
    try:
        return answer.json()["query"]["pages"][0].get("extract") or ""
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
