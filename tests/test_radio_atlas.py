"""The map of the library: a part at a time, albums and artists first."""

import json
from pathlib import Path

import pytest

from linernodes.backend.database.database import LinerDatabase
from linernodes.cli.radio_atlas import Atlases
from linernodes.radio import french, live
from linernodes.radio.atlas import Atlas
from linernodes.radio.french import role

from .test_radio import RECORDS, home  # noqa: F401
from .test_radio_live import serving


def atlas() -> Atlas:
    with LinerDatabase().connection() as conn:
        return Atlas(conn)


@pytest.fixture
def held(home, tmp_path):  # noqa: F811
    with serving(tmp_path / "host") as ask:
        ask.running.atlas = Atlases()
        yield ask


def test_an_album_leads_to_who_made_it_and_to_their_other_albums(home):  # noqa: F811
    known = atlas()
    _, artist, album, *_ = RECORDS[0]
    (note,) = [n for n in known.find(album) if n.kind == "album"]
    assert note.says.startswith("Album d") and artist in note.says
    found = known.around(note.id)
    assert found[0] is note
    assert artist in {n.name for n in found if n.kind == "artist"}
    assert all(set(n.links) & {o.id for o in found} for n in found)


def test_any_word_of_a_name_finds_it(home):  # noqa: F811
    known = atlas()
    note = next(n for n in known.notes.values() if n.kind == "album")
    note.name = "Head Hunters"
    for typed in ("hunt", "Hunters head", "headhunters", "head hunters"):
        assert note in known.find(typed), typed
    assert note not in known.find("unters")
    assert known.find(" - ") == []


def test_the_app_has_the_same_words_for_what_people_do():
    """The phone reads the notes without the radio: roles.txt is written from french.py."""
    kept = Path(__file__).parents[1] / "android/app/res/raw/roles.txt"
    known = sorted({*french._PLAYED, *french._ROLES})
    assert kept.read_text(encoding="utf-8").splitlines() == [
        f"{one}\t{role(one)}" for one in known
    ]


def test_the_middle_is_the_album_heard_last(home):  # noqa: F811
    known = atlas()
    albums = [n for n in known.notes.values() if n.kind == "album"]
    assert len(albums) == len(RECORDS)
    albums[1].last_at = 5
    assert known.middle() == albums[1].id


def test_a_map_has_a_size(home):  # noqa: F811
    known = atlas()
    middle = known.middle()
    assert len(known.around(middle, 5)) <= 1 + len(known.notes[middle].links)
    assert known.around("nobody") == []


def test_who_recommended_an_album_is_in_the_map(home):  # noqa: F811
    with LinerDatabase().connection() as conn:
        album = conn.execute("SELECT entity_id FROM albums").fetchone()[0]
        conn.execute(
            "INSERT INTO entities (id, entity_type, name) VALUES ('person:f', 'person', 'A Friend')"
        )
        conn.execute(
            "INSERT INTO relationships (id, source_id, target_id, relationship_type, origin, "
            "created_at) VALUES ('r', ?, 'person:f', 'recommended_by', 'note', '')",
            (album,),
        )
        conn.commit()
    known = atlas()
    friend = known.notes["person:f"]
    assert (friend.kind, friend.says) == ("friend", "Vous a recommandé 1 album")
    assert known.notes[album].says.endswith("\nRecommandé par A Friend")
    assert friend in known.around(album)
    assert known.around("person:f")[1].id == album
    assert known.find("friend") == [friend]


def test_an_artist_who_recommended_an_album_stays_an_artist(home):  # noqa: F811
    with LinerDatabase().connection() as conn:
        (_, artist), (other, _) = conn.execute(
            "SELECT source_id, target_id FROM relationships "
            "WHERE relationship_type = 'performed_by' ORDER BY id LIMIT 2"
        ).fetchall()
        conn.execute(
            "INSERT INTO relationships (id, source_id, target_id, relationship_type, origin, "
            "created_at) VALUES ('r', ?, ?, 'recommended_by', 'note', '')",
            (other, artist),
        )
        conn.commit()
    note = atlas().notes[artist]
    assert note.kind == "artist"
    assert note.says == "Artiste, 1 album\nVous a recommandé 1 album"


def test_the_phone_gets_a_map_and_the_playlists_of_its_notes(held):
    _, artist, album, *_ = RECORDS[0]
    program = {
        "made_at": 1,
        "playlists": [
            {"name": "Soir", "address": "https://open.spotify.com/playlist/a"}
        ],
        "tracks": [
            {
                "id": "x",
                "uri": "u",
                "title": f"{album} 1",
                "artist": artist,
                "playlist": "https://open.spotify.com/playlist/a",
            }
        ],
    }
    live.default_folder().mkdir(parents=True)
    (live.default_folder() / live.PROGRAM).write_text(json.dumps(program))
    found = json.loads(held("GET", f"/graph.json?q={album.replace(' ', '%20')}")[1])[
        "found"
    ]
    (one,) = [n for n in found if n["kind"] == "album"]
    notes = json.loads(held("GET", f"/graph.json?around={one['id']}")[1])["notes"]
    assert notes[0]["id"] == one["id"]
    assert [p["name"] for p in notes[0]["playlists"]] == ["Soir"]
    assert notes[0]["playlists"][0]["key"] == "https://open.spotify.com/playlist/a"
    # A link is told once, and leads to a note already told.
    assert all(link < n for n, note in enumerate(notes) for link in note["links"])
    assert held("GET", "/graph.json?around=nobody")[0] == 404
    assert json.loads(held("GET", "/graph.json")[1])["notes"]


def test_an_empty_library_has_an_empty_map(tmp_path):
    assert Atlases().around("") == {"notes": []}


def test_what_somebody_does_is_a_noun():
    assert role("piano") == "piano" and role("bass") == "basse"
    assert role("accordion") == "accordéon" and role("performer") == ""
