import copy
import hashlib
from pathlib import Path

import pytest

from linernodes.backend.database.models import DatabaseManager
from linernodes.knowledge_graph.graph_db import (
    GraphData,
    KnowledgeGraphDB,
    make_relationship,
)
from linernodes.knowledge_graph.models import EntityFactory, RelationshipType
from linernodes.knowledge_graph.musicbrainz_credits import release_graph
from linernodes.knowledge_graph.note_credits import NoteCredits
from linernodes.knowledge_graph.notes import ObsidianNotes, block_hash, parse_note

from .test_credits import credit, person


def mbid(number: int) -> str:
    return f"{number:08x}-0000-4000-8000-000000000000"


def album_note(number: int, title: str, artist: str = "Leader", extra: str = "") -> str:
    return (
        f"---\nntype: album\ntitle: {title}\nalbumartist: {artist}\norigin: human\n"
        f"mb_albumid: {mbid(number)}\n---\n\n# data\n\n**artist**:: [[{artist}]]\n{extra}\n"
        "# tracklist\n\n+ 01 One\n\n# notes\nMy own words.   \n"
    )


def tune(number: int, title: str, *writers: dict) -> dict:
    return {
        "type": "performance",
        "target-type": "work",
        "attributes": [],
        "work": {
            "id": f"work{number}",
            "title": title,
            "relations": [credit("composer", writer) for writer in writers],
        },
    }


def answer(number: int, title: str, *tracks: list[dict], relations=(), artist="Leader"):
    return {
        "id": mbid(number),
        "title": title,
        "artist-credit": [{"name": artist, "artist": person(artist)}],
        "relations": list(relations),
        "media": [
            {
                "position": 1,
                "tracks": [
                    {"position": n, "recording": {"id": f"r{n}", "relations": found}}
                    for n, found in enumerate(tracks, 1)
                ],
            }
        ],
    }


RON, TONY, GUEST = person("Ron Carter"), person("Tony Williams"), person("Passer-by")
RUDY = person("Rudy van Gelder")
FIRST = answer(
    1,
    "First",
    [
        credit("instrument", RON, "double bass"),
        credit("instrument", TONY, "drums (drum set)"),
        credit("instrument", person("Leader"), "piano"),
        credit("instrument", person("Leader"), "celesta"),
        tune(1, "Shared Tune", person("Leader"), RON),
        credit("recording", RUDY),
    ],
    [
        credit("instrument", RON, "double bass"),
        credit("instrument", person("Leader"), "piano"),
        credit("vocal", GUEST, "lead vocals", "guest"),
        tune(2, "Only Here", person("Leader")),
        credit("recording", RUDY),
    ],
    relations=[
        credit("producer", person("Alfred Lion")),
        credit("producer", person("Leader"), "co"),
        credit("photography", person("Francis Wolff")),
    ],
)
SECOND = answer(
    2,
    "Second",
    [
        credit("instrument", RON, "electric bass guitar"),
        credit("instrument", TONY, "drums (drum set)"),
        tune(1, "Shared Tune", person("Leader"), RON),
        credit("recording", RUDY),
    ],
)
# The same album once MusicBrainz was corrected: Ron Carter plays the cello on it.
SECOND_CORRECTED = copy.deepcopy(SECOND)
SECOND_CORRECTED["media"][0]["tracks"][0]["recording"]["relations"][0] = credit(
    "instrument", RON, "cello"
)
FIRST_BLOCK = """\
# credits

- [[Leader]]: piano, celesta (1)
- [[Ron Carter]]: double bass
- Passer-by: guest lead vocals (2)
- [[Tony Williams]]: drums (drum set) (1)

Written by [[Leader]], [[Ron Carter]].
Producer: Alfred Lion. Co-producer: Leader. Recording engineer: Rudy van Gelder.
Also played on other albums here: [[Shared Tune]]."""


class World:
    """A vault of album notes and the graph MusicBrainz filled."""

    def __init__(self, folder: Path) -> None:
        (folder / "vault/.obsidian").mkdir(parents=True)
        self.vault = folder / "vault"
        self.dir = self.vault / "music"
        self.library = DatabaseManager().db
        self.answers: list[dict] = []
        self.credits = NoteCredits(ObsidianNotes(self.dir), self.library)

    def note(self, name: str, text: str, kind: str = "albums") -> Path:
        path = self.dir / kind / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def musicbrainz(self, *answers: dict) -> None:
        """Replace what MusicBrainz said."""
        self.answers = list(answers)
        data = GraphData()
        for found in self.answers:
            release_graph(found["id"], found, data)
        graph = KnowledgeGraphDB(self.library.db_path)
        graph.replace_origin("musicbrainz", data)
        graph.close()

    def block(self, name: str) -> str | None:
        """The block the note `name` should hold."""
        return self.credits.plan().blocks.get(f"albums/{name}.md")

    def written(self, name: str) -> str:
        return (self.dir / f"albums/{name}.md").read_text()

    def apply(self) -> int:
        return self.credits.apply(self.credits.plan())


@pytest.fixture
def world(tmp_path) -> World:
    found = World(tmp_path)
    found.note("First", album_note(1, "First"))
    found.note("Second", album_note(2, "Second"))
    found.musicbrainz(FIRST, SECOND)
    return found


def without_block(text: str) -> str:
    """A written note without its only generated block, as the owner left it."""
    note = parse_note(Path("x.md"), text.encode())
    (block,) = note.blocks
    lines = text.split("\n")
    del lines[block.start : block.end + 2]
    return "\n".join(lines).replace("origin: mixed", "origin: human")


def _sentence(text: str) -> str:
    return text if text.endswith(".") else f"{text}."


def digests(world: World) -> dict[str, str]:
    return {
        str(path.relative_to(world.vault)): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in sorted(world.vault.rglob("*"))
        if path.is_file()
    }


# What the block says


def test_who_plays_what_who_wrote_who_produced_and_what_is_shared(world):
    assert world.block("First") == FIRST_BLOCK


def test_the_block_of_a_short_album(world):
    assert world.block("Second") == (
        "# credits\n\n"
        "- [[Ron Carter]]: electric bass guitar\n"
        "- [[Tony Williams]]: drums (drum set)\n\n"
        "Written by [[Leader]], [[Ron Carter]].\n"
        "Recording engineer: Rudy van Gelder.\n"
        "Also played on other albums here: [[Shared Tune]]."
    )


def test_pictures_and_papers_stay_out_of_the_note(world):
    assert "Francis Wolff" not in world.block("First")


def test_an_album_without_credits_gets_no_block(world):
    world.note("Third", album_note(3, "Third"))
    world.musicbrainz(FIRST, SECOND, answer(3, "Third", []))
    assert world.block("Third") is None
    world.note("Unknown", album_note(9, "Unknown"))
    assert world.block("Unknown") is None


def test_track_numbers_are_gathered_and_discs_told_apart(world):
    sax = person("Sax")
    tracks = [
        [credit("instrument", sax, "saxophone")] if n != 4 else [] for n in range(1, 7)
    ]
    wide = answer(3, "Wide", *[t + [credit("instrument", RON, "bass")] for t in tracks])
    wide["media"].append(
        {
            "position": 2,
            "tracks": [
                {
                    "position": 1,
                    "recording": {
                        "id": "x",
                        "relations": [credit("instrument", sax, "flute")],
                    },
                }
            ],
        }
    )
    world.note("Wide", album_note(3, "Wide"))
    world.musicbrainz(FIRST, SECOND, wide)
    assert world.block("Wide").splitlines()[2:4] == [
        "- [[Ron Carter]]: bass (1.1–1.6)",
        "- Sax: saxophone (1.1–1.3, 1.5–1.6), flute (2.1)",
    ]


def test_a_role_on_some_tracks_says_which_even_when_nothing_else_is_credited(world):
    # Ten tracks, one credit: the album's own track list tells it is not the whole album.
    guest = [credit("instrument", GUEST, "harp")]
    world.note("Third", album_note(3, "Third"))
    world.musicbrainz(
        answer(3, "Third", *[guest if n == 3 else [] for n in range(1, 11)])
    )
    assert world.block("Third") == "# credits\n\n- Passer-by: harp (3)"


def test_the_artists_of_the_album_come_first(world):
    sideman = [credit("instrument", person("Aaron"), "drums")]
    leader = [credit("instrument", person("Leader"), "piano")]
    world.note("Third", album_note(3, "Third"))
    world.musicbrainz(answer(3, "Third", sideman + leader, sideman, sideman))
    assert world.block("Third").splitlines()[2:] == [
        "- [[Leader]]: piano (1)",
        "- Aaron: drums",
    ]


def test_a_tune_played_twice_on_an_album_is_named_once(world):
    world.note("Third", album_note(3, "Third"))
    shared = tune(1, "Shared Tune")
    world.musicbrainz(FIRST, SECOND, answer(3, "Third", [shared], [shared]))
    assert world.block("Third").endswith(
        "Also played on other albums here: [[Shared Tune]]."
    )
    # Two tunes of one title, both played elsewhere: the title is said once.
    world.note("Fourth", album_note(4, "Fourth"))
    other = tune(9, "Shared Tune")
    world.musicbrainz(
        FIRST,
        SECOND,
        answer(3, "Third", [shared], [other]),
        answer(4, "Fourth", [other]),
    )
    assert world.block("Third").endswith(
        "Also played on other albums here: Shared Tune."
    )


@pytest.mark.parametrize(
    ("name", "written"),
    [
        ("Line\u2028Break", "Line Break"),
        ("Form\x0cFeed\r\nReturn", "Form Feed Return"),
        ("Per %% cent", "Per % % cent"),
        (
            "Fake %% ai:begin id=x sources=y hash=00 %%",
            "Fake % % ai:begin id=x sources=y hash=00 % %",
        ),
        ("Fake %% ai:end %%", "Fake % % ai:end % %"),
        ("[[Somebody Else]]", "[ [Somebody Else] ]"),
    ],
)
def test_a_name_cannot_break_the_note(world, name, written):
    odd = person(name, "odd")
    world.note("Third", album_note(3, "Third"))
    world.musicbrainz(
        answer(
            3,
            "Third",
            [credit("instrument", odd, "drums"), tune(9, name, odd)],
            relations=[credit("producer", odd)],
        )
    )
    assert world.block("Third") == (
        f"# credits\n\n- {written}: drums\n\n"
        f"Written by {written}.\nProducer: {_sentence(written)}"
    )
    before = album_note(3, "Third")
    world.apply()
    note = parse_note(Path("Third.md"), world.written("Third").encode())
    assert not note.problem and [block.id for block in note.blocks] == ["credits"]
    assert without_block(world.written("Third")) == before
    # Written once, the note is settled.
    plan = world.credits.plan()
    assert not plan.changes and not plan.skipped and plan.same == 1


def test_a_qualifier_is_said_only_when_it_holds_for_the_whole_role(world):
    singer = person("Singer")
    world.note("Third", album_note(3, "Third"))
    world.musicbrainz(
        answer(
            3,
            "Third",
            [credit("vocal", singer, "lead vocals", "guest")],
            [credit("vocal", singer, "lead vocals")],
        )
    )
    assert "- Singer: lead vocals" in world.block("Third").splitlines()


def test_a_name_ending_with_a_full_stop_ends_the_sentence(world):
    world.note("Third", album_note(3, "Third"))
    world.musicbrainz(
        answer(3, "Third", [], relations=[credit("producer", person("Friends, Inc."))])
    )
    assert world.block("Third") == "# credits\n\nProducer: Friends, Inc."


def test_a_linked_name_ending_with_a_full_stop_ends_the_sentence_too(world):
    junior, quintet = person("Sammy Davis Jr."), person("V:S.O.P.")
    world.note("Third", album_note(3, "Third"))
    world.note("Fourth", album_note(4, "Fourth"))
    tunes = [tune(8, "Tune no. 8.", junior), tune(9, "Tune: no.", quintet)]
    world.musicbrainz(answer(3, "Third", tunes), answer(4, "Fourth", tunes))
    assert world.block("Third") == (
        "# credits\n\n"
        "Written by [[Sammy Davis Jr.]], [[V_S.O.P.|V:S.O.P.]]\n"
        "Also played on other albums here: [[Tune no. 8.]], [[Tune_ no.|Tune: no.]]"
    )
    assert world.apply() == 2
    assert not world.credits.plan().changes


# Which names are links


def test_somebody_on_one_album_only_is_plain_text(world):
    assert "- Passer-by:" in world.block("First")
    assert "[[Passer-by]]" not in world.block("First")


def test_a_people_note_makes_a_name_a_link(world):
    world.note("Passer-by", "---\nntype: person\n---\n", kind="people")
    assert "- [[Passer-by]]: guest lead vocals (2)" in world.block("First")


def test_an_artist_of_the_library_is_a_link(world):
    data = GraphData()
    album = data.add_entity(EntityFactory.create_album("Solo", id="album:solo"))
    data.add_entity(
        EntityFactory.create_artist("Passer-by", id="artist:id-Passer-by", mbid="p")
    )
    data.link(
        make_relationship(
            album, "artist:id-Passer-by", RelationshipType.PERFORMED_BY, "beets", "1"
        )
    )
    graph = KnowledgeGraphDB(world.library.db_path)
    graph.replace_origin("beets", data)
    graph.close()
    assert "- [[Passer-by]]:" in world.block("First")


def test_the_artist_of_one_noted_album_only_is_plain_text(world):
    # MusicBrainz naming them as the artist is not owning one of their albums.
    world.note("Third", album_note(3, "Third", artist="Loner"))
    world.musicbrainz(
        answer(
            3,
            "Third",
            [credit("instrument", person("Loner"), "piano")],
            artist="Loner",
        )
    )
    # The owner's own link makes it one all the same: that is where their graph goes.
    assert world.block("Third") == "# credits\n\n- [[Loner]]: piano"
    world.note("Third", album_note(3, "Third", artist="Somebody"))
    assert world.block("Third") == "# credits\n\n- Loner: piano"


def test_being_the_artist_or_the_writer_of_another_album_counts(world):
    # Leader: artist of Second without playing on it. Ron Carter: wrote a tune of it.
    world.note("First", album_note(1, "First", artist="Somebody"))
    world.note("Second", album_note(2, "Second", artist="Somebody"))
    world.note("Third", album_note(3, "Third", artist="Somebody"))
    second = answer(2, "Second", [tune(1, "Shared Tune", RON)])
    third = answer(
        3,
        "Third",
        [
            credit("instrument", person("Leader"), "piano"),
            credit("instrument", RON, "bass"),
            credit("instrument", TONY, "drums"),
        ],
        artist="Other",
    )
    world.musicbrainz(second, third)
    assert world.block("Third").splitlines()[2:] == [
        "- [[Leader]]: piano",
        "- [[Ron Carter]]: bass",
        "- Tony Williams: drums",
    ]


def test_production_is_never_a_link(world):
    assert "[[Rudy van Gelder]]" not in world.block("First")
    assert "[[Rudy van Gelder]]" not in world.block("Second")


def test_of_two_people_with_one_name_the_most_present_keeps_the_link(world):
    other = person("Tony Williams", "another-tony")
    world.note("Third", album_note(3, "Third"))
    world.note("Fourth", album_note(4, "Fourth"))
    third = answer(3, "Third", [credit("instrument", other, "trombone")])
    fourth = answer(4, "Fourth", [credit("instrument", other, "trombone")])
    world.musicbrainz(FIRST, SECOND, third)
    assert "- [[Tony Williams]]: drums" in world.block("First")
    assert "- Tony Williams: trombone" in world.block("Third")
    # On one album only, the other one asked for no link: nothing to tell.
    assert world.credits.names_without_link() == []

    # As many albums each: a link would say they are one person.
    world.musicbrainz(FIRST, SECOND, third, fourth)
    assert "- Tony Williams: drums" in world.block("First")
    assert "- Tony Williams: trombone" in world.block("Third")
    assert world.credits.names_without_link() == ["Tony Williams (2 artists)"]

    # Three albums against two: the drummer keeps the link, the other gets none.
    world.note("Fifth", album_note(5, "Fifth"))
    fifth = answer(5, "Fifth", [credit("instrument", TONY, "drums (drum set)")])
    world.musicbrainz(FIRST, SECOND, third, fourth, fifth)
    assert "- [[Tony Williams]]: drums" in world.block("First")
    assert "- Tony Williams: trombone" in world.block("Third")
    assert world.credits.names_without_link() == ["Tony Williams (2 artists)"]


def test_two_people_whose_names_differ_by_an_accent_share_no_link(world):
    # One note for both spellings: the owner's link is found whatever the accents.
    plain, accented = person("Jose Gonzalez", "plain"), person("José González", "acc")
    for number in (3, 4, 5):
        world.note(f"N{number}", album_note(number, f"N{number}"))
    world.note("José González", "---\nntype: person\n---\n", kind="people")
    answers = [
        answer(3, "N3", [credit("instrument", plain, "guitar")]),
        answer(4, "N4", [credit("instrument", accented, "guitar")]),
    ]
    world.musicbrainz(*answers)
    assert world.block("N3") == "# credits\n\n- Jose Gonzalez: guitar"
    assert world.block("N4") == "# credits\n\n- José González: guitar"
    assert world.credits.names_without_link() == ["José González (2 artists)"]

    # The one on more albums keeps the note, and the other one is told.
    answers.append(answer(5, "N5", [credit("instrument", plain, "guitar")]))
    world.musicbrainz(*answers)
    assert world.block("N3") == (
        "# credits\n\n- [[José González|Jose Gonzalez]]: guitar"
    )
    assert world.block("N4") == "# credits\n\n- José González: guitar"
    assert world.credits.names_without_link() == ["Jose Gonzalez (2 artists)"]


def test_a_name_no_file_could_bear_is_linked_under_a_clean_one(world):
    pistol = person('Richard "Pistol" Allen')
    quest = person("?uestlove")
    for number in (3, 4):
        world.note(f"N{number}", album_note(number, f"N{number}"))
    world.musicbrainz(
        *[
            answer(
                n,
                f"N{n}",
                [credit("instrument", pistol, "drums"), credit("vocal", quest)],
            )
            for n in (3, 4)
        ]
    )
    lines = world.block("N3").splitlines()
    assert '- [[Richard _Pistol_ Allen|Richard "Pistol" Allen]]: drums' in lines
    assert "- [[_uestlove|?uestlove]]: vocals" in lines


def test_a_name_that_would_break_a_link_is_plain_text(world):
    odd = person("A|B [C]")
    for number in (3, 4):
        world.note(f"N{number}", album_note(number, f"N{number}"))
    world.musicbrainz(
        *[answer(n, f"N{n}", [credit("instrument", odd, "drums")]) for n in (3, 4)]
    )
    assert "- A|B [C]: drums" in world.block("N3")


def test_the_link_goes_where_the_owner_already_links(world):
    part = person("Arvo Pärt")
    world.note(
        "Tabula Rasa",
        album_note(3, "Tabula Rasa", artist="Arvo Part"),
    )
    world.musicbrainz(
        answer(
            3,
            "Tabula Rasa",
            [credit("instrument", part, "piano")],
            artist="Arvo Pärt",
        )
    )
    assert "- [[Arvo Part|Arvo Pärt]]: piano" in world.block("Tabula Rasa")
    # Linked under two spellings: the one the owner uses most.
    for name in ("Fratres", "Alina"):
        world.note(name, album_note(9, name, artist="Arvo Pärt"))
    assert "- [[Arvo Pärt]]: piano" in world.block("Tabula Rasa")


def test_a_link_that_would_break_the_block_leaves_the_note_alone(world):
    # The place of a link is the owner's text: here it holds what ends a block.
    world.note("Odd %% ai:end %%", "---\nntype: person\n---\n", kind="people")
    world.note("Third", album_note(3, "Third"))
    before = digests(world)
    world.musicbrainz(
        FIRST, answer(3, "Third", [credit("instrument", person("Odd ai end"), "oud")])
    )
    plan = world.credits.plan()
    assert [change.place for change in plan.changes] == ["albums/First.md"]
    assert plan.skipped == {
        "cannot be written": [
            "albums/Third.md: the AI text or its label would break the block format"
        ]
    }
    world.credits.apply(plan)
    after = digests(world)
    assert after.pop("music/albums/First.md") != before.pop("music/albums/First.md")
    assert after == before


def test_a_name_used_by_another_note_of_the_vault_is_plain_text(world):
    (world.vault / "Ron Carter.md").write_text("A plumber I know.")
    assert "- Ron Carter: double bass" in world.block("First")
    assert world.credits.names_without_link() == [
        "Ron Carter (another note bears this name)"
    ]


def test_without_any_note_two_names_an_accent_apart_are_still_one_name(world):
    # A note made later for one of them would be found under both spellings.
    plain, accented = person("Jose Gonzalez", "plain"), person("José González", "acc")
    for number in (3, 4):
        world.note(f"N{number}", album_note(number, f"N{number}"))
    both = [credit("instrument", plain, "guitar"), credit("vocal", accented)]
    world.musicbrainz(answer(3, "N3", both), answer(4, "N4", both))
    assert world.block("N3").splitlines()[2:] == [
        "- Jose Gonzalez: guitar",
        "- José González: vocals",
    ]
    assert world.credits.names_without_link() == ["José González (2 artists)"]


def test_a_name_borne_by_an_album_note_is_plain_text(world):
    # Obsidian finds a note by its name alone: the link would open the album.
    world.note("Ron Carter", album_note(3, "Ron Carter"))
    assert "- Ron Carter: double bass" in world.block("First")
    assert world.credits.names_without_link() == [
        "Ron Carter (another note bears this name)"
    ]
    # A people note is the very place the link is meant for.
    world.note("Tony Williams", "---\nntype: person\n---\n", kind="people")
    assert "- [[Tony Williams]]: drums (drum set) (1)" in world.block("First")


@pytest.mark.parametrize(
    "title",
    [
        "First",  # an album note
        "Diary",  # a note elsewhere in the vault
        "Blue Note",  # what the owner's notes link as a label
        "A|B",  # no link can hold it
    ],
)
def test_a_tune_named_like_something_else_is_plain_text(world, title):
    (world.vault / "Diary.md").write_text("secret")
    for number in (3, 4):
        world.note(
            f"N{number}",
            album_note(number, f"N{number}", extra="**label**:: [[Blue Note]]\n"),
        )
    shared = tune(9, title)
    world.musicbrainz(FIRST, SECOND, *[answer(n, f"N{n}", [shared]) for n in (3, 4)])
    assert world.block("N3") == (
        f"# credits\n\nAlso played on other albums here: {title}."
    )


def test_a_tune_is_a_link_only_when_shared_and_alone_to_bear_its_title(world):
    assert "[[Only Here]]" not in world.block("First")
    assert "Only Here" not in world.block("First")
    # Another tune of the same title, shared too: neither is a link.
    for number in (3, 4):
        world.note(f"N{number}", album_note(number, f"N{number}"))
    other = {**tune(9, "Shared Tune")}
    world.musicbrainz(FIRST, SECOND, *[answer(n, f"N{n}", [other]) for n in (3, 4)])
    assert world.block("First").endswith(
        "Also played on other albums here: Shared Tune."
    )


def test_a_tune_named_like_somebody_is_plain_text(world):
    for number in (3, 4):
        world.note(f"N{number}", album_note(number, f"N{number}"))
    django = tune(9, "Ron Carter")
    world.musicbrainz(FIRST, SECOND, *[answer(n, f"N{n}", [django]) for n in (3, 4)])
    assert world.block("N3") == (
        "# credits\n\nAlso played on other albums here: Ron Carter."
    )


# Writing


def test_the_plan_writes_nothing(world):
    before = digests(world)
    plan = world.credits.plan()
    assert [change.place for change in plan.changes] == [
        "albums/First.md",
        "albums/Second.md",
    ]
    assert all(change.new for change in plan.changes)
    assert digests(world) == before


def test_the_block_goes_before_the_owners_notes_and_nothing_else_moves(world):
    before = world.written("First")
    assert world.apply() == 2
    after = world.written("First")
    note = parse_note(Path("First.md"), after.encode())
    assert [block.id for block in note.blocks] == ["credits"]
    assert not note.blocks[0].edited_by_human and note.blocks[0].text == FIRST_BLOCK
    lines = after.split("\n")
    assert lines[note.blocks[0].end + 1 : note.blocks[0].end + 3] == ["", "# notes"]
    del lines[note.blocks[0].start : note.blocks[0].end + 2]
    assert "\n".join(lines).replace("origin: mixed", "origin: human") == before
    assert after.endswith("# notes\nMy own words.   \n")


def test_without_a_notes_heading_the_block_goes_last(world):
    path = world.note(
        "First", "---\nntype: album\nmb_albumid: " + mbid(1) + "\n---\nNo end of line"
    )
    world.apply()
    text = path.read_text()
    assert text.startswith(
        "---\nntype: album\nmb_albumid: "
        + mbid(1)
        + "\n---\nNo end of line\n\n%% ai:begin id=credits sources=musicbrainz hash="
    )
    assert text.endswith("%% ai:end %%\n")


def test_the_first_block_makes_the_note_mixed(world):
    world.note("Second", album_note(2, "Second").replace("origin: human", "origin: ai"))
    world.apply()
    assert "\norigin: mixed\n" in world.written("First")
    assert "\norigin: ai\n" in world.written("Second")


def test_origin_in_the_body_is_not_touched(world):
    # No origin in the header: the first one of the text is the owner's sentence.
    text = album_note(1, "First").replace("origin: human\n", "") + "origin: human\n"
    world.note("First", text)
    world.apply()
    assert without_block(world.written("First")) == text
    assert "mixed" not in world.written("First")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('origin: "human"', 'origin: "mixed"'),
        ("origin:   'human'  ", "origin:   'mixed'  "),
        ("origin : human", "origin : mixed"),
        ("origin: human\norigin: human", "origin: mixed\norigin: human"),
        ("origin: ai\norigin: human", "origin: ai\norigin: human"),
        # What the reader does not read as human stays as it is.
        ("origin: human # mine", "origin: human # mine"),
        ("origin: humanist", "origin: humanist"),
        ("  origin: human", "  origin: human"),
        ("# origin: human", "# origin: human"),
    ],
)
def test_origin_changes_only_where_the_reader_sees_human(world, before, after):
    text = album_note(1, "First").replace("origin: human", before)
    world.note("First", text)
    world.apply()
    written = world.written("First")
    assert f"\n{after}\n" in written
    note = parse_note(Path("First.md"), written.encode())
    (block,) = note.blocks
    lines = written.split("\n")
    del lines[block.start : block.end + 2]
    assert "\n".join(lines).replace(after, before) == text


@pytest.mark.parametrize(
    "decoy",
    [
        "---\nntype: album\n# notes\n",  # a comment of the header
        "# data\n\n```\n# notes\n```\n",  # quoted code
        "# data\n\n~~~\n# notes\n~~~\n",
    ],
)
def test_only_a_heading_of_the_owner_is_the_place_of_the_block(world, decoy):
    kind = "---\nntype: album\n" if decoy.startswith("---") else "# data\n"
    text = album_note(1, "First").replace(kind, decoy, 1)
    assert text.count("# notes") == 2
    world.note("First", text)
    world.apply()
    written = world.written("First")
    assert without_block(written) == text
    assert written.endswith("%% ai:end %%\n\n# notes\nMy own words.   \n")
    assert parse_note(Path("First.md"), written.encode()).header["ntype"] == "album"


def test_a_note_that_already_holds_a_block_keeps_its_origin_and_its_block(world):
    # The other block speaks of notes too: its lines are no place for a new one.
    other = "%% ai:begin id=story sources=x hash=" + block_hash("# notes") + " %%\n"
    text = album_note(1, "First").replace(
        "# tracklist", other + "# notes\n%% ai:end %%\n\n# tracklist"
    )
    world.note("First", text)
    world.apply()
    written = world.written("First")
    note = parse_note(Path("First.md"), written.encode())
    assert [block.id for block in note.blocks] == ["story", "credits"]
    assert not note.blocks[0].edited_by_human
    assert "\norigin: human\n" in written
    lines = written.split("\n")
    del lines[note.blocks[1].start : note.blocks[1].end + 2]
    assert "\n".join(lines) == text


def test_a_second_run_writes_nothing(world):
    world.apply()
    before = digests(world)
    plan = world.credits.plan()
    assert not plan.changes and plan.same == 2
    assert world.apply() == 0
    assert digests(world) == before


def test_windows_line_ends_are_kept(world):
    path = world.note("First", album_note(1, "First").replace("\n", "\r\n"))
    world.apply()
    raw = path.read_bytes()
    assert b"\n" not in raw.replace(b"\r\n", b"")
    assert not world.credits.plan().changes


def test_new_credits_replace_the_block(world):
    world.apply()
    world.musicbrainz(FIRST, SECOND_CORRECTED)
    plan = world.credits.plan()
    assert [(c.place, c.new) for c in plan.changes] == [("albums/Second.md", False)]
    world.credits.apply(plan)
    assert "electric bass guitar" not in world.written("Second")
    assert "- [[Ron Carter]]: cello" in world.written("Second")
    assert world.written("Second").count("ai:begin") == 1


def test_a_name_becomes_a_link_in_an_older_note_when_another_album_comes(world):
    world.apply()
    assert "- Passer-by:" in world.written("First")
    world.note("Third", album_note(3, "Third"))
    world.musicbrainz(
        FIRST, SECOND, answer(3, "Third", [credit("vocal", GUEST, "lead vocals")])
    )
    assert sorted(c.place for c in world.credits.plan().changes) == [
        "albums/First.md",
        "albums/Third.md",
    ]
    world.apply()
    assert "- [[Passer-by]]:" in world.written("First")


def test_a_block_the_owner_edited_is_theirs(world):
    world.apply()
    path = world.dir / "albums/First.md"
    edited = path.read_text().replace("- [[Ron Carter]]: double bass", "- Ron, on bass")
    path.write_text(edited)
    world.musicbrainz(FIRST, SECOND_CORRECTED)
    plan = world.credits.plan()
    assert [c.place for c in plan.changes] == ["albums/Second.md"]
    assert plan.skipped == {"edited by a human, left alone": ["albums/First.md"]}
    world.credits.apply(plan)
    assert path.read_text() == edited


def test_a_block_whose_album_lost_its_credits_stays(world):
    world.apply()
    before = world.written("Second")
    world.musicbrainz(FIRST)
    plan = world.credits.plan()
    assert plan.skipped == {
        "no credits any more, block left as it is": ["albums/Second.md"]
    }
    world.credits.apply(plan)
    assert world.written("Second") == before


def test_a_note_that_changed_since_it_was_read_is_skipped(world):
    plan = world.credits.plan()
    path = world.dir / "albums/First.md"
    path.write_text(path.read_text() + "A thought, just now.\n")
    assert world.credits.apply(plan) == 1
    assert "ai:begin" not in path.read_text()
    assert plan.skipped == {"not written": ["First.md changed since it was read"]}
    assert "ai:begin" in world.written("Second")


@pytest.mark.parametrize(
    ("added", "reason"),
    [
        (b"%% ai:begin id=x sources=y hash=00 %%\nnever closed\n", "unclosed AI block"),
        (b"\xff", "not valid UTF-8"),
    ],
)
def test_a_note_the_program_cannot_read_is_never_written(world, added, reason):
    path = world.dir / "albums/First.md"
    raw = path.read_bytes() + added
    path.write_bytes(raw)
    plan = world.credits.plan()
    assert [c.place for c in plan.changes] == ["albums/Second.md"]
    (found,) = plan.skipped.pop("unreadable")
    assert found.startswith(f"albums/First.md: {reason}") and not plan.skipped
    world.credits.apply(plan)
    assert path.read_bytes() == raw


def test_conflict_copies_and_other_files_are_left_alone(world):
    conflict = world.note(
        "First.sync-conflict-20261228-101010-ABCDEFG", album_note(1, "First")
    )
    other = world.vault / "Diary.md"
    other.write_text("secret")
    world.apply()
    assert "ai:begin" not in conflict.read_text()
    assert other.read_text() == "secret"
    assert sorted(p.name for p in world.vault.rglob("*") if p.is_file()) == [
        "Diary.md",
        "First.md",
        "First.sync-conflict-20261228-101010-ABCDEFG.md",
        "Second.md",
    ]


def test_a_symbolic_link_is_never_written(world):
    path = world.dir / "albums/First.md"
    real = world.vault / "Elsewhere.txt"
    path.rename(real)
    path.symlink_to(real)
    before = real.read_bytes()
    plan = world.credits.plan()
    assert plan.skipped == {"cannot be written": ["albums/First.md: symbolic link"]}
    assert world.credits.apply(plan) == 1
    assert path.is_symlink() and real.read_bytes() == before
    assert "ai:begin" in world.written("Second")


def test_what_the_system_refuses_is_told_and_the_others_are_written(world):
    path = world.note("Locked", album_note(1, "First"), kind="albums/a")
    before = path.read_bytes()
    plan = world.credits.plan()
    assert next(change.place for change in plan.changes) != "albums/Second.md"
    path.parent.chmod(0o500)
    try:
        assert world.credits.apply(plan) == 2
    finally:
        path.parent.chmod(0o700)
    assert path.read_bytes() == before
    (told,) = plan.skipped["not written"]
    assert "Permission denied" in told
    assert "ai:begin" in world.written("Second")


def test_only_the_notes_asked_for(world):
    plan = world.credits.plan(only="sec")
    assert [c.place for c in plan.changes] == ["albums/Second.md"]
    # Links are still decided with the whole collection.
    assert "- [[Ron Carter]]:" in plan.changes[0].block


def test_two_notes_of_one_album_both_get_the_block(world):
    world.note("First (other pressing)", album_note(1, "First"))
    assert world.apply() == 3
    assert FIRST_BLOCK in world.written("First (other pressing)")
    # One album, written twice: nobody plays on two albums more than before.
    assert "- Passer-by:" in world.written("First")


# Reading back


def test_what_the_block_says_does_not_come_back_as_the_owners_word(world):
    notes = ObsidianNotes(world.dir)

    def said() -> tuple[set[str], set[str]]:
        data = notes.graph_data(world.library)
        return set(data.entities), set(data.relationships)

    before = said()
    world.note(
        "First",
        album_note(1, "First").replace(
            "# notes",
            "%% ai:begin id=credits sources=musicbrainz hash=00 %%\n"
            "personnel:: [[Somebody Else]]\n#GENRE/jazz\n%% ai:end %%\n\n# notes",
        ),
    )
    assert said() == before
    world.apply()
    assert said() == before
