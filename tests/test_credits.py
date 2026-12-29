import copy
import json
from datetime import datetime
from pathlib import Path

import pytest

from linernodes.knowledge_graph.graph_db import GraphData, NameRank
from linernodes.knowledge_graph.models import EntityType, RelationshipType
from linernodes.knowledge_graph.musicbrainz_credits import (
    VARIOUS_ARTISTS,
    artist_graph,
    artist_path,
    credited_artists,
    has_credits,
    release_graph,
    release_path,
)

DATA = Path(__file__).parent / "data" / "musicbrainz"
HEAD_HUNTERS = json.loads((DATA / "release_head_hunters.json").read_text())
UNA_MAS = json.loads((DATA / "release_una_mas.json").read_text())
HERBIE = json.loads((DATA / "artist_herbie_hancock.json").read_text())

HH = "album:9de3cb3b-d95e-3da2-be09-47fbe55552e6"
UM = "album:c204ed4b-054c-465a-a8c7-338b3eb461ea"
HANCOCK = "artist:27613b78-1b9d-4ec3-9db5-fa0743465fdd"


def graph_of(answer: dict, asked: str | None = None) -> GraphData:
    data = GraphData()
    release_graph(asked or answer["id"], answer, data)
    return data


def links(data: GraphData, kind: RelationshipType, source: str | None = None):
    """Links of one kind as {(source name, target name, role): relationship}."""
    name = {i: e.name for i, e in data.entities.items()}
    return {
        (name[r.source_id], name[r.target_id], r.role): r
        for r in data.relationships.values()
        if r.relationship_type is kind and source in (None, r.source_id)
    }


def person(name: str, mbid: str | None = None) -> dict:
    return {
        "id": mbid or f"id-{name}",
        "name": name,
        "sort-name": name,
        "type": "Person",
    }


def credit(kind: str, who: dict, *attributes: str) -> dict:
    return {
        "type": kind,
        "direction": "backward",
        "target-type": "artist",
        "attributes": list(attributes),
        "artist": who,
    }


def release(*tracks: list[dict], relations=(), artist="Leader") -> dict:
    return {
        "id": "rel",
        "title": "Album",
        "artist-credit": [{"name": artist, "artist": person(artist)}],
        "relations": list(relations),
        "media": [
            {
                "position": 1,
                "tracks": [
                    {"position": n, "recording": {"id": f"rec{n}", "relations": found}}
                    for n, found in enumerate(tracks, 1)
                ],
            }
        ],
    }


# Albums


def test_paths_ask_for_everything_in_one_request():
    path = release_path("abc")
    assert path.startswith("/ws/2/release/abc?")
    for wanted in ("recording-level-rels", "work-level-rels", "artist-rels", "genres"):
        assert wanted in path
    assert "fmt=json" in path and "fmt=json" in artist_path("abc")
    assert artist_path("abc").startswith("/ws/2/artist/abc?")


def test_who_plays_what_on_which_tracks():
    data = graph_of(HEAD_HUNTERS)
    credits = links(data, RelationshipType.CONTRIBUTOR, HH)
    maupin = credits["Head Hunters", "Bennie Maupin", "bass clarinet"]
    assert maupin.attributes == {"tracks": ["1.1", "1.2", "1.3", "1.4"]}
    assert (maupin.origin, maupin.reference) == ("musicbrainz", HEAD_HUNTERS["id"])
    assert credits["Head Hunters", "Harvey Mason", "arranger"].attributes["tracks"] == [
        "1.2"
    ]
    roles = {role for _, who, role in credits if who == "Bennie Maupin"}
    assert roles == {
        "soprano saxophone",
        "tenor saxophone",
        "bass clarinet",
        "alto flute",
    }


def test_one_link_for_a_person_and_a_role():
    data = graph_of(HEAD_HUNTERS)
    credits = links(data, RelationshipType.CONTRIBUTOR, HH)
    # Credited on the release and on each track.
    assert credits["Head Hunters", "David Rubinson", "producer"].attributes == {
        "tracks": ["1.1", "1.2", "1.3", "1.4"]
    }
    # Twice on each track with the same instrument.
    assert ("Head Hunters", "Bill Summers", "percussion") in credits
    assert len(data.relationships) == len({r.id for r in data.relationships.values()})


def test_a_credit_on_the_release_covers_every_track():
    data = graph_of(HEAD_HUNTERS)
    credits = links(data, RelationshipType.CONTRIBUTOR, HH)
    assert credits["Head Hunters", "Scott H. Thompson", "liner notes"].attributes == {
        "tracks": ["1.1", "1.2", "1.3", "1.4"]
    }


def test_precise_track_credits_replace_vague_release_credits():
    credits = links(graph_of(HEAD_HUNTERS), RelationshipType.CONTRIBUTOR, HH)
    mason = {role for _, who, role in credits if who == "Harvey Mason"}
    assert mason == {"drums (drum set)", "arranger"}, "no 'membranophone'"


def test_people_keep_their_identity():
    data = graph_of(UNA_MAS)
    assert data.entities[HANCOCK].name == "Herbie Hancock"
    assert data.entities[HANCOCK].entity_type is EntityType.ARTIST
    names = {e.name for e in data.entities.values()}
    assert "Tony Williams" in names and "Anthony Williams" not in names


def test_tracks_are_counted_by_disc():
    credits = links(graph_of(UNA_MAS), RelationshipType.CONTRIBUTOR, UM)
    assert credits["Una Mas", "Butch Warren", "double bass"].attributes["tracks"] == [
        "1.1",
        "1.2",
        "2.1",
    ]
    assert credits["Una Mas", "Butch Warren", "bass"].attributes["tracks"] == ["2.2"]


def test_tunes_and_their_writers():
    data = graph_of(UNA_MAS)
    tunes = links(data, RelationshipType.INCLUDES_WORK, UM)
    standard = tunes["Una Mas", "If Ever I Would Leave You", ""]
    assert standard.attributes == {
        "tracks": ["2.2"],
        "qualifiers": {"instrumental": ["2.2"]},
    }
    work = data.entities[standard.target_id]
    assert (
        work.entity_type is EntityType.WORK
        and standard.target_id == f"work:{work.mbid}"
    )
    writers = links(data, RelationshipType.CONTRIBUTOR, standard.target_id)
    assert set(writers) == {
        ("If Ever I Would Leave You", "Frederick Loewe", "composer"),
        ("If Ever I Would Leave You", "Alan Jay Lerner", "lyricist"),
    }
    assert all(r.reference == work.mbid for r in writers.values())
    chameleon = links(graph_of(HEAD_HUNTERS), RelationshipType.CONTRIBUTOR)
    assert ("Chameleon", "Paul Jackson", "composer") in chameleon


def test_two_albums_share_a_tune():
    other = copy.deepcopy(UNA_MAS)
    other["id"], other["title"] = "another-release", "Camelot Jazz"
    data = GraphData()
    release_graph(UNA_MAS["id"], UNA_MAS, data)
    release_graph(other["id"], other, data)
    tunes = links(data, RelationshipType.INCLUDES_WORK)
    targets = {
        tunes[album, "If Ever I Would Leave You", ""].target_id
        for album in ("Una Mas", "Camelot Jazz")
    }
    assert len(targets) == 1


def test_a_merged_release_stays_on_the_owned_album():
    data = graph_of(HEAD_HUNTERS, asked="old-id")
    assert "album:old-id" in data.entities and HH not in data.entities
    assert data.entities["album:old-id"].mbid == "old-id"
    found = links(data, RelationshipType.CONTRIBUTOR, "album:old-id")
    assert (
        found["Head Hunters", "Bennie Maupin", "bass clarinet"].reference
        == HEAD_HUNTERS["id"]
    )


def test_album_artist_and_genres():
    data = graph_of(HEAD_HUNTERS)
    assert list(links(data, RelationshipType.PERFORMED_BY)) == [
        ("Head Hunters", "Herbie Hancock", "")
    ]
    genres = {target for _, target, _ in links(data, RelationshipType.HAS_GENRE)}
    assert {"jazz-funk", "jazz fusion"} <= genres
    assert data.entities[HH].artist_credit == "Herbie Hancock"
    assert credited_artists(HEAD_HUNTERS) == [
        ("27613b78-1b9d-4ec3-9db5-fa0743465fdd", {"Herbie Hancock"})
    ]


def test_various_artists_is_nobody():
    various = person("Various Artists", VARIOUS_ARTISTS)
    answer = release(
        [credit("instrument", various, "piano"), credit("producer", person("Real"))],
        artist="Various Artists",
    )
    answer["artist-credit"][0]["artist"] = various
    data = graph_of(answer)
    assert f"artist:{VARIOUS_ARTISTS}" not in data.entities
    assert not links(data, RelationshipType.PERFORMED_BY)
    assert list(links(data, RelationshipType.CONTRIBUTOR)) == [
        ("Album", "Real", "producer")
    ]


@pytest.mark.parametrize(
    ("kind", "attributes", "role", "qualifiers"),
    [
        ("instrument", ["guest", "solo", "piano"], "piano", ["guest", "solo"]),
        ("instrument", [], "instrument", []),
        ("instrument", ["additional"], "instrument", ["additional"]),
        ("vocal", ["lead vocals"], "lead vocals", []),
        ("vocal", [], "vocals", []),
        ("recording", [], "recording engineer", []),
        ("mix", ["assistant"], "mixing", ["assistant"]),
        ("producer", ["executive"], "producer", ["executive"]),
    ],
)
def test_roles_and_qualifiers(kind, attributes, role, qualifiers):
    data = graph_of(release([credit(kind, person("Someone"), *attributes)]))
    found = links(data, RelationshipType.CONTRIBUTOR)["Album", "Someone", role]
    assert found.attributes.get("qualifiers", {}) == {q: ["1.1"] for q in qualifiers}
    assert found.attributes["tracks"] == ["1.1"]


def test_a_qualifier_names_the_tracks_it_applies_to():
    someone = person("Someone")
    data = graph_of(
        release(
            [credit("instrument", someone, "piano")],
            [credit("instrument", someone, "piano", "guest")],
            [credit("instrument", someone, "piano", "guest", "solo")],
        )
    )
    found = links(data, RelationshipType.CONTRIBUTOR)["Album", "Someone", "piano"]
    assert found.attributes == {
        "tracks": ["1.1", "1.2", "1.3"],
        "qualifiers": {"guest": ["1.2", "1.3"], "solo": ["1.3"]},
    }


def test_what_a_credit_says_beyond_its_name_is_kept():
    data = graph_of(
        release(
            [
                credit("instrument arranger", person("Someone"), "strings"),
                credit("programming", person("Other"), "drum machine", "additional"),
            ]
        )
    )
    found = links(data, RelationshipType.CONTRIBUTOR)
    assert found["Album", "Someone", "instrument arranger"].attributes == {
        "tracks": ["1.1"],
        "details": ["strings"],
    }
    assert found["Album", "Other", "programming"].attributes == {
        "tracks": ["1.1"],
        "details": ["drum machine"],
        "qualifiers": {"additional": ["1.1"]},
    }


def test_a_release_credit_stays_unless_every_track_says_better():
    guitarist, pianist = person("Guitarist"), person("Pianist")
    answer = release(
        [credit("instrument", pianist, "piano")],
        [],
        [credit("vocal", guitarist, "background vocals")],
        relations=[
            credit("instrument", guitarist, "guitar"),
            credit("instrument", pianist, "piano"),
        ],
    )
    found = links(graph_of(answer), RelationshipType.CONTRIBUTOR)
    everything = ["1.1", "1.2", "1.3"]
    assert found["Album", "Guitarist", "guitar"].attributes["tracks"] == everything
    assert found["Album", "Guitarist", "background vocals"].attributes["tracks"] == [
        "1.3"
    ]
    assert found["Album", "Pianist", "piano"].attributes["tracks"] == everything


def test_a_release_credit_of_another_kind_than_the_tracks_stays():
    singer, drummer = person("Singer"), person("Drummer")
    track = [credit("instrument", singer, "guitar"), credit("performer", drummer)]
    answer = release(
        track,
        track,
        relations=[
            credit("vocal", singer, "lead vocals"),
            credit("instrument", drummer, "drums"),
        ],
    )
    found = links(graph_of(answer), RelationshipType.CONTRIBUTOR)
    assert {(who, role) for _, who, role in found} == {
        ("Singer", "guitar"),
        ("Singer", "lead vocals"),
        ("Drummer", "performer"),
        ("Drummer", "drums"),
    }
    assert found["Album", "Singer", "lead vocals"].attributes["tracks"] == [
        "1.1",
        "1.2",
    ]


def test_hidden_and_data_tracks_count():
    answer = release([credit("instrument", person("Someone"), "piano")])
    hidden = {
        "position": 0,
        "recording": {"relations": [credit("vocal", person("Ghost"))]},
    }
    video = {
        "position": 2,
        "recording": {"relations": [credit("producer", person("Film"))]},
    }
    answer["media"][0]["pregap"] = hidden
    answer["media"][0]["data-tracks"] = [video]
    found = links(graph_of(answer), RelationshipType.CONTRIBUTOR)
    assert found["Album", "Ghost", "vocals"].attributes["tracks"] == ["1.0"]
    assert found["Album", "Film", "producer"].attributes["tracks"] == ["1.2"]


@pytest.mark.parametrize("name", ["[unknown]", "[traditional]", "[anonymous]"])
def test_placeholders_are_nobody(name):
    nobody = {**person(name), "type": "Other"}
    answer = release([credit("composer", nobody), credit("producer", person("Real"))])
    data = graph_of(answer)
    assert name not in {e.name for e in data.entities.values()}
    assert list(links(data, RelationshipType.CONTRIBUTOR)) == [
        ("Album", "Real", "producer")
    ]
    assert has_credits(answer)
    assert not has_credits(release([credit("composer", nobody)]))


def test_a_band_named_in_brackets_is_somebody():
    band = {**person("[spunge]"), "type": "Group"}
    found = links(
        graph_of(release([credit("performer", band)])), RelationshipType.CONTRIBUTOR
    )
    assert list(found) == [("Album", "[spunge]", "performer")]


def test_nothing_credited():
    bare = release([], [])
    assert not has_credits(bare) and has_credits(HEAD_HUNTERS)
    data = graph_of(bare)
    assert not links(data, RelationshipType.CONTRIBUTOR)
    assert "album:rel" in data.entities


def test_unknown_shapes_are_ignored():
    odd = release(
        [
            {"type": "samples material", "target-type": "recording", "attributes": []},
            {"type": "performance", "target-type": "work", "attributes": []},
            credit("producer", person("Someone")),
        ]
    )
    del odd["artist-credit"]
    odd["media"].append({"position": 2})
    assert list(links(graph_of(odd), RelationshipType.CONTRIBUTOR)) == [
        ("Album", "Someone", "producer")
    ]


# Artists


def artist_links(answer: dict, kind: RelationshipType):
    data = GraphData()
    artist_graph(answer["id"], answer, data)
    return links(data, kind), data


def test_bands_with_their_periods():
    bands, data = artist_links(HERBIE, RelationshipType.MEMBER_OF)
    quintet = bands["Herbie Hancock", "Miles Davis Quintet", ""]
    assert quintet.attributes["periods"] == [["1963-05", "1972"]]
    assert (quintet.begin_date, quintet.end_date) == (
        datetime(1963, 5, 1),
        datetime(1972, 1, 1),
    )
    assert (quintet.origin, quintet.reference) == ("musicbrainz", HERBIE["id"])
    twice = bands["Herbie Hancock", "Future 2 Future", ""]
    assert twice.attributes["details"] == ["keyboard", "piano"]
    assert len([k for k in bands if k[1] == "Future 2 Future"]) == 1
    assert data.entities[twice.target_id].entity_type is EntityType.ARTIST


def test_teachers_and_students():
    taught, _ = artist_links(HERBIE, RelationshipType.TAUGHT_BY)
    assert set(taught) == {
        ("Herbie Hancock", "Vittorio Giannini", ""),
        ("Eric Miller", "Herbie Hancock", ""),
        ("Josh Johnson", "Herbie Hancock", ""),
    }


def test_other_links_keep_the_name_musicbrainz_gives():
    related, _ = artist_links(HERBIE, RelationshipType.RELATED_TO)
    assert ("Jean Hancock", "Herbie Hancock", "sibling") in related
    together, _ = artist_links(HERBIE, RelationshipType.COLLABORATED_WITH)
    assert ("Herbie Hancock", "Giants", "") in together


def test_a_link_seen_from_both_sides_is_one_link():
    quintet = next(
        r["artist"]
        for r in HERBIE["relations"]
        if r.get("artist", {}).get("name") == "Miles Davis Quintet"
    )
    band = {
        **quintet,
        "relations": [
            {
                "type": "member of band",
                "direction": "backward",
                "target-type": "artist",
                "attributes": ["piano"],
                "begin": "1963-05",
                "end": "1972",
                "artist": {k: HERBIE[k] for k in ("id", "name", "sort-name", "type")},
            }
        ],
    }
    data = GraphData()
    artist_graph(HERBIE["id"], HERBIE, data)
    before = set(data.relationships)
    artist_graph(band["id"], band, data)
    assert set(data.relationships) == before


def test_a_merged_artist_stays_the_artist_of_the_library():
    data = GraphData()
    artist_graph("old-id", HERBIE, data)
    assert HANCOCK not in data.entities
    assert data.entities["artist:old-id"].name == "Herbie Hancock"
    bands = links(data, RelationshipType.MEMBER_OF)
    quintet = bands["Herbie Hancock", "Miles Davis Quintet", ""]
    assert quintet.source_id == "artist:old-id"


def test_what_is_known_about_the_artist():
    genres, data = artist_links(HERBIE, RelationshipType.HAS_GENRE)
    assert ("Herbie Hancock", "jazz fusion", "") in genres
    herbie = data.entities[HANCOCK]
    assert herbie.metadata["wikidata"] == "Q105875"
    assert (herbie.country, herbie.begin_date) == ("US", datetime(1940, 4, 12))


def test_various_artists_has_no_links():
    answer = {
        **person("Someone"),
        "relations": [
            {
                "type": "member of band",
                "direction": "forward",
                "target-type": "artist",
                "attributes": [],
                "artist": person("Various Artists", VARIOUS_ARTISTS),
            }
        ],
    }
    bands, data = artist_links(answer, RelationshipType.MEMBER_OF)
    assert not bands and f"artist:{VARIOUS_ARTISTS}" not in data.entities


# Names


def names_of(answer: dict) -> dict[str, NameRank]:
    return {
        name: NameRank(rank) for (_, name), (rank, _) in graph_of(answer).names.items()
    }


def test_musicbrainz_gives_its_own_name_for_an_artist():
    assert names_of(release([credit("producer", person("Richard D. James"))])) == {
        "Leader": NameRank.REFERENCE,
        "Richard D. James": NameRank.REFERENCE,
    }
    data = graph_of(HEAD_HUNTERS)
    assert data.names[HANCOCK, "Herbie Hancock"][0] == NameRank.REFERENCE


def test_a_name_in_another_script_is_also_read_from_the_sort_name():
    takada = {**person("高田みどり"), "sort-name": "Takada, Midori"}
    assert names_of(release([credit("instrument", takada, "marimba")])) == {
        "Leader": NameRank.REFERENCE,
        "高田みどり": NameRank.ALSO,
        "Midori Takada": NameRank.DERIVED,
    }


@pytest.mark.parametrize(
    ("name", "sort_name", "derived"),
    [
        ("Кино", "Kino", "Kino"),
        ("Кино", "Кино", None),
        ("Кино", "", None),
        ("Ιάννης Ξενάκης", "Xenakis, Iannis", "Iannis Xenakis"),
        ("東京キューバンボーイズ", "Tokyo Cuban Boys, The", "The Tokyo Cuban Boys"),
        ("何か", "A, B, C", "A, B, C"),
    ],
)
def test_sort_names_are_turned_around(name, sort_name, derived):
    found = names_of(
        release([credit("performer", {**person(name), "sort-name": sort_name})])
    )
    assert found.pop("Leader") == NameRank.REFERENCE
    assert found == {name: NameRank.ALSO} | (
        {derived: NameRank.DERIVED} if derived else {}
    )


def test_accents_and_punctuation_are_still_latin_script():
    for name in ("Björk", "Sigur Rós", "?uestlove", "Smif‐n‐Wessun", "!!!", "2Pac"):
        assert names_of(release([credit("vocal", person(name))]))[name] == (
            NameRank.REFERENCE
        )


def test_an_artist_asked_about_gives_their_name_too():
    data = GraphData()
    artist_graph(HERBIE["id"], HERBIE, data)
    assert data.names[HANCOCK, "Herbie Hancock"][0] == NameRank.REFERENCE


def test_a_merged_artist_is_named_under_the_identity_of_the_library():
    data = GraphData()
    artist_graph("old-id", HERBIE, data)
    assert data.names["artist:old-id", "Herbie Hancock"][0] == NameRank.REFERENCE
    assert not [key for key in data.names if key[0] == HANCOCK]


def comparable(data: GraphData) -> tuple:
    """All of a graph but its timestamps, in the order it was filled."""

    def facts(thing) -> dict:
        kept = vars(thing).items()
        return {k: v for k, v in kept if k not in ("created_at", "updated_at")}

    return (
        [(i, facts(e)) for i, e in data.entities.items()],
        [(i, facts(r)) for i, r in data.relationships.items()],
        list(data.names.items()),
    )


@pytest.mark.parametrize("artist_first", [False, True])
def test_absorbing_what_was_read_apart_is_reading_it_there(artist_first):
    renamed = {**HERBIE, "name": "H. Hancock", "artist-credit": []}
    steps = [
        (release_graph, HEAD_HUNTERS["id"], HEAD_HUNTERS),
        (artist_graph, HERBIE["id"], renamed),
        (release_graph, UNA_MAS["id"], UNA_MAS),
        (artist_graph, HERBIE["id"], HERBIE),
    ]
    if artist_first:
        steps.reverse()
    together, apart = GraphData(), GraphData()
    for build, asked, answer in steps:
        build(asked, answer, together)
        alone = GraphData()
        build(asked, answer, alone)
        apart.absorb(alone)
    assert comparable(apart) == comparable(together)
    assert apart.entities[HANCOCK].name == (
        "Herbie Hancock" if artist_first else HEAD_HUNTERS["artist-credit"][0]["name"]
    )


# Genres that are not what they should be


@pytest.mark.parametrize(
    "genres",
    [
        5,
        "jazz",
        {"name": "jazz"},
        [None, 5, "jazz", ["jazz"]],
        [{"name": None}, {"name": 5}, {"name": ["jazz"]}, {"name": " "}, {}],
        [{"name": "\ud800", "count": 1}],
    ],
)
def test_malformed_genres_lose_nothing_else_of_an_answer(genres):
    said = release([credit("instrument", person("Ann"), "piano")])
    said |= {"genres": genres, "release-group": {"genres": genres}}
    data = graph_of(said)
    assert not links(data, RelationshipType.HAS_GENRE)
    assert ("Album", "Ann", "piano") in links(data, RelationshipType.CONTRIBUTOR)
    about = GraphData()
    artist_graph("id-Ann", person("Ann") | {"country": "FR", "genres": genres}, about)
    assert about.entities["artist:id-Ann"].country == "FR"


def test_the_good_genres_beside_malformed_ones_are_kept():
    genres = [
        None,
        {"name": "jazz", "count": 2},
        {"name": "funk"},
        {"name": "soul", "count": None},
        {"name": "dub", "count": "2"},
        {"name": "pop", "count": 0},
    ]
    found = links(graph_of(release() | {"genres": genres}), RelationshipType.HAS_GENRE)
    assert {genre for _, genre, _ in found} == {"jazz", "funk", "soul", "dub"}
