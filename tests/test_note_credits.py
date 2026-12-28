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
from linernodes.knowledge_graph.notes import ObsidianNotes, parse_note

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

    # As many albums each: a link would say they are one person.
    world.musicbrainz(FIRST, SECOND, third, fourth)
    assert "- Tony Williams: drums" in world.block("First")
    assert "- Tony Williams: trombone" in world.block("Third")
    assert world.credits.names_without_link() == ["Tony Williams (2 artists)"]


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


def test_a_name_used_by_another_note_of_the_vault_is_plain_text(world):
    (world.vault / "Ron Carter.md").write_text("A plumber I know.")
    assert "- Ron Carter: double bass" in world.block("First")
    assert world.credits.names_without_link() == [
        "Ron Carter (a note outside the music folder)"
    ]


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
    world.note("First", album_note(1, "First") + "origin: human\n")
    world.apply()
    assert world.written("First").endswith("My own words.   \norigin: human\n")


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
