import sqlite3
from contextlib import closing

import pytest

from linernodes.config.config_manager import ConfigManager
from linernodes.knowledge_graph.graph_db import GraphData, KnowledgeGraphDB
from linernodes.knowledge_graph.lookups import LookupStore, default_lookups_path
from linernodes.knowledge_graph.models import EntityFactory
from linernodes.knowledge_graph.musicbrainz_integration import MusicBrainzIntegration
from linernodes.knowledge_graph.polite_client import ServiceError
from linernodes.services.enrich_service import EnrichService
from linernodes.services.sync_service import SyncService

from .fake_web import Reply, web  # noqa: F401
from .test_beets_source import library  # noqa: F401
from .test_sync import home, run  # noqa: F401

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


HANCOCK, CARTER, COLEMAN = (
    person("hh", "Herbie Hancock"),
    person("rc", "Ron Carter"),
    person("gc", "George Coleman"),
)
MAIDEN_VOYAGE = {
    "id": "rel",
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
    "artist": {"id": "mdq", "name": "Miles Davis Quintet", "type": "Group"},
}


class MusicBrainz:
    """Answers like the real service, from what the test put in it."""

    def __init__(self) -> None:
        self.release = {"rel": MAIDEN_VOYAGE}
        self.artist = {
            "hh": {**HANCOCK, "relations": [QUINTET]},
            "rc": {**CARTER, "relations": [QUINTET]},
            "gc": {**COLEMAN, "relations": []},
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


@pytest.fixture
def service(home, web, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        "linernodes.services.enrich_service.time.sleep", web.waits.append
    )
    config = ConfigManager()
    config.set("services", "contact", CONTACT)
    SyncService().sync_library()
    web.route = MusicBrainz()
    return EnrichService()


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
    return [path.split("?")[0].removeprefix("/ws/2/") for path in web.paths]


def test_credits_and_bands_enter_the_graph(service, web):  # noqa: F811
    assert service.pending().requests == 3
    result = service.run()
    assert asked(web) == ["release/rel", "artist/hh", "artist/rc"]
    assert (result.requests, result.kept, result.not_found, result.gave_up) == (
        3,
        3,
        0,
        0,
    )
    assert not result.stopped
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
    assert len([w for w in web.waits if w > 0]) == 2, "one second between requests"


def test_a_second_run_asks_nothing(service, web):  # noqa: F811
    service.run()
    before, links = len(web.requests), credits()
    result = EnrichService().run()
    assert len(web.requests) == before and result.requests == 0
    assert credits() == links
    assert EnrichService().pending().requests == 0
    assert all(count == {"added": 0, "removed": 0} for count in result.links.values())


def test_musicians_of_the_credits_are_asked_on_demand(service, web):  # noqa: F811
    service.run(credited=True)
    assert asked(web) == ["release/rel", "artist/hh", "artist/rc", "artist/gc"]


def test_a_limit_ends_the_run_and_the_next_one_continues(service, web):  # noqa: F811
    result = service.run(limit=2)
    assert result.requests == 2 and "2 requests" in result.stopped
    assert ("Maiden Voyage", "contributor", "bass", "Ron Carter") in credits()
    EnrichService().run()
    assert asked(web) == ["release/rel", "artist/hh", "artist/rc"]


def test_a_run_stopped_by_hand_keeps_its_answers(service, web):  # noqa: F811
    answers = web.route

    def interrupted(host, path, body):
        if "artist/hh" in path:
            raise KeyboardInterrupt
        return answers(host, path, body)

    web.route = interrupted
    result = service.run()
    assert result.stopped == "stopped by hand" and result.kept == 1
    assert ("Maiden Voyage", "contributor", "bass", "Ron Carter") in credits()
    web.route = answers
    EnrichService().run()
    assert asked(web) == ["release/rel", "artist/hh", "artist/hh", "artist/rc"]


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
        assert lookups.keys("musicbrainz", "release", found=True) == {"rel"}


def test_refreshing_something_that_vanished_keeps_the_answer(service, web):  # noqa: F811
    service.run()
    web.route.release.clear()
    result = EnrichService().run(refresh=True)
    assert result.not_found == 1
    assert ("Maiden Voyage", "contributor", "bass", "Ron Carter") in credits()


def test_a_page_for_robots_is_not_kept(service, web):  # noqa: F811
    web.answers.append(Reply(200, b"<html>Verifying...</html>"))
    result = service.run()
    assert result.gave_up == 1 and result.kept == 2
    with LookupStore() as lookups:
        assert lookups.get("musicbrainz", "release", "rel") is None
    assert EnrichService().pending().releases == ["rel"]


def test_an_unknown_release_is_reported_and_not_asked_again(service, web):  # noqa: F811
    web.route.release.clear()
    result = service.run()
    assert result.not_found == 1
    report = service.report()
    assert report["albums MusicBrainz does not know"] == [
        "Herbie Hancock – Maiden Voyage (rel)"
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
    web.route.release["rel"] = {**MAIDEN_VOYAGE, "id": "new-rel"}
    service.run()
    with closing(KnowledgeGraphDB()) as graph:
        links = [
            r for r in graph.get_relationships("album:rel") if r.origin == "musicbrainz"
        ]
        assert links and {r.reference for r in links} == {"new-rel"}
        assert graph.get_entity("album:new-rel") is None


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
        assert lookups.keys("musicbrainz", "release", found=True) == {"rel"}


def test_links_made_before_answers_were_kept_are_left_alone(service):
    album = EntityFactory.create_album("Old", id="album:old", mbid="old")
    with closing(KnowledgeGraphDB()) as graph:
        graph.add_entity(album, origin="musicbrainz")
    assert service.apply() == {}
    with closing(KnowledgeGraphDB()) as graph:
        assert graph.get_entity("album:old") is not None


def test_report_names_what_differs_from_beets(service, web):  # noqa: F811
    other = person("xx", "Somebody Else")
    web.route.release["rel"] = {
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
    web.route.release["rel"] = {
        **MAIDEN_VOYAGE,
        "artist-credit": [
            {"name": "H. Hancock", "artist": person("hh", "Herbert Hancock")}
        ],
    }
    service.run()
    assert service.report()["albums whose artist differs from MusicBrainz"] == [
        "Herbie Hancock – Maiden Voyage: beets says 'Herbie Hancock', MusicBrainz says 'H. Hancock'"
    ]


def test_nothing_to_report_when_all_agrees(service):
    service.run()
    assert service.report() == {}


def test_influences_from_wikidata(service, web):  # noqa: F811
    with closing(KnowledgeGraphDB()) as graph:
        rollins = EntityFactory.create_artist(
            "Sonny Rollins", id=f"artist:{ROLLINS}", mbid=ROLLINS
        )
        graph.add_entity(rollins, origin="manual")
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
    assert b"hh" not in posted[0][3].replace(b"wikibase", b""), (
        "only real identifiers are asked"
    )
    assert credits("wikidata") == {
        ("Sonny Rollins", "influenced_by", "", "Charlie Parker")
    }
    assert result.links["wikidata"] == {"added": 1, "removed": 0}
    before = len(web.requests)
    EnrichService().run()
    assert len(web.requests) == before, "Charlie Parker is not asked about in turn"
    status = service.status()["artists on Wikidata"]
    assert status == {"concerned": 1, "kept": 1, "not found": 0, "to ask": 0}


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
    assert service.status()["artists on Wikidata"]["not found"] == 1


def test_a_release_picked_by_hand_survives_a_rebuild(service, web):  # noqa: F811
    picked = {**MAIDEN_VOYAGE, "id": "picked", "title": "Empyrean Isles"}
    web.route.release["picked"] = picked
    web.answers.append(Reply(200, {"releases": [{"id": "picked"}]}))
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
    assert "3 requests: 3 answers kept, 0 not found, 0 without answer" in output
    assert "musicbrainz:" in output and "links added" in output
    assert "Maiden Voyage" in run(
        "knowledge", "related", "Ron Carter", "--role", "bass"
    )
    assert "Maiden Voyage" not in run(
        "knowledge", "related", "Ron Carter", "--role", "piano"
    )
    web.route.refuse = True
    output = run("enrich", "--refresh", code=1)
    assert "Stopped:" in output and "Try again later" in output


def test_history_and_notes_are_not_touched(service, home):  # noqa: F811
    run("notes", "import", "--apply")
    note = home / "dump/music/albums/Maiden Voyage.md"
    before = note.read_bytes()
    service.run()
    assert note.read_bytes() == before
    with sqlite3.connect(default_lookups_path()) as conn:
        kept = conn.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
    assert kept == 3
