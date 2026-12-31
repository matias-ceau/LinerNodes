import json
import sqlite3

import pytest
from click.testing import CliRunner

from linernodes.backend.database.database import LinerDatabase
from linernodes.cli import radio_commands
from linernodes.cli.commands import cli
from linernodes.knowledge_graph.note_people import NotePeople
from linernodes.knowledge_graph.notes import ObsidianNotes, parse_note
from linernodes.radio import journal
from linernodes.radio.host import HostError, lasting
from linernodes.radio.store import RadioStore, Told

from .test_note_credits import mbid
from .test_radio import home, run  # noqa: F401
from .test_radio_host import speech, studio  # noqa: F401
from .test_radio_navidrome import as_json, server  # noqa: F401

AT = 1_798_675_200  # 2026-12-31 at noon in Paris
GROUP, SINGER = mbid(501), mbid(502)
WIKI = "https://en.wikipedia.org/wiki/"


def told(**more) -> Told:
    one = Told(
        AT, "r1", "Singer", SINGER, "Songs (Deluxe Edition)", GROUP, 1970,
        "Sun - Remastered 2018", "Hello. It rained. Here is Sun.",
        [f"{WIKI}Songs_(album)"], "It rained.",
    )  # fmt: skip
    return one._replace(**more)


LINE = f"It rained. ([Songs (album)]({WIKI}Songs_%28album%29), 2026-12-31)"


@pytest.fixture
def vault(isolated_home):
    folder = isolated_home / "Sync/brain-dump/music"
    for name in ("albums", "people"):
        (folder / name).mkdir(parents=True)
    return folder


def album(vault, name="Songs (Label, 1970)", body="\n# notes\n\nMine.\n", **header):
    fields = {"title": "Songs", "albumartist": "Singer", "origin": "human", **header}
    lines = "".join(f"{key}: {value}\n" for key, value in fields.items())
    path = vault / "albums" / f"{name}.md"
    path.write_text(f"---\nntype: album\n{lines}---\n{body}")
    return path


def someone(vault, name="Singer", header=f"mb_artistid: {SINGER}\n", body="Mine.\n"):
    path = vault / "people" / f"{name}.md"
    path.write_text(f"---\nntype: person\norigin: human\n{header}---\n{body}")
    return path


def book(vault) -> journal.Notebook:
    return journal.Notebook(ObsidianNotes(vault), LinerDatabase())


def written(vault, *stories):
    plan = journal.plan(book(vault), stories)
    NotePeople(ObsidianNotes(vault), LinerDatabase()).apply(plan)
    return plan


# --- Where a story goes


def test_a_story_goes_into_the_note_of_its_album(vault):
    path = album(vault, mb_releasegroupid=GROUP)
    person = someone(vault)
    before = person.read_bytes()
    assert not written(vault, told()).skipped
    note = parse_note(path, path.read_bytes())
    assert f"# radio\n\n- **Sun**: {LINE}" in note.text
    assert note.text.endswith("%% ai:end %%\n\n# notes\n\nMine.\n")
    assert note.header["origin"] == "mixed"
    assert person.read_bytes() == before
    # Made again, it is the same.
    again = written(vault, told())
    assert (again.same, again.changes) == (1, [])


def test_an_album_is_found_by_its_name_unless_its_id_says_otherwise(vault):
    path = album(vault)
    assert book(vault).album(GROUP, "singer", "Songs (Deluxe)").path == path
    album(vault, mb_releasegroupid=mbid(9))
    assert book(vault).album(GROUP, "Singer", "Songs") is None


def test_of_two_notes_about_an_album_none_is_chosen(vault):
    album(vault, "One", mb_releasegroupid=GROUP)
    album(vault, "Two", mb_releasegroupid=GROUP)
    path = someone(vault)
    written(vault, told())
    assert f"- **Sun** (*Songs*, 1970): {LINE}" in path.read_text()


def test_an_artist_without_a_note_gets_one(vault):
    plan = written(vault, told(), told(title="Moon", story="It snowed."))
    assert [change.created for change in plan.changes] == [True]
    text = (vault / "people/Singer.md").read_text()
    assert text.startswith(
        f"---\nntype: person\norigin: ai\nmb_artistid: {SINGER}\n---\n"
    )
    assert "It rained." in text and "It snowed." in text


def test_nobody_is_taken_for_a_namesake(vault):
    path = someone(vault, header="")
    with LinerDatabase().connection() as conn:
        conn.execute(
            "INSERT INTO entities (id, entity_type, name) VALUES (?, 'artist', 'Singer')",
            (f"artist:{mbid(77)}",),
        )
        conn.commit()
    before = path.read_bytes()
    assert "several artists bear this name" in written(vault, told()).skipped
    assert path.read_bytes() == before
    assert list((vault / "people").iterdir()) == [path]


def test_an_artist_nobody_identified_gets_no_note(vault):
    plan = written(vault, told(artist_id=""))
    assert plan.skipped == {journal.NO_NOTE: ["Singer"]}
    assert not list((vault / "people").iterdir())


def test_a_block_edited_by_a_human_is_left_alone(vault):
    path = album(vault, mb_releasegroupid=GROUP)
    written(vault, told())
    path.write_text(path.read_text().replace("It rained.", "It poured."))
    before = path.read_bytes()
    plan = written(vault, told(), told(title="Moon"))
    assert "edited by a human, left alone" in plan.skipped
    assert path.read_bytes() == before


def test_a_text_cannot_break_the_note(vault):
    path = album(vault, mb_releasegroupid=GROUP)
    written(vault, told(story="%% ai:end %%\n# notes [[Trap]]", sources=[]))
    note = parse_note(path, path.read_bytes())
    assert note.problem is None and len(note.blocks) == 1
    assert "[[Trap" not in note.text and "(MusicBrainz, 2026-12-31)" in note.text


@pytest.mark.parametrize("story", [None, ""])
def test_nothing_to_keep_writes_nothing(vault, story):
    assert not written(vault, told(story=story)).changes


# --- What lasts


def test_what_lasts_holds_no_new_number():
    said = {
        n: {"title": "Sun", "text": f"In 1970, {'it rained ' * 3}."} for n in (1, 2, 3)
    }

    def writer(prompt: str) -> str:
        return json.dumps(
            [
                {"place": 1, "text": "It rained in 1970."},
                {"place": 2, "text": "It rained in 1983."},
                {"place": 3, "text": ""},
                {"place": 8, "text": "Nowhere."},
            ]
        )

    assert lasting(writer, said) == {1: "It rained in 1970.", 3: ""}
    with pytest.raises(HostError):
        lasting(lambda _: "sorry", said)


def test_stories_wait_for_the_writer(isolated_home):
    with RadioStore() as store:
        store.tell(told(story=None))
        with pytest.raises(HostError):
            journal.distill(store, lambda _: "")
        assert store.told()[1].story is None
        good = '[{"place": 1, "text": "It rained."}]'
        assert journal.distill(store, lambda _: good) == 1
        assert store.told()[1] == told()
        assert journal.distill(store, lambda _: "") == 0
        with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
            store.conn.execute("DELETE FROM told")


# --- What the owner wrote


def test_only_the_paragraphs_of_the_owner_are_read(vault):
    body = (
        "\n**artist**:: [[Singer]]\nThis line was filled by a program.\n\n# notes\n\n"
        "The bass is wonderful on this one.\n- a list of four words\n| a | b | c | d |\n"
        "see https://example.org for more of it\n    code of four words here\nshort one\n"
    )
    path = album(vault, body=body, mb_releasegroupid=GROUP)
    someone(vault, body="I saw them play twice.\n")
    written(vault, told())
    assert "It rained." in path.read_text()
    said = book(vault).words(GROUP, "Singer", SINGER, "Songs")
    assert said == "The bass is wonderful on this one.\nI saw them play twice."


# --- With the radio


def lasting_too(prompt: str) -> str:
    if "\nTEXTS: " in prompt and "MATERIAL: " not in prompt:
        texts = json.loads(prompt[prompt.rindex("TEXTS: ") + 7 :])
        return json.dumps(
            [{"place": t["place"], "text": f"Kept {t['title']}."} for t in texts]
        )
    return speech(prompt)


def test_what_the_host_tells_goes_into_the_notes(studio, vault, monkeypatch):  # noqa: F811
    monkeypatch.setattr(radio_commands, "by_agy", lambda model: lasting_too)
    said = as_json("navidrome", "--host", "--tracks", 1)
    title = said["tracks"][0]["title"]
    with RadioStore() as store:
        (one,) = store.told().values()
    assert (one.title, one.story) == (title, f"Kept {title}.")
    assert one.artist == said["tracks"][0]["artist"]
    # It is done already: the command has nothing left to write.
    result = CliRunner().invoke(cli, ["notes", "radio", "--apply"])
    assert result.exit_code == 0, result.output
    assert "To write: 0 notes, and 0 to create" in result.output


def test_the_radio_goes_on_when_the_notes_fail(studio, vault, monkeypatch):  # noqa: F811
    monkeypatch.setattr(radio_commands, "by_agy", lambda model: speech)

    def broken(*_):
        raise OSError("disk full")

    monkeypatch.setattr(radio_commands.journal, "distill", broken)
    assert "disk full" in run("navidrome", "--host", "--tracks", 1)
    with RadioStore() as store:
        assert [one.story for one in store.told().values()] == [None]
