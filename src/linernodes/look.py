"""The logo and the colours that every screen shares. `docs/identity.md` tells why."""

from __future__ import annotations

PETROL, PINK = "#0F4A4C", "#FFB59B"  # the two inks
# The night: petrol is the paper.
PAPER, CARD, INK, SOFT = "#08282A", "#113A3C", "#FFEAE1", "#B4CCC9"

PRESSED = "#1D7F80"  # under the white words of Streamlit

# Three linked nodes, each with the hole of a record: 48 by 48, filled "evenodd".
SIGN = (
    "M0 9.5A9.5 9.5 0 0 1 19 9.5V29H38.5A9.5 9.5 0 0 1 38.5 48H9.5A9.5 9.5 0 0 1 0 38.5Z"
    "M5.3 9.5a4.2 4.2 0 1 0 8.4 0a4.2 4.2 0 1 0-8.4 0Z"
    "M5.3 38.5a4.2 4.2 0 1 0 8.4 0a4.2 4.2 0 1 0-8.4 0Z"
    "M34.3 38.5a4.2 4.2 0 1 0 8.4 0a4.2 4.2 0 1 0-8.4 0Z"
)
ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 80">'
    f'<rect width="80" height="80" rx="18" fill="{PETROL}"/>'
    f'<path transform="translate(18 14)" fill="{PINK}" fill-rule="evenodd" d="{SIGN}"/>'
    "</svg>"
)

# The nodes of the graph on PAPER. Any two are told apart, by colour-blind people too.
NODES = {
    "album": "#E8795A",
    "artist": "#32A8A6",
    "track": "#176DC5",
    "genre": "#46A614",
    "label": "#B62325",
    "person": "#BC7BE4",
}
# An album is a sleeve: the shape says it again to those who do not see the colour.
SHAPES = {"album": "square", "genre": "diamond"}
OTHER, EDGES = "#888888", "#6F9594"
GRAPH = {"plot_bgcolor": PAPER, "paper_bgcolor": PAPER, "font": {"color": INK}}

STREAMLIT = [
    "--theme.base=dark",
    f"--theme.primaryColor={PRESSED}",
    f"--theme.backgroundColor={PAPER}",
    f"--theme.secondaryBackgroundColor={CARD}",
    f"--theme.textColor={INK}",
]
