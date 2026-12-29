import gc
import json
import os
import re
import sqlite3
from contextlib import closing

import pytest

from linernodes.config.config_manager import ConfigManager
from linernodes.history.store import default_history_path
from linernodes.knowledge_graph.graph_db import (
    GraphData,
    KnowledgeGraphDB,
    make_relationship,
)
from linernodes.knowledge_graph.lookups import LookupStore, default_lookups_path
from linernodes.knowledge_graph.models import EntityFactory, RelationshipType
from linernodes.knowledge_graph.musicbrainz_integration import MusicBrainzIntegration
from linernodes.knowledge_graph.note_credits import NoteCredits
from linernodes.knowledge_graph.polite_client import ServiceError
from linernodes.services.enrich_service import EnrichService
from linernodes.services.sync_service import SyncService

from .fake_listens import (
    IN_2020,
    hear,  # noqa: F401
    match,
    plays,
)
from .fake_web import Reply, web  # noqa: F401
from .test_beets_source import library  # noqa: F401
from .test_sync import export, home, known_as, listens, run  # noqa: F401

CONTACT = "https://example.org/linernodes"
PARKER = "c7356af9-9ea6-4a78-a55b-c73775716312"
ROLLINS = "3b47247e-5b57-49b6-a0ed-bad80243802a"


def person(mbid: str, name: str) -> dict:
    return {"id": mbid, "name": name, "sort-name": name, "type": "Person"}


def credit(who: dict, kind: str = "instrument", *attributes: str) -> dict:
    return {
        "type": kind,
        "direction": "backward",
        "target-type": "artist",
        "attributes": list(attributes),
        "artist": who,
    }


def mbid(number: int) -> str:
    return f"{number:08x}-0000-4000-8000-000000000000"


REL, HH, RC, GC, MDQ, PICKED = map(mbid, range(1, 7))
HANCOCK, CARTER, COLEMAN = (
    person(HH, "Herbie Hancock"),
    person(RC, "Ron Carter"),
    person(GC, "George Coleman"),
)
MAIDEN_VOYAGE = {
    "id": REL,
    "title": "Maiden Voyage",
    "artist-credit": [{"name": "Herbie Hancock", "artist": HANCOCK}],
    "media": [
        {
            "position": 1,
            "tracks": [
                {
                    "position": 1,
                    "recording": {
                        "id": "rec",
                        "relations": [
                            credit(CARTER, "instrument", "bass"),
                            credit(COLEMAN, "instrument", "tenor saxophone"),
                            {
                                "type": "performance",
                                "target-type": "work",
                                "attributes": [],
                                "work": {
                                    "id": "w1",
                                    "title": "Dolphin Dance",
                                    "relations": [credit(HANCOCK, "composer")],
                                },
                            },
                        ],
                    },
                }
            ],
        }
    ],
}
QUINTET = {
    "type": "member of band",
    "direction": "forward",
    "target-type": "artist",
    "attributes": [],
    "begin": "1963",
    "end": "1968",
    "artist": {"id": MDQ, "name": "Miles Davis Quintet", "type": "Group"},
}


class MusicBrainz:
    """Answers like the real service, from what the test put in it."""

    def __init__(self) -> None:
        self.release = {REL: MAIDEN_VOYAGE}
        self.artist = {
            HH: {**HANCOCK, "relations": [QUINTET]},
            RC: {**CARTER, "relations": [QUINTET]},
            GC: {**COLEMAN, "relations": []},
        }
        self.wikidata: list[dict] = []
        self.refuse = False

    def __call__(self, host: str, path: str, body: bytes | None):
        if self.refuse:
            return Reply(503, {"error": "busy"})
        if host == "query.wikidata.org":
            return Reply(200, {"results": {"bindings": self.wikidata}})
        _, _, _, kind, mbid = path.split("?")[0].split("/")
        found = getattr(self, kind).get(mbid)
        return Reply(200, found) if found else Reply(404, {"error": "Not Found"})


class Clock:
    """Time passes only while waiting, so that waits can be told exactly."""

    def __init__(self, waits: list[float]) -> None:
        self.now, self.waits = 0.0, waits

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def real_ids(library):  # noqa: F811
    """MusicBrainz is only asked about identifiers of its own: give the library some."""
    columns = (
        ("albums", "mb_albumid"),
        ("albums", "mb_albumartistid"),
        ("albums", "mb_albumartistids"),
        ("items", "mb_artistids"),
    )
    with closing(sqlite3.connect(library)) as conn, conn:
        for old, new in (("rel", REL), ("hh", HH), ("rc", RC)):
            for table, column in columns:
                conn.execute(
                    f"UPDATE {table} SET {column} = REPLACE({column}, ?, ?)", (old, new)
                )


@pytest.fixture
def service(home, web, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        "linernodes.services.enrich_service.time.sleep", web.waits.append
    )
    config = ConfigManager()
    config.set("services", "contact", CONTACT)
    SyncService().sync_library()
    web.route = MusicBrainz()
    found = EnrichService()
    clock = Clock(web.waits)
    found.clock, found.sleep = clock, clock.sleep
    return found


def credits(origin: str = "musicbrainz") -> set[tuple[str, str, str, str]]:
    with closing(KnowledgeGraphDB()) as graph:
        rows = graph.conn.execute(
            "SELECT s.name, r.relationship_type, r.role, t.name FROM relationships r "
            "JOIN entities s ON s.id = r.source_id JOIN entities t ON t.id = r.target_id "
            "WHERE r.origin = ?",
            (origin,),
        )
        return {tuple(row) for row in rows}


def asked(web) -> list[str]:  # noqa: F811
    """What MusicBrainz was asked, in order."""
    return [
        path.split("?")[0].removeprefix("/ws/2/")
        for host, _, path, _, _ in web.requests
        if host == "musicbrainz.org"
    ]


ALL = [f"release/{REL}", f"artist/{HH}", f"artist/{RC}"]
LINKS = 7  # album: artist, two musicians, a tune; the tune's writer; two band members


def test_credits_and_bands_enter_the_graph(service, web):  # noqa: F811
    assert service.pending().requests == 4
    result = service.run()
    assert asked(web) == ALL
    assert web.requests[-1][0] == "query.wikidata.org"
    # Wikidata knows none of the four artists: the two of the library, the two of the credits.
    assert (result.requests, result.kept, result.not_found, result.gave_up) == (
        4,
        3,
        4,
        0,
    )
    assert not result.stopped
    assert result.links == {"musicbrainz": {"added": LINKS, "removed": 0}}
    found = credits()
    assert ("Maiden Voyage", "contributor", "bass", "Ron Carter") in found
    assert (
        "Maiden Voyage",
        "contributor",
        "tenor saxophone",
        "George Coleman",
    ) in found
    assert ("Maiden Voyage", "includes_work", "", "Dolphin Dance") in found
    assert ("Dolphin Dance", "contributor", "composer", "Herbie Hancock") in found
    assert ("Ron Carter", "member_of", "", "Miles Davis Quintet") in found
    for _, _, _, _, headers in web.requests:
        assert headers["User-Agent"] == f"LinerNodes/1.0 ( {CONTACT} )"
    assert web.waits == [1.0, 1.0], "one second between requests to the same service"


def test_a_second_run_asks_nothing(service, web):  # noqa: F811
    service.run()
    before, links = len(web.requests), credits()
    result = EnrichService().run()
    assert len(web.requests) == before and result.requests == 0
    assert len(links) == LINKS and credits() == links
    assert EnrichService().pending().requests == 0
    assert result.links == {"musicbrainz": {"added": 0, "removed": 0}}


def test_musicians_of_the_credits_are_asked_on_demand(service, web):  # noqa: F811
    service.run(credited=True)
    assert asked(web) == [*ALL, f"artist/{GC}"]


def test_a_limit_ends_the_run_and_the_next_one_continues(service, web):  # noqa: F811
    result = service.run(limit=2)
    assert result.requests == 2 and "2 requests" in result.stopped
    assert ("Maiden Voyage", "contributor", "bass", "Ron Carter") in credits()
    EnrichService().run()
    assert asked(web) == ALL


def test_every_request_counts_toward_the_limit(service, web):  # noqa: F811
    web.answers.append(Reply(503, {"error": "busy"}))
    result = service.run(limit=2)
    assert asked(web) == [f"release/{REL}"] * 2, "the refused attempt is a request too"
    assert result.requests == 2 and "2 requests" in result.stopped
    assert result.kept == 1 and result.gave_up == 0


def test_the_end_of_a_limited_run_tells_what_was_really_sent(service, web):  # noqa: F811
    web.route.refuse = True
    result = service.run(limit=2)
    assert result.requests == 5, "the attempts for the item under way are not cut short"
    assert result.stopped == "stopped after 5 requests, the limit being 2"


def test_the_steps_tell_how_much_is_left(service, web):  # noqa: F811
    steps = []
    service.run(credited=True, on_step=lambda *step: steps.append(step))
    assert [(kind, outcome) for kind, _, outcome, _ in steps] == [
        ("release", "kept"),
        ("artist", "kept"),
        ("artist", "kept"),
        ("artist", "kept"),
        ("wikidata", "kept"),
    ]
    # The credits of the release name a musician more to ask about.
    assert [left for _, _, _, left in steps] == [3, 3, 2, 1, 0]


def test_a_limited_refresh_moves_through_everything(service, web):  # noqa: F811
    service.run()
    with closing(sqlite3.connect(default_lookups_path())) as conn, conn:
        for key, when in ((REL, 10), (RC, 20), (HH, 30)):
            conn.execute(
                "UPDATE answers SET fetched_at = ? WHERE service = 'musicbrainz' AND key = ?",
                (when, key),
            )
        conn.execute("UPDATE answers SET fetched_at = 25 WHERE service = 'wikidata'")
    for _ in range(4):
        EnrichService().run(refresh=True, limit=1)
    again = [
        (host, path.split("?")[0].rsplit("/", 1)[-1])
        for host, _, path, *_ in web.requests[-4:]
    ]
    assert again == [
        ("musicbrainz.org", REL),
        ("musicbrainz.org", RC),
        ("query.wikidata.org", "sparql"),
        ("musicbrainz.org", HH),
    ], "what was just refreshed waits its turn, albums included"


def test_a_damaged_kept_answer_is_reported_and_can_be_asked_again(service, web):  # noqa: F811
    service.run()
    with closing(sqlite3.connect(default_lookups_path())) as conn, conn:
        conn.execute("UPDATE answers SET body = ? WHERE key = ?", (b"damaged", HH))
    assert service.apply()["musicbrainz"]["removed"] == 1, "the band of that answer"
    assert service.report()["answers that could not be read"] == [
        f"musicbrainz artist {HH}"
    ]
    assert {r.name: r.ok for r in SyncService().sync()}["credits"]
    EnrichService().run(refresh=True)
    assert "answers that could not be read" not in service.report()
    assert len(credits()) == LINKS


@pytest.mark.parametrize(
    "odd", [{"title": ["Maiden", "Voyage"]}, {"title": "Maiden \ud800 Voyage"}]
)
def test_an_answer_the_database_would_refuse_is_skipped(service, web, odd):  # noqa: F811
    web.route.release[REL] = {**MAIDEN_VOYAGE, **odd}
    result = service.run()
    assert result.kept == 3 and not result.stopped
    assert ("Ron Carter", "member_of", "", "Miles Davis Quintet") in credits()
    assert service.report()["answers that could not be read"] == [
        f"musicbrainz release {REL}"
    ]
    web.route = None
    SyncService().rebuild()
    assert ("Ron Carter", "member_of", "", "Miles Davis Quintet") in credits()


def test_a_run_stopped_by_hand_keeps_its_answers(service, web):  # noqa: F811
    answers = web.route

    def interrupted(host, path, body):
        if f"artist/{HH}" in path:
            raise KeyboardInterrupt
        return answers(host, path, body)

    web.route = interrupted
    result = service.run()
    assert result.stopped == "stopped by hand" and result.kept == 1
    assert ("Maiden Voyage", "contributor", "bass", "Ron Carter") in credits()
    web.route = answers
    EnrichService().run()
    assert asked(web) == [ALL[0], ALL[1], ALL[1], ALL[2]]


def test_refusals_end_the_run_and_lose_nothing(service, web):  # noqa: F811
    service.run()
    links, requests = credits(), len(web.requests)
    web.route.refuse = True
    result = EnrichService().run(refresh=True)
    assert result.gave_up == 3 and result.kept == 0
    assert "Try again later" in result.stopped
    assert len(web.requests) == requests + 3 * 5, (
        "five attempts for each of three items"
    )
    assert credits() == links
    with LookupStore() as lookups:
        assert lookups.keys("musicbrainz", "release", found=True) == {REL}


def test_refreshing_something_that_vanished_keeps_the_answer(service, web):  # noqa: F811
    service.run()
    web.route.release.clear()
    result = EnrichService().run(refresh=True)
    assert result.not_found == 1 + 4, (
        "the release, and four artists unknown to Wikidata"
    )
    assert ("Maiden Voyage", "contributor", "bass", "Ron Carter") in credits()


def test_a_page_for_robots_is_not_kept(service, web):  # noqa: F811
    web.answers.append(Reply(200, b"<html>Verifying...</html>"))
    result = service.run()
    assert result.gave_up == 1 and result.kept == 2
    with LookupStore() as lookups:
        assert lookups.get("musicbrainz", "release", REL) is None
    assert EnrichService().pending().releases == [REL]


@pytest.mark.parametrize("odd", [{"error": "Invalid mbid."}, [], None, "busy"])
def test_an_answer_that_is_not_what_was_asked_is_not_kept(service, web, odd):  # noqa: F811
    service.run()
    links = credits()
    web.route = lambda host, path, body: Reply(200, odd)
    result = EnrichService().run(refresh=True)
    assert result.kept == 0 and result.gave_up == 3
    assert "Try again later" in result.stopped
    assert credits() == links
    with LookupStore() as lookups:
        kept = lookups.get("musicbrainz", "release", REL)
        assert kept is not None and kept.json()["title"] == "Maiden Voyage"


def test_an_identifier_that_is_not_one_is_never_asked(service, web):  # noqa: F811
    with closing(KnowledgeGraphDB()) as graph:
        album = EntityFactory.create_album("Odd", id="album:odd", mbid="not-an-id")
        artist = EntityFactory.create_artist("Typo", id="artist:typo", mbid="typo")
        graph.add_entity(album, origin="manual")
        graph.add_entity(artist, origin="manual")
    result = service.run()
    assert asked(web) == ALL and not result.gave_up
    assert b"typo" not in web.requests[-1][3]
    report = service.report()
    assert report["albums whose ID is not a MusicBrainz ID"] == ["Odd (not-an-id)"]
    assert report["artists whose ID is not a MusicBrainz ID"] == ["Typo (typo)"]
    assert service.status()["albums"]["concerned"] == 1


def test_an_answer_that_cannot_be_read_is_skipped_and_reported(service, web):  # noqa: F811
    tracks = [{"position": 1, "recording": {"relations": "not a list"}}]
    web.route.release[REL] = {**MAIDEN_VOYAGE, "media": [{"tracks": tracks}]}
    result = service.run()
    assert result.kept == 3, "what MusicBrainz said is kept all the same"
    found = credits()
    assert ("Ron Carter", "member_of", "", "Miles Davis Quintet") in found
    assert not [link for link in found if link[0] == "Maiden Voyage"], "all or nothing"
    assert service.report()["answers that could not be read"] == [
        f"musicbrainz release {REL}"
    ]
    assert "could not be read (1)" in run("enrich", "--status")


def test_links_written_without_a_kept_answer_survive(service, web):  # noqa: F811
    album = EntityFactory.create_album("Speak Like a Child", id="album:slac", mbid="")
    link = make_relationship(
        "album:slac", f"artist:{HH}", RelationshipType.PERFORMED_BY, "musicbrainz"
    )
    with closing(KnowledgeGraphDB()) as graph:
        graph.add_entity(album, origin="musicbrainz")
        graph.add_relationship(link)
    old = ("Speak Like a Child", "performed_by", "", "Herbie Hancock")
    result = service.run()
    assert result.links["musicbrainz"] == {"added": LINKS, "removed": 0}
    assert old in credits() and len(credits()) == LINKS + 1
    assert service.apply()["musicbrainz"] == {"added": 0, "removed": 0}
    web.route = None
    SyncService().rebuild()
    assert old in credits() and len(credits()) == LINKS + 1


def test_an_unknown_release_is_reported_and_not_asked_again(service, web):  # noqa: F811
    web.route.release.clear()
    result = service.run()
    assert result.not_found == 1 + 3, (
        "the release, and three artists unknown to Wikidata"
    )
    report = service.report()
    assert report["albums MusicBrainz does not know"] == [
        f"Herbie Hancock – Maiden Voyage ({REL})"
    ]
    before = len(web.requests)
    EnrichService().run()
    assert len(web.requests) == before


def test_no_contact_no_request(home, web):  # noqa: F811
    SyncService().sync_library()
    with pytest.raises(ServiceError, match="services contact"):
        EnrichService().run()
    assert not web.requests
    assert not default_lookups_path().exists()
    assert "services contact" in run("enrich", code=1)


def test_the_contact_given_for_listenbrainz_serves_too(home, web, monkeypatch):  # noqa: F811
    monkeypatch.setattr("linernodes.services.enrich_service.time.sleep", lambda _: None)
    ConfigManager().set("listenbrainz", "contact", "someone@example.org")
    SyncService().sync_library()
    web.route = MusicBrainz()
    EnrichService().run(limit=1)
    assert web.requests[0][4]["User-Agent"] == "LinerNodes/1.0 ( someone@example.org )"


def test_a_merged_release_stays_on_the_owned_album(service, web):  # noqa: F811
    web.route.release[REL] = {**MAIDEN_VOYAGE, "id": "new-rel"}
    service.run()
    with closing(KnowledgeGraphDB()) as graph:
        links = [
            r
            for r in graph.get_relationships(f"album:{REL}")
            if r.origin == "musicbrainz"
        ]
        assert links and {r.reference for r in links} == {"new-rel"}
        assert graph.get_entity("album:new-rel") is None


def test_a_release_merged_into_another_is_followed(service, web):  # noqa: F811
    new, answers = mbid(50), web.route
    answers.release[new] = {**MAIDEN_VOYAGE, "id": new}

    def merged(host, path, body):
        if f"release/{REL}" in path:
            return Reply(301, {}, Location=f"https://{host}{path.replace(REL, new)}")
        return answers(host, path, body)

    web.route = merged
    result = service.run()
    assert asked(web) == [f"release/{REL}", f"release/{new}", *ALL[1:]]
    assert result.kept == 3 and not result.gave_up
    with LookupStore() as lookups:
        assert lookups.keys("musicbrainz", "release") == {REL}
    with closing(KnowledgeGraphDB()) as graph:
        links = [
            r
            for r in graph.get_relationships(f"album:{REL}")
            if r.origin == "musicbrainz"
        ]
        assert links and {r.reference for r in links} == {new}
        assert graph.get_entity(f"album:{new}") is None
    assert EnrichService().pending().requests == 0


def test_sync_and_rebuild_read_kept_answers_without_asking(service, web):  # noqa: F811
    service.run()
    links = credits()
    web.route = None  # any request now fails the test
    results = {r.name: r for r in SyncService().sync()}
    assert results["credits"].ok
    assert "0 links added, 0 removed" in results["credits"].message
    assert "wait" not in results["credits"].message
    SyncService().rebuild()
    assert credits() == links
    assert default_lookups_path().exists()


def test_sync_tells_what_waits(home, web):  # noqa: F811
    results = {r.name: r for r in SyncService().sync()}
    assert results["credits"].ok
    assert "1 albums wait for linernodes enrich" in results["credits"].message
    assert not default_lookups_path().exists(), "reading creates nothing"


def test_an_album_that_leaves_the_library_keeps_its_answer(service, web):  # noqa: F811
    service.run()
    with closing(KnowledgeGraphDB()) as graph:
        graph.replace_origin("beets", GraphData())
    assert service.apply()["musicbrainz"]["added"] == 0
    assert not credits()
    with LookupStore() as lookups:
        assert lookups.keys("musicbrainz", "release", found=True) == {REL}


def test_links_made_before_answers_were_kept_are_left_alone(service):
    album = EntityFactory.create_album("Old", id="album:old", mbid="old")
    with closing(KnowledgeGraphDB()) as graph:
        graph.add_entity(album, origin="musicbrainz")
    assert service.apply() == {}
    with closing(KnowledgeGraphDB()) as graph:
        assert graph.get_entity("album:old") is not None


def test_report_names_what_differs_from_beets(service, web):  # noqa: F811
    other = person(mbid(99), "Somebody Else")
    web.route.release[REL] = {
        **MAIDEN_VOYAGE,
        "artist-credit": [{"name": "Somebody Else", "artist": other}],
        "media": [],
    }
    service.run()
    report = service.report()
    assert report["albums whose artist differs from MusicBrainz"] == [
        "Herbie Hancock – Maiden Voyage: beets gives another artist ID than MusicBrainz (Somebody Else)"
    ]
    assert report["albums without any credit in MusicBrainz"] == [
        "Herbie Hancock – Maiden Voyage"
    ]


def test_report_names_an_artist_written_differently(service, web):  # noqa: F811
    web.route.release[REL] = {
        **MAIDEN_VOYAGE,
        "artist-credit": [
            {"name": "H. Hancock", "artist": person(HH, "Herbert Hancock")}
        ],
    }
    service.run()
    assert service.report()["albums whose artist differs from MusicBrainz"] == [
        "Herbie Hancock – Maiden Voyage: beets says 'Herbie Hancock', MusicBrainz says 'H. Hancock'"
    ]


def written_as(name: str, copy: int | None = None) -> None:
    """Change the artist beets wrote, on every copy of the album or on one."""
    with closing(KnowledgeGraphDB()) as graph, graph.conn:
        graph.conn.execute(
            "UPDATE albums SET artist_credit = ? WHERE ? IS NULL OR copy_key = ?",
            (name, copy, f"beets:{copy}"),
        )


DIFFERS = "albums whose artist differs from MusicBrainz"


@pytest.mark.parametrize(
    ("written", "credit"),
    [
        (
            "Herbie Hancock",
            [
                {
                    "name": "ハービー・ハンコック",
                    "artist": {
                        **person(HH, "ハービー・ハンコック"),
                        "sort-name": "Hancock, Herbie",
                    },
                }
            ],
        ),
        (
            "Herbie Hancock & Ron Carter",
            [
                {"name": "Ron Carter", "joinphrase": " / ", "artist": CARTER},
                {"name": "The Herbie Hancock", "artist": HANCOCK},
            ],
        ),
        (
            "Herbie Hancock; Somebody Else, An Orchestra",
            [{"name": "Herbie Hancock", "artist": HANCOCK}],
        ),
        ("H.E.R.B.I.E.", [{"name": "Herbie", "artist": person(HH, "HERBIE")}]),
    ],
)
def test_the_same_artist_written_another_way_is_not_reported(
    service,
    web,  # noqa: F811
    written,
    credit,
):
    web.route.release[REL] = {**MAIDEN_VOYAGE, "artist-credit": credit}
    written_as(written)
    service.run()
    assert DIFFERS not in service.report()


def test_a_name_that_belongs_to_another_artist_is_reported(service, web):  # noqa: F811
    written_as("Ron Carter")
    service.run()
    problem = (
        "beets says 'Ron Carter', another artist than MusicBrainz's 'Herbie Hancock'"
    )
    assert service.report()[DIFFERS] == [f"Herbie Hancock – Maiden Voyage: {problem}"]


def test_a_band_is_not_its_leader(service, web):  # noqa: F811
    with closing(KnowledgeGraphDB()) as graph:
        trio = EntityFactory.create_artist(
            "Herbie Hancock Trio", id=f"artist:{mbid(60)}", mbid=mbid(60)
        )
        graph.add_entity(trio, origin="manual")
    written_as("Herbie Hancock Trio")
    service.run()
    problem = "beets says 'Herbie Hancock Trio', another artist than MusicBrainz's 'Herbie Hancock'"
    assert service.report()[DIFFERS] == [f"Herbie Hancock – Maiden Voyage: {problem}"]


def test_two_artists_credited_together_are_not_the_band_of_that_name(service, web):  # noqa: F811
    with closing(KnowledgeGraphDB()) as graph:
        duo = EntityFactory.create_artist(
            "Herbie Hancock & Ron Carter", id=f"artist:{mbid(61)}", mbid=mbid(61)
        )
        graph.add_entity(duo, origin="manual")
    web.route.release[REL] = {
        **MAIDEN_VOYAGE,
        "artist-credit": [
            {"name": "Herbie Hancock", "joinphrase": " & ", "artist": HANCOCK},
            {"name": "Ron Carter", "artist": CARTER},
        ],
    }
    written_as("Herbie Hancock & Ron Carter")
    service.run()
    assert DIFFERS not in service.report()


def test_a_short_name_inside_a_longer_word_does_not_count(service, web):  # noqa: F811
    air = person(HH, "Air")
    web.route.release[REL] = {
        **MAIDEN_VOYAGE,
        "artist-credit": [{"name": "Air", "artist": air}],
    }
    written_as("Fairport Convention")
    service.run()
    assert service.report()[DIFFERS] == [
        "Herbie Hancock – Maiden Voyage: beets says 'Fairport Convention', MusicBrainz says 'Air'"
    ]


def test_every_copy_of_a_release_is_compared(service, web):  # noqa: F811
    written_as("Ron Carter", copy=1)
    service.run()
    assert len(service.report()[DIFFERS]) == 1
    written_as("Herbie Hancock", copy=1)
    written_as("Ron Carter", copy=2)
    assert len(service.report()[DIFFERS]) == 1


def test_nothing_to_report_when_all_agrees(service):
    service.run()
    assert service.report() == {}


def test_influences_from_wikidata(service, web):  # noqa: F811
    with closing(KnowledgeGraphDB()) as graph:
        rollins = EntityFactory.create_artist(
            "Sonny Rollins", id=f"artist:{ROLLINS}", mbid=ROLLINS
        )
        graph.add_entity(rollins, origin="manual")
        typo = EntityFactory.create_artist("Typo", id="artist:typo", mbid="typo")
        graph.add_entity(typo, origin="manual")
    web.route.wikidata = [
        {
            "mbid": {"value": ROLLINS},
            "artist": {"value": "http://www.wikidata.org/entity/Q299208"},
            "artistLabel": {"value": "Sonny Rollins"},
            "link": {"value": "http://www.wikidata.org/prop/direct/P737"},
            "other": {"value": "http://www.wikidata.org/entity/Q103767"},
            "otherLabel": {"value": "Charlie Parker"},
            "otherMbid": {"value": PARKER},
            "person": {"value": "true"},
        }
    ]
    result = service.run()
    posted = [r for r in web.requests if r[0] == "query.wikidata.org"]
    assert len(posted) == 1 and ROLLINS.encode() in posted[0][3]
    assert b"typo" not in posted[0][3], "only real identifiers are asked"
    assert credits("wikidata") == {
        ("Sonny Rollins", "influenced_by", "", "Charlie Parker")
    }
    assert result.links["wikidata"] == {"added": 1, "removed": 0}
    before = len(web.requests)
    EnrichService().run()
    assert len(web.requests) == before, "Charlie Parker is not asked about in turn"
    status = service.status()["artists on Wikidata"]
    assert status == {"concerned": 5, "kept": 1, "not found": 4, "to ask": 0}


def test_an_artist_wikidata_does_not_know_is_not_asked_again(service, web):  # noqa: F811
    with closing(KnowledgeGraphDB()) as graph:
        graph.add_entity(
            EntityFactory.create_artist("Nobody", id=f"artist:{ROLLINS}", mbid=ROLLINS),
            origin="manual",
        )
    service.run()
    before = len(web.requests)
    EnrichService().run()
    assert len(web.requests) == before
    assert service.status()["artists on Wikidata"]["not found"] == 5


def test_a_release_picked_by_hand_survives_a_rebuild(service, web):  # noqa: F811
    picked = {**MAIDEN_VOYAGE, "id": PICKED, "title": "Empyrean Isles"}
    web.route.release[PICKED] = picked
    web.answers.append(Reply(200, {"releases": [{"id": PICKED}]}))
    albums = MusicBrainzIntegration().search_and_import_release(
        "empyrean isles", limit=1
    )
    assert [a.name for a in albums] == ["Empyrean Isles"]
    assert web.paths[0].startswith("/ws/2/release?query=empyrean+isles&limit=1")
    assert ("Empyrean Isles", "contributor", "bass", "Ron Carter") in credits()
    web.route = None
    SyncService().rebuild()
    assert ("Empyrean Isles", "contributor", "bass", "Ron Carter") in credits()


def test_the_commands(service, web):  # noqa: F811
    output = run("enrich", "--status")
    assert not web.requests
    assert "albums" in output and "To ask" in output
    output = run("enrich")
    assert "4 requests: 3 answers kept, 4 not found, 0 without answer" in output
    assert f"musicbrainz: {LINKS} links added, 0 removed" in output
    assert "Maiden Voyage" in run(
        "knowledge", "related", "Ron Carter", "--role", "bass"
    )
    assert "Maiden Voyage" not in run(
        "knowledge", "related", "Ron Carter", "--role", "piano"
    )
    web.route.refuse = True
    output = run("enrich", "--refresh", code=1)
    assert "Stopped:" in output and "Try again later" in output
    assert "Error" not in output


def test_history_notes_and_beets_are_not_touched(
    service,
    home,  # noqa: F811
    library,  # noqa: F811
    export,  # noqa: F811
    listens,  # noqa: F811
):
    run("notes", "import", "--apply")
    run("history", "import", export)
    note = home / "dump/music/albums/Maiden Voyage.md"
    history = default_history_path()

    def state() -> dict[str, tuple[bytes, int]]:
        files = (note, library, *history.parent.glob(f"{history.name}*"))
        return {str(f): (f.read_bytes(), f.stat().st_mtime_ns) for f in files}

    before = state()
    assert len(before) >= 3 and all(content for content, _ in before.values())
    service.run()
    run("enrich", "--status")
    assert state() == before
    with sqlite3.connect(default_lookups_path()) as conn:
        kept = conn.execute("SELECT COUNT(*) FROM answers WHERE found").fetchone()[0]
    assert kept == 3


def test_one_sync_is_enough_for_a_note_to_find_a_credited_musician(service, home):  # noqa: F811
    # Only MusicBrainz knows who George Coleman is, and the notes are read before it speaks.
    note = home / "dump/music/albums/Maiden Voyage.md"
    note.parent.mkdir(parents=True)
    note.write_text(
        "---\nntype: album\ntitle: Maiden Voyage\nalbumartist: Herbie Hancock\n---\n"
        "**artist**:: [[Herbie Hancock]]\n**personnel**:: [[George Coleman]]\n"
    )
    service.run()

    def named_in_the_note() -> set[str]:
        with closing(KnowledgeGraphDB()) as graph:
            rows = graph.conn.execute(
                "SELECT target_id FROM relationships WHERE origin = 'note' AND relationship_type = 'contributor'"
            )
            return {row[0] for row in rows}

    for build in (SyncService().rebuild, SyncService().sync_notes):
        build()
        assert SyncService().sync_credits().startswith("musicbrainz: 0 links added")
        assert named_in_the_note() == {f"artist:{GC}"}
    with closing(KnowledgeGraphDB()) as graph:
        assert graph.get_entity("artist:name:georgecoleman") is None


def test_the_credits_commands(service, home):  # noqa: F811
    note = home / "dump/music/albums/Maiden Voyage.md"
    note.parent.mkdir(parents=True)
    text = (
        "---\nntype: album\ntitle: Maiden Voyage\nalbumartist: Herbie Hancock\n---\n"
        "**artist**:: [[Herbie Hancock]]\n\n# notes\nMine.\n"
    )
    note.write_text(text)
    service.run()
    assert "1 notes wait for linernodes notes credits" in run("sync", code=1)

    output = run("notes", "credits")
    assert "To write: 1 notes (1 new, 0 updated)" in output
    assert "Nothing written. Add --apply to write." in output
    assert note.read_text() == text
    assert "To write: 0 notes" in run("notes", "credits", "--album", "nothing like it")

    output = run("notes", "credits", "--show", "maiden")
    assert "albums/Maiden Voyage.md" in output
    assert "- Ron Carter: bass" in output
    assert "Written by [[Herbie Hancock]]." in output
    assert note.read_text() == text

    assert "Written: 1 notes" in run("notes", "credits", "--apply")
    written = note.read_text()
    assert "- Ron Carter: bass" in written and written.endswith("# notes\nMine.\n")
    output = run("notes", "credits", "--apply")
    assert "To write: 0 notes" in output and "Up to date: 1" in output
    assert note.read_text() == written
    output = run("sync", code=1)
    assert "wait for linernodes notes credits" not in output
    assert "notes: 0 links added, 0 removed" in output
    assert note.read_text() == written


def test_a_note_that_cannot_be_written_makes_the_command_fail(
    service,
    home,  # noqa: F811
    monkeypatch,
):
    note = home / "dump/music/albums/Maiden Voyage.md"
    note.parent.mkdir(parents=True)
    note.write_text(
        "---\nntype: album\ntitle: Maiden Voyage\nalbumartist: Herbie Hancock\n---\n"
    )
    service.run()
    plan = NoteCredits.plan

    def plan_then_edit(self, only=""):
        found = plan(self, only)
        note.write_text(note.read_text() + "Written meanwhile.\n")
        return found

    monkeypatch.setattr(NoteCredits, "plan", plan_then_edit)
    output = run("notes", "credits", "--apply", code=1)
    assert "Written: 0 notes" in output
    assert "Maiden Voyage.md changed since it was read" in output
    assert "ai:begin" not in note.read_text()


def test_notes_check_tells_what_the_credits_leave_aside(service, home):  # noqa: F811
    note = home / "dump/music/albums/Maiden Voyage.md"
    note.parent.mkdir(parents=True)
    note.write_text(
        "---\nntype: album\ntitle: Maiden Voyage\nalbumartist: Herbie Hancock\n---\n"
    )
    (home / "dump/.obsidian").mkdir()
    (home / "dump/Herbie Hancock.md").write_text("Somebody else.")
    service.run()
    run("notes", "credits", "--apply")
    with closing(KnowledgeGraphDB()) as graph:
        graph.replace_origin("musicbrainz", GraphData())
    output = run("notes", "check")
    assert "blocks whose album has no credits any more (1)" in output
    assert "albums/Maiden Voyage.md" in output
    run("sync", code=1)
    output = run("notes", "check")
    assert "names without a link (1)" in output
    assert "Herbie Hancock (another note bears this name)" in output


def with_a_people_note(home, name: str = "Herbie Hancock"):  # noqa: F811
    """One noted album, and the note of somebody."""
    album = home / "dump/music/albums/Maiden Voyage.md"
    album.parent.mkdir(parents=True)
    album.write_text(
        "---\nntype: album\ntitle: Maiden Voyage\nalbumartist: Herbie Hancock\n"
        "year: 1965\n---\n**artist**:: [[Herbie Hancock]]\n"
    )
    note = home / f"dump/music/people/{name}.md"
    note.parent.mkdir()
    note.write_text("---\nntype: person\norigin: human\n---\nMine.\n")
    return note


HANCOCK_PAGE = "# in the collection\n\n- [[Maiden Voyage]] (1965): writer"


def test_the_people_commands(service, home):  # noqa: F811
    note = with_a_people_note(home)
    text = note.read_text()
    service.run()

    assert run("notes", "people").splitlines() == [
        "To write: 1 notes (1 new, 0 updated)",
        "Up to date: 0",
        "Nothing written. Add --apply to write.",
    ]
    assert note.read_text() == text

    assert run("notes", "people", "--apply").splitlines() == [
        "To write: 1 notes (1 new, 0 updated)",
        "Up to date: 0",
        "Written: 1 notes",
    ]
    written = note.read_text()
    assert HANCOCK_PAGE in written
    assert run("notes", "people", "--apply").splitlines() == [
        "To write: 0 notes (0 new, 0 updated)",
        "Up to date: 1",
        "Written: 0 notes",
    ]
    assert note.read_text() == written

    album = home / "dump/music/albums/Maiden Voyage.md"
    album.write_text(album.read_text().replace("1965", "1966"))
    assert "To write: 1 notes (0 new, 1 updated)" in run("notes", "people")


def test_the_people_command_for_some_notes_only(service, home):  # noqa: F811
    with_a_people_note(home)
    service.run()
    output = run("notes", "people", "--name", "nothing like it")
    assert "To write: 0 notes (0 new, 0 updated)" in output
    output = run("notes", "people", "--name", "hancock")
    assert "To write: 1 notes (1 new, 0 updated)" in output


def test_the_people_command_creates_only_the_notes_asked_for(service, home):  # noqa: F811
    with_a_people_note(home).unlink()
    service.run()
    few = ("notes", "people", "--create", "--least", "1", "--name")
    assert "To create: 0 notes" in run(*few, "nothing like it")
    assert "To create: 1 notes" in run(*few, "hancock")


def test_the_people_command_shows_a_block_and_writes_nothing(service, home):  # noqa: F811
    note = with_a_people_note(home)
    text = note.read_text()
    service.run()
    output = run("notes", "people", "--show", "hancock")
    assert output == f"people/Herbie Hancock.md\n\n{HANCOCK_PAGE}\n\n"
    assert run("notes", "people", "--show", "nothing like it") == ""
    assert note.read_text() == text

    # Up to date, the block is still shown. Edited, it is the owner's.
    run("notes", "people", "--apply")
    assert run("notes", "people", "--show", "hancock") == output
    note.write_text(note.read_text().replace(": writer", ": wrote it all"))
    assert run("notes", "people", "--show", "hancock") == ""


def test_the_people_command_creates_notes_when_asked(service, home):  # noqa: F811
    note = with_a_people_note(home)
    note.unlink()
    service.run()

    assert "To create" not in run("notes", "people")
    # One noted album, where five are needed.
    assert "To create: 0 notes" in run("notes", "people", "--create")
    few = ("notes", "people", "--create", "--least", "1")
    assert run(*few).splitlines() == [
        "To write: 0 notes (0 new, 0 updated)",
        "To create: 1 notes",
        "Up to date: 0",
        "Nothing written. Add --apply to write.",
    ]
    assert "Created" not in run("notes", "people", "--least", "1", "--apply")
    assert not note.exists()

    assert run(*few, "--apply").splitlines() == [
        "To write: 0 notes (0 new, 0 updated)",
        "To create: 1 notes",
        "Up to date: 0",
        "Written: 0 notes",
        "Created: 1 notes",
    ]
    assert note.read_text().startswith(
        f"---\nntype: person\norigin: ai\nmb_artistid: {HH}\n---\n\n%% ai:begin "
    )
    assert HANCOCK_PAGE in note.read_text()


@pytest.mark.parametrize("least", ["0", "-1"])
@pytest.mark.parametrize("options", [(), ("--create", "--apply")])
def test_the_people_command_refuses_a_number_that_is_none(monkeypatch, least, options):
    def read_too_early(*args: object) -> None:
        raise AssertionError("something was read before the options were checked")

    monkeypatch.setattr("linernodes.cli.sync_commands.SyncService", read_too_early)
    output = run("notes", "people", *options, "--least", least, code=2)
    assert "Invalid value for '--least'" in output


def test_a_people_note_that_cannot_be_written_makes_the_command_fail(
    service,
    home,  # noqa: F811
    monkeypatch,
):
    from linernodes.knowledge_graph.note_people import NotePeople

    note = with_a_people_note(home)
    service.run()
    plan = NotePeople.plan

    def plan_then_edit(self, *args, **options):
        found = plan(self, *args, **options)
        note.write_text("Written meanwhile.\n")
        return found

    monkeypatch.setattr(NotePeople, "plan", plan_then_edit)
    assert run("notes", "people", "--apply", code=1).splitlines() == [
        "To write: 1 notes (1 new, 0 updated)",
        "Up to date: 0",
        "Skipped, not written (1)",
        "  Herbie Hancock.md changed since it was read",
        "Written: 0 notes",
    ]
    assert note.read_text() == "Written meanwhile.\n"

    # The same for a note to create, when the owner was faster.
    note.unlink()
    output = run(
        "notes", "people", "--create", "--least", "1", "--apply", code=1
    ).splitlines()
    assert output[-4:] == [
        "Skipped, not written (1)",
        "  Herbie Hancock.md already exists",
        "Written: 0 notes",
        "Created: 0 notes",
    ]
    assert note.read_text() == "Written meanwhile.\n"


def two_john_smiths() -> None:
    data = GraphData()
    for number in (11, 12):
        data.add_entity(
            EntityFactory.create_artist(
                "John Smith", id=f"artist:{mbid(number)}", mbid=mbid(number)
            )
        )
    with closing(KnowledgeGraphDB()) as graph:
        graph.replace_origin("manual", data)


def test_a_skipped_people_note_is_told_and_is_no_failure(service, home):  # noqa: F811
    with_a_people_note(home, "John Smith")
    service.run()
    two_john_smiths()
    assert run("notes", "people", "--apply").splitlines() == [
        "To write: 0 notes (0 new, 0 updated)",
        "Up to date: 0",
        "Skipped, several artists bear this name (1)",
        "  people/John Smith.md",
        "Written: 0 notes",
    ]


def test_sync_tells_how_many_people_notes_wait_and_writes_none(service, home):  # noqa: F811
    note = with_a_people_note(home)
    text = note.read_text()
    service.run()
    waiting = "; 1 people notes wait for linernodes notes people"
    assert SyncService().sync_credits().endswith(waiting)
    assert waiting in run("sync", code=1)
    assert note.read_text() == text

    run("notes", "people", "--apply")
    assert "people notes wait" not in SyncService().sync_credits()


def test_sync_does_not_count_the_notes_that_could_be_created(
    service,
    home,  # noqa: F811
    monkeypatch,
):
    from linernodes.knowledge_graph.note_people import NotePeople

    note = with_a_people_note(home)
    note.unlink()
    service.run()
    # Everybody earns a note here.
    monkeypatch.setattr(NotePeople.plan, "__defaults__", ("", False, 1))
    assert "people notes wait" not in SyncService().sync_credits()


def test_notes_check_tells_which_people_notes_need_a_look(service, home):  # noqa: F811
    note = with_a_people_note(home)
    (note.parent / "John Smith.md").write_text(note.read_text())
    service.run()
    two_john_smiths()
    run("notes", "people", "--apply")
    note.write_text(note.read_text().replace(": writer", ": wrote it all"))
    lines = run("notes", "check").splitlines()
    several = lines.index("several artists bear this name (1)")
    assert lines[several + 1] == "  people/John Smith.md"
    edited = lines.index("edited AI blocks (1)")
    assert lines[edited + 1] == "  people/Herbie Hancock.md: collection"


def test_notes_check_tells_which_identifiers_are_unclear(service, home):  # noqa: F811
    note = with_a_people_note(home)
    note.write_text(note.read_text().replace("---\nM", f"mb_artistid: [{HH}]\n---\nM"))
    service.run()
    lines = run("notes", "check").splitlines()
    unclear = lines.index("unclear mb_artistid (1)")
    assert lines[unclear + 1] == "  people/Herbie Hancock.md"
    assert "Skipped, unclear mb_artistid (1)" in run("notes", "people")


def test_a_file_whose_name_is_no_text_stops_no_notes_command(service, home):  # noqa: F811
    note = with_a_people_note(home)
    album = home / "dump/music/albums/Maiden Voyage.md"
    service.run()
    name = os.fsdecode(b"\xff.md")
    (note.parent / name).write_text(note.read_text())
    (album.parent / name).write_text(album.read_text().replace("title: ", "alias: "))
    conflict = os.fsdecode(b"\xff.sync-conflict-20261228-101010-ABCDEFG.md")
    (note.parent / conflict).write_text("")
    why = "\\xff.md: its name is not valid UTF-8"
    for command, folder in (("people", "people"), ("credits", "albums")):
        output = run("notes", command, "--apply")
        assert f"Skipped, unreadable (1)\n  {folder}/{why}\n" in output
        assert "Written: 1 notes" in output
    output = run("notes", "check")
    assert f"unreadable (2)\n  albums/{why}\n  people/{why}\n" in output
    assert "people/\\xff.sync-conflict-20261228-101010-ABCDEFG.md" in output


def test_the_sync_service_gives_the_people_notes(service):
    from linernodes.knowledge_graph.note_people import NotePeople

    assert isinstance(SyncService().note_people, NotePeople)


# The music heard but not owned. The most heard has the highest IDs: no order is an accident.

HOMEWORK, SAFARI, POSSE = map(mbid, range(20, 23))
AIR, DAFT, SNOOP, BASSIST = map(mbid, range(30, 34))
VARIOUS = "89ad4ac3-39f7-470e-963a-56509c546377"


def heard_albums() -> list:
    """Three albums the library lacks: one heard five times, two heard three times."""
    # Herbie Hancock is on the first: the library has him already.
    posse = match(POSSE, (SNOOP, "Snoop"), (HH, "Herbie Hancock"))
    return [
        *plays(5, IN_2020, posse, "Posse"),
        *plays(3, IN_2020 + 10, match(SAFARI, (AIR, "Air")), "Moon Safari"),
        *plays(3, IN_2020 + 20, match(HOMEWORK, (DAFT, "Daft Punk")), "Homework"),
    ]


def is_heard(identity: str) -> bool:
    """Whether the listens have put that album or artist in the graph."""
    with closing(KnowledgeGraphDB()) as graph:
        return bool(
            graph.conn.execute(
                "SELECT 1 FROM entity_origins WHERE entity_id = ? AND origin = 'listenbrainz'",
                (identity,),
            ).fetchone()
        )


def posse_answer() -> dict:
    snoop = person(SNOOP, "Snoop")
    recording = {
        "id": "rec2",
        "relations": [credit(person(BASSIST, "A Bassist"), "instrument", "bass")],
    }
    return {
        "id": POSSE,
        "title": "Posse",
        "artist-credit": [{"name": "Snoop", "artist": snoop}],
        "media": [{"position": 1, "tracks": [{"position": 1, "recording": recording}]}],
    }


def questions() -> tuple:
    """Everything `enrich` could ask or tell without `--heard`."""
    service = EnrichService()
    return (
        service.pending(),
        service.pending(credited=True),
        service.pending(refresh=True),
        service.status(),
        service.status(credited=True),
        service.report(),
    )


def test_heard_music_is_asked_after_the_rest_the_most_heard_first(service, hear):  # noqa: F811
    hear(*heard_albums())
    found = service.pending(heard=True)
    assert found.releases == [REL, POSSE, HOMEWORK, SAFARI]
    assert found.artists == [HH, RC, SNOOP, AIR, DAFT]
    assert found.wikidata == [HH, RC, SNOOP, AIR, DAFT]


def test_without_heard_nothing_more_is_asked(service, hear):  # noqa: F811
    before = questions()
    assert before[0].releases == [REL]
    hear(*heard_albums())
    assert is_heard(f"album:{POSSE}")
    assert questions() == before


def test_somebody_the_credits_name_is_asked_about_even_when_heard(service, hear):  # noqa: F811
    service.run(limit=1)
    before = questions()
    assert GC in before[0].wikidata and GC in before[1].artists
    hear(*plays(3, IN_2020, match(None, (GC, "George Coleman"))))
    assert is_heard(f"artist:{GC}")
    assert questions() == before


def test_the_answers_about_heard_music_bring_no_question_without_heard(
    service,
    web,  # noqa: F811
    hear,  # noqa: F811
):
    service.run()
    before = questions()
    hear(*heard_albums())
    web.route.release[POSSE] = posse_answer()
    result = EnrichService().run(heard=True, limit=1)
    assert result.kept == 1
    assert ("Posse", "contributor", "bass", "A Bassist") in credits()
    # Nobody would have asked about the bassist of an album that is only heard.
    assert questions() == before


def test_a_run_without_heard_asks_about_no_heard_music(service, web, hear):  # noqa: F811
    hear(*heard_albums())
    assert is_heard(f"album:{POSSE}") and is_heard(f"artist:{SNOOP}")
    service.run()
    assert asked(web) == ALL
    form = web.requests[-1][3]
    assert HH.encode() in form
    assert not [who for who in (AIR, DAFT, SNOOP) if who.encode() in form]


def test_a_run_with_heard_asks_about_albums_and_artists(service, web, hear):  # noqa: F811
    hear(*heard_albums())
    web.route.release[POSSE] = posse_answer()
    service.run(heard=True)
    paths = asked(web)
    assert [p for p in paths if p.startswith("release/")] == [
        f"release/{key}" for key in (REL, POSSE, HOMEWORK, SAFARI)
    ]
    # Snoop is still to ask about once the credits of the album have named them.
    assert [p for p in paths if p.startswith("artist/")] == [
        f"artist/{key}" for key in (HH, RC, SNOOP, AIR, DAFT)
    ]
    assert DAFT.encode() in web.requests[-1][3]
    pending = EnrichService().pending(heard=True)
    assert pending.requests == 0


def test_a_limit_with_heard_takes_the_most_heard_first(service, web, hear):  # noqa: F811
    service.run()
    before = len(asked(web))
    hear(*heard_albums())
    result = EnrichService().run(heard=True, limit=1)
    assert asked(web)[before:] == [f"release/{POSSE}"]
    assert result.requests == 1 and "1 requests" in result.stopped


def test_status_with_heard_counts_the_heard_music_too(service, web, hear):  # noqa: F811
    service.run()
    hear(*heard_albums())
    assert service.status(heard=True) == {
        "albums": {"concerned": 4, "kept": 1, "not found": 0, "to ask": 3},
        "artists": {"concerned": 5, "kept": 2, "not found": 0, "to ask": 3},
        "artists on Wikidata": {
            "concerned": 7,
            "kept": 0,
            "not found": 4,
            "to ask": 3,
        },
    }


def test_various_artists_are_heard_and_never_asked_about(service, hear):  # noqa: F811
    hear(*plays(3, IN_2020, match(SAFARI, (VARIOUS, "Various Artists")), "Hits"))
    assert is_heard(f"artist:{VARIOUS}")
    found = service.pending(heard=True)
    assert found.releases == [REL, SAFARI]
    assert VARIOUS not in found.artists + found.wikidata


def test_the_credits_of_a_heard_album_stay_after_a_sync_and_a_rebuild(
    service,
    web,  # noqa: F811
    hear,  # noqa: F811
):
    hear(*heard_albums())
    web.route.release[POSSE] = posse_answer()
    service.run(heard=True)
    web.route = None  # any request now fails the test
    links = credits()
    assert ("Posse", "performed_by", "", "Snoop") in links
    assert ("Posse", "contributor", "bass", "A Bassist") in links
    SyncService().sync()
    assert credits() == links
    SyncService().rebuild()
    assert credits() == links


def test_rebuild_counts_the_listens_of_somebody_only_the_credits_name(service, hear):  # noqa: F811
    service.run()
    hear(*plays(1, IN_2020, match(None, (GC, "George Coleman"))))

    def rows() -> list[tuple]:
        with closing(KnowledgeGraphDB()) as graph:
            return [
                tuple(row) for row in graph.conn.execute("SELECT * FROM entity_listens")
            ]

    assert rows() == [(f"artist:{GC}", 1, IN_2020, IN_2020)]
    SyncService().rebuild()
    assert rows() == [(f"artist:{GC}", 1, IN_2020, IN_2020)]


def test_the_answer_about_an_album_bought_since_is_kept(
    service,
    web,  # noqa: F811
    hear,  # noqa: F811
    library,  # noqa: F811
):
    tune = {"title": "Bought", "artist": "Snoop"}
    hear(*plays(3, IN_2020, match(POSSE, (SNOOP, "Snoop")), "Posse", **tune))
    web.route.release[POSSE] = posse_answer()
    service.run(heard=True)
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute(
            "UPDATE items SET title = 'Bought', artist = 'Snoop', artists = 'Snoop', "
            "mb_artistids = ? WHERE id = 3",
            (SNOOP,),
        )
    SyncService().sync_library()
    hear()
    SyncService().sync_credits()
    with closing(KnowledgeGraphDB()) as graph:
        assert graph.get_entity(f"album:{POSSE}") is None
    with LookupStore() as lookups:
        assert POSSE in lookups.keys("musicbrainz", "release", found=True)


def test_sync_does_not_say_that_heard_albums_wait(service, hear):  # noqa: F811
    hear(*heard_albums())
    assert is_heard(f"album:{POSSE}")
    assert "1 albums wait for linernodes enrich" in SyncService().sync_credits()


def test_the_enrich_command_with_heard(service, web, hear):  # noqa: F811
    def concerned(output: str) -> list[int]:
        rows = [re.findall(r"\d+", x) for x in output.splitlines() if "│" in x]
        return [int(row[0]) for row in rows if row]

    before = run("enrich", "--status")
    hear(*heard_albums())
    assert run("enrich", "--status") == before
    assert concerned(before) == [1, 2, 2]
    assert concerned(run("enrich", "--status", "--heard")) == [4, 5, 5]
    assert not web.requests
    run("enrich", "--heard", "--limit", "2")
    assert set(asked(web)) >= {f"release/{REL}"} and len(asked(web)) == 2
    run("enrich", "--heard")
    assert f"release/{POSSE}" in asked(web) and f"artist/{SNOOP}" in asked(web)


def listens_table() -> list[tuple]:
    with closing(KnowledgeGraphDB()) as graph:
        return [
            tuple(row)
            for row in graph.conn.execute(
                "SELECT * FROM entity_listens ORDER BY entity_id"
            )
        ]


def whole_graph() -> list[str]:
    with closing(sqlite3.connect(SyncService().db_path)) as conn:
        return [line for line in conn.iterdump() if "sqlite_sequence" not in line]


def test_one_sync_is_enough_to_count_who_the_credits_name(service, hear):  # noqa: F811
    run("notes", "import", "--apply")
    service.run()
    # As in a new library file: the credits come after the history step.
    with closing(KnowledgeGraphDB()) as graph:
        graph.replace_origin("musicbrainz", GraphData())
    nameless = {**match(SAFARI), "artist_mbids": [GC]}
    hear(*plays(3, IN_2020, nameless, "Moon Safari"))
    assert f"artist:{GC}" not in {row[0] for row in listens_table()}
    run("sync")
    rows, graph = listens_table(), whole_graph()
    assert (f"artist:{GC}", 3, IN_2020, IN_2020 + 2) in rows
    run("sync")
    assert listens_table() == rows
    assert whole_graph() == graph


def test_the_history_line_does_not_change_once_musicbrainz_was_asked(
    service,
    web,  # noqa: F811
    hear,  # noqa: F811
):
    said = hear(*heard_albums())
    assert said.endswith(", 3 albums and 3 artists heard but not owned")
    web.route.release[POSSE] = posse_answer()
    web.route.artist[SNOOP] = {**person(SNOOP, "Snoop"), "relations": []}
    service.run(heard=True)
    assert ("Posse", "performed_by", "", "Snoop") in credits()
    assert hear().endswith(", 3 albums and 3 artists heard but not owned")


def test_a_refresh_with_heard_asks_first_what_was_never_asked(service, web, hear):  # noqa: F811
    service.run()
    before = len(asked(web))
    hear(*heard_albums())
    found = service.pending(refresh=True, heard=True)
    assert found.releases == [POSSE, HOMEWORK, SAFARI, REL]
    assert found.artists[:3] == [SNOOP, AIR, DAFT]
    EnrichService().run(refresh=True, heard=True, limit=1)
    assert asked(web)[before:] == [f"release/{POSSE}"]


def test_the_musicians_of_a_heard_album_are_asked_about_with_both_options(
    service,
    web,  # noqa: F811
    hear,  # noqa: F811
):
    service.run(credited=True)
    before = service.pending(credited=True), service.status(credited=True)
    hear(*heard_albums())
    web.route.release[POSSE] = posse_answer()
    EnrichService().run(heard=True, limit=1)
    assert ("Posse", "contributor", "bass", "A Bassist") in credits()
    assert (service.pending(credited=True), service.status(credited=True)) == before
    asked_before = len(asked(web))
    EnrichService().run(credited=True)
    assert len(asked(web)) == asked_before
    found = service.pending(credited=True, heard=True)
    assert found.artists == [SNOOP, AIR, DAFT, BASSIST]
    assert found.wikidata[-1] == BASSIST


def test_a_heard_artist_stays_one_once_answered(service, web, hear):  # noqa: F811
    service.run()
    before = questions()
    hear(*heard_albums())
    band = {**QUINTET, "artist": {**person(PICKED, "A Band"), "type": "Group"}}
    web.route.artist[SNOOP] = {**person(SNOOP, "Snoop"), "relations": [band]}
    EnrichService().run(heard=True)
    assert ("Snoop", "member_of", "", "A Band") in credits()
    assert questions() == before
    assert service.status(heard=True)["artists"]["concerned"] == 5


def test_the_answer_about_a_heard_musician_brings_no_question(service, web, hear):  # noqa: F811
    # George Coleman is in the credits of an owned album, and heard: only --heard asked.
    service.run()
    before = service.pending(), service.status(), service.report()
    hear(*plays(3, IN_2020, match(None, (GC, "George Coleman"))))
    band = {**QUINTET, "artist": {**person(PICKED, "A Band"), "type": "Group"}}
    web.route.artist[GC] = {**COLEMAN, "relations": [band]}
    EnrichService().run(heard=True, limit=1)
    assert ("George Coleman", "member_of", "", "A Band") in credits()
    assert (service.pending(), service.status(), service.report()) == before


def test_what_credited_asked_still_counts_once_heard(service, web, hear):  # noqa: F811
    band = {**QUINTET, "artist": {**person(PICKED, "A Band"), "type": "Group"}}
    web.route.artist[GC] = {**COLEMAN, "relations": [band]}
    service.run(credited=True)
    before = questions()
    hear(*plays(3, IN_2020, match(None, (GC, "George Coleman"))))
    assert questions() == before
    EnrichService().run(heard=True, refresh=True)
    assert questions()[3:5] == before[3:5]


def test_a_namesake_only_heard_changes_no_influence(service, web, hear):  # noqa: F811
    # Wikidata names somebody without an ID; the listens know an artist of that name.
    def cell(value: str) -> dict:
        return {"value": value}

    row = {
        "mbid": cell(HH),
        "artist": cell("http://www.wikidata.org/entity/Q1"),
        "artistLabel": cell("Herbie Hancock"),
        "link": cell("http://www.wikidata.org/prop/direct/P737"),
        "other": cell("http://www.wikidata.org/entity/Q2"),
        "otherLabel": cell("Snoop"),
        "person": cell("true"),
    }
    web.route.wikidata = [row]
    service.run()

    def influences() -> set[str]:
        with closing(KnowledgeGraphDB()) as graph:
            rows = graph.conn.execute(
                "SELECT target_id FROM relationships WHERE origin = 'wikidata'"
            )
            return {found[0] for found in rows}

    assert influences() == {"artist:name:snoop"}
    hear(*heard_albums())
    SyncService().sync_credits()
    assert influences() == {"artist:name:snoop"}


# What is of the collection does not change with what is only heard

NAMESAKE, DEE, OTHER_AIR = map(mbid, range(70, 73))
A_BAND = {**person(PICKED, "A Band"), "type": "Group"}
IN_A_BAND = {**QUINTET, "artist": A_BAND}


def write_note(home, place: str, *header: str, body: str = "") -> None:  # noqa: F811
    path = home / f"dump/music/{place}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = "".join(f"{line}\n" for line in header)
    path.write_text(f"---\norigin: human\n{fields}---\n{body}\n")


def album(home, name: str, *header: str, body: str = "") -> None:  # noqa: F811
    write_note(home, f"albums/{name}", "ntype: album", f"title: {name}", *header, body=body)  # fmt: skip


def influence(who: str, name: str, on: str, on_id: str = "") -> dict:
    """Wikidata says that `on` influenced `who`."""
    row = {
        "mbid": who,
        "artist": "http://www.wikidata.org/entity/Q1",
        "artistLabel": name,
        "link": "http://www.wikidata.org/prop/direct/P737",
        "other": f"http://www.wikidata.org/entity/Q{sum(map(ord, on))}",
        "otherLabel": on,
        "person": "true",
        "otherMbid": on_id,
    }
    return {key: {"value": value} for key, value in row.items() if value}


def collection() -> dict[str, object]:
    """Everything the owner's notes and the default enrichment tell."""
    sync_service, service = SyncService(), EnrichService()
    data = sync_service.notes.graph_data(sync_service.library.db)
    written = known_as("note")
    with closing(KnowledgeGraphDB()) as graph:
        named = {i: graph.get_entity(i).name for i in written}
    return {
        "credits": sync_service.note_credits.plan(),
        "people": sync_service.note_people.plan(create=True, least=1),
        "check": run("notes", "check"),
        "said": (sorted(data.entities), sorted(data.relationships)),
        "written": named,
        "pending": service.pending(),
        "refresh": service.pending(refresh=True).wikidata,
        "status": service.status(),
        "report": service.report(),
    }


@pytest.fixture
def small_world(service, web, home):  # noqa: F811
    """Notes with links and people notes, and every answer the default enrichment asks for."""
    album(
        home,
        "Maiden Voyage",
        f"mb_albumid: {REL}",
        "albumartist: Herbie Hancock",
        body="artist:: [[Herbie Hancock]]\npersonnel:: [[Ron Carter]]\n"
        "recommended_by:: [[A Bassist]]",
    )
    album(home, "Demo", "albumartist: Snoop", body="artist:: [[Snoop]]")
    album(home, "Dee Songs", "albumartist: Dee", body="artist:: [[Dee]]")
    album(
        home,
        "Moon Safari",
        f"mb_albumid: {SAFARI}",
        "albumartist: Air",
        "year: 1998",
        body="artist:: [[Air]]",
    )
    for name in ("Snoop", "Herbie Hancock", "Dee", "George Coleman", "Air"):
        write_note(home, f"people/{name}", "ntype: person")
    web.route.release[SAFARI] = {
        "id": SAFARI,
        "title": "Moon Safari",
        "artist-credit": [{"name": "Air", "artist": person(AIR, "Air")}],
    }
    web.route.wikidata = [
        influence(HH, "Herbie Hancock", "Dee"),
        influence(SNOOP, "Snoop", "Herbie Hancock", HH),
        influence(SNOOP, "Snoop", "Dee"),
        influence(SNOOP, "Snoop", "Ron Carter", mbid(74)),
    ]
    SyncService().sync_notes()
    service.run()
    SyncService().sync_credits()
    service.run()
    SyncService().sync_credits()
    return home


def heard_world() -> list:
    """Namesakes of everybody the notes name, and a noted album under another title."""
    remastered = "Moon Safari [Remastered] FLAC"
    return [
        *plays(9, IN_2020, match(POSSE, (SNOOP, "Snoop")), "Posse"),
        *plays(8, IN_2020 + 10, match(SAFARI, (AIR, "Air")), remastered),
        *plays(7, IN_2020 + 20, match(HOMEWORK, (DEE, "Dee")), "Homework"),
        *plays(6, IN_2020 + 30, match(None, (OTHER_AIR, "Air"))),
        *plays(5, IN_2020 + 40, match(None, (NAMESAKE, "Herbie Hancock"))),
        *plays(4, IN_2020 + 50, match(None, (GC, "George Coleman"))),
    ]


def test_what_is_only_heard_changes_nothing_of_the_collection(
    small_world,
    web,  # noqa: F811
    hear,  # noqa: F811
):
    before = collection()
    people = before["people"].blocks
    assert people["people/Snoop.md"] == "# in the collection\n\n- [[Demo]]"
    assert "Influenced by [[Dee]]." in people["people/Herbie Hancock.md"]
    assert "[[Herbie Hancock]]" in before["credits"].blocks["albums/Maiden Voyage.md"]
    assert before["pending"].requests == 0

    hear(*heard_world())
    assert collection() == before
    run("sync")
    assert is_heard(f"artist:{SNOOP}") and is_heard(f"artist:{DEE}")
    assert collection() == before

    posse = posse_answer()
    tracks = posse["media"][0]["tracks"][0]["recording"]["relations"]
    tracks += [
        credit(person(NAMESAKE, "Herbie Hancock"), "instrument", "piano"),
        credit(person(RC, "Ronald Levin Carter"), "instrument", "bass"),
        {
            "type": "performance",
            "target-type": "work",
            "attributes": [],
            "work": {
                "id": "w1",
                "title": "Dolphin Dance",
                "relations": [credit(person(NAMESAKE, "Herbie Hancock"), "writer")],
            },
        },
    ]
    web.route.release[POSSE] = posse
    taught = {**IN_A_BAND, "type": "teacher", "artist": HANCOCK}
    web.route.artist[SNOOP] = {**person(SNOOP, "Snoop"), "relations": [taught]}
    web.route.artist[GC] = {**COLEMAN, "relations": [IN_A_BAND, taught]}
    EnrichService().run(heard=True, limit=1)
    assert ("Posse", "contributor", "bass", "A Bassist") in credits()
    assert collection() == before
    run("sync")
    assert collection() == before

    EnrichService().run(heard=True)
    assert ("George Coleman", "member_of", "", "A Band") in credits()
    taught_by = {who for who, kind, _, _ in credits() if kind == "taught_by"}
    assert taught_by == {"Herbie Hancock"}
    assert ("Snoop", "influenced_by", "", "Ron Carter") in credits("wikidata")
    assert collection() == before
    run("sync")
    assert collection() == before
    graph = whole_graph()
    run("sync")
    assert whole_graph() == graph
    run("database", "rebuild")
    assert collection() == before


def test_a_note_naming_a_musician_of_a_heard_album_adds_nothing_to_ask(
    service,
    web,  # noqa: F811
    home,  # noqa: F811
    hear,  # noqa: F811
):
    album(home, "Demo", body="recommended_by:: [[A Bassist]]\npersonnel:: [[Snoop]]")
    SyncService().sync_notes()
    service.run()
    before = questions()
    hear(*heard_albums())
    web.route.release[POSSE] = posse_answer()
    EnrichService().run(heard=True, limit=1)
    for _ in range(2):
        run("sync")
        assert {"artist:name:abassist", "artist:name:snoop"} <= known_as("note")
        assert not {f"artist:{BASSIST}", f"artist:{SNOOP}"} & known_as("note")
        assert questions() == before
    sent = len(web.requests)
    EnrichService().run()
    assert len(web.requests) == sent


def test_a_people_note_whose_id_is_only_heard_owns_nobody(service, web, home, hear):  # noqa: F811
    # As without the listens: the graph of the collection knows nobody under that ID.
    album(home, "Maiden Voyage", f"mb_albumid: {REL}", body="artist:: [[Snoop]]")
    write_note(home, "people/Somebody", "ntype: person", f"mb_artistid: {SNOOP}")
    SyncService().sync_notes()
    service.run()
    before = SyncService().note_people.plan()
    hear(*heard_albums())
    assert SyncService().note_people.plan() == before


def test_a_note_can_join_somebody_heard_by_writing_their_id(service, home, hear):  # noqa: F811
    hear(*heard_albums())
    album(
        home,
        "Demo",
        f"mb_albumartistid: {SNOOP}",
        "albumartist: Snoop",
        body="artist:: [[Snoop]]",
    )
    write_note(home, "people/Snoop", "ntype: person", f"mb_artistid: {SNOOP}")
    SyncService().sync_notes()
    assert f"artist:{SNOOP}" in known_as("note")
    assert SNOOP in EnrichService().pending().artists
    blocks = SyncService().note_people.plan().blocks
    assert blocks["people/Snoop.md"].endswith("- [[Demo]]")


@pytest.mark.parametrize("bring_up_to_date", [True, False])
def test_a_noted_album_heard_under_another_title_keeps_its_description(
    service,
    home,  # noqa: F811
    hear,  # noqa: F811
    bring_up_to_date,
):
    note = ("albumartist: Air", "year: 1998")
    album(home, "Moon Safari", f"mb_albumid: {SAFARI}", *note)
    if bring_up_to_date:
        SyncService().sync_notes()
    hear(*plays(3, IN_2020, match(SAFARI, (AIR, "Air")), "Moon Safari FLAC"))
    run("sync")

    def described() -> tuple:
        with closing(KnowledgeGraphDB()) as graph:
            found = graph.get_entity(f"album:{SAFARI}")
        return found.name, found.artist_credit, found.metadata

    assert described() == ("Moon Safari", "Air", {"year": 1998})
    service.run()  # MusicBrainz does not know it
    unknown = [f"Air – Moon Safari ({SAFARI})"]
    assert service.report()["albums MusicBrainz does not know"] == unknown
    run("sync")
    rows = [line for line in whole_graph() if "entity_listens" in line]
    run("database", "rebuild")
    assert described() == ("Moon Safari", "Air", {"year": 1998})
    assert EnrichService().report()["albums MusicBrainz does not know"] == unknown
    assert [line for line in whole_graph() if "entity_listens" in line] == rows


def test_an_album_picked_by_hand_is_no_heard_music_once_heard(service, web, hear):  # noqa: F811
    with LookupStore() as lookups:
        lookups.want("release", POSSE)
    web.route.release[POSSE] = {**posse_answer(), "media": []}
    service.run()
    before = questions()
    bare = before[-1]["albums without any credit in MusicBrainz"]
    assert bare == ["Snoop – Posse"]
    hear(*plays(3, IN_2020, match(POSSE, (SNOOP, "Snoop")), "POSSE (FLAC)"))
    SyncService().sync_credits()
    assert is_heard(f"album:{POSSE}") and questions() == before
    assert service.pending(refresh=True, heard=True).releases.count(POSSE) == 1
    EnrichService().run(heard=True)
    assert questions() == before


@pytest.mark.parametrize("who", [GC, MDQ], ids=["credited", "band"])
def test_credited_tells_the_same_whether_heard_ran_before_or_not(
    service,
    web,  # noqa: F811
    hear,  # noqa: F811
    who,
):
    web.route.artist[GC] = {**COLEMAN, "relations": [IN_A_BAND]}
    web.route.artist[MDQ] = {**QUINTET["artist"], "relations": [IN_A_BAND]}
    hear(*plays(3, IN_2020, match(None, (who, "Somebody"))))
    service.run(credited=True)
    alone = EnrichService().status(credited=True), EnrichService().status()
    assert alone[0]["artists on Wikidata"]["concerned"] == 5
    default_lookups_path().unlink()
    with closing(KnowledgeGraphDB()) as graph:
        for origin in ("musicbrainz", "wikidata"):
            graph.replace_origin(origin, GraphData())
    EnrichService().run()
    plain = EnrichService().status()
    EnrichService().run(heard=True)
    assert EnrichService().status() == plain
    if who == GC:  # his answer is the last thing --credited would ask for
        assert EnrichService().status(credited=True) == alone[0]
    EnrichService().run(credited=True)
    found = EnrichService().status(credited=True), EnrichService().status()
    assert found == alone


def test_with_both_options_the_musicians_of_the_library_are_not_heard_music(
    service,
    web,  # noqa: F811
    hear,  # noqa: F811
):
    web.route.artist[GC] = {**COLEMAN, "relations": [IN_A_BAND]}
    hear(*plays(3, IN_2020, match(None, (GC, "George Coleman"))))
    service.run(credited=True, heard=True)
    assert EnrichService().status()["artists on Wikidata"]["concerned"] == 5


def test_the_answer_about_a_heard_artist_bought_since_counts(
    service,
    web,  # noqa: F811
    hear,  # noqa: F811
    library,  # noqa: F811
):
    service.run()
    hear(*plays(3, IN_2020, match(None, (SNOOP, "Snoop"))))
    web.route.artist[SNOOP] = {**person(SNOOP, "Snoop"), "relations": [IN_A_BAND]}
    EnrichService().run(heard=True)
    assert EnrichService().status()["artists on Wikidata"]["concerned"] == 4
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute(
            "UPDATE items SET artist = 'Snoop', artists = 'Snoop', mb_artistids = ? "
            "WHERE id = 3",
            (SNOOP,),
        )
    SyncService().sync()
    assert EnrichService().status()["artists on Wikidata"]["concerned"] == 6


def test_links_written_without_an_answer_stay_of_the_collection(service, web, hear):  # noqa: F811
    with closing(KnowledgeGraphDB()) as graph:
        bassist = EntityFactory.create_artist(
            "A Bassist", id=f"artist:{BASSIST}", mbid=BASSIST
        )
        graph.add_entity(bassist, origin="musicbrainz")
        graph.add_relationship(
            make_relationship(
                f"album:{REL}",
                f"artist:{BASSIST}",
                RelationshipType.CONTRIBUTOR,
                "musicbrainz",
                role="bass",
            )
        )
    service.run()
    before = questions()
    assert BASSIST in before[1].artists
    hear(*heard_albums(), *plays(3, IN_2020, match(None, (BASSIST, "A Bassist"))))
    web.route.release[POSSE] = posse_answer()
    EnrichService().run(heard=True, limit=1)
    assert ("Posse", "contributor", "bass", "A Bassist") in credits()
    assert questions() == before
    # As a musician of the credits, --credited would have asked about them.
    web.route.artist[BASSIST] = {
        **person(BASSIST, "A Bassist"),
        "relations": [IN_A_BAND],
    }
    plain = EnrichService().status()
    EnrichService().run(heard=True)
    assert EnrichService().status() == plain
    concerned = EnrichService().status(credited=True)["artists on Wikidata"]
    assert concerned["concerned"] == plain["artists on Wikidata"]["concerned"] + 1


def test_the_report_leaves_out_the_answers_about_heard_music(service, web, hear):  # noqa: F811
    # The artist beets gives is a name that only the heard music makes somebody's.
    written_as("Snoop")
    service.run()
    before = service.report()
    assert "MusicBrainz says 'Herbie Hancock'" in before[DIFFERS][0]
    hear(*heard_albums())
    web.route.release[POSSE] = posse_answer()
    EnrichService().run(heard=True)
    with LookupStore() as lookups:
        for kind, key in (("release", POSSE), ("artist", SNOOP)):
            lookups.put("musicbrainz", kind, key, b'{"id": 1, "relations": 5}', "")
    assert service.report() == before


def test_a_namesake_changes_no_influence_once_asked_about(service, web, hear):  # noqa: F811
    web.route.wikidata = [influence(HH, "Herbie Hancock", "Snoop")]
    service.run()
    hear(*heard_albums())
    web.route.artist[SNOOP] = {**person(SNOOP, "Snoop"), "relations": []}
    EnrichService().run(heard=True)
    link = ("Herbie Hancock", "influenced_by", "", "Snoop")
    assert credits("wikidata") == {link}
    with closing(KnowledgeGraphDB()) as graph:
        (target,) = graph.conn.execute(
            "SELECT target_id FROM relationships WHERE origin = 'wikidata'"
        ).fetchone()
    assert target == "artist:name:snoop"


def test_a_rebuild_reads_the_answer_about_a_heard_musician_a_note_names(
    service,
    web,  # noqa: F811
    home,  # noqa: F811
    hear,  # noqa: F811
):
    album(home, "Demo", body="personnel:: [[George Coleman]]")
    hear(*plays(3, IN_2020, match(None, (GC, "George Coleman"))))
    web.route.artist[GC] = {**COLEMAN, "relations": [IN_A_BAND]}
    service.run(heard=True)
    run("database", "rebuild")
    assert f"artist:{GC}" in known_as("note")
    graph = whole_graph()
    run("sync")
    assert whole_graph() == graph


def test_the_progress_bar_counts_the_heard_music(service, hear, monkeypatch):  # noqa: F811
    from rich.progress import Progress

    totals = []
    add_task = Progress.add_task

    def noted(self, description, total=None, **options):
        totals.append(total)
        return add_task(self, description, total=total, **options)

    monkeypatch.setattr(Progress, "add_task", noted)
    hear(*heard_albums())
    waiting = service.pending(heard=True).requests
    assert waiting > service.pending().requests
    run("enrich", "--heard")
    assert totals == [waiting]


def test_a_heard_album_does_not_rename_an_artist_of_the_library(
    service,
    web,  # noqa: F811
    home,  # noqa: F811
    hear,  # noqa: F811
    library,  # noqa: F811
):
    kanye = mbid(75)
    album(home, "Solo", body="artist:: [[Kanye]]")
    album(home, "Demo", body="artist:: [[Ye]]")
    for name in ("Kanye", "Ye"):
        write_note(home, f"people/{name}", "ntype: person")
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute(
            "UPDATE items SET artist = 'Kanye', artists = 'Kanye', mb_artistids = ? "
            "WHERE id = 3",
            (kanye,),
        )
    SyncService().sync_library()
    SyncService().sync_notes()
    service.run()  # MusicBrainz does not know the artist by this ID
    before = SyncService().note_people.plan().blocks, known_as("note")
    assert before[0]["people/Kanye.md"].endswith("- [[Solo]]")
    assert before[0]["people/Ye.md"].endswith("- [[Demo]]")
    hear(*plays(3, IN_2020, match(POSSE, (kanye, "Ye")), "Posse"))
    web.route.release[POSSE] = {
        **posse_answer(),
        "artist-credit": [{"name": "Ye", "artist": person(kanye, "Ye")}],
    }
    EnrichService().run(heard=True)
    SyncService().sync_notes()
    assert ("Posse", "performed_by", "", "Kanye") in credits()
    assert (SyncService().note_people.plan().blocks, known_as("note")) == before


def test_heard_albums_do_not_make_a_name_more_usual(service, web, hear):  # noqa: F811
    def called(name: str, times: int) -> list[dict]:
        return [credit(person(PICKED, name), "instrument", f"flute {i}") for i in range(times)]  # fmt: skip

    web.route.release[REL] = {
        **MAIDEN_VOYAGE,
        "relations": [*called("吉村弘", 1), *called("ヨシムラ", 2)],
    }
    service.run()
    hear(*heard_albums())
    web.route.release[POSSE] = {**posse_answer(), "relations": called("吉村弘", 5)}
    EnrichService().run(heard=True)
    assert ("Posse", "contributor", "flute 1", "ヨシムラ") in credits()


def test_the_kept_answer_about_a_musician_of_a_heard_album_is_read(service, web, hear):  # noqa: F811
    service.run()
    with LookupStore() as lookups:  # asked when the library had an album of theirs
        answer = {**person(BASSIST, "A Bassist"), "relations": [IN_A_BAND]}
        lookups.put("musicbrainz", "artist", BASSIST, json.dumps(answer).encode(), "")
    service.apply()
    assert ("A Bassist", "member_of", "", "A Band") not in credits()
    before = questions()
    hear(*heard_albums())
    web.route.release[POSSE] = posse_answer()
    EnrichService().run(heard=True, limit=1)
    assert ("A Bassist", "member_of", "", "A Band") in credits()
    assert questions() == before


def test_the_answer_about_a_band_no_longer_heard_enough_stays(service, web, hear):  # noqa: F811
    service.run()
    before = questions()
    hear(*plays(3, IN_2020, match(None, (MDQ, "Miles Davis Quintet"))))
    web.route.artist[MDQ] = {**QUINTET["artist"], "relations": [IN_A_BAND]}
    EnrichService().run(heard=True)
    link = ("Miles Davis Quintet", "member_of", "", "A Band")
    assert link in credits()
    ConfigManager().set("listenbrainz", "min_listens", 10)
    hear()
    SyncService().sync_credits()
    assert link in credits()
    assert questions() == before


def test_a_note_describes_whom_it_joins_and_the_listens_nobody(
    service,
    web,  # noqa: F811
    home,  # noqa: F811
    hear,  # noqa: F811
):
    hear(*heard_albums())
    web.route.artist[SNOOP] = {**person(SNOOP, "Snoop Dogg"), "country": "US"}
    service.run(heard=True)

    def snoop() -> tuple[str, str]:
        with closing(KnowledgeGraphDB()) as graph:
            found = graph.get_entity(f"artist:{SNOOP}")
        return found.name, found.country

    assert snoop() == ("Snoop Dogg", "US")
    hear()
    assert snoop() == ("Snoop Dogg", "US")
    header = (f"mb_albumartistid: {SNOOP}", "albumartist: Snoop")
    album(home, "Demo", *header, body="artist:: [[Snoop]]")
    album(home, "Other", body="personnel:: [[Snoop]]")
    for _ in range(2):
        # Another note that only gives the name still means nobody who is only noted.
        SyncService().sync_notes()
        assert snoop()[0] == "Snoop"
        assert {f"artist:{SNOOP}", "artist:name:snoop"} <= known_as("note")


def test_a_file_made_before_heard_music_was_told_apart_is_completed(service, hear):  # noqa: F811
    hear(*heard_albums())
    before = questions()
    with closing(sqlite3.connect(SyncService().db_path)) as conn, conn:
        conn.execute("DROP TABLE only_heard")
    assert questions() == before


def test_the_garbage_collector_is_left_as_it_was(service, monkeypatch):
    service.run()
    seen = []

    def failing(self, *_):
        seen.append(gc.isenabled())
        raise ValueError("no graph")

    monkeypatch.setattr(EnrichService, "_gather", failing)
    for was_on in (True, False):
        (gc.enable if was_on else gc.disable)()
        try:
            with pytest.raises(ValueError, match="no graph"):
                service.apply()
            assert gc.isenabled() is was_on
        finally:
            gc.enable()
    assert seen == [False, False]


def test_waiting_releases_are_those_a_run_would_ask_about(service):
    assert service.waiting_releases() == len(service.pending().releases) > 0
    service.run()
    assert service.waiting_releases() == len(service.pending().releases) == 0
