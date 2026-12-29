import dataclasses
import os
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path

import pytest

from linernodes.knowledge_graph.graph_db import (
    GraphData,
    KnowledgeGraphDB,
    NameRank,
    entity_id,
    make_relationship,
)
from linernodes.knowledge_graph.models import (
    EntityFactory,
    EntityType,
    RelationshipType,
)
from linernodes.knowledge_graph.note_people import (
    BLOCK,
    SOURCES,
    NotePeople,
    PeoplePlan,
    PersonChange,
)
from linernodes.knowledge_graph.note_writing import fits_every_device
from linernodes.knowledge_graph.notes import (
    ObsidianNotes,
    block_hash,
    parse_note,
    write_note,
)

from .test_note_credits import (
    World,
    album_note,
    answer,
    credit,
    digests,
    mbid,
    person,
    tune,
    without_block,
)

MEMBER_OF = RelationshipType.MEMBER_OF
TAUGHT_BY = RelationshipType.TAUGHT_BY
INFLUENCED_BY = RelationshipType.INFLUENCED_BY
PERFORMED_BY = RelationshipType.PERFORMED_BY

# Real identifiers: a note can only hold one of those in `mb_artistid`.
HERBIE = person("Herbie Hancock", mbid(101))
RON = person("Ron Carter", mbid(102))
TONY = person("Tony Williams", mbid(103))
MILES = person("Miles Davis", mbid(104))
BILL = person("Bill Evans", mbid(105))
VITTORIO = person("Vittorio Giannini", mbid(106))
WAYNE = person("Wayne Shorter", mbid(107))
QUINTET = person("Miles Davis Quintet", mbid(108))
HEADHUNTERS = person("The Headhunters", mbid(109))
OTHER_TONY = person("Tony Williams", mbid(110))

SEVERAL = "several artists bear this name"
EDITED = "edited by a human, left alone"
UNCLEAR = "unclear mb_artistid"
NOTHING = "nothing to say any more, block left as it is"

HERBIE_PAGE = """\
# in the collection

- [[Maiden Voyage (Blue Note, 1965)|Maiden Voyage]] (1965): piano, writer
- [[Head Hunters (Columbia, 1973)|Head Hunters]] (1973): Rhodes piano, clavinet, writer
- [[Sextant (Columbia, 1973)|Sextant]] (1973)"""


def person_note(body: str = "\nMy own words.   \n", *header: str) -> str:
    fields = "".join(f"{line}\n" for line in header or ("origin: human",))
    return f"---\nntype: person\n{fields}---\n{body}"


def plays(who: dict, *instruments: str) -> dict:
    return credit("instrument", who, *instruments)


def marked(block: str) -> str:
    """A block between its markers, as it stands in a note."""
    return (
        "%% ai:begin id=collection sources=musicbrainz,wikidata "
        f"hash={block_hash(block)} %%\n{block}\n%% ai:end %%\n"
    )


def created_note(who: dict, block: str) -> str:
    return (
        f"---\nntype: person\norigin: ai\nmb_artistid: {who['id']}\n---\n\n"
        f"{marked(block)}"
    )


class Shelf(World):
    """A vault with people notes too. Each album is noted and known to MusicBrainz."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.people = NotePeople(ObsidianNotes(self.dir), self.library)
        self.known: dict[int, dict] = {}

    def shelve(
        self,
        number: int,
        title: str,
        *tracks: list[dict],
        year: str = "",
        by: dict = HERBIE,
        name: str = "",
        relations: tuple[dict, ...] = (),
        extra: str = "",
    ) -> Path:
        """Note an album, and make MusicBrainz know it."""
        text = album_note(number, title, artist=by["name"], extra=extra)
        if year:
            text = text.replace("origin: human\n", f"origin: human\nyear: {year}\n", 1)
        self.record(number, title, *tracks, by=by, relations=relations)
        return self.note(name or title, text)

    def record(
        self,
        number: int,
        title: str,
        *tracks: list[dict],
        by: dict = HERBIE,
        relations: tuple[dict, ...] = (),
    ) -> None:
        """Make MusicBrainz know an album, without any note."""
        found = answer(number, title, *tracks, relations=relations)
        found["artist-credit"] = [{"name": by["name"], "artist": by}]
        self.known[number] = found
        self.musicbrainz(*self.known.values())

    def busy(self, who: dict, numbers: range, extra: str = "") -> None:
        """Put somebody at the bass of several albums, each by an artist of its own."""
        for number in numbers:
            self.shelve(
                number,
                f"N{number}",
                [plays(who, "bass")],
                by=person(f"Leader {number}", mbid(1000 + number)),
                year=str(1900 + number),
                extra=extra,
            )

    def crowd(self, *people: dict) -> None:
        """Bring people into the collection: they all play on one more album."""
        self.shelve(40, "Crowd", [plays(who, "bells") for who in people], by=MILES)

    def say(
        self,
        *links: tuple[dict | int, RelationshipType, dict | int],
        origin: str = "wikidata",
    ) -> None:
        """Replace what an origin says. An album is given by its number."""
        data = GraphData()

        def add(what: dict | int) -> str:
            if isinstance(what, int):
                identity = f"album:{mbid(what)}"
                return data.add_entity(
                    EntityFactory.create_album("An album", id=identity, mbid=mbid(what))
                )
            name, known_as = what["name"], what["id"]
            identity = entity_id(EntityType.ARTIST, name, known_as)
            return data.add_entity(
                EntityFactory.create_artist(name, id=identity, mbid=known_as)
            )

        for source, kind, target in links:
            data.link(make_relationship(add(source), add(target), kind, origin, "ref"))
        self.replace(origin, data)

    def replace(self, origin: str, data: GraphData) -> None:
        with closing(KnowledgeGraphDB(self.library.db_path)) as graph:
            graph.replace_origin(origin, data)

    def somebody(self, name: str, text: str = person_note()) -> Path:
        return self.note(name, text, kind="people")

    def page(self, name: str) -> str | None:
        """The block the people note `name` should hold."""
        return self.people.plan().blocks.get(f"people/{name}.md")

    def ties(self, name: str) -> list[str]:
        """The lines of a page that name no album."""
        page = self.page(name)
        assert page is not None
        return [line for line in page.splitlines()[2:] if line and line[:2] != "- "]

    def read(self, name: str) -> str:
        return (self.dir / f"people/{name}.md").read_bytes().decode()

    def write(self, **options: object) -> int:
        return self.people.apply(self.people.plan(**options))  # type: ignore[arg-type]

    def created(self, **options: object) -> list[str]:
        """The places of the notes that would be created."""
        plan = self.people.plan(create=True, **options)  # type: ignore[arg-type]
        return [change.place for change in plan.changes if change.created]


def places(plan: PeoplePlan) -> list[str]:
    return [change.place for change in plan.changes]


def bass_page(numbers: range) -> str:
    """What `busy` makes a page say."""
    lines = "\n".join(f"- [[N{n}]] ({1900 + n}): bass" for n in numbers)
    return f"# in the collection\n\n{lines}"


@pytest.fixture
def empty(tmp_path) -> Shelf:
    return Shelf(tmp_path)


@pytest.fixture
def world(empty) -> Shelf:
    empty.shelve(
        1,
        "Maiden Voyage",
        [
            plays(HERBIE, "piano"),
            plays(RON, "double bass"),
            tune(1, "Dolphin Dance", HERBIE),
        ],
        [plays(HERBIE, "piano"), plays(RON, "double bass")],
        year="1965",
        name="Maiden Voyage (Blue Note, 1965)",
    )
    empty.shelve(
        2,
        "Head Hunters",
        [
            plays(HERBIE, "clavinet"),
            plays(HERBIE, "Rhodes piano"),
            tune(2, "Chameleon", HERBIE),
        ],
        [plays(HERBIE, "Rhodes piano")],
        year="1973",
        name="Head Hunters (Columbia, 1973)",
    )
    empty.shelve(3, "Sextant", [], year="1973", name="Sextant (Columbia, 1973)")
    empty.somebody("Herbie Hancock")
    return empty


# The public surface


def test_the_names_other_modules_rely_on():
    assert (BLOCK, SOURCES) == ("collection", "musicbrainz,wikidata")
    assert [f.name for f in dataclasses.fields(PersonChange)] == [
        "place",
        "block",
        "text",
        "new",
        "created",
    ]
    assert [f.name for f in dataclasses.fields(PeoplePlan)] == [
        "changes",
        "same",
        "skipped",
        "blocks",
    ]


def test_a_change_says_all_there_is_to_know(world):
    plan = world.people.plan()
    assert plan.changes == [
        PersonChange(
            place="people/Herbie Hancock.md",
            block=HERBIE_PAGE,
            text=person_note("\nMy own words.   \n", "origin: mixed")
            + "\n"
            + marked(HERBIE_PAGE),
            new=True,
            created=False,
        )
    ]
    assert plan.blocks == {"people/Herbie Hancock.md": HERBIE_PAGE}
    assert (plan.same, plan.skipped) == (0, {})


# Whose note it is


def two_drummers(world: Shelf, first: int, second: int) -> None:
    """Two artists of one name, with an album count for each."""
    world.busy(TONY, range(50, 50 + first))
    world.busy(OTHER_TONY, range(60, 60 + second))


def test_the_identifier_in_the_header_decides_first(empty):
    # The credits link the name to the other one, who is on more albums.
    two_drummers(empty, 2, 1)
    empty.somebody("Tony Williams", person_note("", f"mb_artistid: {OTHER_TONY['id']}"))
    assert empty.page("Tony Williams") == bass_page(range(60, 61))


def test_the_identifier_finds_the_artist_whatever_the_name_of_the_note(world):
    world.somebody("The pianist", person_note("", f"mb_artistid: {HERBIE['id']}"))
    assert world.page("The pianist") == HERBIE_PAGE


def test_an_identifier_nobody_has_here_is_not_replaced_by_the_name(world):
    # The owner said who it is: the artist of that name is somebody else.
    world.somebody("Herbie Hancock", person_note("", f"mb_artistid: {mbid(999)}"))
    plan = world.people.plan()
    assert not plan.changes and not plan.blocks and not plan.skipped
    world.somebody("Herbie Hancock", person_note(""))
    assert world.page("Herbie Hancock") == HERBIE_PAGE


def test_the_identifier_of_an_album_is_nobody(world):
    world.somebody("Herbie Hancock", person_note("", f"mb_artistid: {mbid(1)}"))
    plan = world.people.plan()
    assert not plan.changes and not plan.blocks and not plan.skipped


@pytest.mark.parametrize(
    "field",
    [
        "mb_artistid: ",
        'mb_artistid: ""',
        "mb_artistid:\nalias: H",
        "mb_artistid:\n\n# a comment\nother name: H",
        '"mb_artistid":',
    ],
)
def test_an_empty_header_field_lets_the_name_decide(world, field):
    world.somebody("Herbie Hancock", person_note("", field))
    assert world.page("Herbie Hancock") == HERBIE_PAGE


@pytest.mark.parametrize(
    "field",
    [
        "mb_artistid: unknown",
        f"mb_artistid: {HERBIE['id'][:-1]}",
        f"mb_artistid: {HERBIE['id']} (to check)",
        f"mb_artistid: {HERBIE['id']} # to check",
        f"mb_artistid: https://musicbrainz.org/artist/{HERBIE['id']}",
        f"mb_artistid: [{HERBIE['id']}]",
        f"mb_artistid:\n  - {HERBIE['id']}",
        f"mb_artistid:\n- {HERBIE['id']}\n- {RON['id']}",
        f"mb_artistid:\n\n# which one?\n- {HERBIE['id']}",
        f"MB_ArtistID:\n  - {HERBIE['id']}",
        f"mb_artistid:\n  {HERBIE['id']}",
        f"mb_artistid:\nhttps://musicbrainz.org/artist/{HERBIE['id']}",
        f"mb_artistid:{HERBIE['id']}",
        f'"mb_artistid": {HERBIE["id"]}',
        f"mb_artistid: {HERBIE['id']}\nMB_ARTISTID: {RON['id']}",
    ],
)
def test_a_header_field_that_is_not_one_identifier_is_told(world, field):
    # The owner meant somebody: the name of the note must not decide instead.
    path = world.somebody("Herbie Hancock", person_note("", field))
    before = path.read_bytes()
    plan = world.people.plan()
    assert not plan.changes and not plan.blocks
    assert plan.skipped == {UNCLEAR: ["people/Herbie Hancock.md"]}
    assert world.people.apply(plan) == 0
    assert path.read_bytes() == before


@pytest.mark.parametrize("key", ["mb_artistid", "MB_ARTISTID", "Mb_ArtistId"])
@pytest.mark.parametrize("in_graph", [str.lower, str.upper])
@pytest.mark.parametrize("in_note", [str.lower, str.upper])
def test_neither_the_case_of_the_field_nor_that_of_the_identifier_counts(
    world, key, in_graph, in_note
):
    identity = mbid(0xABCDEF)
    world.say((HERBIE, INFLUENCED_BY, person("Bill Evans", in_graph(identity))))
    world.somebody("The pianist", person_note("", f"{key}: {in_note(identity)}"))
    assert world.page("The pianist") == (
        "# in the collection\n\nInfluenced [[Herbie Hancock]]."
    )


def nameless(name: str) -> dict:
    """Somebody the graph knows by name only."""
    return {"id": None, "name": name}


def test_an_artist_without_identifier_owns_the_note_of_that_name(world):
    world.say((HERBIE, INFLUENCED_BY, nameless("Tony Williams")))
    world.somebody("Tony Williams")
    assert world.page("Tony Williams") == (
        "# in the collection\n\nInfluenced [[Herbie Hancock]]."
    )


def test_an_artist_without_identifier_is_no_second_bearer_of_a_name(world):
    world.crowd(RON)
    world.say(
        (HERBIE, INFLUENCED_BY, nameless("Tony Williams")),
        (RON, INFLUENCED_BY, TONY),
    )
    world.somebody("Tony Williams")
    plan = world.people.plan()
    assert plan.skipped == {}
    assert plan.blocks["people/Tony Williams.md"] == (
        "# in the collection\n\nInfluenced [[Ron Carter]]."
    )


def test_a_person_of_the_graph_is_an_artist_too(world):
    data = GraphData()
    bill = data.add_entity(
        EntityFactory.create_person(
            "Bill Evans", id=f"artist:{BILL['id']}", mbid=BILL["id"]
        )
    )
    herbie = data.add_entity(
        EntityFactory.create_artist(
            "Herbie Hancock", id=f"artist:{HERBIE['id']}", mbid=HERBIE["id"]
        )
    )
    data.link(make_relationship(herbie, bill, INFLUENCED_BY, "wikidata", "ref"))
    world.replace("wikidata", data)
    world.somebody("Bill Evans")
    page = "# in the collection\n\nInfluenced [[Herbie Hancock]]."
    assert world.page("Bill Evans") == page
    world.somebody("Bill Evans", person_note("", f"mb_artistid: {BILL['id']}"))
    assert world.page("Bill Evans") == page


def test_an_identifier_in_the_body_does_not_count(world):
    world.somebody("Herbie Hancock", person_note(f"mb_artistid:: {RON['id']}\n"))
    assert world.page("Herbie Hancock") == HERBIE_PAGE


@pytest.mark.parametrize(("first", "second"), [(1, 2), (2, 1), (2, 2)])
def test_a_note_several_artists_could_own_gets_no_block(empty, first, second):
    # Also when the credits link one of them: a number of albums never chooses.
    two_drummers(empty, first, second)
    empty.somebody("Tony Williams")
    plan = empty.people.plan()
    assert not plan.changes and not plan.blocks
    assert plan.skipped == {SEVERAL: ["people/Tony Williams.md"]}


def test_several_artists_away_from_the_noted_albums_are_told_apart_too(world):
    world.say((HERBIE, INFLUENCED_BY, TONY), (HERBIE, INFLUENCED_BY, OTHER_TONY))
    world.somebody("Tony Williams")
    plan = world.people.plan()
    assert "people/Tony Williams.md" not in plan.blocks
    assert plan.skipped == {SEVERAL: ["people/Tony Williams.md"]}


@pytest.mark.parametrize(
    "name", ["Frédéric Chopin", "frederic chopin", "Frederic-Chopin"]
)
def test_the_only_artist_of_that_name_owns_the_note_however_it_is_written(world, name):
    # On no noted album: the credits do not link them, only their name leads to them.
    world.say((HERBIE, INFLUENCED_BY, person("Frédéric Chopin", mbid(120))))
    world.somebody(name)
    assert world.page(name) == "# in the collection\n\nInfluenced [[Herbie Hancock]]."


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("Midori Takada", True),  # the sort name turned around
        ("Takada Midori san", True),  # what the library usually says
        ("Midori", False),  # how one record credited them
        ("高田みどり", False),  # their name in another script
    ],
)
def test_an_artist_is_found_by_their_usual_names_only(world, name, found):
    midori = person("Midori Takada", mbid(121))
    data = GraphData()
    ends = [
        data.add_entity(
            EntityFactory.create_artist(
                who["name"], id=f"artist:{who['id']}", mbid=who["id"]
            )
        )
        for who in (HERBIE, midori)
    ]
    data.link(make_relationship(ends[0], ends[1], INFLUENCED_BY, "wikidata", "ref"))
    data.name(ends[1], "高田みどり", NameRank.ALSO)
    data.name(ends[1], "Midori Takada", NameRank.DERIVED)
    data.name(ends[1], "Takada Midori san", NameRank.LIBRARY)
    data.name(ends[1], "Midori", NameRank.ALSO)
    world.replace("wikidata", data)
    world.somebody(name)
    assert (world.page(name) is not None) is found


def test_an_album_named_after_its_artist_is_not_another_artist(empty):
    # The album note bears the name too, so the credits link nobody.
    report = person("Weather Report", mbid(122))
    empty.shelve(4, "Weather Report", [plays(report, "synthesizer")], by=report)
    empty.somebody("Weather Report")
    plan = empty.people.plan()
    assert plan.blocks == {
        "people/Weather Report.md": (
            "# in the collection\n\n- [[Weather Report]]: synthesizer"
        )
    }
    assert plan.skipped == {}


def name_a_label(world: Shelf, name: str) -> None:
    data = GraphData()
    identity = entity_id(EntityType.LABEL, name)
    data.add_entity(EntityFactory.create_label(name, id=identity))
    world.replace("manual", data)


@pytest.mark.parametrize("name", ["Blue Note", "Chameleon", "Head Hunters"])
def test_a_label_a_tune_or_an_album_of_that_name_is_nobody(world, name):
    name_a_label(world, "Blue Note")
    world.somebody(name)
    plan = world.people.plan()
    assert places(plan) == ["people/Herbie Hancock.md"]
    assert plan.skipped == {}


def test_only_artists_make_a_name_ambiguous(world):
    # A label and a tune are called that too.
    name_a_label(world, "Chameleon")
    world.say((HERBIE, INFLUENCED_BY, person("Chameleon", mbid(129))))
    world.somebody("Chameleon")
    assert world.page("Chameleon") == (
        "# in the collection\n\nInfluenced [[Herbie Hancock]]."
    )


def test_a_note_nobody_owns_is_not_concerned(world):
    world.somebody("My neighbour")
    plan = world.people.plan()
    assert places(plan) == ["people/Herbie Hancock.md"]
    assert plan.skipped == {}


def test_two_notes_of_one_artist_both_get_the_block(world):
    world.somebody("The pianist", person_note("", f"mb_artistid: {HERBIE['id']}"))
    assert world.people.plan().blocks == {
        "people/Herbie Hancock.md": HERBIE_PAGE,
        "people/The pianist.md": HERBIE_PAGE,
    }


def test_the_header_makes_a_people_note_and_not_the_folder(world):
    (world.dir / "people/Herbie Hancock.md").unlink()
    world.note("Herbie Hancock", person_note(), kind="pianists")
    world.somebody("Ron Carter", "---\nntype: place\n---\n")
    plan = world.people.plan()
    assert places(plan) == ["pianists/Herbie Hancock.md"]
    assert plan.skipped == {}


# What the block says: albums


def test_the_albums_of_an_artist_with_what_they_do_on_each(world):
    assert world.page("Herbie Hancock") == HERBIE_PAGE


def one_album(world: Shelf, *tracks: list[dict], relations=(), by=MILES) -> list[str]:
    """What Herbie's page says when this album is the only one."""
    world.somebody("Herbie Hancock")
    world.shelve(4, "Four", *tracks, relations=relations, by=by)
    page = world.page("Herbie Hancock")
    return page.splitlines()[2:] if page else []


def test_roles_come_by_number_of_tracks_then_by_alphabet_without_track_numbers(empty):
    assert one_album(
        empty,
        [plays(HERBIE, "piano"), plays(HERBIE, "organ"), plays(HERBIE, "celesta")],
        [plays(HERBIE, "piano")],
        [],
    ) == ["- [[Four]]: piano, celesta, organ"]


def test_roles_are_worded_as_in_the_album_notes(empty):
    assert one_album(
        empty,
        [
            plays(HERBIE, "piano"),
            plays(HERBIE, "trumpet", "guest"),
            credit("arranger", HERBIE, "co"),
            credit("conductor", HERBIE),
            credit("vocal", HERBIE),
        ],
    ) == ["- [[Four]]: co-arranger, conductor, piano, guest trumpet, vocals"]


def test_roles_on_as_many_tracks_come_in_the_order_of_the_album_notes(empty):
    empty.somebody("Herbie Hancock")
    empty.shelve(
        4,
        "Four",
        [
            plays(HERBIE, "trumpet", "guest"),
            plays(HERBIE, "clavinet"),
            plays(HERBIE, "piano"),
            plays(HERBIE, "Rhodes piano"),
        ],
    )
    roles = "Rhodes piano, clavinet, piano, guest trumpet"
    assert empty.block("Four") == f"# credits\n\n- [[Herbie Hancock]]: {roles}"
    assert empty.page("Herbie Hancock") == (
        f"# in the collection\n\n- [[Four]]: {roles}"
    )


@pytest.mark.parametrize("kind", ["arranger", "conductor"])
def test_arranging_or_conducting_is_being_on_the_album(empty, kind):
    assert one_album(empty, [credit(kind, HERBIE)]) == [f"- [[Four]]: {kind}"]


def test_a_writer_of_a_tune_who_does_not_play_is_on_the_album(empty):
    assert one_album(empty, [tune(1, "Tune", HERBIE)]) == ["- [[Four]]: writer"]


def test_a_writer_credited_on_the_record_itself_counts(empty):
    assert one_album(empty, [], relations=(credit("lyricist", HERBIE),)) == [
        "- [[Four]]: writer"
    ]


def test_writer_is_said_once_and_last(empty):
    assert one_album(
        empty,
        [tune(1, "Tune", HERBIE), tune(2, "Other", HERBIE), plays(HERBIE, "zither")],
        [tune(3, "Third", HERBIE)],
        relations=(credit("composer", HERBIE), credit("lyricist", HERBIE)),
    ) == ["- [[Four]]: zither, writer"]


def test_production_and_pictures_are_not_said(empty):
    others = (
        credit("producer", HERBIE),
        credit("mix", HERBIE),
        credit("photography", HERBIE),
    )
    assert one_album(empty, [plays(HERBIE, "piano")], relations=others) == [
        "- [[Four]]: piano"
    ]


def test_the_artist_of_an_album_they_only_produced_has_no_role(empty):
    made = (credit("producer", HERBIE),)
    assert one_album(empty, [], relations=made, by=HERBIE) == ["- [[Four]]"]


def test_who_only_produces_is_not_on_the_album(empty):
    made = (credit("producer", HERBIE), credit("design", HERBIE))
    assert one_album(empty, [], relations=made) == []
    plan = empty.people.plan()
    assert not plan.changes and not plan.blocks and not plan.skipped
    assert one_album(empty, [plays(HERBIE, "piano")]) == ["- [[Four]]: piano"]


def test_an_album_without_note_is_not_listed(world):
    world.record(4, "Thrust", [plays(HERBIE, "piano")])
    assert world.page("Herbie Hancock") == HERBIE_PAGE


def test_an_album_note_that_cannot_be_read_is_not_listed(world):
    path = world.dir / "albums/Sextant (Columbia, 1973).md"
    path.write_text(path.read_text() + "%% ai:begin id=x sources=y hash=00 %%\n")
    plan = world.people.plan()
    assert plan.blocks["people/Herbie Hancock.md"] == HERBIE_PAGE.rsplit("\n", 1)[0]
    # It is no people note: `notes credits` is the one to report it.
    assert plan.skipped == {}


def test_albums_come_by_year_then_title_then_note_and_undated_ones_last(empty):
    empty.somebody("Herbie Hancock")
    for number, (title, year, name) in enumerate(
        [
            ("Alpha", "", "a1"),
            ("Beta", "1970", "b2"),
            ("Beta", "1970", "b1"),
            ("Alpha", "1970", "z"),
            ("Zeta", "1960", "c"),
            ("Aleph", "", "z2"),
        ],
        start=1,
    ):
        empty.shelve(number, title, [], year=year, name=name)
    assert empty.page("Herbie Hancock") == (
        "# in the collection\n\n"
        "- [[c|Zeta]] (1960)\n"
        "- [[z|Alpha]] (1970)\n"
        "- [[b1|Beta]] (1970)\n"
        "- [[b2|Beta]] (1970)\n"
        "- [[z2|Aleph]]\n"
        "- [[a1|Alpha]]"
    )


def test_an_album_without_title_is_ordered_by_the_name_shown(empty):
    empty.somebody("Herbie Hancock")
    empty.shelve(1, "Gamma", [], year="1970", name="a")
    untitled = empty.shelve(2, "Beta", [], year="1970")
    untitled.write_text(untitled.read_text().replace("title: Beta\n", ""))
    empty.shelve(3, "Alpha", [], year="1970", name="c")
    page = empty.page("Herbie Hancock")
    assert page is not None and page.splitlines()[2:] == [
        "- [[c|Alpha]] (1970)",
        "- [[Beta]] (1970)",
        "- [[a|Gamma]] (1970)",
    ]


@pytest.mark.parametrize(
    "ordered",
    [
        # (title, note), in the order of the page: neither case nor accents count,
        [("alpha", "4"), ("Beta", "3"), ("Écho", "2"), ("Zeta", "1")],
        # nor spaces and punctuation, as when step 2b compares names,
        [("Ab", "3"), ("A.C.", "2"), ("A d", "1")],
        # then what is written decides, before the name of the note,
        [("ALPHA", "3"), ("Alpha", "2"), ("alpha", "1")],
        # and names of notes are compared in the same way.
        [("Same", "a"), ("Same", "B"), ("Same", "É"), ("Same", "f")],
        [("Same", "Note"), ("Same", "note"), ("Same", "nóte")],
        # A title that no link can show still gives the note its place.
        [("Beta", "2"), ("Zeta [live]", "1")],
    ],
)
def test_titles_and_names_are_ordered_without_case_nor_accents(empty, ordered):
    empty.somebody("Herbie Hancock")
    for number, (title, name) in enumerate(reversed(ordered), start=1):
        empty.shelve(number, title, [], year="1970", name=name)
    page = empty.page("Herbie Hancock")
    assert page is not None and page.splitlines()[2:] == [
        f"- [[{name}]] (1970)" if "[" in title else f"- [[{name}|{title}]] (1970)"
        for title, name in ordered
    ]


def test_an_album_without_title_is_ordered_without_case_nor_accents(empty):
    empty.somebody("Herbie Hancock")
    empty.shelve(1, "Zeta", [], name="1")
    untitled = empty.shelve(2, "Écho", [])
    untitled.write_text(untitled.read_text().replace("title: Écho\n", ""))
    empty.shelve(3, "alpha", [], name="3")
    assert empty.page("Herbie Hancock") == (
        "# in the collection\n\n- [[3|alpha]]\n- [[Écho]]\n- [[1|Zeta]]"
    )


def test_an_album_of_an_unknown_year_comes_last(empty):
    empty.somebody("Herbie Hancock")
    for number, (title, year) in enumerate(
        [("Alpha", "1000"), ("Beta", "0000"), ("Gamma", ""), ("Zeta", "1970")], start=1
    ):
        empty.shelve(number, title, [], year=year)
    assert empty.page("Herbie Hancock") == (
        "# in the collection\n\n- [[Zeta]] (1970)\n- [[Alpha]]\n- [[Beta]]\n- [[Gamma]]"
    )


def test_two_notes_of_one_album_give_two_lines(empty):
    empty.somebody("Herbie Hancock")
    for name in ("Four (reissue)", "Four"):
        empty.shelve(4, "Four", [plays(HERBIE, "piano")], year="1964", name=name)
    assert empty.page("Herbie Hancock") == (
        "# in the collection\n\n"
        "- [[Four]] (1964): piano\n"
        "- [[Four (reissue)|Four]] (1964): piano"
    )


@pytest.mark.parametrize(
    ("year", "said"),
    [
        ("1964", " (1964)"),
        ('"1964"', " (1964)"),
        ("0000", ""),
        ("1000", ""),  # what the owner writes for an unknown year
        ('"1000"', ""),
        ("1001", " (1001)"),
        ("64", ""),
        ("19645", ""),
        ("1964-03-01", ""),
        ("c. 1964", ""),
    ],
)
def test_only_a_year_of_four_digits_is_said(empty, year, said):
    empty.somebody("Herbie Hancock")
    empty.shelve(4, "Four", [plays(HERBIE, "piano")], year=year)
    assert empty.page("Herbie Hancock") == (
        f"# in the collection\n\n- [[Four]]{said}: piano"
    )


def test_title_and_year_are_those_of_the_header(empty):
    empty.somebody("Herbie Hancock")
    path = empty.shelve(
        4, "Four", [], name="4", extra="title:: Not this\nyear:: 1964\n"
    )
    path.write_text(path.read_text().replace("title: Four\n", ""))
    assert empty.page("Herbie Hancock") == "# in the collection\n\n- [[4]]"


@pytest.mark.parametrize(
    ("title", "link"),
    [
        ("Third", "[[Third]]"),  # nothing to add to the name of the note
        ("The Third", "[[Third|The Third]]"),
        # No link can show these.
        ("Third [live]", "[[Third]]"),
        ("Third]", "[[Third]]"),
        ("Third|3", "[[Third]]"),
        # Text from outside stays on its line and out of the marks of Obsidian.
        ("Per %% cent", "[[Third|Per % % cent]]"),
        ("One\ttwo", "[[Third|One two]]"),
        ("[[Somebody Else]]", "[[Third]]"),
        # The reader of the header stops at a line break, whatever its kind.
        ("Line\u2028Break", "[[Third|Line]]"),
    ],
)
def test_how_an_album_is_linked(empty, title, link):
    empty.somebody("Herbie Hancock")
    empty.shelve(3, title, [plays(HERBIE, "piano")], year="1970", name="Third")
    assert empty.page("Herbie Hancock") == (
        f"# in the collection\n\n- {link} (1970): piano"
    )
    empty.write()
    note = parse_note(Path("x.md"), empty.read("Herbie Hancock").encode())
    assert not note.problem and [block.id for block in note.blocks] == ["collection"]
    assert not empty.people.plan().changes


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("Per %% cent", "Per %% cent"),  # equal as written only
        ("One two", "One\ttwo"),  # equal once on one line only
    ],
)
def test_a_title_that_says_the_name_of_the_note_is_not_repeated(empty, name, title):
    empty.somebody("Herbie Hancock")
    empty.shelve(3, title, [], name=name)
    assert empty.page("Herbie Hancock") == f"# in the collection\n\n- [[{name}]]"


def test_a_rare_line_break_in_the_name_of_a_note_is_written_once(empty):
    empty.somebody("Herbie Hancock")
    empty.shelve(3, "Third", [], name="Line\u2028Break")
    assert empty.write() == 1
    before = digests(empty)
    plan = empty.people.plan()
    assert (plan.changes, plan.same, plan.skipped) == ([], 1, {})
    assert empty.people.apply(plan) == 0
    assert digests(empty) == before


def test_a_role_credited_twice_is_said_once(empty):
    assert one_album(
        empty, [plays(HERBIE, "trumpet", "guest"), plays(HERBIE, "guest trumpet")]
    ) == ["- [[Four]]: guest trumpet"]


@pytest.mark.parametrize("mark", ["[", "]", "|", "#", "^"])
def test_a_note_no_link_can_name_shows_its_title(empty, mark):
    empty.somebody("Herbie Hancock")
    empty.shelve(3, "Third", [plays(HERBIE, "piano")], year="1970", name=f"No{mark}1")
    assert empty.page("Herbie Hancock") == (
        "# in the collection\n\n- Third (1970): piano"
    )


def test_a_title_shown_as_plain_text_makes_no_link_of_its_own(empty):
    empty.somebody("Herbie Hancock")
    empty.shelve(3, "See [[Somebody]] %% x", [], name="No#1")
    assert empty.page("Herbie Hancock") == (
        "# in the collection\n\n- See [ [Somebody] ] % % x"
    )


def test_a_note_no_link_can_name_and_without_title_shows_its_name(empty):
    empty.somebody("Herbie Hancock")
    path = empty.shelve(3, "Third", [], name="No#1")
    path.write_text(path.read_text().replace("title: Third\n", ""))
    assert empty.page("Herbie Hancock") == "# in the collection\n\n- No#1"
    # A name is made harmless like any text.
    path.rename(path.with_name("No#1 %% x.md"))
    assert empty.page("Herbie Hancock") == "# in the collection\n\n- No#1 % % x"


# What the block says: ties


def test_every_kind_of_tie_in_both_directions_and_in_order(world):
    world.somebody("Bill Evans")
    world.crowd(RON, TONY, BILL, VITTORIO, WAYNE, QUINTET, HEADHUNTERS)
    world.say(
        (WAYNE, INFLUENCED_BY, HERBIE),
        (HERBIE, INFLUENCED_BY, BILL),
        (TONY, TAUGHT_BY, HERBIE),
        (HERBIE, TAUGHT_BY, VITTORIO),
        (RON, MEMBER_OF, HERBIE),
        (HERBIE, MEMBER_OF, HEADHUNTERS),
        (HERBIE, MEMBER_OF, QUINTET),
    )
    # Linked: a people note, or two noted albums. The others are on one album only.
    assert world.page("Herbie Hancock") == HERBIE_PAGE + (
        "\n\n"
        "Member of Miles Davis Quintet, The Headhunters.\n"
        "Members: [[Ron Carter]].\n"
        "Taught by Vittorio Giannini.\n"
        "Taught Tony Williams.\n"
        "Influenced by [[Bill Evans]].\n"
        "Influenced Wayne Shorter."
    )


def test_a_page_without_album_has_one_blank_line_after_its_heading(world):
    world.say((HERBIE, TAUGHT_BY, VITTORIO))
    world.somebody("Vittorio Giannini")
    assert world.page("Vittorio Giannini") == (
        "# in the collection\n\nTaught [[Herbie Hancock]]."
    )


def test_the_note_of_a_band_names_its_members(world):
    world.crowd(RON)
    world.say((HERBIE, MEMBER_OF, QUINTET), (RON, MEMBER_OF, QUINTET))
    world.somebody("Miles Davis Quintet")
    assert world.page("Miles Davis Quintet") == (
        "# in the collection\n\nMembers: [[Herbie Hancock]], [[Ron Carter]]."
    )


def test_somebody_named_by_two_origins_is_said_once(world):
    world.crowd(BILL)
    world.say((HERBIE, INFLUENCED_BY, BILL))
    world.say((HERBIE, INFLUENCED_BY, BILL), origin="manual")
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]


def test_a_tie_counts_whatever_its_origin(world):
    world.crowd(BILL)
    world.say((HERBIE, INFLUENCED_BY, BILL), origin="manual")
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]


def test_other_links_between_artists_are_not_said(world):
    world.crowd(BILL)
    world.say(
        (HERBIE, RelationshipType.COLLABORATED_WITH, BILL),
        (HERBIE, RelationshipType.RELATED_TO, BILL),
    )
    assert world.page("Herbie Hancock") == HERBIE_PAGE


def test_somebody_the_owner_has_no_record_of_is_not_named(world):
    # Known to MusicBrainz as the artist of an album, but the owner does not have it.
    world.record(4, "Portraits", [plays(BILL, "piano")], by=BILL)
    world.say((HERBIE, INFLUENCED_BY, BILL), (HERBIE, MEMBER_OF, QUINTET))
    assert world.page("Herbie Hancock") == HERBIE_PAGE


def test_who_only_produced_a_noted_album_is_not_named(world):
    world.shelve(4, "Four", [], relations=(credit("producer", BILL),), by=MILES)
    world.say((HERBIE, INFLUENCED_BY, BILL))
    assert world.page("Herbie Hancock") == HERBIE_PAGE


def test_the_artist_of_a_noted_album_is_named_without_playing_on_it(world):
    world.shelve(4, "Four", [], by=BILL)
    world.say((HERBIE, INFLUENCED_BY, BILL))
    assert world.ties("Herbie Hancock") == ["Influenced by [[Bill Evans]]."]


def test_the_writer_of_a_noted_tune_is_named(world):
    world.shelve(4, "Four", [tune(9, "Tune", BILL)], by=MILES)
    world.say((HERBIE, INFLUENCED_BY, BILL))
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]


def test_the_artist_of_an_album_of_the_library_is_named_in_plain_text(world):
    # No noted album: the credits have no link for them.
    world.say((9, PERFORMED_BY, BILL), origin="beets")
    world.say((HERBIE, INFLUENCED_BY, BILL))
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]


def owned_influence(world: Shelf) -> None:
    """The library holds an album of Bill's, without a note: the credits say nothing."""
    world.say((9, PERFORMED_BY, BILL), origin="beets")
    world.say((HERBIE, INFLUENCED_BY, BILL))


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("Bill Evans", "[[Bill Evans]]"),
        ("bill evans", "[[bill evans|Bill Evans]]"),
        ("The pianist", "[[The pianist|Bill Evans]]"),
        ("Bill#1", "Bill Evans"),  # no link can name this note
    ],
)
def test_a_name_the_credits_do_not_link_leads_to_their_only_note(world, name, said):
    owned_influence(world)
    world.somebody(name, person_note("", f"mb_artistid: {BILL['id']}"))
    assert world.ties("Herbie Hancock") == [f"Influenced by {said}."]


@pytest.mark.parametrize("mark", ["[", "]", "|"])
def test_a_name_no_link_can_show_is_plain_text_despite_a_note(world, mark):
    odd = person(f"Bill {mark} Evans", BILL["id"])
    world.say((9, PERFORMED_BY, odd), origin="beets")
    world.say((HERBIE, INFLUENCED_BY, odd))
    world.somebody("The pianist", person_note("", f"mb_artistid: {BILL['id']}"))
    assert world.ties("Herbie Hancock") == [f"Influenced by Bill {mark} Evans."]


@pytest.mark.parametrize(
    "place",
    [
        "music/friends/The Pianíst.md",  # in the notes folder
        "The Pianíst.md",  # in the rest of the vault
        "music/friends/the pianíst.md",
        "THE PIANÍST.md",
        unicodedata.normalize("NFD", "The Pianíst.md"),
        "The Pianíst.MD",
    ],
)
def test_a_name_two_notes_bear_is_no_place_to_link(world, place):
    owned_influence(world)
    world.somebody("The Pianíst", person_note("", f"mb_artistid: {BILL['id']}"))
    linked = ["Influenced by [[The Pianíst|Bill Evans]]."]
    assert world.ties("Herbie Hancock") == linked
    other = world.vault / place
    other.parent.mkdir(exist_ok=True)
    other.write_text("---\nntype: place\n---\n")
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]
    other.unlink()
    assert world.ties("Herbie Hancock") == linked


def test_a_note_several_artists_could_own_is_no_place_to_link(world):
    owned_influence(world)
    world.somebody("Bill Evans")
    linked = ["Influenced by [[Bill Evans]]."]
    # The same name without identifier is not somebody else.
    world.say((9, PERFORMED_BY, nameless("Bill Evans")), origin="manual")
    assert world.ties("Herbie Hancock") == linked
    saxophonist = person("Bill Evans", mbid(111))
    world.say((8, PERFORMED_BY, saxophonist), origin="manual")
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]


def test_a_note_found_by_its_name_alone_is_a_place_to_link(world):
    owned_influence(world)
    world.somebody("Bill Evans")
    assert world.ties("Herbie Hancock") == ["Influenced by [[Bill Evans]]."]


def test_between_two_notes_of_one_artist_no_link_is_chosen(world):
    owned_influence(world)
    world.somebody("Bill Evans")
    world.somebody("The pianist", person_note("", f"mb_artistid: {BILL['id']}"))
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]
    # A note that was not asked for is still there.
    (change,) = world.people.plan(only="hancock").changes
    assert change.block.endswith("\n\nInfluenced by Bill Evans.")


def test_the_credits_choose_between_two_notes_of_one_artist(world):
    world.crowd(BILL)
    world.somebody("Bill Evans")
    world.somebody("The pianist", person_note("", f"mb_artistid: {BILL['id']}"))
    world.say((HERBIE, INFLUENCED_BY, BILL))
    assert world.ties("Herbie Hancock") == ["Influenced by [[Bill Evans]]."]


def test_somebody_on_one_noted_album_is_linked_to_a_note_of_another_name(world):
    # The credits write this name in plain text: nothing there leads to the note.
    world.crowd(TONY)
    world.somebody("The drummer", person_note("", f"mb_artistid: {TONY['id']}"))
    world.say((HERBIE, INFLUENCED_BY, TONY))
    assert "- Tony Williams: bells" in (world.block("Crowd") or "")
    assert world.ties("Herbie Hancock") == [
        "Influenced by [[The drummer|Tony Williams]]."
    ]


def test_of_two_artists_of_one_name_only_the_owner_of_the_note_is_linked(world):
    two_drummers(world, 2, 2)
    world.somebody("The drummer", person_note("", f"mb_artistid: {OTHER_TONY['id']}"))
    world.say((HERBIE, INFLUENCED_BY, OTHER_TONY), (HERBIE, INFLUENCED_BY, TONY))
    assert world.ties("Herbie Hancock") == [
        "Influenced by Tony Williams, [[The drummer|Tony Williams]]."
    ]


def test_a_note_nobody_owns_is_no_place_to_link(world):
    owned_influence(world)
    world.somebody("Bill Evans", person_note("", f"mb_artistid: {mbid(999)}"))
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]


def test_a_name_links_where_the_credits_link_it(world):
    part = person("Arvo Pärt", mbid(123))
    world.shelve(
        4, "Four", [plays(part, "piano")], by=MILES, extra="personnel:: [[Arvo Part]]\n"
    )
    world.say((HERBIE, INFLUENCED_BY, part))
    assert world.ties("Herbie Hancock") == ["Influenced by [[Arvo Part|Arvo Pärt]]."]


def test_names_come_by_alphabet_of_what_is_shown(world):
    # Neither the marks of a link nor the place it leads to count.
    abel, zoot = person("Abel", mbid(124)), person("Zoot", mbid(123))
    world.somebody("Abel")
    world.crowd(abel, zoot, BILL)
    world.say(*[(HERBIE, INFLUENCED_BY, who) for who in (zoot, BILL, abel)])
    assert world.ties("Herbie Hancock") == ["Influenced by [[Abel]], Bill Evans, Zoot."]


def test_names_are_ordered_without_case_nor_accents_then_as_written(world):
    ordered = ["abel", "Arvo Part", "Arvo Pärt", "Bill", "Élan", "van Dyke", "Zoot"]
    # The identifiers run the other way.
    crowd = [person(n, mbid(140 - i)) for i, n in enumerate(ordered)]
    world.crowd(*crowd)
    world.say(*[(HERBIE, INFLUENCED_BY, who) for who in crowd])
    assert world.ties("Herbie Hancock") == [f"Influenced by {', '.join(ordered)}."]


def test_two_artists_of_one_name_are_both_said_by_identifier(world):
    world.busy(TONY, range(50, 52))
    world.busy(OTHER_TONY, range(60, 61))
    world.say((HERBIE, INFLUENCED_BY, OTHER_TONY), (HERBIE, INFLUENCED_BY, TONY))
    assert world.ties("Herbie Hancock") == [
        "Influenced by [[Tony Williams]], Tony Williams."
    ]


def test_a_name_ending_with_a_full_stop_ends_the_sentence(world):
    junior = person("Sammy Davis Jr.", mbid(125))
    world.crowd(junior)
    world.say((HERBIE, INFLUENCED_BY, junior), (junior, TAUGHT_BY, HERBIE))
    assert world.ties("Herbie Hancock") == [
        "Taught Sammy Davis Jr.",
        "Influenced by Sammy Davis Jr.",
    ]


def test_a_linked_name_ending_with_a_full_stop_ends_the_sentence_too(world):
    quintet = person("V:S.O.P.", mbid(125))
    junior = person("Sammy Davis Jr.", mbid(126))
    linked = "personnel:: [[V_S.O.P.]]\n"
    world.shelve(4, "Four", [plays(quintet, "bells")], by=MILES, extra=linked)
    world.somebody("Sammy Davis Jr.")
    world.crowd(junior)
    world.say((HERBIE, MEMBER_OF, quintet), (HERBIE, INFLUENCED_BY, junior))
    assert world.ties("Herbie Hancock") == [
        "Member of [[V_S.O.P.|V:S.O.P.]]",
        "Influenced by [[Sammy Davis Jr.]]",
    ]


def test_a_name_from_outside_cannot_break_the_note(world):
    odd = person("Odd\u2028%% ai:end %% [[Ron Carter]]", mbid(126))
    world.crowd(odd)
    world.say((HERBIE, INFLUENCED_BY, odd))
    assert world.ties("Herbie Hancock") == [
        "Influenced by Odd % % ai:end % % [ [Ron Carter] ]."
    ]


def test_an_artist_with_neither_album_nor_tie_gets_no_block(world):
    world.say((BILL, INFLUENCED_BY, VITTORIO))
    world.somebody("Bill Evans")
    plan = world.people.plan()
    assert places(plan) == ["people/Herbie Hancock.md"]
    assert plan.skipped == {}


def test_the_order_the_graph_was_filled_in_does_not_count(world):
    world.crowd(BILL, WAYNE, TONY)
    ties = [(HERBIE, INFLUENCED_BY, who) for who in (BILL, WAYNE, TONY)]
    world.say(*ties)
    before = world.page("Herbie Hancock")
    assert before is not None and before.endswith(
        "\n\nInfluenced by Bill Evans, Tony Williams, Wayne Shorter."
    )
    for origin in ("musicbrainz", "wikidata"):
        world.replace(origin, GraphData())
    world.say(*reversed(ties))
    world.musicbrainz(*reversed(world.known.values()))
    assert world.page("Herbie Hancock") == before


# Where the block goes


@pytest.mark.parametrize(
    ("text", "gap"),
    [
        (person_note("\nMy own words.   \n", "alias: H"), "\n"),
        (person_note("No end of line", "alias: H"), "\n\n"),
        (person_note("", "alias: H"), "\n"),
        # A heading of the album notes means nothing here.
        (person_note("\n# notes\nMine.\n", "alias: H"), "\n"),
    ],
)
def test_the_block_goes_last_after_a_blank_line(world, text, gap):
    world.somebody("Herbie Hancock", text)
    assert world.write() == 1
    assert world.read("Herbie Hancock") == text + gap + marked(HERBIE_PAGE)


def test_an_updated_block_stays_where_it_is(world):
    world.write()
    path = world.dir / "people/Herbie Hancock.md"
    path.write_text(path.read_text() + "\nWritten below.\n")
    before = path.read_text()
    world.shelve(4, "Thrust", [], year="1974")
    assert world.write() == 1
    page = f"{HERBIE_PAGE}\n- [[Thrust]] (1974)"
    assert path.read_text() == before.replace(marked(HERBIE_PAGE), marked(page))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("origin: human", "origin: mixed"),
        ('origin: "human"', 'origin: "mixed"'),
        ("origin: ai", "origin: ai"),
        ("origin: import", "origin: import"),
        ("alias: human", "alias: human"),
    ],
)
def test_the_first_block_makes_a_human_note_mixed(world, before, after):
    body = "\norigin: human\n"
    world.somebody("Herbie Hancock", person_note(body, before))
    world.write()
    assert world.read("Herbie Hancock") == (
        person_note(body, after) + "\n" + marked(HERBIE_PAGE)
    )


def test_a_note_that_already_holds_another_block_keeps_both_and_its_origin(world):
    story = f"%% ai:begin id=story sources=x hash={block_hash('Born.')} %%\nBorn.\n%% ai:end %%\n"
    text = person_note("\n" + story)
    world.somebody("Herbie Hancock", text)
    world.write()
    assert world.read("Herbie Hancock") == text + "\n" + marked(HERBIE_PAGE)


def test_windows_line_ends_are_kept(world):
    text = person_note()
    path = world.somebody("Herbie Hancock", text.replace("\n", "\r\n"))
    world.write()
    wanted = text.replace("human", "mixed") + "\n" + marked(HERBIE_PAGE)
    assert path.read_bytes() == wanted.replace("\n", "\r\n").encode()
    assert not world.people.plan().changes


# Writing


def test_the_plan_writes_nothing(empty):
    empty.busy(RON, range(50, 55))
    before = digests(empty)
    assert places(empty.people.plan(create=True)) == ["people/Ron Carter.md"]
    assert digests(empty) == before
    assert not (empty.dir / "people").exists()


def test_human_text_stays_as_it_is(world):
    before = world.read("Herbie Hancock")
    assert world.write() == 1
    after = world.read("Herbie Hancock")
    assert after != before and without_block(after) == before


def test_a_second_run_writes_nothing(world):
    world.write()
    before = digests(world)
    plan = world.people.plan()
    assert (plan.changes, plan.same, plan.skipped) == ([], 1, {})
    # What is up to date can still be shown.
    assert plan.blocks == {"people/Herbie Hancock.md": HERBIE_PAGE}
    assert world.people.apply(plan) == 0
    assert digests(world) == before


def test_new_data_replaces_the_block(world):
    world.write()
    world.shelve(4, "Thrust", [], year="1974")
    (change,) = world.people.plan().changes
    assert (change.place, change.new, change.created) == (
        "people/Herbie Hancock.md",
        False,
        False,
    )
    world.write()
    assert world.read("Herbie Hancock") == (
        person_note("\nMy own words.   \n", "origin: mixed")
        + "\n"
        + marked(f"{HERBIE_PAGE}\n- [[Thrust]] (1974)")
    )


def test_a_block_the_owner_edited_is_theirs(world):
    world.write()
    path = world.dir / "people/Herbie Hancock.md"
    edited = path.read_text().replace(": piano, writer", ": piano, and how!")
    path.write_text(edited)
    world.shelve(4, "Thrust", [], year="1974")
    plan = world.people.plan()
    assert not plan.changes and plan.same == 0
    assert plan.skipped == {EDITED: ["people/Herbie Hancock.md"]}
    assert plan.blocks == {}
    assert world.people.apply(plan) == 0
    assert path.read_text() == edited


def test_an_edited_block_is_told_as_such_also_without_its_artist(world):
    world.write()
    path = world.dir / "people/Herbie Hancock.md"
    path.write_text(path.read_text().replace(": piano, writer", ": piano, and how!"))
    world.musicbrainz()
    assert world.people.plan().skipped == {EDITED: ["people/Herbie Hancock.md"]}


@pytest.mark.parametrize("field", ["alias: T", "mb_artistid: unknown"])
def test_an_edited_block_is_told_as_such_whoever_could_own_the_note(empty, field):
    empty.busy(TONY, range(50, 52))
    path = empty.somebody("Tony Williams")
    empty.write()
    edited = path.read_text().replace(": bass", ": drums")
    path.write_text(edited.replace("origin:", f"{field}\norigin:", 1))
    empty.busy(OTHER_TONY, range(60, 62))
    plan = empty.people.plan()
    assert not plan.changes and not plan.blocks
    assert plan.skipped == {EDITED: ["people/Tony Williams.md"]}


def test_a_block_with_nothing_to_say_any_more_stays(world):
    world.write()
    before = world.read("Herbie Hancock")
    for path in (world.dir / "albums").iterdir():
        path.unlink()
    plan = world.people.plan()
    assert not plan.changes and not plan.blocks and plan.same == 0
    assert plan.skipped == {NOTHING: ["people/Herbie Hancock.md"]}
    assert world.people.apply(plan) == 0
    assert world.read("Herbie Hancock") == before


def test_a_block_whose_artist_left_the_graph_stays_and_is_told(world):
    world.write()
    before = world.read("Herbie Hancock")
    world.musicbrainz()
    plan = world.people.plan()
    assert not plan.changes and not plan.blocks and plan.same == 0
    assert plan.skipped == {NOTHING: ["people/Herbie Hancock.md"]}
    world.people.apply(plan)
    assert world.read("Herbie Hancock") == before


def test_a_block_whose_note_became_nobodys_stays_and_is_told(world):
    world.write()
    path = world.dir / "people/Herbie Hancock.md"
    path.write_text(
        path.read_text().replace("origin:", f"mb_artistid: {mbid(999)}\norigin:", 1)
    )
    before = path.read_text()
    plan = world.people.plan()
    assert not plan.changes and not plan.blocks and plan.same == 0
    assert plan.skipped == {NOTHING: ["people/Herbie Hancock.md"]}
    world.people.apply(plan)
    assert path.read_text() == before


@pytest.mark.parametrize("albums", [1, 2, 3])
def test_a_block_several_artists_could_now_own_stays_and_is_told(empty, albums):
    empty.busy(TONY, range(50, 52))
    empty.somebody("Tony Williams")
    assert empty.write() == 1
    before = empty.read("Tony Williams")
    empty.busy(OTHER_TONY, range(60, 60 + albums))
    plan = empty.people.plan()
    assert not plan.changes and not plan.blocks and plan.same == 0
    assert plan.skipped == {SEVERAL: ["people/Tony Williams.md"]}
    empty.people.apply(plan)
    assert empty.read("Tony Williams") == before


def test_a_note_that_changed_since_it_was_read_is_skipped(world):
    other = world.somebody("Ron Carter")
    plan = world.people.plan()
    path = world.dir / "people/Herbie Hancock.md"
    path.write_text(path.read_text() + "A thought, just now.\n")
    changed = path.read_text()
    assert world.people.apply(plan) == 1
    assert path.read_text() == changed
    assert plan.skipped == {
        "not written": ["Herbie Hancock.md changed since it was read"]
    }
    assert "ai:begin" in other.read_text()


def test_a_note_deleted_since_it_was_read_does_not_come_back(world):
    plan = world.people.plan()
    path = world.dir / "people/Herbie Hancock.md"
    path.unlink()
    assert world.people.apply(plan) == 0
    assert not path.exists()
    assert plan.skipped == {
        "not written": ["Herbie Hancock.md changed since it was read"]
    }


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"No header at all.\n", "no header"),
        (person_note().encode() + b"\xff", "not valid UTF-8"),
        (
            person_note().encode()
            + b"%% ai:begin id=x sources=y hash=00 %%\nnever closed\n",
            "unclosed AI block at line 7",
        ),
    ],
)
def test_a_note_the_program_cannot_read_is_never_written(world, raw, reason):
    path = world.somebody("Herbie Hancock")
    path.write_bytes(raw)
    plan = world.people.plan(create=True, least=1)
    assert "people/Herbie Hancock.md" not in places(plan)
    assert "people/Herbie Hancock.md" not in plan.blocks
    assert plan.skipped == {"unreadable": [f"people/Herbie Hancock.md: {reason}"]}
    world.people.apply(plan)
    assert path.read_bytes() == raw


def test_an_unreadable_album_note_among_the_people_is_left_to_the_credits(world):
    text = album_note(9, "Odd") + "%% ai:begin id=x sources=y hash=00 %%\n"
    world.note("Odd", text, kind="people")
    assert world.people.plan().skipped == {}
    assert list(world.credits.plan().skipped) == ["unreadable"]


BAD = os.fsdecode(b"Ron Carter\xff.md")


@pytest.mark.parametrize("folder", ["people", "albums"])
def test_a_file_whose_name_is_no_text_stops_nothing(world, folder):
    world.crowd(RON)
    world.say((HERBIE, INFLUENCED_BY, RON))
    before = world.ties("Herbie Hancock")
    # Without title, the name of the album note would be what a page says.
    text = person_note("") if folder == "people" else album_note(1, "")
    path = world.dir / folder / BAD
    path.write_text(text)
    told = {"unreadable": [f"{folder}/Ron Carter\\xff.md: its name is not valid UTF-8"]}
    plan = world.people.plan(create=True, least=1)
    assert plan.skipped == (told if folder == "people" else {})
    assert world.ties("Herbie Hancock") == before
    assert world.people.apply(plan) == len(plan.changes) >= 1
    credits = world.credits.plan()
    assert credits.skipped == (told if folder == "albums" else {})
    assert world.credits.apply(credits) == len(credits.changes) >= 1
    assert path.read_text() == text


def test_a_folder_whose_name_is_no_text_stops_nothing(world):
    folder = world.dir / "people" / os.fsdecode(b"\xff")
    folder.mkdir()
    (folder / "Ron Carter.md").write_text(person_note())
    plan = world.people.plan()
    assert plan.skipped == {
        "unreadable": ["people/\\xff/Ron Carter.md: its name is not valid UTF-8"]
    }
    assert world.people.apply(plan) == 1


def test_a_note_whose_name_is_no_text_is_still_the_artists(world):
    owned_influence(world)
    path = world.dir / "people" / BAD
    path.write_text(person_note("", f"mb_artistid: {BILL['id']}"))
    # No link can name it.
    assert world.ties("Herbie Hancock") == ["Influenced by Bill Evans."]
    world.busy(BILL, range(50, 55))
    assert world.created() == []
    path.unlink()
    assert world.created() == ["people/Bill Evans.md"]


def test_a_symbolic_link_is_never_written(world):
    world.somebody("Ron Carter")
    path = world.dir / "people/Herbie Hancock.md"
    real = world.vault / "Elsewhere.txt"
    path.rename(real)
    path.symlink_to(real)
    before = real.read_bytes()
    plan = world.people.plan()
    assert places(plan) == ["people/Ron Carter.md"]
    assert list(plan.blocks) == ["people/Ron Carter.md"]
    assert plan.skipped == {
        "cannot be written": ["people/Herbie Hancock.md: symbolic link"]
    }
    assert world.people.apply(plan) == 1
    assert path.is_symlink() and real.read_bytes() == before


def test_a_note_that_became_a_symbolic_link_is_not_written(world):
    plan = world.people.plan()
    path = world.dir / "people/Herbie Hancock.md"
    real = world.vault / "Elsewhere.txt"
    path.rename(real)
    path.symlink_to(real)
    assert world.people.apply(plan) == 0
    assert path.is_symlink()
    assert plan.skipped == {"not written": ["Herbie Hancock.md: symbolic link"]}


def test_what_the_system_refuses_is_told_and_the_others_are_written(world):
    locked = world.note("Herbie Hancock", person_note(), kind="people/locked")
    (world.dir / "people/Herbie Hancock.md").unlink()
    world.somebody("Ron Carter")
    before = locked.read_bytes()
    plan = world.people.plan()
    blocks = dict(plan.blocks)
    assert places(plan) == ["people/Ron Carter.md", "people/locked/Herbie Hancock.md"]
    plan.changes.reverse()  # the refusal comes first
    locked.parent.chmod(0o500)
    try:
        assert world.people.apply(plan) == 1
    finally:
        locked.parent.chmod(0o700)
    assert "ai:begin" in world.read("Ron Carter")
    assert locked.read_bytes() == before
    (told,) = plan.skipped.pop("not written")
    assert "Permission denied" in told and not plan.skipped
    assert plan.blocks == blocks and len(blocks) == 2


@pytest.mark.parametrize("error", [OSError("refused"), ValueError("refused")])
def test_no_refusal_stops_a_command(world, monkeypatch, error):
    world.busy(RON, range(50, 55))
    world.busy(BILL, range(60, 65))
    world.somebody("Ron Carter")

    def refuse(path: Path, text: str, expected: bytes | None) -> None:
        if path.stem in ("Herbie Hancock", "Bill Evans", "N50"):
            raise error
        write_note(path, text, expected)

    monkeypatch.setattr("linernodes.knowledge_graph.note_writing.write_note", refuse)
    plan = world.people.plan(create=True)
    assert world.people.apply(plan) == len(plan.changes) - 2 == 1
    assert plan.skipped == {"not written": ["refused", "refused"]}
    credits = world.credits.plan()
    assert world.credits.apply(credits) == len(credits.changes) - 1 > 5
    assert credits.skipped == {"not written": ["refused"]}


def test_places_are_told_in_order(empty):
    # The order of paths is not that of their text: a space comes before a slash.
    folders = ["people/x y", "people/x"]
    for folder in folders:
        empty.note("Unclear", person_note("", "mb_artistid: ?"), kind=folder)
        empty.note("Ron", person_note("", f"mb_artistid: {RON['id']}"), kind=folder)
    empty.busy(RON, range(50, 55))
    empty.busy(BILL, range(60, 65))
    plan = empty.people.plan(create=True)
    ordered = ["people/Bill Evans.md", "people/x y/Ron.md", "people/x/Ron.md"]
    assert places(plan) == list(plan.blocks) == ordered
    assert plan.skipped == {
        UNCLEAR: ["people/x y/Unclear.md", "people/x/Unclear.md"],
    }


@pytest.mark.parametrize("folder", ["albums", "pianists"])
@pytest.mark.parametrize(
    "text",
    ["No header at all.\n", person_note("%% ai:begin id=x sources=y hash=00 %%\n")],
)
def test_only_the_people_folder_is_searched_for_unreadable_notes(world, folder, text):
    path = world.note("Ron Carter", text, kind=folder)
    plan = world.people.plan(create=True)
    assert places(plan) == ["people/Herbie Hancock.md"]
    assert plan.skipped == {}
    world.people.apply(plan)
    assert path.read_text() == text


def test_a_text_that_would_break_the_block_leaves_the_note_alone(world):
    # The name of an album note is the owner's text: here it holds what ends a block.
    world.shelve(4, "Odd", [plays(RON, "bass")], by=MILES, name="Odd %% ai:end %%")
    path = world.somebody("Ron Carter")
    before = path.read_bytes()
    plan = world.people.plan()
    assert places(plan) == ["people/Herbie Hancock.md"]
    assert plan.skipped == {
        "cannot be written": [
            "people/Ron Carter.md: the AI text or its label would break the block format"
        ]
    }
    assert plan.blocks == {"people/Herbie Hancock.md": HERBIE_PAGE}
    assert world.people.apply(plan) == 1
    assert path.read_bytes() == before


def test_conflict_copies_are_left_alone(world):
    copy = world.somebody("Herbie Hancock.sync-conflict-20261228-101010-ABCDEFG")
    before = copy.read_bytes()
    assert world.write() == 1
    assert copy.read_bytes() == before
    assert world.people.plan().skipped == {}


def test_only_the_notes_asked_for(world):
    world.somebody("Ron Carter")
    world.somebody("Tony Williams", "No header.")
    plan = world.people.plan(only="CARTER")
    assert places(plan) == ["people/Ron Carter.md"]
    assert list(plan.blocks) == ["people/Ron Carter.md"]
    assert plan.skipped == {}


@pytest.mark.parametrize("form", ["NFC", "NFD"])
@pytest.mark.parametrize("asked", ["PÄRT", "pärt"])
def test_neither_case_nor_unicode_form_counts_in_what_is_asked_for(empty, form, asked):
    asked = unicodedata.normalize("NFC" if form == "NFD" else "NFD", asked)
    part = person(unicodedata.normalize(form, "Arvo Pärt"), mbid(123))
    empty.busy(part, range(50, 55))
    assert len(empty.created(only=asked)) == 1
    empty.write(create=True)
    assert len(empty.people.plan(only=asked).blocks) == 1
    assert not empty.people.plan(only="part").blocks


def test_links_are_decided_with_the_whole_collection_whatever_is_asked_for(world):
    world.crowd(RON)
    world.somebody("Miles Davis Quintet")
    world.say((HERBIE, MEMBER_OF, QUINTET), (RON, MEMBER_OF, QUINTET))
    (change,) = world.people.plan(only="quintet").changes
    assert change.block == (
        "# in the collection\n\nMembers: [[Herbie Hancock]], [[Ron Carter]]."
    )


# New notes


def test_the_text_of_a_created_note(empty):
    empty.busy(RON, range(50, 55))
    page = bass_page(range(50, 55))
    plan = empty.people.plan(create=True)
    assert plan.changes == [
        PersonChange(
            place="people/Ron Carter.md",
            block=page,
            text=created_note(RON, page),
            new=True,
            created=True,
        )
    ]
    assert plan.blocks == {"people/Ron Carter.md": page}
    assert empty.people.apply(plan) == 1
    raw = (empty.dir / "people/Ron Carter.md").read_bytes()
    assert raw == created_note(RON, page).encode()


def test_nothing_is_created_without_being_asked(empty):
    empty.busy(RON, range(50, 55))
    before = digests(empty)
    plan = empty.people.plan()
    assert not plan.changes and not plan.blocks and not plan.skipped
    assert empty.people.apply(plan) == 0
    assert digests(empty) == before
    assert empty.created() == ["people/Ron Carter.md"]


def test_five_noted_albums_earn_a_note(empty):
    empty.busy(RON, range(50, 55))
    empty.busy(BILL, range(60, 64))
    assert empty.created() == ["people/Ron Carter.md"]


def test_the_number_of_albums_can_be_chosen(empty):
    empty.busy(RON, range(50, 53))
    empty.busy(BILL, range(60, 62))
    assert empty.created(least=3) == ["people/Ron Carter.md"]
    assert empty.created(least=4) == []


def test_leading_playing_and_writing_all_count(empty):
    empty.busy(RON, range(50, 53))
    empty.shelve(60, "Led", [], by=RON)
    assert empty.created() == []
    empty.shelve(61, "Written", [tune(1, "Tune", RON)], by=MILES)
    assert empty.created() == ["people/Ron Carter.md"]


def test_production_does_not_count(empty):
    empty.busy(RON, range(50, 54))
    empty.shelve(60, "Made", [], by=MILES, relations=(credit("producer", RON),))
    assert empty.created() == []
    empty.busy(RON, range(54, 55))
    assert empty.created() == ["people/Ron Carter.md"]


def test_an_album_without_note_does_not_count(empty):
    empty.busy(RON, range(50, 54))
    empty.record(60, "Unnoted", [plays(RON, "bass")], by=MILES)
    assert empty.created() == []
    empty.note("Unnoted", album_note(60, "Unnoted", artist="Miles Davis"))
    assert empty.created() == ["people/Ron Carter.md"]


def test_two_notes_of_one_album_count_once(empty):
    empty.busy(RON, range(50, 54))
    empty.note("N50 (reissue)", album_note(50, "N50", artist="Leader 50"))
    assert empty.created() == []
    empty.busy(RON, range(54, 55))
    assert empty.created() == ["people/Ron Carter.md"]


def test_no_note_for_names_the_credits_do_not_link(empty):
    # As many albums each: the credits link neither.
    two_drummers(empty, 5, 5)
    assert empty.credits.names_without_link() == ["Tony Williams (2 artists)"]
    assert empty.created() == []


@pytest.mark.parametrize(
    "name", ["Tony Williams", "TONY WILLIAMS", "Tóny Williams", "Tony-Williams"]
)
def test_no_note_when_somebody_else_on_a_noted_album_bears_the_name(empty, name):
    # The credits link the first one. With a note, they would see two artists there.
    empty.busy(TONY, range(50, 55))
    empty.busy(person(name, mbid(110)), range(60, 61))
    plan = empty.people.plan(create=True)
    assert not plan.changes and not plan.blocks and not plan.skipped
    # Without that album note, the other one is in no credits.
    (empty.dir / "albums/N60.md").unlink()
    (change,) = empty.people.plan(create=True).changes
    assert change.text == created_note(TONY, bass_page(range(50, 55)))


@pytest.mark.parametrize(
    ("rank", "created"),
    [
        (NameRank.LIBRARY, []),
        (NameRank.DERIVED, []),
        # How one record credited them may be a wrong tag.
        (NameRank.ALSO, ["people/Tony Williams.md"]),
    ],
)
def test_somebody_else_counts_under_each_of_their_usual_names(empty, rank, created):
    empty.busy(TONY, range(50, 55))
    other = person("Anthony Williams", mbid(110))
    empty.busy(other, range(60, 61))
    data = GraphData()
    identity = f"artist:{other['id']}"
    data.add_entity(
        EntityFactory.create_artist(other["name"], id=identity, mbid=other["id"])
    )
    data.name(identity, other["name"], NameRank.REFERENCE)
    data.name(identity, "Tony Williams", rank)
    empty.replace("manual", data)
    assert empty.created() == created


def test_somebody_else_who_only_produces_does_not_count(empty):
    empty.busy(TONY, range(50, 55))
    empty.shelve(60, "Made", [], by=MILES, relations=(credit("producer", OTHER_TONY),))
    assert empty.created() == ["people/Tony Williams.md"]


@pytest.mark.parametrize(
    "place",
    [f"Ron{mark} Carter" for mark in '[^\\/:*"<>?'] + [".Ron Carter"],
)
def test_no_note_under_a_name_no_file_or_link_can_hold(empty, place):
    # That is how the owner links them, so that is where the link goes.
    empty.busy(RON, range(50, 55), extra=f"**personnel**:: [[{place}]]\n")
    assert f"- [[{place}|Ron Carter]]: bass" in (empty.block("N50") or "")
    plan = empty.people.plan(create=True)
    assert not plan.changes and not plan.blocks and not plan.skipped
    empty.busy(RON, range(50, 55), extra="**personnel**:: [[Ron Carter]]\n")
    assert empty.created() == ["people/Ron Carter.md"]


@pytest.mark.parametrize(
    ("name", "fits"),
    [
        ("Ron\x07 Carter", False),
        ("Ron\x7f Carter", False),
        ("Ron Carter Jr.", False),
        ("CON", False),
        ("nul", False),
        ("Lpt9", False),
        ("Aux.1", False),  # Windows reads AUX there too
        ("Console", True),
        ("COM10", True),
        ("x" * 197, True),  # 200 bytes with the extension
        ("x" * 198, False),
        ("é" * 99, False),
    ],
)
def test_a_name_must_suit_every_device(empty, name, fits):
    empty.busy(person(name, mbid(123)), range(50, 55))
    plan = empty.people.plan(create=True)
    assert places(plan) == ([f"people/{name}.md"] if fits else [])
    assert plan.skipped == {}
    assert empty.people.apply(plan) == fits


@pytest.mark.parametrize(
    "name",
    ["", " ", " Ron", "Ron ", ".Ron", "Ron.", "\0", "a\nb", "a\u2028b", "\udcff"]
    + [f"COM{n}" for n in range(1, 10)]
    + [f"lpt{n}" for n in range(1, 10)]
    + ["con", "PRN", "Aux", "nUL"],
)
def test_names_no_new_note_can_bear(name):
    assert not fits_every_device(name)
    assert fits_every_device("Ron Carter")


def test_no_note_for_an_identifier_that_is_none(empty):
    empty.busy(person("Ron Carter", "not-an-identifier"), range(50, 55))
    assert empty.created() == []


def test_a_new_note_whose_text_would_break_its_block_is_not_created(empty):
    empty.busy(BILL, range(60, 65))
    empty.busy(RON, range(50, 54))
    empty.shelve(54, "Odd", [plays(RON, "bass")], by=MILES, name="Odd %% ai:end %%")
    plan = empty.people.plan(create=True)
    assert places(plan) == list(plan.blocks) == ["people/Bill Evans.md"]
    assert plan.skipped == {
        "cannot be written": [
            "people/Ron Carter.md: the AI text or its label would break the block format"
        ]
    }
    assert empty.people.apply(plan) == 1
    assert not (empty.dir / "people/Ron Carter.md").exists()


def test_the_note_bears_the_name_the_credits_link(empty):
    empty.busy(person('Richard "Pistol" Allen', mbid(127)), range(50, 55))
    part = person("Arvo Pärt", mbid(123))
    empty.busy(part, range(60, 65), extra="**personnel**:: [[Arvo Part]]\n")
    assert empty.created() == [
        "people/Arvo Part.md",
        "people/Richard _Pistol_ Allen.md",
    ]


def test_no_note_without_a_musicbrainz_id(empty):
    empty.busy(BILL, range(50, 55))
    unknown, known = {"id": None, "name": "Nameless"}, person("Named", mbid(128))
    empty.say(
        *[(n, PERFORMED_BY, who) for n in range(50, 55) for who in (unknown, known)],
        origin="manual",
    )
    assert empty.created() == ["people/Bill Evans.md", "people/Named.md"]


def test_no_second_note_for_an_artist_who_has_one_under_another_name(empty):
    empty.busy(RON, range(50, 55))
    empty.somebody("The bassist", person_note("", f"mb_artistid: {RON['id']}"))
    assert places(empty.people.plan(create=True)) == ["people/The bassist.md"]
    # Also when the notes asked for leave that one aside.
    assert places(empty.people.plan(only="ron", create=True)) == []


def test_no_second_note_for_an_artist_whose_note_is_malformed(empty):
    # Its header is readable: it says whose note it is.
    empty.busy(RON, range(50, 55))
    broken = "%% ai:begin id=x sources=y hash=00 %%\n"
    empty.somebody("The bassist", person_note(broken, f"mb_artistid: {RON['id']}"))
    plan = empty.people.plan(create=True)
    assert not plan.changes and not plan.blocks
    assert plan.skipped == {
        "unreadable": ["people/The bassist.md: unclosed AI block at line 5"]
    }


def test_no_note_where_the_note_of_somebody_else_is(empty):
    empty.busy(RON, range(50, 55))
    empty.crowd(TONY)
    note = empty.somebody("Ron Carter", person_note("", f"mb_artistid: {TONY['id']}"))
    assert empty.created() == []
    note.unlink()
    assert empty.created() == ["people/Ron Carter.md"]


def test_no_note_under_a_name_borne_in_another_folder_of_the_notes(empty):
    empty.busy(RON, range(50, 55))
    empty.crowd(TONY)
    text = person_note("", f"mb_artistid: {TONY['id']}")
    note = empty.note("Ron Carter", text, kind="friends")
    assert empty.created() == []
    note.unlink()
    assert empty.created() == ["people/Ron Carter.md"]


def test_no_note_under_a_name_that_differs_by_case_only(empty):
    # The owner's links say "Ron Carter": the link place is not the name of that note.
    empty.busy(RON, range(50, 55), extra="**personnel**:: [[Ron Carter]]\n")
    empty.crowd(TONY)
    note = empty.somebody("ron carter", person_note("", f"mb_artistid: {TONY['id']}"))
    assert empty.created() == []
    note.unlink()
    assert empty.created() == ["people/Ron Carter.md"]


@pytest.mark.parametrize("name", ["Ron Carter", "RON CARTER"])
def test_no_note_under_a_name_borne_elsewhere_in_the_vault(empty, name):
    empty.busy(RON, range(50, 55))
    note = empty.vault / f"{name}.md"
    note.write_text("A plumber I know.")
    assert empty.created() == []
    note.unlink()
    assert empty.created() == ["people/Ron Carter.md"]


# Every way a note can already bear the name "Arvo Pärt", from the vault.
SAME_NAME = [
    "music/people/ARVO PÄRT.md",
    "music/friends/arvo pärt.md",
    "Arvo Pärt.md",
    "Arvo Pärt.MD",
    "music/people/Arvo Pärt.Md",
    unicodedata.normalize("NFD", "Arvo Pärt.md"),
    unicodedata.normalize("NFD", "music/friends/ARVO PÄRT.md"),
]


@pytest.mark.parametrize("place", SAME_NAME)
def test_a_name_is_taken_whatever_its_case_and_unicode_form(empty, place):
    empty.busy(person("Arvo Pärt", mbid(123)), range(50, 55))
    assert empty.created() == ["people/Arvo Pärt.md"]
    other = empty.vault / place
    other.parent.mkdir(exist_ok=True)
    other.write_text("Mine.")
    assert empty.created() == []


@pytest.mark.parametrize("place", ["music/people/Arvo Pärt.md", *SAME_NAME])
def test_a_name_taken_since_the_plan_cancels_the_creation(empty, place):
    empty.busy(person("Arvo Pärt", mbid(123)), range(50, 55))
    empty.busy(BILL, range(60, 65))
    empty.busy(HERBIE, range(70, 71))
    empty.somebody("Herbie Hancock")
    plan = empty.people.plan(create=True)
    blocks = dict(plan.blocks)
    other = empty.vault / place
    other.parent.mkdir(exist_ok=True)
    other.write_text("Mine, just now.")
    before = set(digests(empty))
    assert empty.people.apply(plan) == 2
    assert plan.skipped == {"not written": ["Arvo Pärt.md already exists"]}
    assert set(digests(empty)) - before == {"music/people/Bill Evans.md"}
    assert other.read_text() == "Mine, just now."
    assert plan.blocks == blocks


def test_a_note_in_the_bin_of_obsidian_does_not_take_the_name(empty):
    empty.busy(RON, range(50, 55))
    (empty.vault / ".trash").mkdir()
    (empty.vault / ".trash/Ron Carter.md").write_text("Deleted.")
    assert empty.created() == ["people/Ron Carter.md"]


def test_a_created_note_is_not_created_twice(empty):
    empty.busy(RON, range(50, 55))
    empty.write(create=True)
    before = digests(empty)
    plan = empty.people.plan(create=True)
    assert (plan.changes, plan.same, plan.skipped) == ([], 1, {})
    assert empty.people.apply(plan) == 0
    assert digests(empty) == before


def test_a_created_note_is_updated_like_any_other(empty):
    empty.busy(RON, range(50, 55))
    empty.write(create=True)
    empty.busy(RON, range(55, 56))
    (change,) = empty.people.plan().changes
    assert (change.new, change.created) == (False, False)
    assert empty.write() == 1
    assert empty.read("Ron Carter") == created_note(RON, bass_page(range(50, 56)))


def test_a_created_note_the_owner_deleted_comes_back_only_when_asked(empty):
    empty.busy(RON, range(50, 55))
    empty.write(create=True)
    (empty.dir / "people/Ron Carter.md").unlink()
    assert empty.people.plan().changes == []
    assert empty.created() == ["people/Ron Carter.md"]


def test_a_note_that_appeared_meanwhile_is_never_overwritten(empty):
    empty.busy(RON, range(50, 55))
    empty.busy(BILL, range(60, 65))
    plan = empty.people.plan(create=True)
    path = empty.somebody("Ron Carter", "Mine, just now.")
    assert empty.people.apply(plan) == 1
    assert path.read_text() == "Mine, just now."
    assert plan.skipped == {"not written": ["Ron Carter.md already exists"]}
    assert empty.read("Bill Evans") == created_note(BILL, bass_page(range(60, 65)))


def test_the_notes_asked_for_hold_for_creations_too(empty):
    empty.busy(RON, range(50, 55))
    empty.busy(BILL, range(60, 65))
    assert empty.created(only="evans") == ["people/Bill Evans.md"]
    # It is the name of the note that counts, not that of the artist.
    part = person("Arvo Pärt", mbid(123))
    empty.busy(part, range(70, 75), extra="**personnel**:: [[Arvo Part]]\n")
    assert empty.created(only="part") == ["people/Arvo Part.md"]
    assert empty.created(only="pärt") == []


def test_blocks_and_creations_are_planned_together_by_place(empty):
    empty.busy(RON, range(50, 55))
    empty.busy(BILL, range(60, 65))
    empty.busy(HERBIE, range(70, 71))
    empty.somebody("Herbie Hancock")
    plan = empty.people.plan(create=True)
    assert [(c.place, c.created) for c in plan.changes] == [
        ("people/Bill Evans.md", True),
        ("people/Herbie Hancock.md", False),
        ("people/Ron Carter.md", True),
    ]
    assert empty.people.apply(plan) == 3


# What must stay as it was


def full_vault(world: Shelf) -> None:
    """Everything at once: blocks to write, notes to create, files that are none of ours."""
    world.busy(WAYNE, range(50, 55))
    world.busy(TONY, range(60, 65))
    world.busy(OTHER_TONY, range(70, 71))
    world.somebody("My neighbour")
    (world.vault / "Diary.md").write_text("secret")
    (world.vault / "people.canvas").write_text("{}")


def test_no_other_file_is_written_created_or_deleted(world):
    full_vault(world)
    before = digests(world)
    assert world.write(create=True) == 2
    after = digests(world)
    assert after.keys() - before.keys() == {"music/people/Wayne Shorter.md"}
    assert before.keys() - after.keys() == set()
    assert {place for place in before if after[place] != before[place]} == {
        "music/people/Herbie Hancock.md"
    }


def test_what_the_notes_tell_the_graph_does_not_change(world):
    full_vault(world)
    notes = ObsidianNotes(world.dir)

    def said() -> tuple[set[str], set[str]]:
        data = notes.graph_data(world.library)
        return set(data.entities), set(data.relationships)

    before = said()
    assert before[1]
    assert world.write(create=True) == 2
    assert said() == before


def test_the_album_notes_stay_up_to_date(world):
    full_vault(world)
    albums = world.apply()
    assert albums and world.credits.plan().same == albums
    assert world.write(create=True) == 2
    plan = world.credits.plan()
    assert (plan.changes, plan.same, plan.skipped) == ([], albums, {})


def test_no_album_note_nor_name_without_link_moves_when_everybody_gets_a_note(empty):
    # Two homonyms the credits tell apart, and two they do not.
    two_drummers(empty, 2, 1)
    for number, start in ((130, 70), (131, 80)):
        empty.busy(person("John Smith", mbid(number)), range(start, start + 2))
    empty.say(
        (TONY, INFLUENCED_BY, OTHER_TONY),
        (TONY, TAUGHT_BY, person("Leader 60", mbid(1060))),
    )
    albums = empty.apply()
    names = empty.credits.names_without_link()
    assert albums == 7 and names == ["John Smith (2 artists)"]

    leaders = [*range(50, 52), 60, *range(70, 72), *range(80, 82)]
    assert empty.created(least=1) == [f"people/Leader {n}.md" for n in leaders]
    assert empty.write(create=True, least=1) == 7

    plan = empty.credits.plan()
    assert (plan.changes, plan.same, plan.skipped) == ([], albums, {})
    assert empty.credits.names_without_link() == names
    again = empty.people.plan(create=True, least=1)
    assert (again.changes, again.same, again.skipped) == ([], 7, {})


def test_the_databases_are_only_read(world, isolated_home):
    full_vault(world)

    def state() -> tuple[list[str], set[str]]:
        with closing(sqlite3.connect(world.library.db_path)) as conn:
            content = list(conn.iterdump())
        # The journal of a database comes and goes with its readers.
        files = {
            str(path)
            for path in isolated_home.rglob("*")
            if not path.name.endswith(("-wal", "-shm"))
        }
        return content, files

    before = state()
    assert world.write(create=True) == 2
    assert state() == before
