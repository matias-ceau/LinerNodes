import json
from urllib.parse import parse_qs, urlsplit

import pytest

from linernodes.backend.database.database import LinerDatabase
from linernodes.cli import radio_commands
from linernodes.history import HistoryStore
from linernodes.knowledge_graph.lookups import LookupStore
from linernodes.knowledge_graph.polite_client import ServiceError
from linernodes.radio import sound

from .fake_listens import play, remember
from .test_note_credits import answer, mbid
from .test_radio import home, run, shelf_of  # noqa: F401


def analysis(level: float) -> tuple[dict, dict]:
    """What AcousticBrainz says of a recording as lively as `level`, from 0 to 1."""
    calm = 1 - level
    said = {
        "mood_aggressive": {"aggressive": level, "not_aggressive": calm},
        "mood_party": {"party": level, "not_party": calm},
        "danceability": {"danceable": level, "not_danceable": calm},
        "mood_relaxed": {"relaxed": calm, "not_relaxed": level},
        "mood_acoustic": {"acoustic": calm, "not_acoustic": level},
        "mood_sad": {"sad": calm, "not_sad": level},
    }
    high = {k: {"all": v, "version": {}} for k, v in said.items()}
    low = {
        "lowlevel": {"average_loudness": level},
        "rhythm": {"onset_rate": 5 * level, "bpm": 120},
        "metadata": {"audio_properties": {"replay_gain": -10 * level}},
    }
    return {"0": {"highlevel": high}}, {"0": low}


class FakeAcousticBrainz:
    def __init__(self, **levels: float) -> None:
        self.levels = levels
        self.asked: list[list[str]] = []
        self.broken = False

    def get(self, path: str) -> bytes | None:
        if self.broken:
            return None
        ids = parse_qs(urlsplit(path).query, separator="&")["recording_ids"][0]
        self.asked.append(ids.split(";"))
        which = 0 if "/high-level" in path else 1
        found = {
            i: analysis(self.levels[i])[which]
            for i in ids.split(";")
            if i in self.levels
        }
        return json.dumps({**found, "mbid_mapping": {}}).encode()

    def close(self) -> None:
        pass


def test_each_recording_is_asked_about_once(isolated_home):
    service = FakeAcousticBrainz(**{mbid(1): 0.2})
    wanted = {mbid(n) for n in range(1, 31)}
    with LookupStore() as lookups:
        assert sound.ask(service, lookups, wanted) == 1  # type: ignore[arg-type]
        assert [len(ids) for ids in service.asked] == [25, 25, 5, 5]
        assert sound.ask(service, lookups, wanted) == 0  # type: ignore[arg-type]
        assert len(service.asked) == 4
        assert sound.scale(lookups).keys() == {mbid(1)}


def test_a_failure_is_not_kept_as_unknown(isolated_home):
    service = FakeAcousticBrainz()
    service.broken = True
    with LookupStore() as lookups:
        with pytest.raises(ServiceError):
            sound.ask(service, lookups, {mbid(1)})  # type: ignore[arg-type]
        assert not lookups.keys(sound.SERVICE, sound.KIND)


def test_an_analysis_that_lacks_a_measure_is_not_used(isolated_home):
    high, low = analysis(0.5)
    del low["0"]["rhythm"]["onset_rate"]
    assert sound._kept(high, low) is None
    assert sound._kept(None, None) is None


def test_what_the_radio_may_choose_is_asked_about(home):  # noqa: F811
    listen = play(1_700_000_000, {"recording_mbid": mbid(50)})
    remember(listen)
    found = answer(9, "Elsewhere", [])
    found["media"][0]["tracks"][0]["recording"]["id"] = mbid(51)
    with LookupStore() as lookups, HistoryStore() as history:
        lookups.put("musicbrainz", "release", mbid(9), json.dumps(found).encode(), "u")
        wanted = sound.recordings(LinerDatabase(), history, lookups)
    assert wanted == {mbid(50), mbid(51)}  # "rec11" and the like are no such ID


def measured(**levels: float) -> dict[str, float]:
    return levels


def test_the_two_ends_of_the_scale(home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sound, "ENOUGH", 1)
    shelf = shelf_of()
    levels = measured(rec11=0.1, rec21=0.5, rec22=0.55, rec31=0.9, rec32=0.95)
    calm = {t.title for t in sound.third(shelf, levels, lively=False)}
    # "First 2" goes with its album, the two of "Fourth" with their genre, jazz.
    assert calm == {"First 1", "First 2", "Second 1", "Fourth 1", "Fourth 2"}
    lively = {t.title for t in sound.third(shelf, levels, lively=True)}
    assert lively == {"Third 1", "Third 2"}
    monkeypatch.setattr(sound, "ENOUGH", 5)
    calm = {t.title for t in sound.third(shelf, levels, lively=False)}
    assert calm == {"First 1", "First 2", "Second 1"}
    assert sound.third(shelf, {}, lively=True) == []


def test_the_scale_goes_from_calm_to_lively(isolated_home):
    levels = {mbid(n): n / 4 for n in range(1, 4)}
    with LookupStore() as lookups:
        sound.ask(FakeAcousticBrainz(**levels), lookups, levels)  # type: ignore[arg-type]
        found = sound.scale(lookups)
    assert sorted(found, key=found.__getitem__) == sorted(levels)


# --- The commands


def test_the_commands(home, monkeypatch):  # noqa: F811
    assert "radio sound" in run("plan", "--mood", "calm", code=1)
    service = FakeAcousticBrainz(**{mbid(1): 0.2})
    monkeypatch.setattr(radio_commands, "PoliteClient", lambda *_: service)
    monkeypatch.setattr(sound, "recordings", lambda *_: {mbid(1), mbid(2)})
    assert "2 recordings asked about, 1 known." in run("sound")
    monkeypatch.setattr(sound, "scale", lambda _: measured(rec11=0.1, rec31=0.9))
    said = run("plan", "--mood", "lively", "--tracks", 9)
    assert "Third 1" in said and "First 1" not in said
    assert "No lively track" in run(
        "plan", "--mood", "lively", "--genre", "jazz", code=1
    )
