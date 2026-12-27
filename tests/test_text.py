import pytest

from linernodes.text import normalize_name, normalize_title


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Björk", "bjork"),
        ("hip_hop", "Hip-Hop"),
        ("Népal", "NEPAL"),
        ("A Tribe Called Quest ", "a tribe called quest"),
    ],
)
def test_same_name(left, right):
    assert normalize_name(left) == normalize_name(right)


def test_punctuation_only_names_stay_distinct():
    assert len({normalize_name(n) for n in ("!!!", "???", "( )", "+/-")}) == 4


def test_non_latin_names_are_kept():
    assert normalize_name("吉村弘") and normalize_name("吉村弘") != normalize_name(
        "坂本龍一"
    )


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Mauvaise tête (feat. Someone)", "Mauvaise Tête"),
        ("So What - 2009 Remaster", "So What"),
        ("So What (Remastered 1997)", "So What"),
        ("Song [Mono]", "Song"),
    ],
)
def test_same_title(left, right):
    assert normalize_title(left) == normalize_title(right)


@pytest.mark.parametrize(
    "other", ["Song (Live)", "Song (Aphex Twin remix)", "Song - Live"]
)
def test_other_versions_stay_distinct(other):
    assert normalize_title(other) != normalize_title("Song")


def test_title_made_only_of_a_bracket():
    assert normalize_title("(Remastered)")
