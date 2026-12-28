import http.client
import sqlite3

import pytest

from linernodes.knowledge_graph.lookups import LookupStore, default_lookups_path
from linernodes.knowledge_graph.polite_client import (
    PoliteClient,
    ServiceBusy,
    ServiceError,
)

from .fake_web import Reply, web  # noqa: F401

CONTACT = "https://example.org/linernodes"


class Clock:
    """Time moves only when the client sleeps, or when a test says so."""

    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def client(clock: Clock | None = None, **options) -> PoliteClient:
    clock = clock or Clock()
    return PoliteClient(
        "musicbrainz.org", CONTACT, clock=clock, sleep=clock.sleep, **options
    )


# Kept answers


def test_an_answer_is_kept_as_received(tmp_path):
    body = b'{"title": "T\xc3\xaate", "tracks": [1, 2]}'
    with LookupStore(tmp_path / "lookups.db") as store:
        store.put("musicbrainz", "release", "rel", body, "https://x/rel", now=50)
    with LookupStore(tmp_path / "lookups.db") as store:
        answer = store.get("musicbrainz", "release", "rel")
        assert answer is not None and answer.found
        assert (answer.body, answer.url, answer.fetched_at) == (
            body,
            "https://x/rel",
            50,
        )
        assert answer.json()["title"] == "Tête"
        assert store.get("musicbrainz", "release", "other") is None


def test_default_place_is_beside_the_library():
    assert default_lookups_path().name == "lookups.db"
    with LookupStore() as store:
        assert store.path == default_lookups_path()
        assert store.path.exists()


def test_reading_does_not_create_the_file(tmp_path):
    with LookupStore(tmp_path / "l.db", create=False) as store:
        assert store.keys("musicbrainz", "release") == set()
        assert store.counts() == {}
    assert not (tmp_path / "l.db").exists()
    with LookupStore(tmp_path / "l.db") as store:
        store.put("musicbrainz", "release", "rel", b"{}", "u")
    with LookupStore(tmp_path / "l.db", create=False) as store:
        assert store.keys("musicbrainz", "release") == {"rel"}


def test_what_is_not_json_is_not_kept(tmp_path):
    with LookupStore(tmp_path / "l.db") as store:
        for body in (b"<html>Verifying...</html>", b'{"title": "cut', b""):
            with pytest.raises(ValueError):
                store.put("musicbrainz", "release", "rel", body, "u")
        assert store.get("musicbrainz", "release", "rel") is None


def test_not_found_never_replaces_an_answer(tmp_path):
    with LookupStore(tmp_path / "l.db") as store:
        store.put_missing("musicbrainz", "release", "gone", "u", now=1)
        missing = store.get("musicbrainz", "release", "gone")
        assert missing is not None and not missing.found
        store.put("musicbrainz", "release", "rel", b"{}", "u", now=1)
        store.put_missing("musicbrainz", "release", "rel", "u", now=2)
        kept = store.get("musicbrainz", "release", "rel")
        assert kept is not None and kept.found and kept.fetched_at == 1
        store.put("musicbrainz", "release", "gone", b'{"back": true}', "u", now=3)
        assert store.keys("musicbrainz", "release", found=True) == {"rel", "gone"}
        assert store.keys("musicbrainz", "release", found=False) == set()


def test_a_newer_answer_replaces_the_old_one(tmp_path):
    with LookupStore(tmp_path / "l.db") as store:
        store.put("wikidata", "artist", "a", b'{"v": 1}', "u", now=1)
        store.put("wikidata", "artist", "a", b'{"v": 2}', "u", now=2)
        assert [a.json() for a in store.answers("wikidata", "artist")] == [{"v": 2}]
        assert store.counts() == {("wikidata", "artist"): {"found": 1, "missing": 0}}


def test_answers_cannot_be_deleted(tmp_path):
    with LookupStore(tmp_path / "l.db") as store:
        store.put("musicbrainz", "release", "rel", b"{}", "u")
        with pytest.raises(sqlite3.DatabaseError, match="never deleted"):
            store.conn.execute("DELETE FROM answers")
        assert store.keys("musicbrainz", "release") == {"rel"}


def test_releases_picked_by_hand(tmp_path):
    with LookupStore(tmp_path / "l.db") as store:
        store.want("release", "rel")
        store.want("release", "rel")
        assert store.wanted("release") == {"rel"}
        assert store.wanted("artist") == set()


def test_a_file_from_a_newer_version_is_refused(tmp_path):
    with LookupStore(tmp_path / "l.db") as store:
        store.conn.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="newer version"):
        LookupStore(tmp_path / "l.db")


# The polite client


def test_a_request_names_its_contact(web):  # noqa: F811
    web.answers.append(Reply(200, {"id": "rel"}))
    assert client().get("/ws/2/release/rel?fmt=json") == b'{"id": "rel"}'
    host, method, path, _, headers = web.requests[0]
    assert (host, method, path) == (
        "musicbrainz.org",
        "GET",
        "/ws/2/release/rel?fmt=json",
    )
    assert headers["User-Agent"] == f"LinerNodes/1.0 ( {CONTACT} )"


@pytest.mark.parametrize("contact", [None, "", "  "])
def test_no_contact_no_request(contact):
    with pytest.raises(ServiceError, match="services contact"):
        PoliteClient("musicbrainz.org", contact)


def test_one_request_per_second(web):  # noqa: F811
    clock = Clock()
    web.answers += [Reply(200, {}) for _ in range(4)]
    polite = client(clock)
    polite.get("/a")
    polite.get("/b")
    clock.now += 0.4
    polite.get("/c")
    clock.now += 5
    polite.get("/d")
    assert clock.sleeps == [1.0, pytest.approx(0.6)]


def test_a_clock_going_backwards_still_waits(web):  # noqa: F811
    clock = Clock()
    web.answers += [Reply(200, {}), Reply(200, {})]
    polite = client(clock)
    polite.get("/a")
    clock.now -= 3600
    polite.get("/b")
    assert clock.sleeps == [1.0]


def test_not_found_is_an_answer(web):  # noqa: F811
    web.answers.append(Reply(404, {"error": "Not Found"}))
    assert client().get("/ws/2/release/gone") is None


def test_a_refusal_shifts_the_instant_of_the_next_attempt(web):  # noqa: F811
    # MusicBrainz refills its budget at a fixed instant of each second: asking again
    # a whole number of seconds later would fall at the same bad instant.
    clock = Clock()
    web.answers += [Reply(503, {}, Retry_After="1"), Reply(503, {}), Reply(200, {})]
    assert client(clock).get("/a") == b"{}"
    assert clock.sleeps == [pytest.approx(1.3), pytest.approx(1.3)]


def test_waits_as_long_as_asked_then_longer_each_time(web):  # noqa: F811
    clock = Clock()
    web.answers += [
        Reply(503, {}, Retry_After="30"),
        Reply(429, {}),
        ConnectionResetError("reset"),
        http.client.IncompleteRead(b"cut"),
        Reply(503, {}),
        Reply(503, {}),
        Reply(200, {"ok": True}),
    ]
    assert client(clock, attempts=7).get("/a") == b'{"ok": true}'
    assert clock.sleeps == pytest.approx([30.3, 1.3, 1.3, 2.3, 4.3, 8.3])


@pytest.mark.parametrize(
    ("asked", "waited"),
    [("nan", 1.3), ("inf", 1.3), ("-5", 1.3), ("soon", 1.3), ("999999", 3600.3)],
)
def test_a_senseless_wait_is_not_obeyed(web, asked, waited):  # noqa: F811
    clock = Clock()
    web.answers += [Reply(503, {}, Retry_After=asked), Reply(200, {})]
    client(clock).get("/a")
    assert clock.sleeps == pytest.approx([waited])


def test_the_wait_counts_from_the_refusal(web):  # noqa: F811
    clock = Clock()

    def slow(host, path, body):
        clock.now += 4  # the service takes its time to decline
        return (
            Reply(503, {}, Retry_After="5")
            if len(web.requests) == 1
            else Reply(200, {})
        )

    web.route = slow
    client(clock).get("/a")
    assert clock.sleeps == pytest.approx([5.3])


def test_opening_the_connection_is_not_part_of_the_second(web):  # noqa: F811
    clock, left = Clock(), []

    def handshake() -> None:
        clock.now += 0.4

    web.on_connect = handshake
    web.route = lambda host, path, body: left.append(clock.now) or Reply(200, {})
    polite = client(clock)
    polite.get("/a")
    polite.get("/b")
    assert left[1] - left[0] == pytest.approx(1.0)


def test_the_wait_never_exceeds_a_minute_unless_asked(web):  # noqa: F811
    clock = Clock()
    web.answers += [Reply(503, {}) for _ in range(12)]
    with pytest.raises(ServiceBusy):
        client(clock, attempts=12).get("/a")
    assert max(clock.sleeps) == pytest.approx(60.3)


def test_gives_up_after_its_attempts(web):  # noqa: F811
    clock = Clock()
    web.answers += [Reply(503, {}) for _ in range(3)]
    with pytest.raises(ServiceBusy, match="HTTP 503"):
        client(clock, attempts=3).get("/a")
    assert len(web.requests) == 3
    assert len(clock.sleeps) == 2, "no wait once it has given up"


def test_the_next_request_waits_after_a_give_up(web):  # noqa: F811
    clock = Clock()
    web.answers += [Reply(503, {}, Retry_After="120") for _ in range(2)]
    web.answers += [Reply(200, {}), Reply(200, {})]
    polite = client(clock, attempts=2)
    with pytest.raises(ServiceBusy):
        polite.get("/a")
    polite.get("/b")
    polite.get("/c")
    assert clock.sleeps == pytest.approx([120.3, 120.3, 1.0])


def test_a_connection_left_idle_is_opened_again(web):  # noqa: F811
    clock = Clock()
    web.answers += [Reply(200, {}) for _ in range(3)]
    polite = client(clock)
    polite.get("/a")
    polite.get("/b")
    assert web.opened == 1
    clock.now += 30
    polite.get("/c")
    assert web.opened == 2


@pytest.mark.parametrize(
    "error", [EOFError("cut"), __import__("zlib").error("bad"), OSError("gzip")]
)
def test_a_damaged_answer_is_asked_again(web, error, monkeypatch):  # noqa: F811
    import gzip

    bodies = iter([error, b'{"a": 1}'])

    def decompress(data):
        found = next(bodies)
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(gzip, "decompress", decompress)
    web.answers += [Reply(200, b"x", Content_Encoding="gzip") for _ in range(2)]
    assert client().get("/a") == b'{"a": 1}'


@pytest.mark.parametrize(
    "contact", ["caf\u00e9@example.org", "a\nInjected: header", "x\ry"]
)
def test_a_contact_that_cannot_be_sent_is_refused(contact):
    with pytest.raises(ServiceError, match="contact"):
        PoliteClient("musicbrainz.org", contact)


def test_what_was_merged_is_followed_to_its_new_address(web):  # noqa: F811
    clock = Clock()
    new = "https://musicbrainz.org/ws/2/release/new?fmt=json"
    web.answers += [Reply(301, {"id": "new"}, Location=new), Reply(200, {"id": "new"})]
    assert client(clock).get("/ws/2/release/old?fmt=json") == b'{"id": "new"}'
    assert web.paths == ["/ws/2/release/old?fmt=json", "/ws/2/release/new?fmt=json"]
    assert clock.sleeps == [1.0], "the second request is a request like any other"
    assert all(CONTACT in headers["User-Agent"] for *_, headers in web.requests)


def test_the_question_stays_the_same_at_the_new_address(web):  # noqa: F811
    web.route = lambda host, path, body: (
        Reply(200, {"id": "new"})
        if "/new" in path
        else Reply(301, {}, Location="/ws/2/release/new?fmt=xml")
    )
    client().get("/ws/2/release/old?inc=recordings&fmt=json")
    assert web.paths[-1] == "/ws/2/release/new?inc=recordings&fmt=json"


def test_a_new_address_may_be_given_without_the_host(web):  # noqa: F811
    web.answers += [Reply(302, {}, Location="/ws/2/artist/new"), Reply(200, {})]
    assert client().get("/ws/2/artist/old") == b"{}"
    assert web.paths[-1] == "/ws/2/artist/new"


@pytest.mark.parametrize(
    "elsewhere",
    [
        "https://example.org/x",
        "http://musicbrainz.org/x",
        "//evil/x",
        None,
        "/ws/2/artist/x",  # something of another kind than what was asked
        "/b c",
        "/b\u00e9",
    ],
)
def test_nothing_is_followed_to_another_place(web, elsewhere):  # noqa: F811
    headers = {"Location": elsewhere} if elsewhere else {}
    web.answers.append(Reply(301, {}, **headers))
    with pytest.raises(ServiceError, match="HTTP 301") as caught:
        client().get("/a")
    assert not isinstance(caught.value, ServiceBusy)
    assert len(web.requests) == 1


def test_addresses_that_go_round_in_circles_end(web):  # noqa: F811
    web.route = lambda host, path, body: Reply(301, {}, Location="/a")
    with pytest.raises(ServiceError, match="elsewhere"):
        client().get("/a")
    assert len(web.requests) == 4


def test_a_form_is_not_sent_elsewhere(web):  # noqa: F811
    web.answers.append(Reply(301, {}, Location="/b"))
    with pytest.raises(ServiceError, match="HTTP 301"):
        client().post("/a", {"query": "x"})
    assert len(web.requests) == 1


def test_a_refusal_that_will_not_change_is_not_retried(web):  # noqa: F811
    web.answers.append(Reply(400, {"error": "bad include"}))
    with pytest.raises(ServiceError, match="HTTP 400") as caught:
        client().get("/a")
    assert not isinstance(caught.value, ServiceBusy)
    assert len(web.requests) == 1


def test_a_page_for_robots_is_not_an_answer(web):  # noqa: F811
    web.answers.append(Reply(200, b"<html>Verifying you are human</html>"))
    with pytest.raises(ServiceError, match="not JSON"):
        client().get("/a")


def test_a_form_is_posted(web):  # noqa: F811
    web.answers.append(Reply(200, {"results": {}}))
    polite = PoliteClient("query.wikidata.org", CONTACT, sleep=lambda _: None)
    polite.post("/sparql", {"query": "SELECT ?a { }", "format": "json"})
    host, method, path, body, headers = web.requests[0]
    assert (host, method, path) == ("query.wikidata.org", "POST", "/sparql")
    assert body == b"query=SELECT+%3Fa+%7B+%7D&format=json"
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"


def test_a_compressed_answer_is_read(web):  # noqa: F811
    import gzip

    web.answers.append(Reply(200, gzip.compress(b'{"a": 1}'), Content_Encoding="gzip"))
    assert client().get("/a") == b'{"a": 1}'
