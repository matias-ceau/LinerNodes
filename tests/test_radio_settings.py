"""The settings of the host: a closed list, each value checked, and a sample of each voice."""

import json

import pytest
import yaml

from linernodes.cli import radio_commands, radio_settings
from linernodes.config.config_manager import ConfigManager
from linernodes.radio import settings
from linernodes.radio.host import write
from linernodes.radio.playlist import Spoken
from linernodes.radio.store import RadioStore

from .test_radio_live import serving

MARK = {"X-LinerNodes": "1"}


@pytest.fixture
def held(tmp_path):
    with serving(tmp_path) as ask:
        ask.running.settings = radio_settings.Settings()
        yield ask


@pytest.fixture
def paid(monkeypatch):
    said = []

    class Voice:
        def speak(self, model, voice, text):
            said.append((model, voice, text))
            return b"sound", 0.01

    def record(sound, text, title, folder):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{len(said):016x}.mp3").write_bytes(sound)
        return Spoken(f"{folder.name}/{len(said):016x}.mp3", title, 5)

    monkeypatch.setattr(radio_commands.Purse, "open", lambda self: Voice())
    monkeypatch.setattr(radio_settings, "record", record)
    return said


def post(ask, path, body):
    status, answer = ask("POST", path, json.dumps(body), **MARK)
    return status, json.loads(answer) if status == 200 else None


def test_the_settings_before_any_change(held):
    said = json.loads(held("GET", "/settings")[1])
    assert (said["name"], said["every"], said["length"]) == ("Verso", 4, "normal")
    assert said["voice"] == "fr-FR-Marc:MAI-Voice-2.1-Flash"
    assert [one["name"] for one in said["voices"]] == [
        "Marc",
        "Soleil",
        "Grant",
        "Harper",
    ]
    assert (said["month"], said["spent"]) == (2.0, 0)
    assert "key_file" not in said and "model" not in said


def test_a_change_is_written_and_nothing_else_is_touched(held):
    place = ConfigManager().config_file
    place.write_text(
        yaml.dump({"host": {"key_file": "/k", "every": 4}, "mine": {"a": 1}})
    )
    status, said = post(
        held, "/settings", {"name": "Iris", "every": 6, "tone": " plus\nlent "}
    )
    assert status == 200 and (said["name"], said["every"], said["tone"]) == (
        "Iris",
        6,
        "plus lent",
    )
    assert yaml.safe_load(place.read_text()) == {
        "host": {"key_file": "/k", "every": 6, "name": "Iris", "tone": "plus lent"},
        "mine": {"a": 1},
    }
    assert radio_commands.every() == radio_commands.every(3) == 6
    assert json.loads(held("GET", "/radios.json")[1])["host"] == "Iris"


@pytest.mark.parametrize(
    "asked",
    [
        {"key_file": "/etc/passwd"},
        {"model": "dearest"},
        {"voice": "en-GB-Emily:MAI-Voice-2.1-Flash"},
        {"voice": ["a"]},
        {"every": 2},
        {"every": True},
        {"length": "endless"},
        {"month": 1000},
        {"month": float("nan")},
        {"month": True},
        {"name": ""},
        {"name": "{facts}"},
        {"name": "A" * 31},
        {"tone": "a" * 301},
        {"language": "Klingon"},
        {"name": "Iris", "every": 99},
    ],
)
def test_what_is_not_a_setting_changes_nothing(held, asked):
    before = held("GET", "/settings")
    assert post(held, "/settings", asked)[0] == 400
    assert held("GET", "/settings") == before


def test_a_page_of_the_web_cannot_change_them(held):
    for path in ("/settings", "/sample"):
        assert held("POST", path, json.dumps({"name": "Iris"}))[0] == 404


def test_another_language_has_other_voices(held):
    said = post(held, "/settings", {"language": "English"})[1]
    assert (
        said["voice"].startswith("en-GB-Emily")
        and said["voice"] == said["voices"][0]["id"]
    )
    kept = post(
        held,
        "/settings",
        {"language": "French", "voice": "fr-FR-Soleil:MAI-Voice-2.1-Flash"},
    )
    assert kept[1]["voice"].startswith("fr-FR-Soleil")


def test_a_voice_set_by_hand_stays_among_the_choices():
    said = settings.shown({"model": "somebody/else", "voice": "theirs"})
    assert said["voices"] == [{"id": "theirs", "name": "theirs"}]


def test_a_sample_is_paid_for_once_and_counts(held, paid):
    voice = {"voice": "fr-FR-Soleil:MAI-Voice-2.1-Flash"}
    status, one = post(held, "/sample", voice)
    assert status == 200 and post(held, "/sample", voice)[1] == one
    assert len(paid) == 1 and paid[0][1] == voice["voice"] and "Verso" in paid[0][2]
    assert held("GET", f"/samples/{one['file']}") == (200, b"sound")
    assert json.loads(held("GET", "/settings")[1])["spent"] == 0.01
    with RadioStore() as store:
        assert not any(store.last_said(5))
    # With another name, they say something else.
    post(held, "/settings", {"name": "Iris"})
    assert post(held, "/sample", voice)[1] != one and "Iris" in paid[1][2]


def test_no_sample_without_a_known_voice_nor_over_the_budget(held, paid):
    assert post(held, "/sample", {"voice": "nobody"})[0] == 400
    post(held, "/settings", {"month": 0})
    assert post(held, "/sample", {"voice": "fr-FR-Marc:MAI-Voice-2.1-Flash"})[0] == 502
    assert not paid
    assert held("GET", "/samples/../program.json")[0] == 404


def test_the_writer_knows_the_name_and_the_length():
    asked = []

    def writer(prompt):
        asked.append(prompt)
        return '[{"place": 0, "text": "Ici Iris."}]'

    given = [{"place": 0, "just_played": [], "next": {"title": "A"}}]
    write(writer, given, "French", ["lent"], (), "Iris", settings.LENGTHS["short"])
    assert "what Iris, the host" in asked[0] and "20 to 40 words" in asked[0]
