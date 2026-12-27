import http.client
import json
import sqlite3
import zipfile
from email.message import Message
from typing import ClassVar

import pytest

from linernodes.backend.database.models import DatabaseManager
from linernodes.history import (
    ExportNeededError,
    HistoryError,
    HistoryPage,
    HistorySource,
    HistoryStore,
    Listen,
    ListenBrainzHistory,
    match_listens,
)
from linernodes.history.base import DAY, OVERLAP_SECONDS
from linernodes.sources.base import SourceTrack

ACCOUNT = "fake:someone"


def listen(at: int, msid: str = "a", **values) -> Listen:
    return Listen(
        at, msid, values.pop("artist", "Artist"), values.pop("title", "Title"), **values
    )


class FakeHistory(HistorySource):
    """Behaves like the API: newest first, `before` excluded, limited page size."""

    name = "fake"  # type: ignore[assignment]

    def __init__(self, listens, page_size=3):
        super().__init__("someone")
        self.listens = listens
        self.page_size = page_size
        self.fail_after = None
        self.calls = []

    def fetch(self, before):
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise HistoryError("network down")
        self.calls.append(before)
        found = sorted(self.listens, key=lambda x: -x.listened_at)
        found = [x for x in found if before is None or x.listened_at < before]
        return HistoryPage(
            found[: self.page_size],
            min((x.listened_at for x in self.listens), default=0),
        )

    def count(self):
        return len(self.listens)


@pytest.fixture
def store(tmp_path):
    with HistoryStore(tmp_path / "history.db") as opened:
        yield opened


def synced(store, source, now):
    """Pretend an export was imported at `now`."""
    store.add(source.account, source.listens)
    store.set_state(source.account, last_sync=now)


def test_an_export_is_needed_first(store):
    with pytest.raises(ExportNeededError, match="no fake export"):
        FakeHistory([listen(1)]).sync(store, now=DAY)


def test_long_gap_asks_for_an_export(store):
    source = FakeHistory([listen(DAY)])
    synced(store, source, now=2 * DAY)
    with pytest.raises(ExportNeededError, match="90 days"):
        source.sync(store, now=200 * DAY)
    assert source.calls == []


def test_same_second_across_a_page_border(store):
    times = [109, 108, 107, 107, 107, 106, 105]
    source = FakeHistory([], page_size=4)
    synced(store, source, now=1000)
    source.listens += [listen(at, str(i)) for i, at in enumerate(times)]
    assert source.sync(store, now=1000) == len(times)
    assert source.sync(store, now=1001) == 0


def test_no_listens_at_all(store):
    source = FakeHistory([])
    synced(store, source, now=1000)
    assert source.sync(store, now=1000) == 0


def test_late_listens_are_found_without_reading_everything(store):
    now = 400 * DAY
    source = FakeHistory([listen(now - i * DAY, str(i)) for i in range(1, 300)])
    synced(store, source, now)
    source.listens.append(listen(now - 20 * DAY + 5, "late"))
    assert source.sync(store, now=now + DAY) == 1
    assert min(c for c in source.calls if c) > now - OVERLAP_SECONDS - 5 * DAY


def test_weeks_without_sync_leave_no_gap(store):
    now = 100 * DAY
    source = FakeHistory([listen(now - i * DAY, str(i)) for i in range(1, 50)])
    synced(store, source, now)
    source.listens += [listen(now + i * DAY, f"new{i}") for i in range(80)]
    assert source.sync(store, now=now + 80 * DAY) == 80


def test_interrupted_sync_is_done_again(store):
    now = 100 * DAY
    source = FakeHistory([])
    synced(store, source, now)
    source.listens += [listen(now + i * DAY, f"new{i}") for i in range(40)]
    source.fail_after = 2
    with pytest.raises(HistoryError):
        source.sync(store, now=now + 40 * DAY)
    assert store.count() == 5
    source.fail_after = None
    assert source.sync(store, now=now + 40 * DAY) == 35


def test_hole_in_the_history_is_an_error(store):
    class Broken(FakeHistory):
        def fetch(self, before):
            page = super().fetch(before)
            return page if before is None else HistoryPage([], page.oldest_available)

    source = Broken([listen(100 + i, str(i)) for i in range(10)])
    store.set_state(source.account, last_sync=1000)
    with pytest.raises(HistoryError, match="empty page"):
        source.sync(store, now=1000)


def test_listens_cannot_be_deleted(store):
    store.add(ACCOUNT, [listen(1)])
    with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
        store.conn.execute("DELETE FROM listens")


def test_removed_upstream_stays_here(store):
    source = FakeHistory([listen(100, "a"), listen(101, "b")])
    synced(store, source, now=1000)
    source.listens.pop()
    source.sync(store, now=1001)
    assert store.count() == 2


def test_missing_match_is_filled_but_never_replaced(store):
    def stored():
        return store.conn.execute("SELECT recording_mbid FROM listens").fetchall()[0][0]

    store.add(ACCOUNT, [listen(1)])
    store.add(ACCOUNT, [listen(1, recording_mbid="first")])
    assert stored() == "first"
    store.add(ACCOUNT, [listen(1, recording_mbid="second")])
    store.add(ACCOUNT, [listen(1)])
    assert stored() == "first"


def test_original_record_survives_a_late_match(store):
    first = {
        "track_metadata": {"additional_info": {"player": "x"}, "mbid_mapping": None}
    }
    later = {
        "track_metadata": {
            "additional_info": {},
            "mbid_mapping": {"recording_mbid": "rec"},
        }
    }
    store.add(ACCOUNT, [listen(1, raw=first)])
    store.add(ACCOUNT, [listen(1, recording_mbid="rec", raw=later)])
    raw = json.loads(store.conn.execute("SELECT raw FROM listens").fetchone()[0])
    assert raw["track_metadata"] == {
        "additional_info": {"player": "x"},
        "mbid_mapping": {"recording_mbid": "rec"},
    }


def test_user_name_case_does_not_duplicate_the_history():
    assert ListenBrainzHistory("Me").account == ListenBrainzHistory("me").account


def test_newer_database_is_refused(tmp_path):
    path = tmp_path / "history.db"
    HistoryStore(path).close()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(RuntimeError, match="newer version"):
        HistoryStore(path)


def test_matching_owned_tracks(store):
    manager = DatabaseManager()

    def track(key, title, mbid=None, album="Album"):
        return SourceTrack(
            title=title,
            source_type="beets",
            source_id=key,
            artist="Björk",
            album=album,
            mbid=mbid,
        )

    manager.sync_source_tracks(
        "beets",
        [
            track("1", "Jóga", "rec"),
            track("2", "Jóga", "rec", "Best of"),
            track("3", "Hunter"),
            track("4", "5 Years"),
        ],
    )
    store.add(
        ACCOUNT,
        [
            listen(1, "by-id", artist="Other", title="Other", recording_mbid="rec"),
            listen(2, "by-id", artist="Other", title="Other", recording_mbid="rec"),
            listen(3, "by-name", artist="bjork", title="Hunter (Remastered)"),
            listen(4, "live", artist="Björk", title="5 Years (Live)"),
            listen(5, "unknown", artist="", title=""),
        ],
    )
    expected = {
        "recordings": 4,
        "owned_recordings": 2,
        "listens": 5,
        "owned_listens": 3,
    }
    assert match_listens(store, manager.db) == expected
    assert match_listens(store, manager.db) == expected
    with manager.db.connection() as conn:
        links = conn.execute(
            "SELECT recording_msid, COUNT(*) FROM listen_tracks GROUP BY 1"
        ).fetchall()
    assert [tuple(r) for r in links] == [("by-id", 2), ("by-name", 1)]


class FakeConnection:
    answers: ClassVar[list] = []
    requests: ClassVar[list] = []

    def __init__(self, host, timeout):
        assert host == "api.listenbrainz.org"

    def request(self, method, path, headers):
        self.requests.append((method, path, headers))

    def getresponse(self):
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self):
        pass


class Answer:
    def __init__(self, status, payload=None, **headers):
        self.status = status
        self.headers = Message()
        for key, value in headers.items():
            self.headers[key.replace("_", "-")] = value
        self.body = json.dumps({"payload": payload}).encode()

    def read(self):
        return self.body


@pytest.fixture
def api(monkeypatch):
    waits = []
    monkeypatch.setattr(FakeConnection, "answers", [])
    monkeypatch.setattr(FakeConnection, "requests", [])
    monkeypatch.setattr(http.client, "HTTPSConnection", FakeConnection)
    monkeypatch.setattr("linernodes.history.listenbrainz.time.sleep", waits.append)
    return FakeConnection, waits


RAW = {
    "listened_at": 5,
    "recording_msid": "m",
    "track_metadata": {
        "artist_name": "A6el",
        "track_name": "Mauvaise tête",
        "mbid_mapping": {"recording_mbid": "rec"},
    },
}


def test_api_page(api):
    connection, _ = api
    connection.answers.append(Answer(200, {"listens": [RAW], "oldest_listen_ts": 5}))
    page = ListenBrainzHistory("some one").fetch(10)
    assert page == HistoryPage(
        [Listen(5, "m", "A6el", "Mauvaise tête", None, "rec")], 5
    )
    assert page.listens[0].raw == RAW
    method, path, headers = connection.requests[0]
    assert (method, path) == ("GET", "/1/user/some%20one/listens?count=1000&max_ts=10")
    assert "@" not in headers["User-Agent"]


def test_api_waits_when_told_to(api):
    connection, waits = api
    connection.answers += [
        Answer(429, X_RateLimit_Reset_In="7"),
        ConnectionResetError("reset"),
        Answer(503),
        Answer(200, {"count": 3}, X_RateLimit_Remaining="0", X_RateLimit_Reset_In="9"),
    ]
    assert ListenBrainzHistory("me").count() == 3
    assert [w for w in waits if w > 1] == [7, 2, 4, 9]
    assert len([w for w in waits if 0 < w <= 1]) == 3, "at most one request per second"


def test_api_gives_up_clearly(api):
    connection, _ = api
    connection.answers += [Answer(500)] * 6
    with pytest.raises(HistoryError, match="cannot be reached: HTTP 500"):
        ListenBrainzHistory("me").count()
    connection.answers.append(Answer(404))
    with pytest.raises(HistoryError, match="no user named 'me'"):
        ListenBrainzHistory("me").count()


def test_verification_page_stops_the_sync(api):
    connection, _ = api
    page = Answer(200)
    page.body = b"<!DOCTYPE html><html><title>Verifying</title></html>"
    connection.answers.append(page)
    with pytest.raises(HistoryError, match="verification page"):
        ListenBrainzHistory("me").count()
    assert len(connection.requests) == 1


def test_contact_is_sent_only_when_given(api):
    connection, _ = api
    connection.answers += [Answer(200, {"count": 1})] * 2
    ListenBrainzHistory("me").count()
    ListenBrainzHistory("me", contact="https://example.org").count()
    agents = [headers["User-Agent"] for _, _, headers in connection.requests]
    assert agents == ["LinerNodes/1.0", "LinerNodes/1.0 ( https://example.org )"]


def write_export(path, *months, user="Me"):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("user.json", json.dumps({"user_id": 1, "username": user}))
        for number, listens in enumerate(months, 1):
            lines = "".join(json.dumps(raw) + "\n" for raw in listens)
            archive.writestr(f"listens/2026/{number}.jsonl", lines)
        archive.writestr("feedback.jsonl", '{"recording_msid": "m", "score": 1}\n')
    return path


def test_export_and_api_agree(store, tmp_path, api):
    connection, _ = api
    exported = RAW | {
        "listened_at": 5.0,
        "track_metadata": RAW["track_metadata"] | {"mbid_mapping": None},
    }
    path = write_export(
        tmp_path / "listenbrainz_me_1000000000.zip",
        [exported],
        [exported | {"listened_at": 9.0}],
    )
    source = ListenBrainzHistory("me")
    assert source.import_export(path, store) == 2
    assert source.import_export(path, store) == 0
    connection.answers.append(Answer(200, {"listens": [RAW], "oldest_listen_ts": 5}))
    assert source.sync(store, now=1000000000 + DAY) == 0


def test_older_export_does_not_move_the_last_sync_back(store, tmp_path):
    source = ListenBrainzHistory("me")
    store.set_state(source.account, last_sync=1500000000)
    source.import_export(
        write_export(tmp_path / "listenbrainz_me_1000000000.zip", [RAW]), store
    )
    assert store.get_state(source.account, "last_sync") == 1500000000


def test_wrong_exports_are_refused(store, tmp_path):
    source = ListenBrainzHistory("me")
    with pytest.raises(HistoryError, match="belongs to 'other'"):
        source.import_export(
            write_export(tmp_path / "a.zip", [RAW], user="other"), store
        )
    (tmp_path / "b.zip").write_text("nothing")
    with pytest.raises(HistoryError, match="not a readable"):
        source.import_export(tmp_path / "b.zip", store)
    broken = write_export(tmp_path / "c.zip", [RAW, {"listened_at": 3}])
    with pytest.raises(HistoryError, match="not a readable"):
        source.import_export(broken, store)
    assert store.count() == 0
