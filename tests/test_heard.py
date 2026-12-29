import itertools
import json
import random
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from linernodes.backend.database.models import DatabaseManager
from linernodes.config.config_manager import ConfigManager
from linernodes.history import HistoryStore, Listen, match_listens
from linernodes.history.heard import (
    MIN_LISTENS,
    ORIGIN,
    Heard,
    heard,
    owned_ids,
    read_plays,
    weigh,
)
from linernodes.knowledge_graph.graph_db import (
    GraphData,
    KnowledgeGraphDB,
    NameRank,
    in_collection,
    make_relationship,
)
from linernodes.knowledge_graph.models import (
    EntityFactory,
    EntityType,
    RelationshipType,
)
from linernodes.sources.beets_source import _ALBUM_COLUMNS, _ITEM_COLUMNS
from linernodes.sources.source_manager import SourceManager

from .fake_listens import ACCOUNT, match, mbid, play, plays
from .test_beets_source import SEP, add

ALSO = int(NameRank.ALSO)

# In the library. The best-of has the lowest ID, so that the order of IDs is no accident.
BEST_OF, VOYAGE = mbid(1), mbid(2)
HERBIE, RON = mbid(11), mbid(12)
DOLPHIN, LITTLE_ONE = mbid(21), mbid(22)
# Only heard.
SAFARI, HOMEWORK = mbid(31), mbid(32)
AIR, DAFT, BETH = mbid(41), mbid(42), mbid(43)

DOLPHIN_DANCE = {"title": "Dolphin Dance", "artist": "Herbie Hancock"}
REHEARSAL = {"title": "Rehearsal", "artist": "Local Band"}
MATCHED_SAFARI = match(SAFARI, (AIR, "Air"))


class World:
    """A library, a history, and what they say together."""

    def __init__(self, folder: Path) -> None:
        self.beets = folder / "beets.db"
        with closing(sqlite3.connect(self.beets)) as conn, conn:
            for table, columns in (
                ("items", _ITEM_COLUMNS),
                ("albums", _ALBUM_COLUMNS),
            ):
                conn.execute(f"CREATE TABLE {table} ({', '.join(columns)})")
        self.manager = DatabaseManager(folder / "music.db")
        self.store = HistoryStore(folder / "history.db")

    def own_album(self, number: int, title: str, artist: str, by: str, release: str):
        with closing(sqlite3.connect(self.beets)) as conn, conn:
            add(
                conn,
                "albums",
                id=number,
                album=title,
                albumartist=artist,
                mb_albumartistids=by,
                mb_albumid=release,
            )

    def own_track(
        self, number: int, album: int, title: str, artist: str, by: str, recording: str
    ):
        with closing(sqlite3.connect(self.beets)) as conn, conn:
            add(
                conn,
                "items",
                id=number,
                album_id=album,
                path=b"/m/%d.flac" % number,
                title=title,
                artist=artist,
                artists=artist,
                mb_artistids=by,
                mb_trackid=recording,
                mb_releasetrackid=str(number),
            )

    def sync_library(self) -> None:
        config = ConfigManager()
        config.config["sources"] = {"beets": {"main": {"library": str(self.beets)}}}
        result = SourceManager(config, self.manager).sync_source("beets")
        assert result["status"] == "success"

    def hear(self, *listens: Listen, **options: int) -> Heard:
        self.store.add(ACCOUNT, listens)
        match_listens(self.store, self.manager.db)
        return heard(self.store, self.manager.db, **options)

    def graph(self) -> KnowledgeGraphDB:
        return KnowledgeGraphDB(self.manager.db.db_path)

    def write(self, found: Heard) -> None:
        with closing(self.graph()) as graph:
            graph.replace_origin(ORIGIN, found.graph)

    def name_of(self, identity: str) -> str:
        with closing(self.graph()) as graph:
            entity = graph.get_entity(identity)
            assert entity is not None
            return entity.name


@pytest.fixture
def world(tmp_path):
    """Two copies of Maiden Voyage, a best-of that shares a tune, and an album without IDs."""
    found = World(tmp_path)
    found.own_album(1, "Maiden Voyage", "Herbie Hancock", HERBIE, VOYAGE)
    found.own_album(2, "Maiden Voyage", "Herbie Hancock", HERBIE, VOYAGE)
    found.own_album(3, "The Best of Herbie", "Herbie Hancock", HERBIE, BEST_OF)
    found.own_album(4, "Demo", "Local Band", "", "")
    found.own_track(1, 1, "Dolphin Dance", "Herbie Hancock", HERBIE, DOLPHIN)
    found.own_track(2, 1, "Little One", "Ron Carter", RON, LITTLE_ONE)
    found.own_track(3, 2, "Dolphin Dance", "Herbie Hancock", HERBIE, DOLPHIN)
    found.own_track(4, 3, "Dolphin Dance", "Herbie Hancock", HERBIE, DOLPHIN)
    found.own_track(5, 4, "Rehearsal", "Local Band", "", "")
    found.sync_library()
    yield found
    found.store.close()


def albums(found: Heard) -> dict[str, str]:
    """Title of each album, by identity."""
    return {
        identity: entity.name
        for identity, entity in found.graph.entities.items()
        if entity.entity_type is EntityType.ALBUM
    }


def artists(found: Heard) -> set[str]:
    return {
        identity
        for identity, entity in found.graph.entities.items()
        if entity.entity_type is EntityType.ARTIST
    }


def test_the_public_names():
    assert ORIGIN == "listenbrainz"
    assert MIN_LISTENS == 3


# Which listens count for what


def test_a_listen_of_several_owned_tracks_counts_once_for_the_album_of_the_first(world):
    found = world.hear(play(10, **DOLPHIN_DANCE))
    # Three tracks are linked: two copies of Maiden Voyage, and the best-of.
    assert found.listens == {
        f"album:{VOYAGE}": (1, 10, 10),
        f"artist:{HERBIE}": (1, 10, 10),
    }


def test_an_owned_listen_with_a_match_takes_its_album_from_the_library_and_its_artists_from_the_match(
    world,
):
    matched = match(SAFARI, (AIR, "Air"), recording=DOLPHIN)
    found = world.hear(*plays(3, 10, matched, "Moon Safari", **DOLPHIN_DANCE))
    assert albums(found) == {}, "an owned track never makes an album"
    assert found.listens == {
        f"album:{VOYAGE}": (3, 10, 12),
        f"artist:{AIR}": (3, 10, 12),
    }


def test_an_owned_listen_without_match_counts_for_the_artist_of_the_track(world):
    found = world.hear(play(10, title="Little One", artist="Ron Carter"))
    # Not for Herbie Hancock, whose album it is.
    assert found.listens == {
        f"album:{VOYAGE}": (1, 10, 10),
        f"artist:{RON}": (1, 10, 10),
    }


def test_an_owned_album_and_artist_without_any_id_are_counted_too(world):
    found = world.hear(*plays(2, 10, **REHEARSAL))
    assert found.listens == {
        "album:name:localbanddemo": (2, 10, 11),
        "artist:name:localband": (2, 10, 11),
    }
    assert not found.graph.entities


def test_a_listen_not_owned_counts_for_the_release_and_each_artist_of_its_match(world):
    matched = match(SAFARI, (AIR, "Air"), (BETH, "Beth Hirsch"))
    found = world.hear(*plays(3, 10, matched, "Moon Safari"))
    assert found.listens == {
        f"album:{SAFARI}": (3, 10, 12),
        f"artist:{AIR}": (3, 10, 12),
        f"artist:{BETH}": (3, 10, 12),
    }


def test_an_artist_named_twice_in_one_match_is_heard_once(world):
    matched = match(SAFARI, (AIR, "Air"), (AIR, "AIR French Band"))
    found = world.hear(*plays(3, 10, matched, "Moon Safari"))
    assert found.listens[f"artist:{AIR}"] == (3, 10, 12)


def test_an_artist_of_the_match_without_an_id_is_left_out(world):
    matched = match(SAFARI, (AIR, "Air"), (None, "Beth Hirsch"))
    found = world.hear(*plays(3, 10, matched, "Moon Safari"))
    assert artists(found) == {f"artist:{AIR}"}


def test_a_release_without_any_artist_id_counts_for_the_album_only(world):
    found = world.hear(*plays(3, 10, match(SAFARI, (None, "Air")), "Moon Safari"))
    assert set(found.graph.entities) == {f"album:{SAFARI}"}
    assert found.listens == {f"album:{SAFARI}": (3, 10, 12)}
    assert found.not_placed == 0


def test_a_match_without_release_counts_for_the_artists_only(world):
    found = world.hear(*plays(3, 10, match(None, (AIR, "Air")), "Moon Safari"))
    assert set(found.graph.entities) == {f"artist:{AIR}"}
    assert not found.graph.relationships
    assert found.not_placed == 0


def test_only_a_listen_that_counts_for_nothing_is_not_placed(world):
    found = world.hear(
        play(10, None, "Moon Safari"),
        play(11, None, "Moon Safari"),
        play(12, **REHEARSAL),  # owned
        play(13, match(SAFARI, (AIR, "Air"))),  # placed, though too rare for the graph
    )
    assert found.not_placed == 2


def test_ids_that_are_not_musicbrainz_ids_place_nothing(world):
    odd = match("not-an-id", ("typo", "Air"), recording="odd")
    found = world.hear(*plays(3, 10, odd, "Moon Safari"))
    assert not found.graph.entities and not found.listens
    assert found.not_placed == 3


def test_a_release_id_that_is_not_one_does_not_hide_the_artists(world):
    found = world.hear(*plays(3, 10, match("not-an-id", (AIR, "Air")), "Moon Safari"))
    assert set(found.graph.entities) == {f"artist:{AIR}"}
    assert found.not_placed == 0


# What enters the graph


def test_a_heard_album_is_known_by_its_release_id(world):
    found = world.hear(*plays(3, 10, MATCHED_SAFARI, "Moon Safari"))
    album = found.graph.entities[f"album:{SAFARI}"]
    assert (album.id, album.entity_type, album.name, album.mbid) == (
        f"album:{SAFARI}",
        EntityType.ALBUM,
        "Moon Safari",
        SAFARI,
    )


def test_a_heard_artist_is_known_by_their_musicbrainz_id(world):
    found = world.hear(*plays(3, 10, MATCHED_SAFARI, "Moon Safari"))
    artist = found.graph.entities[f"artist:{AIR}"]
    assert (artist.id, artist.entity_type, artist.name, artist.mbid) == (
        f"artist:{AIR}",
        EntityType.ARTIST,
        "Air",
        AIR,
    )


def test_an_album_bears_the_title_its_listens_give_most_often(world):
    found = world.hear(
        *plays(1, 10, MATCHED_SAFARI, "A Moon Safari"),
        *plays(2, 20, MATCHED_SAFARI, "Moon Safari"),
        *plays(3, 30, MATCHED_SAFARI, None),  # says nothing, however often
    )
    assert albums(found) == {f"album:{SAFARI}": "Moon Safari"}


def test_between_two_titles_as_frequent_the_alphabet_decides(world):
    found = world.hear(
        *plays(2, 10, MATCHED_SAFARI, "Moon Safari (Deluxe)"),
        *plays(2, 20, MATCHED_SAFARI, "Moon Safari"),
    )
    assert albums(found) == {f"album:{SAFARI}": "Moon Safari"}


def test_a_release_without_title_is_no_album_but_its_artists_are_heard(world):
    found = world.hear(*plays(3, 10, MATCHED_SAFARI, None))
    assert set(found.graph.entities) == {f"artist:{AIR}"}
    assert not found.graph.relationships
    assert found.listens == {f"artist:{AIR}": (3, 10, 12)}
    assert found.not_placed == 0


def test_listens_without_title_count_toward_the_threshold_of_the_album(world):
    found = world.hear(
        *plays(1, 10, MATCHED_SAFARI, "Moon Safari"),
        *plays(2, 20, MATCHED_SAFARI, None),
    )
    assert albums(found) == {f"album:{SAFARI}": "Moon Safari"}


def test_what_was_heard_twice_stays_out_of_the_graph(world):
    found = world.hear(*plays(2, 10, MATCHED_SAFARI, "Moon Safari"))
    assert not found.graph.entities
    assert not found.graph.relationships
    assert found.listens == {}


def test_the_threshold_can_be_chosen(world):
    listens = plays(2, 10, MATCHED_SAFARI, "Moon Safari")
    assert set(world.hear(*listens, min_listens=2).graph.entities) == {
        f"album:{SAFARI}",
        f"artist:{AIR}",
    }
    assert not world.hear(min_listens=3).graph.entities


def test_an_artist_heard_enough_over_several_rare_albums_enters_alone(world):
    found = world.hear(
        *plays(2, 10, MATCHED_SAFARI, "Moon Safari"),
        *plays(1, 20, match(HOMEWORK, (AIR, "Air")), "Homework"),
    )
    assert set(found.graph.entities) == {f"artist:{AIR}"}


def test_listens_of_owned_tracks_count_toward_the_threshold_of_an_artist(world):
    owned = match(VOYAGE, (HERBIE, "Herbie Hancock"), recording=DOLPHIN)
    found = world.hear(
        *plays(1, 10, None, **DOLPHIN_DANCE),
        *plays(1, 20, owned, "Maiden Voyage", **DOLPHIN_DANCE),
        *plays(1, 30, match(SAFARI, (HERBIE, "Herbie Hancock")), "Moon Safari"),
    )
    assert artists(found) == {f"artist:{HERBIE}"}
    assert found.listens[f"artist:{HERBIE}"] == (3, 10, 30)


def test_every_artist_of_an_album_that_enters_comes_with_it(world):
    guest = match(SAFARI, (AIR, "Air"), (BETH, "Beth Hirsch"))
    found = world.hear(
        *plays(2, 10, MATCHED_SAFARI, "Moon Safari"),
        play(20, guest, "Moon Safari", title="All I Need"),
    )
    assert artists(found) == {f"artist:{AIR}", f"artist:{BETH}"}
    assert found.listens[f"artist:{BETH}"] == (1, 20, 20)


def test_an_owned_artist_on_a_heard_album_is_in_the_origin_too(world):
    found = world.hear(*plays(3, 10, match(SAFARI, (RON, "Ron Carter")), "Moon Safari"))
    assert artists(found) == {f"artist:{RON}"}


def test_an_album_is_linked_to_each_of_its_artists_and_claims_no_more(world):
    guest = match(SAFARI, (AIR, "Air"), (BETH, "Beth Hirsch"))
    found = world.hear(
        *plays(2, 10, MATCHED_SAFARI, "Moon Safari"),
        *plays(2, 20, guest, "Moon Safari", title="All I Need"),
    )
    expected = {
        link.id: link
        for link in (
            make_relationship(
                f"album:{SAFARI}",
                f"artist:{artist}",
                RelationshipType.CONTRIBUTOR,
                ORIGIN,
                reference=SAFARI,
                role="",
            )
            for artist in (AIR, BETH)
        )
    }

    def said(links):
        return {
            (r.id, r.source_id, r.target_id, r.relationship_type, r.role, r.origin)
            + (r.reference,)
            for r in links.values()
        }

    assert said(found.graph.relationships) == said(expected)


def test_every_credited_name_is_kept_with_the_number_of_listens_that_give_it(world):
    found = world.hear(
        *plays(2, 10, MATCHED_SAFARI, "Moon Safari"),
        *plays(3, 20, match(SAFARI, (AIR, "AIR French Band")), "Moon Safari"),
    )
    assert artists(found) == {f"artist:{AIR}"}, "one artist, whatever the name"
    assert found.graph.names == {
        (f"artist:{AIR}", "Air"): [ALSO, 2],
        (f"artist:{AIR}", "AIR French Band"): [ALSO, 3],
    }


def test_an_artist_only_heard_bears_the_name_given_most_often(world):
    found = world.hear(
        *plays(2, 10, MATCHED_SAFARI, "Moon Safari"),
        *plays(3, 20, match(SAFARI, (AIR, "Zed")), "Moon Safari"),
    )
    world.write(found)
    assert world.name_of(f"artist:{AIR}") == "Zed"


def test_an_artist_of_the_library_keeps_their_name(world):
    credited = match(SAFARI, (HERBIE, "Herbert Jeffrey Hancock"))
    world.write(world.hear(*plays(50, 10, credited, "Moon Safari")))
    assert world.name_of(f"artist:{HERBIE}") == "Herbie Hancock"


def test_a_library_name_in_another_script_is_kept_too(world):
    # The library records such a name as one of the weakest kind, as listens do.
    world.own_track(6, 1, "Blink", "吉村弘", mbid(13), mbid(23))
    world.sync_library()
    credited = match(SAFARI, (mbid(13), "Hiroshi Yoshimura"))
    world.write(world.hear(*plays(50, 10, credited, "Moon Safari")))
    assert world.name_of(f"artist:{mbid(13)}") == "吉村弘"


def test_an_artist_musicbrainz_knows_keeps_the_name_it_gives(world):
    with closing(world.graph()) as graph:
        artist = EntityFactory.create_artist("Air", id=f"artist:{AIR}", mbid=AIR)
        known = GraphData()
        known.name(known.add_entity(artist), "Air", NameRank.REFERENCE)
        graph.replace_origin("musicbrainz", known)
    credited = match(SAFARI, (AIR, "AIR French Band"))
    world.write(world.hear(*plays(50, 10, credited, "Moon Safari")))
    assert world.name_of(f"artist:{AIR}") == "Air"


def test_an_unlinked_listen_of_an_owned_release_adds_no_album(world):
    # A bonus track the owner's files lack, on the very release they own.
    bonus = match(VOYAGE, (HERBIE, "Herbie Hancock"))
    found = world.hear(
        *plays(3, 10, bonus, "Maiden Voyage", title="Bonus"),
        play(20, **DOLPHIN_DANCE),
    )
    assert albums(found) == {} and not found.graph.relationships
    assert found.listens[f"album:{VOYAGE}"] == (4, 10, 20)


def test_two_editions_of_one_album_stay_two_albums(world):
    other = match(SAFARI, (HERBIE, "Herbie Hancock"))
    owned = match(SAFARI, (HERBIE, "Herbie Hancock"), recording=DOLPHIN)
    found = world.hear(
        *plays(2, 10, owned, "Maiden Voyage", **DOLPHIN_DANCE),
        *plays(3, 20, other, "Maiden Voyage", title="Bonus"),
    )
    assert albums(found) == {f"album:{SAFARI}": "Maiden Voyage"}
    assert found.listens[f"album:{VOYAGE}"] == (2, 10, 11)
    assert found.listens[f"album:{SAFARI}"] == (3, 20, 22)


def test_an_album_only_the_notes_know_is_not_owned(world):
    with closing(world.graph()) as graph:
        noted = EntityFactory.create_album("Safari", id=f"album:{SAFARI}", mbid=SAFARI)
        graph.add_entity(noted, origin="note")
    found = world.hear(*plays(3, 10, MATCHED_SAFARI, "Moon Safari"))
    assert albums(found) == {f"album:{SAFARI}": "Moon Safari"}


def test_various_artists_are_an_artist_like_any_other(world):
    various = "89ad4ac3-39f7-470e-963a-56509c546377"
    found = world.hear(
        *plays(3, 10, match(SAFARI, (various, "Various Artists")), "Hits")
    )
    assert artists(found) == {f"artist:{various}"}


def test_an_album_bought_after_it_was_heard_leaves_the_graph(world):
    heard_as = match(SAFARI, (AIR, "Air"), recording=mbid(24))
    tune = {"title": "La femme d'argent", "artist": "Air"}
    world.write(world.hear(*plays(3, 10, heard_as, "Moon Safari", **tune)))
    # Another edition, whose release ID is not the one that was heard.
    world.own_album(5, "Moon Safari", "Air", AIR, mbid(33))
    world.own_track(6, 5, tune["title"], "Air", AIR, mbid(24))
    world.sync_library()

    found = world.hear()
    assert found.listens == {
        f"album:{mbid(33)}": (3, 10, 12),
        f"artist:{AIR}": (3, 10, 12),
    }
    world.write(found)
    with closing(world.graph()) as graph:
        assert graph.get_entity(f"album:{SAFARI}") is None
        assert graph.get_entity(f"artist:{AIR}") is not None


def test_the_order_of_the_imports_does_not_matter(tmp_path):
    listens = [
        *plays(2, 10, MATCHED_SAFARI, "Moon Safari"),
        *plays(2, 20, MATCHED_SAFARI, "Moon Safari (Deluxe)", title="Two"),
        *plays(2, 30, match(SAFARI, (AIR, "AIR")), "Lune", title="Three"),
        *plays(3, 40, match(HOMEWORK, (DAFT, "Daft Punk")), "Homework"),
        *plays(2, 50, match(HOMEWORK, (DAFT, "Daft")), "Homework", title="Two"),
    ]

    def said(number: int) -> tuple:
        folder = tmp_path / str(number)
        folder.mkdir()
        order = list(listens)
        if number:
            random.Random(number).shuffle(order)
        world = World(folder)
        found = world.hear(*order)
        world.write(found)
        world.store.close()
        with closing(world.graph()) as graph:
            return (
                [
                    tuple(row)
                    for row in graph.conn.execute(
                        "SELECT id, entity_type, name, mbid FROM entities ORDER BY id"
                    )
                ],
                {i: e.name for i, e in found.graph.entities.items()},
                set(found.graph.relationships),
                found.graph.names,
                found.listens,
                found.not_placed,
            )

    first = said(0)
    assert len(first[0]) == 4
    assert all(said(number) == first for number in range(1, 6))


# How much was heard


def test_the_first_and_the_last_listen_are_found_in_any_order(world):
    found = world.hear(
        play(500, MATCHED_SAFARI, "Moon Safari"),
        play(100, MATCHED_SAFARI, "Moon Safari", title="Two"),
        play(300, MATCHED_SAFARI, "Moon Safari", title="Three"),
    )
    assert found.listens[f"album:{SAFARI}"] == (3, 100, 500)
    assert found.listens[f"artist:{AIR}"] == (3, 100, 500)


def test_an_owned_artist_heard_once_is_counted_without_entering_the_origin(world):
    found = world.hear(play(10, match(SAFARI, (RON, "Ron Carter")), "Moon Safari"))
    assert not found.graph.entities
    assert found.listens == {f"artist:{RON}": (1, 10, 10)}


def test_what_another_origin_knows_is_counted_even_heard_once(world):
    with closing(world.graph()) as graph:
        artist = EntityFactory.create_artist("Air", id=f"artist:{AIR}", mbid=AIR)
        graph.add_entity(artist, origin="manual")
    found = world.hear(play(10, MATCHED_SAFARI, "Moon Safari"))
    assert found.listens == {f"artist:{AIR}": (1, 10, 10)}


def test_an_empty_history_says_nothing(world):
    found = world.hear()
    assert not found.graph.entities
    assert not found.graph.relationships
    assert not found.graph.names
    assert found.listens == {}
    assert found.not_placed == 0


def test_heard_only_reads(world):
    listens = [
        *plays(3, 10, MATCHED_SAFARI, "Moon Safari"),
        play(20, **DOLPHIN_DANCE),
        play(30),
    ]
    world.store.add(ACCOUNT, listens)
    match_listens(world.store, world.manager.db)

    def state() -> list[list[str]]:
        with world.manager.db.connection() as conn:
            return [list(world.store.conn.iterdump()), list(conn.iterdump())]

    before, changes = state(), world.store.conn.total_changes
    assert heard(world.store, world.manager.db).graph.entities
    assert state() == before
    assert world.store.conn.total_changes == changes


# What the spec settled once the tests above were written


@pytest.mark.parametrize("ids", [(None, "Air"), ("typo", "Air")])
def test_an_owned_listen_whose_match_has_no_artist_id_counts_for_the_library_s(
    world, ids
):
    matched = match(SAFARI, ids, recording=LITTLE_ONE)
    found = world.hear(play(10, matched, "Moon Safari", title="Little One"))
    assert found.listens == {
        f"album:{VOYAGE}": (1, 10, 10),
        f"artist:{RON}": (1, 10, 10),
    }


def test_the_id_of_a_track_tells_its_artist_whatever_the_credit(world):
    # Two artists bear the name, and the library usually writes this one otherwise.
    for number in (6, 7):
        world.own_track(number, 1, f"Solo {number}", "Ronald Carter", RON, "")
    world.own_track(8, 1, "Homonym", "Ron Carter", mbid(13), "")
    world.own_track(9, 1, "Duet", "Ronald L. Carter", RON, "")
    world.sync_library()
    found = world.hear(
        play(10, title="Little One", artist="Ron Carter"),
        play(20, title="Homonym", artist="Ron Carter"),
        play(30, title="Duet", artist="Ronald L. Carter"),
    )
    assert found.listens[f"artist:{RON}"] == (2, 10, 30)
    assert found.listens[f"artist:{mbid(13)}"] == (1, 20, 20)


def test_a_joint_credit_that_is_no_artist_of_the_graph_counts_for_nobody(world):
    both = "Herbie Hancock & Ron Carter"
    joined = f"{HERBIE}{SEP}{RON}"
    world.own_track(6, 1, "Duet", both, joined, "")
    with closing(sqlite3.connect(world.beets)) as conn, conn:
        conn.execute("UPDATE items SET mb_artistid = ? WHERE id = 6", (HERBIE,))
    world.sync_library()
    found = world.hear(play(10, title="Duet", artist=both))
    assert found.listens == {f"album:{VOYAGE}": (1, 10, 10)}
    assert found.not_placed == 0


def test_a_joint_credit_that_is_an_artist_of_the_graph_counts_for_them(world):
    duo = EntityFactory.create_artist("Air & Friends", id=f"artist:{AIR}", mbid=AIR)
    with closing(world.graph()) as graph:
        graph.add_entity(duo, origin="manual")
    world.own_track(6, 1, "Duet", "Air & Friends", f"{HERBIE}{SEP}{RON}", "")
    world.own_track(7, 1, "Solo", "air & friends", f"{HERBIE}{SEP}{RON}", "")
    world.sync_library()
    found = world.hear(
        play(10, title="Duet", artist="Air & Friends"),
        play(20, title="Solo", artist="Air & Friends"),  # not written exactly so
    )
    assert found.listens[f"artist:{AIR}"] == (1, 10, 10)


def test_an_artist_id_without_a_credited_name_counts_and_brings_no_name(world):
    matched = {**MATCHED_SAFARI, "artist_mbids": [AIR, RON]}
    found = world.hear(*plays(3, 10, matched, "Moon Safari"))
    assert found.listens[f"artist:{RON}"] == (3, 10, 12)
    assert artists(found) == {f"artist:{AIR}", f"artist:{RON}"}
    assert {identity for identity, _ in found.graph.names} == {f"artist:{AIR}"}
    assert {r.target_id for r in found.graph.relationships.values()} == artists(found)
    world.write(found)
    assert world.name_of(f"artist:{RON}") == "Ron Carter"


def test_an_artist_nobody_can_name_does_not_enter_the_graph(world):
    matched = {**match(SAFARI), "artist_mbids": [BETH]}
    found = world.hear(*plays(3, 10, matched, "Moon Safari"))
    assert set(found.graph.entities) == {f"album:{SAFARI}"}
    assert not found.graph.relationships
    assert found.listens == {f"album:{SAFARI}": (3, 10, 12)}


@pytest.mark.parametrize("least", [0, -1])
def test_a_threshold_below_one_is_no_threshold(world, least):
    with pytest.raises(ValueError):
        world.hear(play(10), min_listens=least)


def test_an_artist_noted_after_they_were_heard_bears_the_name_of_the_note(world):
    # Whichever comes first, the listens never name somebody another origin knows.
    world.write(world.hear(*plays(50, 10, MATCHED_SAFARI, "Moon Safari")))
    noted = GraphData()
    noted.add_entity(
        EntityFactory.create_artist("AIR (band)", id=f"artist:{AIR}", mbid=AIR)
    )
    with closing(world.graph()) as graph:
        graph.replace_origin("note", noted)
    assert world.name_of(f"artist:{AIR}") == "AIR (band)"
    world.write(world.hear())
    assert world.name_of(f"artist:{AIR}") == "AIR (band)"
    with closing(world.graph()) as graph:
        graph.replace_origin("note", GraphData())
    assert world.name_of(f"artist:{AIR}") == "Air"


def test_a_heard_album_keeps_its_title_until_the_library_holds_it(world):
    world.write(world.hear(*plays(3, 10, MATCHED_SAFARI, "Moon Safari (heard)")))
    answered = GraphData()
    answered.add_entity(
        EntityFactory.create_album("Moon Safari", id=f"album:{SAFARI}", mbid=SAFARI)
    )
    with closing(world.graph()) as graph:
        graph.replace_origin("musicbrainz", answered)
    assert world.name_of(f"album:{SAFARI}") == "Moon Safari (heard)"
    world.own_album(5, "Moon Safari (owned)", "Air", AIR, SAFARI)
    world.own_track(6, 5, "Talisman", "Air", AIR, "")
    world.sync_library()
    assert world.name_of(f"album:{SAFARI}") == "Moon Safari (owned)"


# Listens that are not what they should be: they cannot be corrected, only passed over

GOOD = {"artist_mbid": AIR, "artist_credit_name": "Air"}


def odd(**said: object) -> dict:
    """A match that names Moon Safari and Air, with parts replaced."""
    return {"release_mbid": SAFARI, "artists": [GOOD], "artist_mbids": [AIR], **said}


@pytest.mark.parametrize(
    "said",
    [
        {"artists": 5},
        {"artists": True},
        {"artists": "Air"},
        {"artists": {"0": GOOD}},
        {"artist_mbids": 3},
        {"artist_mbids": True},
        {"artist_mbids": {"a": 1}},
        {"artist_mbids": [AIR, 7, None, ["x"], {}]},
        {"artists": [GOOD, 5, None, "Beth", [BETH]]},
        {"artists": [GOOD, {"artist_mbid": 7, "artist_credit_name": "Beth"}]},
        {"artists": [GOOD, {"artist_mbid": [BETH], "artist_credit_name": "Beth"}]},
        {"artists": [GOOD, {"artist_mbid": AIR, "artist_credit_name": 7}]},
        {"artists": [GOOD, {"artist_mbid": AIR, "artist_credit_name": ["Beth"]}]},
        {"artists": [GOOD, {"artist_mbid": AIR, "artist_credit_name": "  "}]},
        {"artists": [GOOD, {"artist_mbid": AIR, "artist_credit_name": "\ud800"}]},
    ],
)
def test_a_part_of_a_match_that_is_not_what_it_should_be_is_passed_over(world, said):
    known(world, (AIR, "Air"))
    found = world.hear(*plays(3, 10, odd(), "Moon Safari"))
    world.store.conn.execute(
        "UPDATE listens SET raw = ?",
        (json.dumps({"track_metadata": {"mbid_mapping": odd(**said)}}),),
    )
    again = world.hear()
    assert again.listens == found.listens == {
        f"album:{SAFARI}": (3, 10, 12),
        f"artist:{AIR}": (3, 10, 12),
    }  # fmt: skip
    # An ID that only `artist_mbids` holds counts and brings no name.
    named = isinstance(said.get("artists", []), list)
    names = {(f"artist:{AIR}", "Air"): [ALSO, 3]}
    assert again.graph.names == (names if named else {})
    world.write(again)


@pytest.mark.parametrize("identifier", [7, True, ["x"], {}, 1.5])
def test_a_release_id_that_is_no_text_is_no_release(world, identifier):
    found = world.hear(*plays(3, 10, odd(release_mbid=identifier), "Moon Safari"))
    assert found.listens == {f"artist:{AIR}": (3, 10, 12)}


@pytest.mark.parametrize("matched", [5, True, "text", ["a", GOOD]])
def test_a_match_that_is_no_object_is_no_match(world, matched):
    found = world.hear(*plays(3, 10, matched, "Moon Safari"))
    assert (found.listens, found.not_placed) == ({}, 3)


@pytest.mark.parametrize(
    "raw",
    [
        "{bad",
        "",
        "null",
        "[]",
        "5",
        '{"track_metadata": 5}',
        "[" * 3000 + "]" * 3000,
        '{"track_metadata": {"mbid_mapping": {"x": ' + "9" * 5000 + "}}}",
    ],
)
def test_a_stored_listen_that_cannot_be_read_counts_as_one_without_match(world, raw):
    world.hear(play(10, MATCHED_SAFARI, "Moon Safari"))
    world.store.conn.execute("UPDATE listens SET raw = ?", (raw,))
    listens = plays(3, 20, MATCHED_SAFARI, "Moon Safari", title="Two")
    found = world.hear(*listens)
    assert found.listens[f"album:{SAFARI}"] == (3, 20, 22)
    assert found.not_placed == 1


def test_a_number_that_is_none_does_not_hide_the_match(world):
    # Python writes NaN, which is no JSON to SQLite.
    matched = {**MATCHED_SAFARI, "score": float("nan")}
    found = world.hear(*plays(3, 10, matched, "Moon Safari"))
    assert found.listens[f"album:{SAFARI}"] == (3, 10, 12)


def test_a_listen_that_cannot_be_read_does_not_stop_its_own_correction(world):
    world.hear(play(10, None, "Moon Safari"))
    world.store.conn.execute("UPDATE listens SET raw = '{bad'")
    found = world.hear(play(10, MATCHED_SAFARI, "Moon Safari"))
    assert found.not_placed == 1
    assert world.store.conn.execute("SELECT raw FROM listens").fetchone()[0] == "{bad"


def test_a_title_made_of_spaces_is_no_title(world):
    found = world.hear(*plays(3, 10, MATCHED_SAFARI, "   "))
    assert albums(found) == {}
    assert found.listens == {f"artist:{AIR}": (3, 10, 12)}


def test_a_name_made_of_spaces_is_no_name(world):
    found = world.hear(*plays(3, 10, match(SAFARI, (AIR, "  ")), "Moon Safari"))
    assert artists(found) == set() and not found.graph.names


def test_among_equals_the_first_in_alphabetical_order_wins(world):
    found = world.hear(
        *plays(2, 10, match(SAFARI, (AIR, "Zed")), "Zulu"),
        *plays(2, 20, match(SAFARI, (AIR, "Abe")), "Alpha"),
        *plays(2, 30, match(SAFARI, (AIR, "Moe")), "Mike"),
    )
    assert albums(found) == {f"album:{SAFARI}": "Alpha"}
    assert found.graph.entities[f"artist:{AIR}"].name == "Abe"


# Whom an exact credit means


def known(world: World, *found: tuple[str, str], person: bool = False) -> None:
    """Artists the graph knows by hand, as (ID, name)."""
    create = EntityFactory.create_person if person else EntityFactory.create_artist
    with closing(world.graph()) as graph:
        for identifier, name in found:
            entity = create(name, id=f"artist:{identifier}", mbid=identifier)
            graph.add_entity(entity, origin="manual")


def duet(world: World) -> None:
    """A track the library credits to two artists together: the credit has no ID."""
    both = f"{HERBIE}{SEP}{RON}"
    world.own_track(6, 1, "Duet", "The Pair", both, "")
    world.sync_library()


def test_a_credit_can_mean_somebody_the_graph_calls_a_person(world):
    known(world, (AIR, "The Pair"), person=True)
    duet(world)
    found = world.hear(play(10, title="Duet", artist="The Pair"))
    assert found.listens[f"artist:{AIR}"] == (1, 10, 10)


def test_a_credit_several_artists_bear_counts_for_nobody(world):
    known(world, (AIR, "The Pair"), (BETH, "The Pair"))
    duet(world)
    found = world.hear(play(10, title="Duet", artist="The Pair"))
    assert found.listens == {f"album:{VOYAGE}": (1, 10, 10)}
    assert found.not_placed == 0


def test_a_credit_without_id_means_the_artist_without_id_first(world):
    known(world, (AIR, "Local Band"))
    found = world.hear(play(10, **REHEARSAL))
    assert set(found.listens) == {"album:name:localbanddemo", "artist:name:localband"}


# What the library holds


def test_who_wrote_a_tune_of_the_library_is_not_owned_for_it(world):
    writer = EntityFactory.create_artist("Writer", id="artist:name:writer")
    with closing(world.graph()) as graph:
        graph.add_entity(writer, origin="beets")
        graph.add_relationship(
            make_relationship(
                f"album:{VOYAGE}",
                "artist:name:writer",
                RelationshipType.CONTRIBUTOR,
                "beets",
                role="composer",
            )
        )
    with world.manager.db.connection() as conn:
        owned = owned_ids(conn)
    assert "artist:name:writer" not in owned
    assert f"artist:{HERBIE}" in owned


def test_somebody_without_id_is_not_owned_because_a_namesake_with_one_is(world):
    with world.manager.db.connection() as conn:
        owned = owned_ids(conn)
    assert "artist:name:localband" in owned
    assert "artist:name:herbiehancock" not in owned


# Who describes an album


def described(world: World, origin: str, title: str, artist: str = "") -> None:
    data = GraphData()
    data.add_entity(
        EntityFactory.create_album(
            title, id=f"album:{SAFARI}", mbid=SAFARI, artist_credit=artist
        )
    )
    with closing(world.graph()) as graph:
        graph.replace_origin(origin, data)


@pytest.mark.parametrize("order", list(itertools.permutations(("n", "l", "m"))))
def test_a_noted_album_is_described_by_the_note_whoever_came_first(world, order):
    for step in order * 2:
        if step == "n":
            described(world, "note", "Moon Safari", "Air")
        elif step == "m":
            described(world, "musicbrainz", "Moon Safari (MB)")
        else:
            heard_as = "Moon Safari [Remastered] FLAC"
            world.write(world.hear(*plays(3, 10, MATCHED_SAFARI, heard_as)))
    with closing(world.graph()) as graph:
        album = graph.get_entity(f"album:{SAFARI}")
    assert (album.name, album.artist_credit) == ("Moon Safari", "Air")


def test_the_listens_and_the_services_describe_an_album_alike_in_any_order(world):
    described(world, "musicbrainz", "Moon Safari (MB)")
    world.write(world.hear(*plays(3, 10, MATCHED_SAFARI, "Moon Safari FLAC")))
    described(world, "musicbrainz", "Moon Safari (MB)")
    assert world.name_of(f"album:{SAFARI}") == "Moon Safari FLAC"


def test_the_library_does_not_describe_again_what_was_entered_by_hand(world):
    described(world, "manual", "By hand")
    world.write(world.hear(*plays(3, 10, MATCHED_SAFARI, "Moon Safari FLAC")))
    described(world, "beets", "Moon Safari")
    assert world.name_of(f"album:{SAFARI}") == "By hand"


@pytest.mark.parametrize("order", itertools.permutations(("beets", "note")))
@pytest.mark.parametrize("listened", [False, True])
def test_an_owned_album_is_described_by_beets_whoever_came_first(
    world, order, listened
):
    if listened:
        world.write(world.hear(*plays(3, 10, MATCHED_SAFARI, "Moon Safari FLAC")))
    for origin in order * 2:
        described(world, origin, f"Moon Safari ({origin})", "Air")
    assert world.name_of(f"album:{SAFARI}") == "Moon Safari (beets)"


ALBUM_SAY = ("beets", "note", "listenbrainz", "musicbrainz")


@pytest.mark.parametrize("strongest", range(len(ALBUM_SAY)))
def test_the_same_origin_describes_an_album_whatever_the_order(world, strongest):
    def says(origin: str, title: str) -> GraphData:
        data = GraphData()
        album, artist = f"album:{SAFARI}", f"artist:{AIR}"
        data.add_entity(EntityFactory.create_album(title, id=album, mbid=SAFARI))
        data.add_entity(EntityFactory.create_artist("Air", id=artist, mbid=AIR))
        kind = RelationshipType.PERFORMED_BY
        data.link(make_relationship(album, artist, kind, origin, "answer"))
        return data

    speaking = ALBUM_SAY[strongest:]
    with closing(world.graph()) as graph:
        for order in itertools.permutations(speaking):
            for origin in order:
                graph.replace_origin(origin, says(origin, f"by {origin}"))
            assert graph.get_entity(f"album:{SAFARI}").name == f"by {speaking[0]}"
            # A title corrected where it comes from is corrected here.
            graph.replace_origin(speaking[0], says(speaking[0], "Corrected"))
            assert graph.get_entity(f"album:{SAFARI}").name == "Corrected"
            for origin in order:
                graph.replace_origin(origin, GraphData())


# Who describes an artist


def says(origin: str, heard: bool = False, **details) -> GraphData:
    """What an origin says of Air: who speaks is told by the disambiguation."""
    data = GraphData()
    data.add_entity(
        EntityFactory.create_artist(
            "Air", id=f"artist:{AIR}", mbid=AIR, disambiguation=origin, **details
        )
    )
    if heard:
        data.heard[f"artist:{AIR}", ""] = False
    return data


def who_describes(world: World, order: tuple[tuple[str, bool], ...]) -> str:
    with closing(world.graph()) as graph:
        for origin, only_heard in order:
            graph.replace_origin(origin, says(origin, only_heard))
        return graph.get_entity(f"artist:{AIR}").disambiguation


ALL_SAY = ("manual", "musicbrainz", "beets", "note", "wikidata", "listenbrainz")


@pytest.mark.parametrize("strongest", range(len(ALL_SAY)))
def test_the_same_origin_describes_an_artist_whatever_the_order(world, strongest):
    speaking = [(origin, False) for origin in ALL_SAY[strongest:]]
    # Every order, or one in seven when they are hundreds.
    step = 7 if len(speaking) > 4 else 1
    for order in itertools.islice(itertools.permutations(speaking), 0, None, step):
        assert who_describes(world, order) == ALL_SAY[strongest]
        with closing(world.graph()) as graph:
            for origin, _ in order:
                graph.replace_origin(origin, GraphData())


@pytest.mark.parametrize("order", itertools.permutations(range(3)))
def test_an_answer_about_heard_music_gives_way_to_the_collection(world, order):
    speaking = (("musicbrainz", True), ("note", False), ("wikidata", True))
    assert who_describes(world, tuple(speaking[i] for i in order)) == "note"


@pytest.mark.parametrize("order", itertools.permutations(range(3)))
def test_of_what_is_only_heard_musicbrainz_describes(world, order):
    speaking = (("musicbrainz", True), ("listenbrainz", True), ("wikidata", True))
    assert who_describes(world, tuple(speaking[i] for i in order)) == "musicbrainz"


def test_a_better_answer_reaches_an_artist_a_note_names(world):
    with closing(world.graph()) as graph:
        graph.replace_origin("musicbrainz", says("musicbrainz"))
        graph.replace_origin("note", says("note"))
        graph.replace_origin("musicbrainz", says("musicbrainz", country="FR"))
        graph.replace_origin("note", says("note"))
        assert graph.get_entity(f"artist:{AIR}").country == "FR"


# What is of the collection


def test_the_definition_of_the_collection(world):
    def said(*names: str) -> GraphData:
        data = GraphData()
        for name in names:
            data.add_entity(EntityFactory.create_artist(name, id=f"artist:name:{name}"))
        first, last = (f"artist:name:{name}" for name in (names[0], names[-1]))
        kind = RelationshipType.MEMBER_OF
        data.link(make_relationship(first, last, kind, "musicbrainz", "answer"))
        return data

    answered = said("plain", "credited", "heard", "both")
    link = next(iter(answered.relationships))
    answered.name("artist:name:plain", "Ye", NameRank.REFERENCE)
    answered.heard = {
        ("artist:name:credited", ""): True,
        ("artist:name:heard", ""): False,
        ("artist:name:both", ""): False,
        ("artist:name:plain", "Ye"): False,
        (link, ""): False,
    }
    world.write(world.hear(*plays(3, 10, MATCHED_SAFARI, "Moon Safari")))
    with closing(world.graph()) as graph:
        graph.replace_origin("musicbrainz", answered)
        both = EntityFactory.create_artist("both", id="artist:name:both")
        graph.add_entity(both, origin="note")
        plain, credited = in_collection(graph.conn), in_collection(graph.conn, True)
        listened = graph.conn.execute(
            "SELECT id FROM relationships WHERE origin = 'listenbrainz'"
        ).fetchall()
    assert plain.held_by["artist:name:plain"] == {"musicbrainz"}
    assert plain.held_by["artist:name:both"] == {"note"}
    assert "beets" in plain.held_by[f"album:{VOYAGE}"]
    for entity in ("artist:name:credited", "artist:name:heard", f"artist:{AIR}"):
        assert entity not in plain
    assert "artist:name:credited" in credited and "artist:name:heard" not in credited
    assert plain.heard_links == {link, listened[0][0]}
    assert plain.heard_names == {("artist:name:plain", "Ye", "musicbrainz")}


def test_what_was_weighed_stands_until_the_library_or_the_graph_says_otherwise(world):
    heard_as = match(SAFARI, (AIR, "Air"), recording=mbid(24))
    tune = {"title": "La femme d'argent", "artist": "Air"}
    last = world.hear(*plays(3, 10, heard_as, "Moon Safari", **tune))
    counted = read_plays(world.store)

    def weighed_again() -> bool:
        """Whether the last weighing is given up. It must say the same as a new one."""
        nonlocal last
        found, new = (weigh(counted, world.manager.db, 3, x) for x in (last, None))
        assert found.listens == new.listens
        assert (albums(found), artists(found)) == (albums(new), artists(new))
        again, last = found is not last, found
        return again

    assert not weighed_again()
    # Another origin names the artist.
    with closing(world.graph()) as graph:
        air = EntityFactory.create_artist("Air (FR)", id=f"artist:{AIR}", mbid=AIR)
        graph.add_entity(air, "note")
    assert weighed_again()
    assert not weighed_again()
    # The album is bought, then one of its tracks, which is then linked to the listens.
    world.own_album(5, "Moon Safari", "Air", AIR, mbid(33))
    world.sync_library()
    assert weighed_again()
    world.own_track(6, 5, tune["title"], "Air", AIR, mbid(24))
    world.sync_library()
    match_listens(world.store, world.manager.db)
    assert weighed_again()
    assert f"album:{mbid(33)}" in last.listens
    assert not weighed_again()
