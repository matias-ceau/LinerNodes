# ruff: noqa: F811
"""Step 2e, the editions of one album: written from SPEC.md alone."""

import json
import re
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from linernodes.config.config_manager import ConfigManager
from linernodes.knowledge_graph.graph_db import (
    KnowledgeGraphDB,
    entity_id,
    in_collection,
    make_relationship,
)
from linernodes.knowledge_graph.lookups import LookupStore
from linernodes.knowledge_graph.models import EntityType, RelationshipType
from linernodes.services.enrich_service import EnrichService
from linernodes.services.sync_service import SyncService

from .fake_listens import (
    IN_2019,
    IN_2020,
    IN_2023,
    hear,  # noqa: F401
    match,
    mbid,
    play,
    plays,
    remember,
)
from .fake_web import web  # noqa: F401
from .test_beets_source import library  # noqa: F401
from .test_enrich import (
    AIR,
    GC,
    HANCOCK,
    HH,
    HOMEWORK,
    MAIDEN_VOYAGE,
    POSSE,
    REL,
    SAFARI,
    asked,
    collection,
    heard_world,
    person,
    posse_answer,
    questions,
    real_ids,  # noqa: F401
    service,  # noqa: F401
    small_world,  # noqa: F401
    whole_graph,
)
from .test_sync import heard_rows, home, run, top  # noqa: F401

# Other editions of Maiden Voyage (REL, owned) and of Moon Safari (SAFARI, only heard).
VOYAGE_2, SAFARI_2, SAFARI_3 = map(mbid, range(100, 103))
G_VOYAGE, G_SAFARI, G_OTHER = map(mbid, range(200, 203))
AIR_PERSON = person(AIR, "Air")
MISSING: Any = object()


def group(
    identifier: Any = G_SAFARI,
    title: Any = "Moon Safari",
    date: Any = "1998-01-16",
    primary: Any = "Album",
    secondary: Any = (),
) -> dict[str, Any]:
    """A release group as a release answer carries it. `MISSING` leaves a key out."""
    found = {
        "id": identifier,
        "title": title,
        "first-release-date": date,
        "primary-type": primary,
        "secondary-types": list(secondary) if secondary == () else secondary,
    }
    return {key: value for key, value in found.items() if value is not MISSING}


def answer(release: str, title: str, who: dict, of: Any = MISSING) -> dict[str, Any]:
    found = {
        "id": release,
        "title": title,
        "artist-credit": [{"name": who["name"], "artist": who}],
    }
    return found if of is MISSING else {**found, "release-group": of}


def voyage(of: Any = MISSING, release: str = REL) -> dict[str, Any]:
    """What MusicBrainz says of the owned album, credits included."""
    said = group(G_VOYAGE, "Maiden Voyage", "1965") if of is MISSING else of
    return {**MAIDEN_VOYAGE, "id": release, "release-group": said}


def safari(of: Any = MISSING, release: str = SAFARI) -> dict[str, Any]:
    said = group() if of is MISSING else of
    return answer(release, "Moon Safari", AIR_PERSON, said)


def keep(said: dict[str, Any], at: int = 100, asked_as: str | None = None) -> None:
    """Keep an answer about a release, as `enrich` would have at the time `at`."""
    with LookupStore() as lookups:
        body = json.dumps(said).encode()
        key = asked_as or said["id"]
        lookups.put("musicbrainz", "release", key, body, "", now=at)


def hear_safari(times: int, start: int, release: str = SAFARI) -> list:
    return plays(times, start, match(release, (AIR, "Air")), "Moon Safari")


def hear_voyage(times: int, start: int, release: str = REL) -> list:
    return plays(times, start, match(release, (HH, "Herbie Hancock")), "Maiden Voyage")


def own_second_voyage(library: Path) -> None:
    """The second copy of Maiden Voyage becomes another edition."""
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute("UPDATE albums SET mb_albumid = ? WHERE id = 2", (VOYAGE_2,))


def buy_safari(library: Path) -> None:
    """The second copy of Maiden Voyage becomes an edition of Moon Safari never heard."""
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute(
            "UPDATE albums SET mb_albumid = ?, album = 'Moon Safari', albumartist = 'Air', "
            "mb_albumartistid = ?, mb_albumartistids = ? WHERE id = 2",
            (SAFARI_2, AIR, AIR),
        )
        conn.execute(
            "UPDATE items SET title = 'Some Tune', artist = 'Some Player', "
            "artists = 'Air', mb_artistids = ? WHERE album_id = 2",
            (AIR,),
        )


def settle() -> None:
    """One sync, every step of which must succeed."""
    for result in SyncService().sync():
        assert result.ok, f"{result.name}: {result.message}"


def groups() -> dict[str, str]:
    """Title of each release group of the graph, by identity."""
    with closing(KnowledgeGraphDB()) as graph:
        rows = graph.conn.execute(
            "SELECT id, name FROM entities WHERE entity_type = 'release_group'"
        )
        return {row[0]: row[1] for row in rows}


def details(identifier: str) -> dict[str, Any]:
    """What the graph says of a release group besides its name, where an album has its year."""
    with closing(KnowledgeGraphDB()) as graph:
        entity = graph.get_entity(f"release_group:{identifier}")
    assert entity is not None
    return entity.metadata


def links() -> set[tuple[str, str, str, str, str]]:
    """Every link that touches a group or says `edition_of`."""
    with closing(KnowledgeGraphDB()) as graph:
        rows = graph.conn.execute(
            "SELECT source_id, target_id, role, origin, reference FROM relationships "
            "WHERE relationship_type = 'edition_of' OR source_id LIKE 'release_group:%' "
            "OR target_id LIKE 'release_group:%'"
        )
        return {tuple(row) for row in rows}


def editions() -> set[tuple[str, str]]:
    """Which release is an edition of which group, by MusicBrainz ID."""
    return {
        (source.removeprefix("album:"), target.removeprefix("release_group:"))
        for source, target, *_ in links()
    }


def group_rows() -> dict[str, tuple[int, int, int]]:
    """How much each group was heard, by MusicBrainz ID."""
    prefix = "release_group:"
    return {
        identity.removeprefix(prefix): found
        for identity, found in heard_rows().items()
        if identity.startswith(prefix)
    }


def tables(without_groups: bool = False) -> dict[str, list[str]]:
    """Every table of the graph database, but for the times at which rows were written."""

    def plain(row: sqlite3.Row) -> dict[str, Any]:
        found = {k: row[k] for k in row.keys() if k not in ("created_at", "updated_at")}  # noqa: SIM118
        if found.get("attributes"):
            said = json.loads(found["attributes"])
            found["attributes"] = {
                k: v
                for k, v in sorted(said.items())
                if k not in ("created_at", "updated_at")
            }
        return found

    with closing(sqlite3.connect(SyncService().db_path)) as conn:
        conn.row_factory = sqlite3.Row
        aside = {
            row[0]
            for row in conn.execute(
                "SELECT id FROM entities WHERE entity_type = 'release_group' UNION "
                "SELECT id FROM relationships WHERE relationship_type = 'edition_of'"
            )
        }
        names = [
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if not row[0].startswith("sqlite_")
        ]
        return {
            name: sorted(
                repr(plain(row))
                for row in conn.execute(f"SELECT * FROM {name}")
                if not (without_groups and aside.intersection(map(str, tuple(row))))
            )
            for name in names
        }


GRAPH_TABLES = (
    "entities",
    "entity_origins",
    "relationships",
    "entity_names",
    "entity_listens",
    "only_heard",
)


def graph_tables() -> dict[str, list[str]]:
    found = tables()
    return {name: found[name] for name in GRAPH_TABLES}


def give_groups(titles: dict[str, str]) -> None:
    """Every kept answer about a release of `titles` now names a group with that title.

    Nothing else of the answers changes, not even when they were fetched.
    """
    with LookupStore() as lookups:
        for number, (release, title) in enumerate(sorted(titles.items())):
            kept = lookups.get("musicbrainz", "release", release)
            assert kept is not None
            said = {**kept.json(), "release-group": group(mbid(300 + number), title)}
            body = json.dumps(said).encode()
            lookups.put(
                "musicbrainz", "release", release, body, kept.url, now=kept.fetched_at
            )


@pytest.fixture
def world(service, web, hear):
    """An owned album, a note, a history that can be synchronized. Any request fails."""
    run("notes", "import", "--apply")
    web.route = None
    remember()
    yield web
    assert not web.requests, "no request is made: the kept answers are enough"


# What enters the graph


def test_the_link_has_a_name_of_its_own():
    assert RelationshipType.EDITION_OF.value == "edition_of"
    assert RelationshipType("edition_of") is RelationshipType.EDITION_OF


def test_sync_puts_the_group_of_an_answer_in_the_graph(world):
    keep(voyage(group(G_VOYAGE, "Maiden Voyage", "1965-03", "Album", ["Live", "Demo"])))
    settle()
    identity = entity_id(EntityType.RELEASE_GROUP, "Maiden Voyage", G_VOYAGE)
    assert groups() == {identity: "Maiden Voyage"}
    with closing(KnowledgeGraphDB()) as graph:
        entity = graph.get_entity(identity)
        origins = graph.conn.execute(
            "SELECT origin FROM entity_origins WHERE entity_id = ?", (identity,)
        ).fetchall()
    assert entity is not None
    assert (entity.entity_type, entity.mbid) == (EntityType.RELEASE_GROUP, G_VOYAGE)
    assert [row[0] for row in origins] == ["musicbrainz"]
    found = details(G_VOYAGE)
    assert found["first_release_date"] == "1965-03"
    assert found["primary_type"] == "Album"
    assert sorted(found["secondary_types"]) == ["Demo", "Live"]


def test_the_album_is_linked_to_its_group_and_nothing_else_is_said_of_it(world):
    keep(voyage({**group(G_VOYAGE, "MV"), "genres": [{"name": "jazz", "count": 3}]}))
    settle()
    assert links() == {
        (f"album:{REL}", f"release_group:{G_VOYAGE}", "", "musicbrainz", REL)
    }


@pytest.mark.parametrize("date", ["1997", "1997-02", "1997-02-25"])
@pytest.mark.parametrize("primary", ["Album", "EP"])
def test_a_group_is_described_as_musicbrainz_gives_it(world, date, primary):
    keep(voyage(group(G_VOYAGE, "X", date, primary)))
    settle()
    assert details(G_VOYAGE) == {
        "first_release_date": date,
        "primary_type": primary,
        "secondary_types": [],
    }


@pytest.mark.parametrize("date", [None, "", MISSING])
@pytest.mark.parametrize("primary", [None, MISSING])
@pytest.mark.parametrize("secondary", [(), MISSING])
def test_what_musicbrainz_does_not_give_is_absent(world, date, primary, secondary):
    keep(voyage(group(G_VOYAGE, "X", date, primary, secondary)))
    settle()
    assert details(G_VOYAGE) == {"secondary_types": []}


# Only a bad ID or title costs the group: a bad date or type is left out, as one
# MusicBrainz does not give, and the group enters.
@pytest.mark.parametrize(
    "odd",
    [
        {"first-release-date": 1997},
        {"first-release-date": "19\ud800"},
        {"primary-type": ["Album"]},
        {"primary-type": ""},
        {"primary-type": "\ud800"},
        {"secondary-types": None},
        {"secondary-types": 5},
        {"secondary-types": [5, None]},
        {"secondary-types": ["Live", 5]},
        {"secondary-types": ["Live", "\ud800"]},
        {"secondary-types": "Live"},
        {"secondary-types": {"Live": 1}},
    ],
)
def test_a_detail_that_is_not_what_it_should_be_is_left_out(world, odd):
    keep(voyage({**group(G_VOYAGE, "X", "1965", "EP"), **odd}))
    settle()
    expected = {
        "first-release-date": ("first_release_date", "1965"),
        "primary-type": ("primary_type", "EP"),
    }
    assert details(G_VOYAGE) == {
        "secondary_types": [],
        **dict(said for key, said in expected.items() if key not in odd),
    }


def test_enrich_brings_the_groups_with_the_questions_it_already_asked(service, web):
    web.route.release[REL] = voyage()
    service.run()
    assert editions() == {(REL, G_VOYAGE)}
    assert asked(web) == [f"release/{REL}", f"artist/{HH}", f"artist/{mbid(3)}"]
    assert EnrichService().pending().requests == 0


# When MusicBrainz merged the release asked about into another, the album is the one the
# owner has, the reference the one of its credits.
def test_a_merged_release_keeps_its_own_node_and_the_reference_of_its_credits(world):
    keep(voyage(release=VOYAGE_2), asked_as=REL)
    settle()
    assert links() == {
        (f"album:{REL}", f"release_group:{G_VOYAGE}", "", "musicbrainz", VOYAGE_2)
    }


def test_the_group_of_an_album_picked_by_hand_enters_with_its_credits(world):
    keep(safari())
    with LookupStore() as lookups:
        lookups.want("release", SAFARI)
    settle()
    assert editions() == {(SAFARI, G_SAFARI)}


def test_an_answer_whose_credits_are_not_read_brings_no_group(world):
    keep(voyage())
    # Nobody owns, noted or picked these; one was heard, too rarely for the graph.
    keep(safari())
    keep(answer(HOMEWORK, "Homework", AIR_PERSON, group(G_OTHER, "Homework")))
    remember(*hear_safari(2, IN_2020))
    settle()
    assert groups() == {f"release_group:{G_VOYAGE}": "Maiden Voyage"}
    assert editions() == {(REL, G_VOYAGE)}


def test_two_owned_editions_share_one_group(world, library):
    own_second_voyage(library)
    keep(voyage())
    keep(voyage(release=VOYAGE_2))
    settle()
    assert len(groups()) == 1
    assert editions() == {(REL, G_VOYAGE), (VOYAGE_2, G_VOYAGE)}


def test_the_same_title_and_artist_make_no_edition(world):
    keep(safari())
    keep(safari(group(G_OTHER), SAFARI_2))
    remember(
        *hear_safari(3, IN_2020),
        *hear_safari(4, IN_2020 + 10, SAFARI_2),
        *hear_safari(5, IN_2020 + 20, SAFARI_3),  # MusicBrainz was not asked about it
    )
    settle()
    assert editions() == {(SAFARI, G_SAFARI), (SAFARI_2, G_OTHER)}
    assert [line[2] for line in top("--albums")] == [5, 4, 3]


def test_the_group_beets_gives_joins_nothing(world, library):
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute("UPDATE albums SET mb_releasegroupid = ?", (G_OTHER,))
    settle()
    assert not groups() and not links()
    keep(voyage())
    settle()
    assert editions() == {(REL, G_VOYAGE)}


def test_an_album_changes_group_with_its_answer(world):
    keep(voyage(), at=100)
    settle()
    assert editions() == {(REL, G_VOYAGE)}
    keep(voyage(group(G_OTHER, "Merged")), at=200)
    settle()
    assert editions() == {(REL, G_OTHER)}, "at most one group"
    assert groups() == {f"release_group:{G_OTHER}": "Merged"}
    keep(voyage(None), at=300)
    settle()
    assert not editions() and not groups()


# Which answer describes a group


@pytest.mark.parametrize("latest", [REL, VOYAGE_2])
def test_the_answer_fetched_last_describes_the_group(world, library, latest):
    own_second_voyage(library)
    for release in (REL, VOYAGE_2):
        last = release == latest
        said = group(G_VOYAGE, "New", "1966", "EP", ["Live"]) if last else None
        keep(
            voyage(said or group(G_VOYAGE, "Old"), release),
            at=200 if last else 100,
        )
    settle()
    assert groups() == {f"release_group:{G_VOYAGE}": "New"}
    assert details(G_VOYAGE) == {
        "first_release_date": "1966",
        "primary_type": "EP",
        "secondary_types": ["Live"],
    }


def test_of_answers_of_the_same_second_the_greatest_id_describes(world, library):
    own_second_voyage(library)
    # Kept in the other order, so that the last one written is not the one.
    keep(voyage(group(G_VOYAGE, "Greatest"), VOYAGE_2))
    keep(voyage(group(G_VOYAGE, "Smallest"), REL))
    settle()
    assert groups() == {f"release_group:{G_VOYAGE}": "Greatest"}


def test_one_answer_describes_the_whole_group(world, library):
    own_second_voyage(library)
    keep(voyage(group(G_VOYAGE, "Old", "1965", "Album", ["Live"]), VOYAGE_2), at=100)
    keep(voyage(group(G_VOYAGE, "New", "", None)), at=200)
    settle()
    assert groups() == {f"release_group:{G_VOYAGE}": "New"}
    assert details(G_VOYAGE) == {"secondary_types": []}, "nothing is mixed in"


def test_an_answer_without_a_usable_title_describes_nothing(world, library):
    own_second_voyage(library)
    keep(voyage(), at=100)
    keep(voyage(group(G_VOYAGE, " "), VOYAGE_2), at=200)
    settle()
    assert groups() == {f"release_group:{G_VOYAGE}": "Maiden Voyage"}
    assert editions() == {(REL, G_VOYAGE)}


# What is only heard does not describe the collection.
@pytest.mark.parametrize("heard_at", [50, 100, 200])
def test_an_answer_about_a_heard_edition_does_not_describe_the_collection(
    world, heard_at
):
    keep(voyage(group(G_VOYAGE, "Owned", "1965")), at=100)
    heard = group(G_VOYAGE, "Heard", "1966", "EP", ["Live"])
    keep(voyage(heard, VOYAGE_2), at=heard_at)
    remember(*hear_voyage(3, IN_2020, VOYAGE_2))
    settle()
    assert editions() == {(REL, G_VOYAGE), (VOYAGE_2, G_VOYAGE)}
    assert groups() == {f"release_group:{G_VOYAGE}": "Owned"}
    assert details(G_VOYAGE) == {
        "first_release_date": "1965",
        "primary_type": "Album",
        "secondary_types": [],
    }


def test_the_last_answer_about_the_collection_describes_it(world, library):
    own_second_voyage(library)
    third = mbid(103)
    keep(voyage(group(G_VOYAGE, "Last owned")), at=200)
    keep(voyage(group(G_VOYAGE, "First owned"), VOYAGE_2), at=100)
    keep(voyage(group(G_VOYAGE, "Heard"), third), at=300)
    remember(*hear_voyage(3, IN_2020, third))
    settle()
    assert len(editions()) == 3
    assert groups() == {f"release_group:{G_VOYAGE}": "Last owned"}


@pytest.mark.parametrize("latest", [SAFARI, SAFARI_2])
def test_a_group_only_heard_is_described_by_the_last_answer(world, latest):
    for release in (SAFARI, SAFARI_2):
        last = release == latest
        said = group(title="New" if last else "Old")
        keep(safari(said, release), at=200 if last else 100)
    remember(*hear_safari(3, IN_2020), *hear_safari(3, IN_2023, SAFARI_2))
    settle()
    assert groups() == {f"release_group:{G_SAFARI}": "New"}


def test_a_group_is_described_anew_when_an_edition_is_bought(world, library):
    keep(safari(group(title="Heard")), at=200)
    keep(safari(group(title="Bought"), SAFARI_2), at=100)
    remember(*hear_safari(3, IN_2020))
    settle()
    assert groups() == {f"release_group:{G_SAFARI}": "Heard"}
    # Some tune of the edition heard is still of none of the owned tracks.
    remember(*plays(3, IN_2023, match(SAFARI, (AIR, "Air")), "Moon Safari", title="B"))
    buy_safari(library)
    settle()
    assert editions() == {(SAFARI, G_SAFARI), (SAFARI_2, G_SAFARI)}
    assert groups() == {f"release_group:{G_SAFARI}": "Bought"}


def test_a_group_described_anew_is_described_as_in_a_new_database(world):
    keep(voyage(group(G_VOYAGE, "Old", "1965", "Album", ["Live"])), at=100)
    settle()
    assert groups() == {f"release_group:{G_VOYAGE}": "Old"}
    keep(voyage(group(G_VOYAGE, "New", "1966", "EP")), at=200)
    settle()
    assert groups() == {f"release_group:{G_VOYAGE}": "New"}
    assert details(G_VOYAGE)["first_release_date"] == "1966"
    updated = graph_tables()
    run("database", "rebuild")
    assert graph_tables() == updated


# Answers that name no group


def short(said: Any) -> str:
    """The odd part of a group, to name a test after it."""
    if isinstance(said, dict) and said:
        usual = group()
        return repr({k: said.get(k) for k in usual if said.get(k) != usual[k]})
    return "missing" if said is MISSING else repr(said)[:20]


@pytest.mark.parametrize(
    "said",
    [
        MISSING,
        None,
        [],
        [group()],
        "a group",
        5,
        True,
        {},
        *(group(odd) for odd in (MISSING, None, "", 5, [G_OTHER], "not-an-id")),
        group(f"{G_OTHER}\n"),
        *(group(title=odd) for odd in (MISSING, None, 5, ["X"], "", " \t\n")),
        # Half a character cannot be stored.
        group(title="Moon \ud800 Safari"),
    ],
    ids=short,
)
def test_an_answer_without_a_usable_group_loses_nothing_else(world, service, said):
    usable = answer(SAFARI, "Moon Safari", AIR_PERSON)
    album = voyage(None)
    del album["release-group"]
    keep(album)
    keep(usable)
    remember(*hear_safari(3, IN_2020))
    settle()
    before, report = tables(), service.report()
    assert any("Ron Carter" in row for row in before["entities"])

    if said is not MISSING:
        album["release-group"] = usable["release-group"] = said
    # A second album has a group, so that the reading of groups is known to work.
    keep(album)
    keep(usable)
    settle()
    assert not groups() and not editions()
    assert tables() == before
    assert service.report() == report
    run("enrich", "--status")
    assert [line[1] for line in top("--albums")] == ["Moon Safari"]
    run("database", "rebuild")
    assert not groups()

    keep(voyage())
    settle()
    assert editions() == {(REL, G_VOYAGE)}


def test_the_genres_of_a_group_that_cannot_enter_stay_on_the_album(world):
    genres = {"genres": [{"name": "electronica", "count": 2}]}
    keep(voyage({**group("not-an-id"), **genres}))
    keep(safari())
    remember(*hear_safari(3, IN_2020))
    settle()
    assert editions() == {(SAFARI, G_SAFARI)}
    with closing(KnowledgeGraphDB()) as graph:
        found = graph.get_connected_entities(f"album:{REL}", RelationshipType.HAS_GENRE)
    assert "electronica" in {genre.name for genre in found}


def test_an_album_musicbrainz_does_not_know_has_no_group(world):
    with LookupStore() as lookups:
        lookups.put_missing("musicbrainz", "release", REL, "", now=100)
    keep(safari())
    remember(*hear_voyage(4, IN_2020), *hear_safari(3, IN_2020 + 10))
    settle()
    assert editions() == {(SAFARI, G_SAFARI)}
    assert [line[1] for line in top("--albums")] == ["Maiden Voyage", "Moon Safari"]


# Of the collection, or only heard


def of_the_collection(identifier: str) -> bool:
    identity = f"release_group:{identifier}"
    assert identity in groups()
    with closing(KnowledgeGraphDB()) as graph:
        return identity in in_collection(graph.conn)


def test_a_group_is_of_the_collection_when_an_answer_without_heard_names_it(world):
    keep(voyage())
    keep(voyage(release=VOYAGE_2))
    keep(safari())
    remember(*hear_voyage(3, IN_2020, VOYAGE_2), *hear_safari(3, IN_2020 + 10))
    settle()
    assert of_the_collection(G_VOYAGE), "one edition is owned, another only heard"
    assert not of_the_collection(G_SAFARI)
    with closing(KnowledgeGraphDB()) as graph:
        heard = in_collection(graph.conn).heard_links
        rows = graph.conn.execute(
            "SELECT source_id, id FROM relationships WHERE relationship_type = 'edition_of'"
        ).fetchall()
    assert {source for source, link in rows if link in heard} == {
        f"album:{VOYAGE_2}",
        f"album:{SAFARI}",
    }


def test_a_group_joins_the_collection_with_the_first_edition_bought(world, library):
    keep(safari())
    keep(safari(release=SAFARI_2))
    remember(*hear_safari(3, IN_2020))
    settle()
    assert editions() == {(SAFARI, G_SAFARI)} and not of_the_collection(G_SAFARI)
    buy_safari(library)
    settle()
    assert of_the_collection(G_SAFARI)


def test_the_group_of_a_heard_album_bought_later(world, library):
    keep(safari())
    keep(safari(release=SAFARI_2))
    remember(*hear_safari(3, IN_2020))
    settle()
    assert group_rows() == {G_SAFARI: (3, IN_2020, IN_2020 + 2)}
    # Its listens are now of the tracks of another edition.
    buy_safari(library)
    settle()
    assert f"album:{SAFARI}" not in heard_rows()
    assert editions() == {(SAFARI_2, G_SAFARI)}
    assert group_rows() == {G_SAFARI: (3, IN_2020, IN_2020 + 2)}
    assert top("--albums") == [(1, "Moon Safari", 3, 2020, 2020, "owned")]


def test_a_group_no_answer_read_names_any_more_leaves(world, library):
    keep(safari())
    remember(*hear_safari(3, IN_2020))
    settle()
    assert editions() == {(SAFARI, G_SAFARI)}
    buy_safari(library)  # MusicBrainz was not asked about the edition bought
    settle()
    assert not groups() and not group_rows()
    assert top("--albums") == [(1, "Moon Safari", 3, 2020, 2020, "owned")]


# How much was heard


def test_a_group_was_heard_as_much_as_its_editions_together(world):
    for release in (SAFARI, SAFARI_2, SAFARI_3):
        keep(safari(release=release))
    remember(
        *hear_safari(3, IN_2020),
        *hear_safari(4, IN_2019, SAFARI_2),
        *hear_safari(5, IN_2023, SAFARI_3),
    )
    settle()
    assert heard_rows() == {
        f"album:{SAFARI}": (3, IN_2020, IN_2020 + 2),
        f"album:{SAFARI_2}": (4, IN_2019, IN_2019 + 3),
        f"album:{SAFARI_3}": (5, IN_2023, IN_2023 + 4),
        f"release_group:{G_SAFARI}": (12, IN_2019, IN_2023 + 4),
        f"artist:{AIR}": (12, IN_2019, IN_2023 + 4),
    }


def test_the_first_and_last_listen_may_be_of_one_edition(world):
    keep(safari())
    keep(safari(release=SAFARI_2))
    remember(
        *hear_safari(2, IN_2019),
        *hear_safari(3, IN_2023),
        *hear_safari(4, IN_2020, SAFARI_2),
    )
    settle()
    assert group_rows() == {G_SAFARI: (9, IN_2019, IN_2023 + 2)}


def test_a_listen_of_two_owned_editions_counts_once(world, library):
    own_second_voyage(library)
    keep(voyage())
    keep(voyage(release=VOYAGE_2))
    dance = {"title": "Dolphin Dance", "artist": "Herbie Hancock"}
    remember(*plays(3, IN_2020, **dance), *hear_voyage(2, IN_2023, VOYAGE_2))
    settle()
    assert heard_rows()[f"album:{REL}"] == (3, IN_2020, IN_2020 + 2)
    assert heard_rows()[f"album:{VOYAGE_2}"] == (2, IN_2023, IN_2023 + 1)
    assert group_rows() == {G_VOYAGE: (5, IN_2020, IN_2023 + 1)}


# Nothing in the graph says that it is an edition of the group: it has no row.
def test_an_edition_too_rarely_heard_for_the_graph_adds_nothing(world):
    keep(safari())
    keep(safari(release=SAFARI_2))
    remember(*hear_safari(3, IN_2020), *hear_safari(2, IN_2023, SAFARI_2))
    settle()
    assert group_rows() == {G_SAFARI: (3, IN_2020, IN_2020 + 2)}


def test_a_group_none_of_whose_editions_was_heard_has_no_row_and_no_line(world):
    keep(voyage())
    keep(safari())
    remember(*hear_safari(3, IN_2020))
    settle()
    assert set(groups()) == {f"release_group:{g}" for g in (G_VOYAGE, G_SAFARI)}
    assert set(group_rows()) == {G_SAFARI}
    assert [line[1] for line in top("--albums")] == ["Moon Safari"]


def everything_heard() -> list:
    return [
        *hear_voyage(3, IN_2019),
        *hear_voyage(4, IN_2023, VOYAGE_2),
        *hear_safari(5, IN_2020),
        *hear_safari(6, IN_2020 + 10, SAFARI_2),
        *plays(7, IN_2020 + 20, match(HOMEWORK, (AIR, "Air")), "Homework"),
    ]


def keep_everything() -> None:
    keep(voyage(group(G_VOYAGE, "Voyage", "1965")), at=100)
    keep(voyage(group(G_VOYAGE, "The Maiden Voyage"), VOYAGE_2), at=200)
    keep(safari(), at=100)
    keep(safari(release=SAFARI_2), at=100)


def test_one_sync_is_enough_and_a_second_changes_nothing(world):
    keep_everything()
    remember(*everything_heard())
    settle()
    assert group_rows() == {
        G_VOYAGE: (7, IN_2019, IN_2023 + 3),
        G_SAFARI: (11, IN_2020, IN_2020 + 15),
    }
    before = whole_graph()
    settle()
    assert whole_graph() == before


def test_a_rebuilt_database_equals_the_one_brought_up_to_date(world):
    remember(*everything_heard())
    settle()
    keep(voyage(group(G_OTHER, "Wrong")), at=50)
    settle()
    keep_everything()
    settle()
    assert len(group_rows()) == 2
    updated = graph_tables()
    run("database", "rebuild")
    assert graph_tables() == updated
    settle()
    assert graph_tables() == updated


def test_an_edition_joining_a_known_group_is_counted_by_the_same_sync(world, library):
    # Neither the albums, the artists nor the groups of the graph change: only a link.
    own_second_voyage(library)
    keep(voyage())
    keep(voyage(None, VOYAGE_2))
    remember(*hear_voyage(3, IN_2020), *hear_voyage(4, IN_2023, VOYAGE_2))
    settle()
    assert group_rows() == {G_VOYAGE: (3, IN_2020, IN_2020 + 2)}
    keep(voyage(release=VOYAGE_2))
    settle()
    assert group_rows() == {G_VOYAGE: (7, IN_2020, IN_2023 + 3)}


def test_an_edition_moving_between_groups_is_counted_by_the_same_sync(world, library):
    own_second_voyage(library)
    other = group(G_OTHER, "Other")
    keep(voyage())
    keep(voyage(other, VOYAGE_2))
    keep(safari(other))
    remember(
        *hear_voyage(3, IN_2019),
        *hear_voyage(4, IN_2020, VOYAGE_2),
        *hear_safari(5, IN_2023),
    )
    settle()
    assert {g: row[0] for g, row in group_rows().items()} == {G_VOYAGE: 3, G_OTHER: 9}
    keep(voyage(release=VOYAGE_2))
    settle()
    assert {g: row[0] for g, row in group_rows().items()} == {G_VOYAGE: 7, G_OTHER: 5}


def test_an_edition_no_longer_heard_enough_leaves_the_sum_at_once(world):
    keep(safari())
    keep(safari(release=SAFARI_2))
    remember(*hear_safari(5, IN_2020), *hear_safari(3, IN_2023, SAFARI_2))
    settle()
    assert group_rows()[G_SAFARI][0] == 8
    ConfigManager().set("listenbrainz", "min_listens", 4)
    settle()
    assert group_rows() == {G_SAFARI: (5, IN_2020, IN_2020 + 4)}
    assert editions() == {(SAFARI, G_SAFARI)}


def test_history_sync_alone_counts_the_new_listens_of_a_group(world):
    keep(safari())
    remember(*hear_safari(3, IN_2020))
    settle()
    remember(play(IN_2023, match(SAFARI, (AIR, "Air")), "Moon Safari"))
    run("history", "sync")
    assert group_rows() == {G_SAFARI: (4, IN_2020, IN_2023)}


def test_history_import_counts_the_new_listens_of_a_group(world, tmp_path):
    keep(safari())
    remember(*hear_safari(3, IN_2020))
    settle()
    path = tmp_path / "listenbrainz_me_1700000050.zip"
    (new,) = hear_safari(1, IN_2023)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("user.json", '{"username": "me"}')
        archive.writestr("listens/1.jsonl", json.dumps(new.raw))
    run("history", "import", path)
    assert group_rows() == {G_SAFARI: (4, IN_2020, IN_2023)}


def test_enrich_counts_the_groups_it_brings_and_nothing_else(service, web, hear):
    run("notes", "import", "--apply")
    hear(*hear_safari(3, IN_2020))
    before = heard_rows()
    web.route.release[SAFARI] = safari()
    service.run(heard=True)
    assert editions() == {(SAFARI, G_SAFARI)}
    row = (3, IN_2020, IN_2020 + 2)
    assert heard_rows() == before | {f"release_group:{G_SAFARI}": row}
    settle()
    assert group_rows() == {G_SAFARI: row}


def test_the_rows_of_the_groups_follow_from_the_links_alone(world):
    keep(safari())
    remember(*hear_safari(3, IN_2020), *hear_safari(4, IN_2023, SAFARI_2))
    settle()
    remember(*hear_safari(5, IN_2019))  # not counted before the next sync
    before = heard_rows()
    keep(safari(release=SAFARI_2))
    EnrichService().apply()
    row = (7, IN_2020, IN_2023 + 3)
    assert heard_rows() == before | {f"release_group:{G_SAFARI}": row}
    keep(safari(None))
    keep(safari(None, SAFARI_2))
    EnrichService().apply()
    del before[f"release_group:{G_SAFARI}"]
    assert heard_rows() == before


# history top


def test_history_top_shows_one_line_for_each_album_as_the_owner_thinks_of_it(world):
    keep_everything()
    remember(*everything_heard(), *hear_voyage(1000, IN_2020 + 100))
    settle()
    assert run("history", "top", "--albums").splitlines() == [
        # Owned by one edition, and named by the group: no edition bears that title.
        "  1. Voyage: 1,007 listens, 2019-2023, owned",
        "  2. Moon Safari: 11 listens, 2020, not owned",
        # MusicBrainz was not asked about this one.
        "  3. Homework: 7 listens, 2020, not owned",
    ]


def test_an_album_without_an_id_keeps_its_line(world, library):
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute("UPDATE albums SET mb_albumid = '', album = 'Demo' WHERE id = 1")
        conn.execute(
            "UPDATE items SET title = 'Rehearsal', mb_trackid = '' WHERE id = 1"
        )
    keep(safari())
    tune = {"title": "Rehearsal", "artist": "Herbie Hancock"}
    remember(*plays(4, IN_2020, **tune), *hear_safari(3, IN_2023))
    settle()
    assert groups()
    assert top("--albums") == [
        (1, "Demo", 4, 2020, 2020, "owned"),
        (2, "Moon Safari", 3, 2023, 2023, "not owned"),
    ]


def test_with_editions_the_lines_are_those_of_before(world):
    remember(*everything_heard())
    settle()
    choices = ((), ("--not-owned",), ("--limit", "2"))
    before = [run("history", "top", "--albums", *choice) for choice in choices]
    assert len(before[0].splitlines()) == 5
    keep_everything()
    settle()
    assert len(groups()) == 2
    after = [
        run("history", "top", "--albums", "--editions", *choice) for choice in choices
    ]
    assert after == before


def test_two_owned_editions_show_as_one_line(world, library):
    own_second_voyage(library)
    keep(voyage())
    keep(voyage(release=VOYAGE_2))
    remember(*hear_voyage(3, IN_2020), *hear_voyage(4, IN_2023, VOYAGE_2))
    settle()
    assert top("--albums") == [(1, "Maiden Voyage", 7, 2020, 2023, "owned")]


def test_a_group_with_an_owned_edition_is_left_out_with_its_heard_editions(world):
    keep_everything()
    remember(*everything_heard())
    settle()
    assert run("history", "top", "--albums", "--not-owned").splitlines() == [
        "  1. Moon Safari: 11 listens, 2020, not owned",
        "  2. Homework: 7 listens, 2020, not owned",
    ]


def test_a_group_is_owned_by_an_edition_that_was_never_heard(world):
    keep(voyage())
    keep(voyage(release=VOYAGE_2))
    remember(*hear_voyage(3, IN_2020, VOYAGE_2))
    settle()
    assert f"album:{REL}" not in heard_rows()
    assert top("--albums") == [(1, "Maiden Voyage", 3, 2020, 2020, "owned")]
    said = run("history", "top", "--albums", "--not-owned")
    assert said == "Everything heard is in the library.\n"


def test_an_edition_that_is_only_noted_does_not_make_a_group_owned(world, home):
    note = home / "dump/music/albums/Moon Safari.md"
    note.write_text(
        f"---\nntype: album\ntitle: Moon Safari\nmb_albumid: {SAFARI}\n---\n"
    )
    keep(safari())
    remember(*hear_safari(3, IN_2020))
    settle()
    assert of_the_collection(G_SAFARI)
    assert top("--albums") == [(1, "Moon Safari", 3, 2020, 2020, "not owned")]


def test_the_line_bears_the_title_of_the_group(world):
    keep(voyage(group(G_VOYAGE, "Kind of\n  Blue")))
    remember(*hear_voyage(1, IN_2020))
    settle()
    # On one line, as every name since step 2d; one listen is in the singular.
    line = "  1. Kind of Blue: 1 listen, 2020, owned\n"
    assert run("history", "top", "--albums") == line
    line = "  1. Maiden Voyage: 1 listen, 2020, owned\n"
    assert run("history", "top", "--albums", "--editions") == line


def test_the_limit_counts_the_lines_after_grouping(world):
    keep_everything()
    remember(*everything_heard())
    settle()
    lines = run("history", "top", "--albums").splitlines()
    assert len(lines) == 3
    for limit in (1, 2, 3):
        shown = run("history", "top", "--albums", "--limit", limit).splitlines()
        assert shown == lines[:limit]
    # Counted before grouping, the second line would be an edition of Moon Safari.
    shown = run("history", "top", "--albums", "--not-owned", "--limit", 2).splitlines()
    assert shown[1] == "  2. Homework: 7 listens, 2020, not owned"


def test_twenty_groups_are_shown_unless_told_otherwise(world):
    heard = []
    for i in range(21):
        for copy in (0, 1):
            release = mbid(1000 + 2 * i + copy)
            of = group(mbid(2000 + i), f"Album {i}")
            keep(answer(release, f"Album {i}", AIR_PERSON, of))
            matched = match(release, (AIR, "Air"))
            heard += plays(3, IN_2020 + 100 * i + 10 * copy, matched, f"Album {i}")
    remember(*heard)
    settle()
    assert len(top("--albums")) == 20
    assert {line[2] for line in top("--albums", "--limit", "50")} == {6}
    assert len(top("--albums", "--limit", "50")) == 21


def test_ties_are_broken_by_the_name_then_the_id_of_the_group(world):
    # Editions whose titles and IDs say the contrary of those of the groups.
    said = [
        (mbid(1003), G_VOYAGE, "Same", IN_2019),
        (mbid(1002), G_SAFARI, "Same", IN_2020),
        (mbid(1001), G_OTHER, "Alpha", IN_2023),
    ]
    for number, (release, of, title, start) in enumerate(said):
        edition = f"Edition {number}"
        keep(answer(release, edition, AIR_PERSON, group(of, title)))
        remember(*plays(3, start, match(release, (AIR, "Air")), edition))
    settle()
    assert run("history", "top", "--albums").splitlines() == [
        "  1. Alpha: 3 listens, 2023, not owned",
        "  2. Same: 3 listens, 2019, not owned",
        "  3. Same: 3 listens, 2020, not owned",
    ]


# The graph's own IDs are compared: `album:…` comes before `release_group:…`.
def test_an_album_comes_before_a_group_of_the_same_name_and_listens(world):
    keep(safari())
    late = match(mbid(9000), (AIR, "Air"))
    remember(*hear_safari(3, IN_2019), *plays(3, IN_2023, late, "Moon Safari"))
    settle()
    assert group_rows()
    assert run("history", "top", "--albums").splitlines() == [
        "  1. Moon Safari: 3 listens, 2023, not owned",
        "  2. Moon Safari: 3 listens, 2019, not owned",
    ]


def total_heard(*options: str) -> int:
    return sum(line[2] for line in top("--albums", *options))


# Right after `enrich --heard`, without a `sync`.
def test_the_groups_enrich_brings_show_at_once(service, web, hear):
    hear(*hear_safari(3, IN_2020), *hear_safari(4, IN_2020 + 10, SAFARI_2))
    assert total_heard() == 7
    web.route.release[SAFARI] = safari()
    web.route.release[SAFARI_2] = safari(release=SAFARI_2)
    service.run(heard=True)
    assert len(editions()) == 2
    assert group_rows() == {G_SAFARI: (7, IN_2020, IN_2020 + 13)}
    assert top("--albums") == [(1, "Moon Safari", 7, 2020, 2020, "not owned")]
    assert total_heard("--editions") == 7


def test_an_edition_enrich_joins_to_a_known_group_is_counted_at_once(
    service, web, hear
):
    run("notes", "import", "--apply")
    keep(safari())
    remember(*hear_safari(3, IN_2020), *hear_safari(4, IN_2020 + 10, SAFARI_2))
    settle()
    assert group_rows()[G_SAFARI][0] == 3
    assert total_heard() == total_heard("--editions") == 7
    web.route.release[SAFARI_2] = safari(release=SAFARI_2)
    service.run(heard=True)
    assert len(editions()) == 2
    assert group_rows() == {G_SAFARI: (7, IN_2020, IN_2020 + 13)}
    assert top("--albums") == [(1, "Moon Safari", 7, 2020, 2020, "not owned")]
    assert total_heard("--editions") == 7


@pytest.mark.parametrize("more", [(), ("--not-owned",), ("--limit", "3")])
def test_editions_without_albums_is_refused(world, more):
    said = run("history", "top", "--editions", *more, code=2)
    assert "No such option" not in said
    assert "--editions" in said and "--albums" in said


def test_history_top_says_when_nothing_was_heard(world):
    keep(voyage())
    settle()
    assert groups()
    for options in ((), ("--editions",), ("--not-owned",)):
        said = run("history", "top", "--albums", *options)
        assert said == "Nothing heard yet.\n"


def test_history_top_for_artists_does_not_change(world):
    remember(*everything_heard())
    settle()
    before = run("history", "top"), run("history", "top", "--not-owned")
    keep(voyage(group(G_VOYAGE, "Herbie Hancock")))
    keep(safari(group(title="Air")))
    settle()
    assert len(group_rows()) == 2
    assert (run("history", "top"), run("history", "top", "--not-owned")) == before


# Nothing else changes


def test_every_table_is_what_it_was_but_for_the_groups(world):
    keep(voyage(None))
    keep(voyage(None, VOYAGE_2))
    keep(safari(None))
    remember(*everything_heard())
    settle()
    before = tables()
    # No edition is merged, renamed or removed: each keeps its credits and listens.
    give_groups(dict.fromkeys((REL, VOYAGE_2), "Voyage") | {SAFARI: "Air"})
    settle()
    assert len(editions()) == 3
    assert tables(without_groups=True) == before


def test_the_commands_that_count_albums_and_artists_count_no_group(world):
    keep(voyage(None))
    keep(safari(None))
    remember(*everything_heard())
    settle()

    def said() -> tuple:
        rebuilt = re.search(r"\d+ tracks, \d+ albums", run("database", "rebuild"))
        assert rebuilt
        return (
            run("history", "sync"),
            run("history", "stats"),
            run("enrich", "--status"),
            run("enrich", "--status", "--credited"),
            run("enrich", "--status", "--heard"),
            rebuilt.group(),
        )

    before = said()
    assert "4 albums and 1 artists heard but not owned" in before[0]
    give_groups({REL: "Herbie Hancock", SAFARI: "Air"})
    settle()
    assert len(groups()) == 2
    assert said() == before
    assert len(groups()) == 2, "after a rebuild too"
    with closing(KnowledgeGraphDB()) as graph:
        assert all(a.entity_type is EntityType.ALBUM for a in graph.get_albums())


def test_the_numbers_of_links_rise_by_the_links_to_the_groups(world):
    keep(voyage(None))
    keep(safari(None))
    remember(*everything_heard())
    settle()

    def rebuilt() -> int:
        found = re.search(r"(\d+) links", run("database", "rebuild"))
        assert found
        return int(found.group(1))

    before = rebuilt()
    give_groups({REL: "Voyage", SAFARI: "Moon Safari"})
    assert "musicbrainz: 2 links added, 0 removed" in run("sync")
    assert "musicbrainz: 0 links added, 0 removed" in run("sync")
    assert rebuilt() == before + 2


@pytest.mark.parametrize("odd", ["a group", 5, [group()], True])
def test_an_answer_whose_group_is_no_object_can_be_read(world, odd):
    keep(voyage(odd))
    settle()
    assert "answers that could not be read" not in EnrichService().report()
    assert "could not be read" not in run("enrich", "--status")
    with closing(KnowledgeGraphDB()) as graph:
        credited = graph.get_connected_entities(
            f"album:{REL}", RelationshipType.CONTRIBUTOR
        )
    assert "Ron Carter" in {artist.name for artist in credited}


def test_groups_change_no_note_and_no_question(small_world, service, hear):
    hear()
    run("sync")
    before = collection(), questions()
    assert before[0]["credits"].blocks and before[0]["people"].blocks
    # Groups named as the artists and the albums of the notes.
    give_groups({REL: "Herbie Hancock", SAFARI: "Air"})
    service.apply()
    assert len(editions()) == 2
    assert (collection(), questions()) == before
    run("sync")
    assert (collection(), questions()) == before
    run("database", "rebuild")
    assert len(editions()) == 2
    assert (collection(), questions()) == before


def test_groups_only_heard_change_no_note_and_no_question(small_world, web, hear):
    hear(*heard_world())
    web.route.release[POSSE] = posse_answer()
    web.route.release[HOMEWORK] = answer(HOMEWORK, "Homework", HANCOCK)
    EnrichService().run(heard=True)
    run("sync")

    def said() -> tuple:
        kept = EnrichService()
        heard = kept.pending(heard=True), kept.status(credited=True, heard=True)
        return collection(), questions(), heard

    before = said()
    notes = {p: p.read_bytes() for p in (small_world / "dump").rglob("*.md")}
    # Named as an artist of a note, and as a musician of an owned album.
    give_groups({HOMEWORK: "George Coleman", POSSE: "Snoop"})
    EnrichService().apply()
    assert editions() == {(HOMEWORK, mbid(300)), (POSSE, mbid(301))}
    assert said() == before
    run("sync")
    assert said() == before
    run("database", "rebuild")
    assert len(group_rows()) == 2
    assert said() == before
    assert {p: p.read_bytes() for p in (small_world / "dump").rglob("*.md")} == notes


def test_groups_bring_no_request_with_any_option(service, web, hear):
    hear(*everything_heard(), *plays(3, IN_2020 + 90, match(None, (GC, "George"))))
    web.route.release |= {
        REL: voyage(),
        SAFARI: safari(),
        SAFARI_2: safari(release=SAFARI_2),
    }
    service.run(heard=True, credited=True)
    assert len(editions()) == 3
    paths = asked(web)
    assert {path.split("/")[0] for path in paths} == {"release", "artist"}
    assert len(paths) == len(set(paths))
    concerned = {f"release/{r}" for r in (REL, VOYAGE_2, SAFARI, SAFARI_2, HOMEWORK)}
    assert {path for path in paths if path.startswith("release/")} == concerned
    pending = EnrichService().pending(heard=True, credited=True)
    assert pending.requests == 0
    assert not [i for i in (G_VOYAGE, G_SAFARI) if any(i in p for p in web.paths)]


# Found by the review: right, and untested


def test_of_three_answers_the_one_fetched_last_describes_whatever_their_order(world):
    for release, title, at in (
        (mbid(20), "old", 100),
        (mbid(21), "new", 300),
        (mbid(22), "middle", 200),
    ):
        keep(safari(group(title=title), release), at=at)
        remember(*hear_safari(3, IN_2020 + at, release))
    settle()
    assert set(groups().values()) == {"new"}


def test_several_heard_answers_do_not_describe_the_collection_either(world):
    keep(voyage(group(G_VOYAGE, "Owned")), at=100)
    for release, at in ((mbid(20), 200), (mbid(21), 300)):
        keep(voyage(group(G_VOYAGE, "Heard"), release), at=at)
        remember(*hear_voyage(3, IN_2020 + at, release))
    settle()
    assert set(groups().values()) == {"Owned"}


def test_the_groups_change_nothing_in_who_describes_an_artist(world):
    # As before this step: of two answers that describe an artist differently, the first by ID.
    for release, said, at in ((SAFARI, "first", 100), (SAFARI_2, "second", 200)):
        keep(
            answer(release, "Moon Safari", {**AIR_PERSON, "disambiguation": said}),
            at=at,
        )
        remember(*hear_safari(3, IN_2020 + at, release))
    settle()
    with closing(KnowledgeGraphDB()) as graph:
        assert graph.get_entity(f"artist:{AIR}").disambiguation == "first"


def test_a_link_added_by_hand_is_counted_at_once(world):
    keep(safari())
    remember(*hear_safari(3, IN_2020), *hear_safari(4, IN_2023, SAFARI_2))
    settle()
    whole = f"release_group:{G_SAFARI}"
    assert group_rows()[G_SAFARI][0] == 3
    with closing(KnowledgeGraphDB()) as graph:
        graph.add_relationship(
            make_relationship(
                f"album:{SAFARI_2}", whole, RelationshipType.EDITION_OF, "manual"
            )
        )
    assert group_rows()[G_SAFARI] == (7, IN_2020, IN_2023 + 3)


def test_search_and_the_graph_explorer_show_albums_and_not_their_groups(world):
    keep_everything()
    remember(*everything_heard())
    settle()
    assert len(group_rows()) == 2
    said = run("knowledge", "search", "Moon Safari")
    assert "Album: Moon Safari" in said and "Release_Group" not in said
    drawn = SyncService().library.get_graph_data_bulk()
    assert {"album", "artist"} <= {node["type"] for node in drawn["nodes"]}
    assert "release_group" not in {node["type"] for node in drawn["nodes"]}
    assert "edition_of" not in {edge["type"] for edge in drawn["edges"]}


def test_a_graph_kept_by_an_earlier_version_is_read_again(world, monkeypatch):
    settle()
    library = SyncService().library
    with monkeypatch.context() as earlier:
        earlier.setattr("linernodes.backend.database.models.GRAPH_CONTENT", 1)
        library.cache_graph_data({"nodes": [], "edges": []}, 5000)
        assert library.get_cached_graph_data() is not None
    assert library.get_cached_graph_data() is None


def test_a_search_that_only_finds_a_group_says_there_is_nothing(world):
    keep(voyage(group(G_VOYAGE, "Quite Another Title")))
    settle()
    assert "No results found" in run("knowledge", "search", "Quite Another Title")
