"""Tests for the Canva design tap-list parser. The fixture is Old Stove
Brewing's Pike Place draft list (saved 2026-09-30), trimmed to the design
data the parser reads."""

import logging
from pathlib import Path
from typing import Iterator

import aiohttp
import pytest
from aioresponses import aioresponses

from around_the_grounds.config.loader import load_site_config
from around_the_grounds.models import Venue
from around_the_grounds.parsers.base import EmptyTapListError
from around_the_grounds.parsers.generic.canva import (
    BROWSER_HEADERS,
    CanvaParser,
    decode_design,
    parse_design,
)
from around_the_grounds.parsers.generic.listing_common import build_listings
from around_the_grounds.parsers.registry import ParserRegistry
from around_the_grounds.utils.host_throttle import listing_throttle

LOGGER = logging.getLogger(__name__)
VENUE = next(
    v
    for v in load_site_config("seattle-freshies").venues
    if v.key == "old-stove-pike-place-taps"
)


@pytest.fixture(autouse=True)
def no_throttle() -> Iterator[None]:
    saved = listing_throttle.min_interval
    listing_throttle.min_interval = 0
    yield
    listing_throttle.min_interval = saved


@pytest.fixture
def html(html_fixtures_dir: Path) -> str:
    return (html_fixtures_dir / "canva_old_stove_pike_place.html").read_text()


def test_registered() -> None:
    assert ParserRegistry.get_parser(VENUE) is CanvaParser


def test_pike_place_beers_with_abv_and_description(html: str) -> None:
    entries = parse_design(decode_design(html))
    beers = [e for e in entries if e.abv]

    assert len(beers) == 19
    timeless = next(e for e in beers if e.name == "Timeless Lager")
    assert timeless.abv == "4.6%"
    # The description sits between name and ABV line; "16oz" is not a name.
    assert "Our deliciously crispy" in (timeless.description or "")
    names = {e.name for e in beers}
    assert "16oz" not in names and "Whiskey" not in names


def test_note_between_beers_is_its_own_entry(html: str) -> None:
    entries = parse_design(decode_design(html))
    streaker = next(e for e in entries if e.name == "Streaker Citra Pale Ale")
    # The fresh-hop note is not taken into Streaker's card.
    assert "fresh hop" not in (streaker.description or "")
    assert any(
        e.name.startswith("Ask your server about our fresh hop") for e in entries
    )


def test_pike_place_listings(html: str) -> None:
    events = build_listings(VENUE, parse_design(decode_design(html)), "canva", LOGGER)
    assert [(e.category, e.title) for e in events] == [
        ("festbier", "Festbier"),
        ("festbier", "Smoked Märzen"),
        (
            "fresh-hop",
            "Ask your server about our fresh hop beers! "
            "Strata, Citra, Mosaic, and Dolcita",
        ),
    ]


def test_ship_canal_layout_with_style_under_abv(html_fixtures_dir: Path) -> None:
    # A different design: the style sits under the ABV line, and a style can
    # come before its name in the document.
    html = (html_fixtures_dir / "canva_old_stove_ship_canal.html").read_text()
    entries = parse_design(decode_design(html))
    by_name = {e.name: e for e in entries if e.abv}

    assert by_name["OkStoverFest"].style == "Festbier"
    assert by_name["Fresh Hop Citra"].style == "Fresh Hop Hazy Pale Ale"
    # Section headings ("DRAFT POURS") are not names.
    assert by_name["Belgian Blonde"].style == "Wheat Beer"
    assert "DRAFT POURS" not in by_name

    venue = next(
        v
        for v in load_site_config("seattle-freshies").venues
        if v.key == "old-stove-ship-canal-taps"
    )
    events = build_listings(venue, entries, "canva", LOGGER)
    assert [(e.category, e.title, e.description) for e in events] == [
        ("winter", "Castaway ‘25", "Barrel Aged Barleywine · 13%"),
        ("fresh-hop", "Fresh hop strata", "Fresh Hop West Coast IPA · 7.7%"),
        ("festbier", "OkStoverFest", "Festbier · 6.2%"),
        ("fresh-hop", "Fresh Hop Citra", "Fresh Hop Hazy Pale Ale · 6%"),
        ("winter", "Quiet eon ‘25", "Barrel Aged Imperial Stout · 14%"),
        ("festbier", "The Claw!", "Cherrywood Smoked Märzen · 5.6%"),
        ("festbier", "BEST DAY Oktoberfest", None),  # non-alcoholic, no ABV line
    ]


def _box(text: str, top: float, left: float, width: float, font: float) -> dict:
    """A Canva text box node, as decode_design returns them."""
    return {
        "A?": "K",
        "A": top,
        "B": left,
        "D": width,
        "C": font * 1.2,
        "a": {"C": {"A": [text], "C": [{"G": f"{font}px"}]}},
    }


def test_section_heading_under_abv_line_is_not_a_style() -> None:
    # Pike Place's December 2026 list: the "Fresh Hop" heading sits right
    # under Black Currant Sour's ABV line. It is not the sour's style, and on
    # its own it is not a fresh hop beer either.
    page = {
        "c": [
            _box("Black Currant Sour", 625, 43, 151, 20.0),
            _box(
                "Our newest sour! Bursting with bold blackcurrant", 651, 43, 208, 12.0
            ),
            _box("4.4% ABV | 8 IBU", 753, 43, 123, 14.0),
            _box("Fresh Hop", 770, -28, 342, 28.0),
            _box("FH Dolcita", 806, 44, 90, 20.0),
            _box("An unfiltered West Coast-style Pilsner", 832, 43, 208, 12.0),
            _box("5.4% ABV | 25 IBU", 965, 43, 119, 13.3335),
        ]
    }
    entries = parse_design(page)
    by_name = {e.name: e for e in entries}

    assert by_name["Black Currant Sour"].style is None
    assert "Fresh Hop" not in by_name
    events = build_listings(VENUE, entries, "canva", LOGGER)
    assert [(e.category, e.title) for e in events] == [("fresh-hop", "FH Dolcita")]


@pytest.mark.parametrize(
    "note", ["Closed Christmas Day", "Open New Year's Eve 11am-8pm", "Holiday hours"]
)
def test_holiday_notice_is_not_a_beer(note: str) -> None:
    page = {
        "c": [
            _box("FH Dolcita", 806, 44, 90, 20.0),
            _box("5.4% ABV | 25 IBU", 965, 43, 119, 13.3335),
            _box(note, 1400, 43, 200, 14.0),
        ]
    }
    events = build_listings(VENUE, parse_design(page), "canva", LOGGER)
    assert [e.title for e in events] == ["FH Dolcita"]


@pytest.mark.asyncio
async def test_design_without_abv_lines_is_a_failed_venue(
    html: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restyled menu must not count as checked with nothing on."""
    page = {"c": [_box("A clean and tasty Oktoberfest lager", 651, 43, 208, 12.0)]}
    monkeypatch.setattr(
        "around_the_grounds.parsers.generic.canva.decode_design", lambda _: page
    )
    with aioresponses() as m:
        m.get(VENUE.parser_config["design_url"], status=200, body=html)
        async with aiohttp.ClientSession() as session:
            with pytest.raises(EmptyTapListError):
                await CanvaParser(VENUE).parse(session)


def test_blocked_page_raises() -> None:
    with pytest.raises(ValueError, match="no design data"):
        decode_design("<html><title>Unsupported client – Canva</title></html>")


@pytest.mark.asyncio
async def test_fetches_design_url_with_browser_user_agent(html: str) -> None:
    design_url = VENUE.parser_config["design_url"]
    with aioresponses() as m:
        m.get(design_url, status=200, body=html)
        async with aiohttp.ClientSession(
            headers={"User-Agent": "Around-the-Grounds Event Scraper"}
        ) as session:
            events = await CanvaParser(VENUE).parse(session)
        [call] = next(iter(m.requests.values()))

    assert call.kwargs["headers"]["User-Agent"] == BROWSER_HEADERS["User-Agent"]
    assert len(events) == 3


@pytest.mark.asyncio
async def test_falls_back_to_venue_url() -> None:
    venue = Venue("x", "X", "https://www.canva.com/design/a/b/view", "canva", {})
    with aioresponses() as m:
        m.get(venue.url, status=200, body="<html>Unsupported client</html>")
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ValueError, match="no design data"):
                await CanvaParser(venue).parse(session)
