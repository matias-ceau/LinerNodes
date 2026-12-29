import sqlite3

import pytest

from linernodes.backend.database.database import LinerDatabase, SchemaMismatchError
from linernodes.knowledge_graph.graph_db import (
    GraphData,
    KnowledgeGraphDB,
    NameRank,
    entity_id,
    make_relationship,
)
from linernodes.knowledge_graph.models import (
    BaseEntity,
    EntityFactory,
    EntityType,
    RelationshipType,
)


def contribution(origin: str, *names: str) -> GraphData:
    data = GraphData()
    album = data.add_entity(EntityFactory.create_album("Album", id="album:1"))
    for name in names:
        artist = data.add_entity(
            EntityFactory.create_artist(name, id=entity_id(EntityType.ARTIST, name))
        )
        data.link(
            make_relationship(
                album, artist, RelationshipType.PERFORMED_BY, origin, "ref"
            )
        )
    return data


@pytest.fixture
def graph():
    db = KnowledgeGraphDB(":memory:")
    yield db
    db.close()


def test_artist_and_person_share_one_identity():
    assert entity_id(EntityType.ARTIST, "Ron Carter") == entity_id(
        EntityType.PERSON, "ron carter"
    )
    assert entity_id(EntityType.ARTIST, "Ron Carter", "x") != entity_id(
        EntityType.ARTIST, "Ron Carter", "y"
    )


def test_replacing_an_origin_leaves_others_alone(graph):
    graph.replace_origin("beets", contribution("beets", "Ron Carter", "Wayne Shorter"))
    graph.replace_origin("note", contribution("note", "Ron Carter"))
    assert len(graph.get_relationships("album:1")) == 3

    result = graph.replace_origin("beets", contribution("beets", "Wayne Shorter"))

    assert result == {"added": 0, "removed": 1}
    assert {(r.origin, r.target_id) for r in graph.get_relationships("album:1")} == {
        ("beets", "artist:name:wayneshorter"),
        ("note", "artist:name:roncarter"),
    }
    graph.replace_origin("note", GraphData())
    assert graph.get_entity("artist:name:roncarter") is None


def test_replacing_with_the_same_data_changes_nothing(graph):
    graph.replace_origin("beets", contribution("beets", "Ron Carter"))
    before = list(graph.conn.iterdump())
    assert graph.replace_origin("beets", contribution("beets", "Ron Carter")) == {
        "added": 0,
        "removed": 0,
    }
    assert list(graph.conn.iterdump()) == before


def test_exported_origins_can_be_restored(graph):
    graph.replace_origin("beets", contribution("beets", "Ron Carter"))
    graph.replace_origin("musicbrainz", contribution("musicbrainz", "Wayne Shorter"))
    exported = graph.export_origins(excluded=("beets", "note"))
    assert list(exported) == ["musicbrainz"]
    other = KnowledgeGraphDB(":memory:")
    other.replace_origin("musicbrainz", exported["musicbrainz"])
    assert [r.target_id for r in other.get_relationships("album:1")] == [
        "artist:name:wayneshorter"
    ]


def test_exported_origins_keep_the_names_they_gave(graph):
    data = contribution("musicbrainz", "Wayne Shorter")
    artist = "artist:name:wayneshorter"
    data.name(artist, "Wayne Shorter", NameRank.REFERENCE)
    data.name(artist, "Shorter, Wayne", NameRank.ALSO, uses=3)
    graph.replace_origin("musicbrainz", data)
    named_by_beets = contribution("beets", "Wayne Shorter")
    named_by_beets.name(artist, "W. Shorter", NameRank.LIBRARY)
    graph.replace_origin("beets", named_by_beets)

    exported = graph.export_origins(excluded=("beets",))["musicbrainz"]
    assert exported.names == {
        (artist, "Wayne Shorter"): [int(NameRank.REFERENCE), 1],
        (artist, "Shorter, Wayne"): [int(NameRank.ALSO), 3],
    }


def test_links_without_a_reference_keep_the_names_of_their_ends(graph):
    data = GraphData()
    album = data.add_entity(EntityFactory.create_album("Album", id="album:1"))
    artist = data.add_entity(EntityFactory.create_artist("Rich", id="artist:x"))
    data.link(
        make_relationship(album, artist, RelationshipType.PERFORMED_BY, "manual", "")
    )
    data.name(artist, "Rich", NameRank.LIBRARY, uses=2)
    graph.replace_origin("manual", data)
    assert graph.unreferenced("manual").names == {
        (artist, "Rich"): [int(NameRank.LIBRARY), 2]
    }


def test_a_name_said_twice_keeps_its_strongest_rank_and_counts_twice():
    data = GraphData()
    data.name("artist:x", "Rich", NameRank.ALSO)
    data.name("artist:x", "Rich", NameRank.LIBRARY, uses=2)
    data.name("artist:x", "Rich", NameRank.ALSO)
    assert data.names == {("artist:x", "Rich"): [int(NameRank.LIBRARY), 4]}


def test_exact_names_come_first_in_search(graph):
    graph.replace_origin(
        "beets", contribution("beets", "Ron Carter Quartet", "Ron Carter")
    )
    assert [e.name for e in graph.search_entities("ron carter")] == [
        "Ron Carter",
        "Ron Carter Quartet",
    ]


def test_default_store_shares_the_library_file(isolated_home):
    graph = KnowledgeGraphDB()
    graph.add_entity(EntityFactory.create_genre("Jazz", id="genre:jazz"))
    assert (isolated_home / ".local/share/linernodes/music.db").exists()
    assert LinerDatabase().get_database_stats()["tracks"] == 0


def test_database_from_another_version_is_refused(tmp_path):
    path = tmp_path / "music.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE tracks (id INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaMismatchError, match="database rebuild"):
        LinerDatabase(path)


def test_a_link_that_comes_back_with_other_details_is_updated():
    graph = KnowledgeGraphDB(":memory:")

    def credit(tracks):
        data = GraphData()
        for kind, name in ((EntityType.ALBUM, "Album"), (EntityType.ARTIST, "Bassist")):
            data.add_entity(
                BaseEntity(id=entity_id(kind, name), entity_type=kind, name=name)
            )
        link = make_relationship(
            entity_id(EntityType.ALBUM, "Album"),
            entity_id(EntityType.ARTIST, "Bassist"),
            RelationshipType.CONTRIBUTOR,
            "musicbrainz",
            role="bass",
        )
        link.attributes = {"tracks": tracks}
        data.link(link)
        return data

    assert graph.replace_origin("musicbrainz", credit(["1.1"])) == {
        "added": 1,
        "removed": 0,
    }
    first = graph.get_relationships(entity_id(EntityType.ALBUM, "Album"))[0]
    assert graph.replace_origin("musicbrainz", credit(["1.1", "1.2"])) == {
        "added": 0,
        "removed": 0,
    }
    again = graph.get_relationships(entity_id(EntityType.ALBUM, "Album"))[0]
    assert again.attributes == {"tracks": ["1.1", "1.2"]}
    assert (again.id, again.created_at) == (first.id, first.created_at)


def named(origin: str, name: str, rank: NameRank, uses: int = 1) -> GraphData:
    """One artist, always the same, called `name` by `origin`."""
    data = GraphData()
    artist = data.add_entity(EntityFactory.create_artist(name, id="artist:x", mbid="x"))
    for _ in range(uses):
        data.name(artist, name, rank)
    return data


def name_of(graph: KnowledgeGraphDB) -> str:
    entity = graph.get_entity("artist:x")
    assert entity is not None
    return entity.name


def test_the_strongest_name_is_the_name_of_the_artist(graph):
    graph.replace_origin("beets", named("beets", "Rich", NameRank.LIBRARY))
    assert name_of(graph) == "Rich"
    graph.replace_origin(
        "musicbrainz", named("musicbrainz", "Richard D. James", NameRank.REFERENCE)
    )
    assert name_of(graph) == "Richard D. James"

    # The origins come again in any order: the name does not move.
    graph.replace_origin("beets", named("beets", "Rich", NameRank.LIBRARY))
    assert name_of(graph) == "Richard D. James"

    graph.replace_origin("musicbrainz", GraphData())
    assert name_of(graph) == "Rich"


def test_between_two_names_of_one_strength_the_most_used_wins(graph):
    # The alphabet would choose the other one.
    data = named("beets", "Bill Evans", NameRank.LIBRARY)
    data.name("artist:x", "Bill Evans Trio", NameRank.LIBRARY, uses=3)
    graph.replace_origin("beets", data)
    assert name_of(graph) == "Bill Evans Trio"


def test_a_name_from_one_record_only_stands_when_nothing_else_is_known(graph):
    graph.replace_origin("beets", named("beets", "Rich", NameRank.ALSO, uses=9))
    assert name_of(graph) == "Rich"
    graph.replace_origin(
        "musicbrainz", named("musicbrainz", "James, Richard D.", NameRank.DERIVED)
    )
    assert name_of(graph) == "James, Richard D."


def test_every_name_of_an_artist_is_remembered_with_its_origin(graph):
    graph.replace_origin("beets", named("beets", "Rich", NameRank.LIBRARY))
    graph.replace_origin(
        "musicbrainz", named("musicbrainz", "Richard D. James", NameRank.REFERENCE)
    )
    assert graph.names() == {"artist:x": {"Rich", "Richard D. James"}}
    assert graph.names(without="musicbrainz") == {"artist:x": {"Rich"}}


def test_an_artist_without_recorded_names_keeps_the_name_it_came_with(graph):
    graph.replace_origin("beets", contribution("beets", "Friends"))
    assert graph.get_entity("artist:name:friends").name == "Friends"


def test_a_library_file_made_before_names_were_kept_gets_them(tmp_path):
    path = tmp_path / "music.db"
    LinerDatabase(path)
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE entity_names")
    db = KnowledgeGraphDB(path)
    db.replace_origin("beets", named("beets", "Rich", NameRank.LIBRARY))
    assert db.names() == {"artist:x": {"Rich"}}
    db.close()


def test_a_library_file_made_before_listens_were_counted_gains_the_table(tmp_path):
    path = tmp_path / "music.db"
    LinerDatabase(path)
    with sqlite3.connect(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()
        conn.execute("DROP TABLE IF EXISTS entity_listens")
    LinerDatabase(path)
    with sqlite3.connect(path) as conn:
        columns = [
            (name, kind, bool(required), bool(key))
            for _, name, kind, required, _, key in conn.execute(
                "PRAGMA table_info(entity_listens)"
            )
        ]
        assert conn.execute("PRAGMA user_version").fetchone() == version
    assert columns == [
        ("entity_id", "TEXT", False, True),
        ("listens", "INTEGER", True, False),
        ("first_at", "INTEGER", True, False),
        ("last_at", "INTEGER", True, False),
    ]


def heard_and_named(uses: int = 1, credited: bool = False) -> GraphData:
    data = contribution("musicbrainz", "Ron Carter", "Wayne Shorter")
    data.name("artist:name:roncarter", "R. Carter", NameRank.ALSO, uses)
    data.heard = {
        ("artist:name:wayneshorter", ""): credited,
        ("artist:name:roncarter", "R. Carter"): credited,
    }
    return data


def test_what_did_not_change_is_not_written_again(graph):
    listens = {"artist:name:roncarter": (3, 1, 2), "album:1": (5, 1, 9)}
    graph.replace_origin("musicbrainz", heard_and_named())
    graph.replace_listens(listens)
    written = graph.conn.total_changes
    graph.replace_origin("musicbrainz", heard_and_named())
    graph.replace_listens(dict(reversed(listens.items())))
    assert graph.conn.total_changes == written


def test_every_change_beside_the_links_is_written(graph):
    graph.replace_origin("musicbrainz", heard_and_named())
    graph.replace_listens({"album:1": (5, 1, 9)})
    changed = heard_and_named(uses=4, credited=True)
    changed.entities["album:1"] = EntityFactory.create_album(
        "Album", id="album:1", country="JP"
    )
    graph.replace_origin("musicbrainz", changed)
    graph.replace_listens({"album:1": (6, 1, 10)})

    def rows(sql: str) -> list[tuple]:
        return [tuple(row) for row in graph.conn.execute(sql)]

    assert rows("SELECT name, uses FROM entity_names") == [("R. Carter", 4)]
    assert rows("SELECT DISTINCT credited FROM only_heard") == [(1,)]
    assert rows("SELECT listens, last_at FROM entity_listens") == [(6, 10)]
    assert graph.get_entity("album:1").country == "JP"

    graph.replace_origin("musicbrainz", contribution("musicbrainz", "Ron Carter"))
    assert rows("SELECT * FROM entity_names") == rows("SELECT * FROM only_heard") == []
    assert len(rows("SELECT * FROM entity_origins")) == 2


def test_attributes_written_another_way_still_say_the_same(graph):
    data = contribution("beets", "Ron Carter")
    graph.replace_origin("beets", data)
    before = graph.get_entity("album:1")
    graph.conn.execute(
        "UPDATE entities SET attributes = json_set(json_remove(attributes, '$.metadata'), "
        "'$.metadata', json('{}')) WHERE id = 'album:1'"
    )
    graph.replace_origin("beets", contribution("beets", "Ron Carter"))
    assert graph.get_entity("album:1") == before


def album_of_group(*groups: str) -> GraphData:
    """One album, linked to each group as MusicBrainz's answers do."""
    data = contribution("musicbrainz")
    for name in groups:
        group = data.add_entity(
            BaseEntity(
                id=f"release_group:{name}",
                entity_type=EntityType.RELEASE_GROUP,
                name=name,
            )
        )
        data.link(
            make_relationship(
                "album:1", group, RelationshipType.EDITION_OF, "musicbrainz", "ref"
            )
        )
    return data


def test_the_listens_of_the_groups_follow_every_write(graph):
    def rows() -> dict[str, tuple]:
        found = graph.conn.execute("SELECT * FROM entity_listens")
        return {row[0]: tuple(row)[1:] for row in found}

    graph.replace_origin("musicbrainz", album_of_group("a"))
    assert rows() == {}
    graph.replace_listens({"album:1": (5, 1, 9)})
    assert rows() == {"album:1": (5, 1, 9), "release_group:a": (5, 1, 9)}
    written = graph.conn.total_changes
    graph.replace_listens({"album:1": (5, 1, 9)})
    graph.replace_origin("musicbrainz", album_of_group("a"))
    assert graph.conn.total_changes == written, "nothing changed"
    graph.replace_origin("musicbrainz", album_of_group("b"))
    assert rows() == {"album:1": (5, 1, 9), "release_group:b": (5, 1, 9)}
    graph.replace_listens({"album:1": (6, 1, 10)})
    assert rows() == {"album:1": (6, 1, 10), "release_group:b": (6, 1, 10)}
    graph.replace_origin("musicbrainz", contribution("musicbrainz"))
    assert rows() == {"album:1": (6, 1, 10)}
    graph.replace_origin("musicbrainz", album_of_group("a"))
    graph.replace_listens({})
    assert rows() == {}


def test_an_album_linked_twice_to_its_group_counts_once(graph):
    graph.replace_origin("musicbrainz", album_of_group("a"))
    graph.replace_listens({"album:1": (5, 1, 9)})
    again = album_of_group("a")
    again.link(
        make_relationship(
            "album:1", "release_group:a", RelationshipType.EDITION_OF, "musicbrainz"
        )
    )
    graph.replace_origin("musicbrainz", again)
    found = graph.conn.execute("SELECT * FROM entity_listens ORDER BY entity_id")
    assert [tuple(row) for row in found] == [
        ("album:1", 5, 1, 9),
        ("release_group:a", 5, 1, 9),
    ]
