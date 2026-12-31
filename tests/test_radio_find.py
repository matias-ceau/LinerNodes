import pytest

from linernodes.radio.find import Entry, Index, fold, matches

ENTRIES = [
    Entry("Speak No Evil", "Wayne Shorter", "Speak No Evil", 1966, 503, "a.flac"),
    Entry("Infant Eyes", "Wayne Shorter", "Speak No Evil", 1966, 411, "b.flac"),
    Entry("Águas de Março", "Elis Regina", "Elis & Tom", 1974, 213, "c.flac"),
    Entry("Blue in Green", "Miles Davis", "Kind of Blue", 1959, 337, "", "u:4", 9),
    Entry("Blue in Green", "Bill Evans", "Portrait in Jazz", 1960, 325, "e.flac"),
    Entry("So What", "Miles Davis", "Kind of Blue", 1959, 562, "f.flac"),
    Entry("So What (Live)", "Miles Davis", "Elsewhere", 1961, 700, "", "u:7"),
]


def titles(query: str, **more) -> list[str]:
    return [hit.entry.title for hit in Index(ENTRIES).search(query, **more)]


@pytest.mark.parametrize(
    ("typed", "first"),
    [
        ("speak", "Speak No Evil"),
        ("spknoevl", "Speak No Evil"),
        ("evil speak", "Speak No Evil"),
        ("shorter infant", "Infant Eyes"),
        ("aguas", "Águas de Março"),
        ("MARÇO", "Águas de Março"),
        ("so wh", "So What"),
    ],
)
def test_a_title_is_found_by_its_letters_in_their_order(typed, first):
    assert titles(typed)[0] == first


def test_every_word_counts_and_nothing_is_found_for_nothing():
    assert titles("speak zebra") == titles("") == titles("   ") == []
    assert titles("xq") == []


def test_each_song_is_there_once_the_one_that_is_owned():
    again = ENTRIES[5]._replace(album="The Best", path="", uri="u:8")
    found = Index([again, *ENTRIES]).search("so what")
    # Played on stage, it is something else.
    assert [hit.entry.path for hit in found] == ["f.flac", ""]
    assert found[1].entry.title == "So What (Live)"


def test_what_is_often_heard_comes_first_and_only_what_is_owned_when_asked():
    found = [hit.entry.artist for hit in Index(ENTRIES).search("blue in green")]
    assert found == ["Miles Davis", "Bill Evans"]
    own = Index(ENTRIES).search("blue in green", own=True)
    assert [hit.entry.artist for hit in own] == ["Bill Evans"]


def test_the_letters_found_are_those_of_the_title():
    hit = matches(ENTRIES[2], "marco elis")
    assert hit and "".join(ENTRIES[2].title[n] for n in hit.marks) == "Março"
    assert matches(ENTRIES[2], "zebra") is None


def test_folded_text_keeps_its_places():
    for text in ("Águas", "Straße", "ﬁn", "İstanbul", "日本", "e\u0301"):
        assert len(fold(text)) == len(text)


def test_a_track_is_matched_by_its_names_and_never_by_another_artist():
    index = Index(ENTRIES)
    assert index.match("miles davis", "So what") == ENTRIES[5]
    assert index.match("Miles Davis", "Blue in Green", own=True) is None
    assert index.match("Nobody", "Speak No Evil") is None
    assert index.match("Miles Davis Quintet", "So What") == ENTRIES[5]
