"""Tests for the venues added on 2026-10-01 (pages and API responses saved
that day; Ridgecrest's sheet and the Maize & Barley and TeKu Tavern Square
Online categories on 2026-10-10; The Crown's page on 2026-10-11): the Menu
Tools, TapHunter, and Square Online parsers,
html-taplist's ``source_url`` / ``json_html_key`` options, and the venue
configs that use existing parsers."""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List

import aiohttp
import pytest
from aioresponses import aioresponses

from around_the_grounds.config.loader import load_site_config
from around_the_grounds.models import Event, Venue
from around_the_grounds.parsers.generic.html_taplist import (
    HtmlTaplistParser,
    TapHunterParser,
    parse_html_taplist,
)
from around_the_grounds.parsers.generic.listing_common import build_listings
from around_the_grounds.parsers.generic.menu_tools import (
    API_URL,
    MenuToolsParser,
    parse_menu_tools,
)
from around_the_grounds.parsers.generic.sheet_taplist import (
    SheetTaplistParser,
    parse_sheet_rows,
)
from around_the_grounds.parsers.generic.square_online import API_URL as SQUARE_API_URL
from around_the_grounds.parsers.generic.square_online import (
    SquareOnlineParser,
    parse_square_online,
)
from around_the_grounds.parsers.generic.text_taplist import parse_text_taplist
from around_the_grounds.parsers.registry import ParserRegistry
from around_the_grounds.utils.host_throttle import listing_throttle

LOGGER = logging.getLogger(__name__)
VENUES = {v.key: v for v in load_site_config("seattle-freshies").venues}
Listing = List[Any]


@pytest.fixture(autouse=True)
def no_throttle() -> Iterator[None]:
    saved = listing_throttle.min_interval
    listing_throttle.min_interval = 0
    yield
    listing_throttle.min_interval = saved


def summary(events: List[Event]) -> List[Listing]:
    return [[e.title, e.category, e.description] for e in events]


@pytest.mark.parametrize(
    "source_type,parser",
    [
        ("menu-tools", MenuToolsParser),
        ("taphunter", TapHunterParser),
        ("square-online", SquareOnlineParser),
    ],
)
def test_source_types_are_registered(source_type: str, parser: type) -> None:
    venue = Venue("some-taproom", "Some Taproom", "https://example.com", source_type)
    assert ParserRegistry.get_parser(venue) is parser


class TestMenuTools:
    VENUE = VENUES["burke-gilman-taps"]
    URL = API_URL.format(display_path="bgbc/my-location/main-menu")

    @pytest.fixture
    def payload(self, fixtures_dir: Path) -> Dict[str, Any]:
        data: Dict[str, Any] = json.loads(
            (fixtures_dir / "json" / "menu_tools_burke_gilman.json").read_text()
        )
        return data

    def test_items_from_every_section(self, payload: Dict[str, Any]) -> None:
        entries = parse_menu_tools(payload)
        first = entries[0]
        assert (first.name, first.brewery, first.style, first.abv) == (
            "Semiquincentennial",
            None,
            "American Pale Ale",
            "4.8%",
        )
        guest = next(e for e in entries if e.name == "Skyfinder")
        assert (guest.brewery, guest.style) == ("Single Hill", "FH Hazy IPA")

    def test_unavailable_and_unnamed_items_are_skipped(self) -> None:
        payload = {
            "sections": [
                {
                    "items": [
                        {"name": "Kicked Fresh Hop", "available": False},
                        {"name": " ", "available": True},
                        {"name": "Fresh Hop IPA", "available": True, "abv": 6},
                    ]
                }
            ]
        }
        entries = parse_menu_tools(payload)
        assert [(e.name, e.abv) for e in entries] == [("Fresh Hop IPA", "6%")]

    @pytest.mark.asyncio
    async def test_parse_reads_the_display_api(self, payload: Dict[str, Any]) -> None:
        with aioresponses() as m:
            m.get(self.URL, status=200, payload=payload)
            async with aiohttp.ClientSession() as session:
                events = await MenuToolsParser(self.VENUE).parse(session)
        assert summary(events)[0] == [
            "Festbier",
            "festbier",
            "Bavarian Festbier · 5.8%",
        ]
        assert "Fresh Hop Fiend Simcoe Italian Pils" in [e.title for e in events]
        # A guest beer whose only fresh-hop marker is its "FH Hazy IPA" style.
        assert ["Skyfinder", "fresh-hop", "Single Hill · FH Hazy IPA · 6.8%"] in (
            summary(events)
        )

    @pytest.mark.asyncio
    async def test_missing_display_path_raises(self) -> None:
        venue = Venue("x-taps", "X", "https://example.com", "menu-tools", {})
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ValueError, match="needs display_path"):
                await MenuToolsParser(venue).parse(session)

    @pytest.mark.asyncio
    async def test_invalid_json_raises(self) -> None:
        with aioresponses() as m:
            m.get(self.URL, status=200, body="<html>Menu unavailable</html>")
            async with aiohttp.ClientSession() as session:
                with pytest.raises(ValueError, match="Invalid JSON from Menu Tools"):
                    await MenuToolsParser(self.VENUE).parse(session)


class TestTapHunter:
    VENUE = VENUES["good-society-west-seattle-taps"]
    URL = TapHunterParser.WIDGET_URL.format(
        location="4908654823079936", menu="5330337463664640"
    )

    @pytest.mark.asyncio
    async def test_parse_decodes_the_widget_script(self, fixtures_dir: Path) -> None:
        script = (fixtures_dir / "js" / "taphunter_good_society.js").read_text()
        with aioresponses() as m:
            m.get(self.URL, status=200, body=script)
            async with aiohttp.ClientSession() as session:
                events = await TapHunterParser(self.VENUE).parse(session)
        assert summary(events) == [
            ["All Points West - Fresh Hop", "fresh-hop", "IPA - Fresh Hop · 6.4%"],
            ["C+C Hop Factory", "fresh-hop", "IPA - Fresh Hop · 6.5%"],
            ["Green Envy", "fresh-hop", "Fresh Hop IPA · 5.3%"],
            ["Festbier", "festbier", "Festbier · 5.9%"],
        ]

    @pytest.mark.asyncio
    async def test_script_without_menu_raises(self) -> None:
        with aioresponses() as m:
            m.get(self.URL, status=200, body="(function () {})();")
            async with aiohttp.ClientSession() as session:
                with pytest.raises(ValueError, match="no menu HTML"):
                    await TapHunterParser(self.VENUE).parse(session)

    @pytest.mark.asyncio
    async def test_missing_ids_raise(self) -> None:
        venue = Venue("x-taps", "X", "https://example.com", "taphunter", {})
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ValueError, match="needs location_id and menu_id"):
                await TapHunterParser(venue).parse(session)


class TestHtmlTaplistSources:
    @pytest.mark.asyncio
    async def test_json_wrapped_html_from_source_url(self, fixtures_dir: Path) -> None:
        """The Good Society (Queen Anne): a Sippo embed's JSON API."""
        venue = VENUES["good-society-queen-anne-taps"]
        body = (fixtures_dir / "json" / "sippo_good_society.json").read_text()
        with aioresponses() as m:
            m.get("https://app.sippo.io/api/embed/0qj45", status=200, body=body)
            async with aiohttp.ClientSession() as session:
                events = await HtmlTaplistParser(venue).parse(session)
        assert summary(events) == [
            ["FRESH HOP: All Points West", "fresh-hop", "Fresh Hop IPA · 6.4%"],
            ["FRESH HOP: C + C Hop Factory", "fresh-hop", "Fresh Hop IPA · 6.5%"],
            ["Festbier", "festbier", "Festbier · 5.9%"],
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "body,message",
        [
            ("<html>down</html>", "no 'html' HTML in response"),
            ('{"status": "failure"}', "no 'html' HTML in response"),
            ('{"html": 5}', "is not HTML"),
        ],
    )
    async def test_bad_json_wrapper_raises(self, body: str, message: str) -> None:
        venue = VENUES["good-society-queen-anne-taps"]
        with aioresponses() as m:
            m.get("https://app.sippo.io/api/embed/0qj45", status=200, body=body)
            async with aiohttp.ClientSession() as session:
                with pytest.raises(ValueError, match=message):
                    await HtmlTaplistParser(venue).parse(session)

    @pytest.mark.asyncio
    async def test_uber_tavern_table_from_source_url(
        self, html_fixtures_dir: Path
    ) -> None:
        venue = VENUES["uber-tavern-taps"]
        body = (html_fixtures_dir / "taplist_uber.html").read_text()
        with aioresponses() as m:
            m.get(
                re.compile(r"^https://www\.uberbier\.com/menu/menuPage\.php"),
                status=200,
                body=body,
            )
            async with aiohttp.ClientSession() as session:
                events = await HtmlTaplistParser(venue).parse(session)
        assert summary(events) == [
            # A spirit-barrel stout, though the name never says "aged".
            [
                "Whiskey Barrel Imperial Stout",
                "winter",
                "Boulevard Kansas City, MO USA · 11.8%",
            ],
            [
                "Festbier Oktoberfest Style Lager",
                "festbier",
                "Dru Bru Snoqualmie Pass, WA · 5.6%",
            ],
        ]


class TestSquareOnline:
    VENUE = VENUES["maize-and-barley-taps"]
    URL = re.compile(
        re.escape(
            SQUARE_API_URL.format(user_id="125835288", site_id="507456299749329449")
        )
        + r"\?.*"
    )

    @pytest.fixture
    def payload(self, fixtures_dir: Path) -> Dict[str, Any]:
        data: Dict[str, Any] = json.loads(
            (fixtures_dir / "json" / "square_online_maize_barley.json").read_text()
        )
        return data

    def test_every_item_without_a_name_pattern(self, payload: Dict[str, Any]) -> None:
        entries = parse_square_online(payload)
        assert len(entries) == 17
        assert "TASTER" in [e.name for e in entries]

    def test_out_of_stock_and_unnamed_items_are_skipped(self) -> None:
        payload = {
            "data": [
                {"name": "Kicked Fresh Hop", "badges": {"out_of_stock": True}},
                {"name": " "},
                "junk",
                {"name": "Fresh Hop IPA", "short_description": "<p>Yakima; 6%</p>"},
            ]
        }
        entries = parse_square_online(payload)
        assert [(e.name, e.abv) for e in entries] == [("Fresh Hop IPA", "6%")]

    @pytest.mark.asyncio
    async def test_parse_keeps_numbered_draft_lines(
        self, payload: Dict[str, Any]
    ) -> None:
        with aioresponses() as m:
            m.get(self.URL, status=200, payload=payload)
            async with aiohttp.ClientSession() as session:
                events = await SquareOnlineParser(self.VENUE).parse(session)
            ((call,),) = m.requests.values()
        params = call.kwargs["params"]
        assert params["categories[]"] == "3IQ72W2FVUNOOR3CY6EV5AYG"
        assert params["location"] == "4BVH25KR5VSFN"
        assert sorted(summary(events)) == [
            [
                "EXCESSIVE CELEBRATIONS FESTBIER",
                "festbier",
                "OTHERLANDS · 5.6%",
            ],
            [
                "GREEN RUSH FRESH HOP IPA",
                "fresh-hop",
                "BALE BREAKER/ RUSSIAN RIVER · 6.9%",
            ],
            [
                "KETTLE & CAST FRESH HOP HAZY PALE",
                "fresh-hop",
                "BURIAL/VARIETAL · 4.8%",
            ],
            [
                "MOONSHAKE PUMPKIN OAT STOUT",
                "pumpkin",
                "BIZARRE · 5.5%",
            ],
            [
                "MR. GOLDEN SUN FRESH HOP HAZY Hazy IPA",
                "fresh-hop",
                "HUMAN PEOPLE · 6.7%",
            ],
            [
                "SIMCOE ARCHITECT FRESH HOP WC IPA",
                "fresh-hop",
                "FORT GEORGE/ GHOST TOWN · 6.66%",
            ],
            ["TIME LAPSE FH WC IPA", "fresh-hop", "KINGS & DAUGHTERS · 7.1%"],
        ]

    def test_teku_emoji_tags_match_but_are_not_shown(self, fixtures_dir: Path) -> None:
        venue = VENUES["teku-taps"]
        config = venue.parser_config or {}
        payload = json.loads(
            (fixtures_dir / "json" / "square_online_teku.json").read_text()
        )
        entries = parse_square_online(payload, re.compile(config["name_pattern"]))
        events = build_listings(venue, entries, "square-online", LOGGER)
        assert sorted(summary(events)) == [
            ["Bizarre Fresh Hop Skitch", "fresh-hop", None],
            ["Cloudburst Wet Side Story", "fresh-hop", None],
            ["Fort George Topaz", "pumpkin", None],
            ["Four Generals Rauch Märzen", "festbier", None],
            ["Grains Of Wrath Gerstenwolf", "festbier", None],
            ["Great Notion Fresh Hop Northleft", "fresh-hop", None],
            ["Ilk Dripping Wet Hops", "fresh-hop", None],
            ["Ilk Fresh Hop Strata Pale", "fresh-hop", None],
            ["Lucky Envelope Pumpkin Emoji", "pumpkin", None],
            ["Otherlands Excessive Celebrations", "festbier", None],
            ["Reuben's FH Party On (Can Pour)", "fresh-hop", None],
            ["Stoup Fresh Hop Fiend (Thora)", "fresh-hop", None],
        ]

    @pytest.mark.asyncio
    async def test_follows_pages(self) -> None:
        def page(name: str) -> Dict[str, Any]:
            return {
                "data": [{"name": f"01. {name} - X"}],
                "meta": {"pagination": {"total_pages": 2}},
            }

        with aioresponses() as m:
            m.get(self.URL, status=200, payload=page("Fresh Hop One"))
            m.get(self.URL, status=200, payload=page("Fresh Hop Two"))
            async with aiohttp.ClientSession() as session:
                events = await SquareOnlineParser(self.VENUE).parse(session)
        assert [e.title for e in events] == ["Fresh Hop One", "Fresh Hop Two"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "config,message",
        [
            ({"user_id": "1", "site_id": "2"}, "needs user_id, site_id"),
            (
                {
                    "user_id": "1",
                    "site_id": "2",
                    "category_id": "C",
                    "name_pattern": "(",
                },
                "Invalid name_pattern",
            ),
            (
                {
                    "user_id": "1",
                    "site_id": "2",
                    "category_id": "C",
                    "name_pattern": "x",
                },
                "needs a",
            ),
        ],
    )
    async def test_bad_config_raises(
        self, config: Dict[str, Any], message: str
    ) -> None:
        venue = Venue("x-taps", "X", "https://example.com", "square-online", config)
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ValueError, match=message):
                await SquareOnlineParser(venue).parse(session)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "body,message",
        [
            ("<html>Not found</html>", "Invalid JSON from Square Online"),
            ('{"error": "nope"}', "Unexpected Square Online response"),
        ],
    )
    async def test_bad_response_raises(self, body: str, message: str) -> None:
        with aioresponses() as m:
            m.get(self.URL, status=200, body=body)
            async with aiohttp.ClientSession() as session:
                with pytest.raises(ValueError, match=message):
                    await SquareOnlineParser(self.VENUE).parse(session)


class TestPublishedSheet:
    VENUE = VENUES["beer-authority-taps"]

    @pytest.fixture
    def csv_text(self, csv_fixtures_dir: Path) -> str:
        return (csv_fixtures_dir / "beer_authority_taplist.csv").read_text()

    def test_no_header_row_brewery_column_and_bare_abv(self, csv_text: str) -> None:
        entries = parse_sheet_rows(csv_text, self.VENUE.parser_config or {})
        assert len(entries) == 13
        first = entries[0]
        assert (first.name, first.brewery, first.abv) == (
            "Dry Nitro Stout",
            "Ferment",
            "4.5%",
        )

    @pytest.mark.asyncio
    async def test_parse_reads_csv_url(self, csv_text: str) -> None:
        url = (self.VENUE.parser_config or {})["csv_url"]
        with aioresponses() as m:
            m.get(url, status=200, body=csv_text)
            async with aiohttp.ClientSession() as session:
                events = await SheetTaplistParser(self.VENUE).parse(session)
        assert summary(events) == [
            ["Animal Cookies Fresh Hop Hazy IPA", "fresh-hop", "Block 15 · 7%"],
            ["Wet Season Citra FH Hazy IPA", "fresh-hop", "Ravenna · 6.8%"],
            ["Bug Hazy FH IPA", "fresh-hop", "Human People · 7%"],
            ["Wet Season Centennial FH Hazy IPA", "fresh-hop", "Ravenna · 6.3%"],
            ["Wet Season Amarillo FH WC IPA", "fresh-hop", "Ravenna · 6.5%"],
        ]

    @pytest.mark.asyncio
    async def test_needs_sheet_or_csv_url(self) -> None:
        venue = Venue("x-taps", "X", "https://example.com", "sheet-taplist", {})
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ValueError, match="or csv_url"):
                await SheetTaplistParser(venue).parse(session)


class TestConfiguredVenues:
    def test_jellyfish_numbered_headings(self, html_fixtures_dir: Path) -> None:
        venue = VENUES["jellyfish-taps"]
        entries = parse_text_taplist(
            (html_fixtures_dir / "taplist_jellyfish.html").read_text(),
            venue.parser_config or {},
        )
        names = [e.name for e in entries]
        assert names[4] == "Medusa Oktoberfest"
        assert len(names) == 14  # tap 14 is empty; bottles are unnumbered
        events = build_listings(venue, entries, "html", LOGGER)
        assert summary(events) == [
            ["Medusa Oktoberfest", "festbier", None],
            ["Fresh Nooky Fresh Hop IPA", "fresh-hop", None],
        ]

    def test_here_today_strong_name_em_style(self, html_fixtures_dir: Path) -> None:
        # Menu page saved 2026-11-11; scripts, images, and most attributes removed.
        # The footer is kept: its bold "Hours" and "Follow" lines are not taps.
        venue = VENUES["here-today-taps"]
        entries = parse_html_taplist(
            (html_fixtures_dir / "taplist_here_today.html").read_text(),
            venue.parser_config or {},
        )
        names = [e.name for e in entries]
        # Thirteen beers and the guest cider; cocktails, wine, and food are
        # under excluded headings.
        assert len(names) == 14
        assert names[0] == "RUNNER’S HIGH"
        by_name = {e.name: e for e in entries}
        # The cider's ABV is outside its <strong>, after a dash.
        cider = by_name["ALPENFIRE HEIRLOOM CIDER"]
        assert (cider.style, cider.abv) == (None, "6.6%")
        assert (by_name["HALL OF MIRRORS"].style, by_name["HALL OF MIRRORS"].abv) == (
            "MARZEN - 5.8%",
            "5.8%",
        )
        events = build_listings(venue, entries, "html", LOGGER)
        # The ABV in the style is not repeated in the description.
        assert summary(events) == [
            ["HALL OF MIRRORS", "festbier", "MÄRZEN · 5.8%"],
            ["FRESH HOP SUN KASTLE", "fresh-hop", "FRESH HOP PALE ALE · 5.9%"],
        ]

    def test_crown_heading_per_tap(self, html_fixtures_dir: Path) -> None:
        venue = VENUES["crown-taps"]
        entries = parse_text_taplist(
            (html_fixtures_dir / "taplist_crown.html").read_text(),
            venue.parser_config or {},
        )
        # The Wi-Fi lines and the price column are not taps.
        assert len(entries) == 12
        assert (entries[0].name, entries[0].brewery, entries[0].abv) == (
            "Manny's Pale Ale",
            "Georgetown Brewing",
            "5.4%",
        )
        # "Non-Alcoholic" stands where the ABV would be.
        assert (entries[5].name, entries[5].abv) == ("Run Wild NA IPA", None)
        events = build_listings(venue, entries, "html", LOGGER)
        assert summary(events) == [
            ["Topcutter Fresh Hop IPA", "fresh-hop", "Bale Breaker Brewing · 6.8%"],
            ["FH Nectar of the Gods IPA", "fresh-hop", "White Bluffs Brewing · 7%"],
            ["Strata FH West Coast Pilsner", "fresh-hop", "Bizarre Brewing · 4.8%"],
            ["Rooftop Amarillo Fresh Hop IPA", "fresh-hop", "Rooftop Brewing · 6%"],
        ]

    def test_trailbend_drafts_sheet(self, csv_fixtures_dir: Path) -> None:
        venue = VENUES["trailbend-taps"]
        entries = parse_sheet_rows(
            (csv_fixtures_dir / "trailbend_drafts.csv").read_text(),
            venue.parser_config or {},
        )
        assert (entries[0].name, entries[0].abv) == ("Bizarre Italian Pils", "4.90%")
        events = build_listings(venue, entries, "sheet", LOGGER)
        assert [e.title for e in events] == [
            "Cloudburst Fresh Hop Strata IPA",
            "pFriem Fresh Hop Pale",
        ]

    def test_ridgecrest_abv_inside_the_beer_cell(self, csv_fixtures_dir: Path) -> None:
        venue = VENUES["ridgecrest-taps"]
        entries = parse_sheet_rows(
            (csv_fixtures_dir / "ridgecrest_taplist.csv").read_text(),
            venue.parser_config or {},
        )
        # Section rows ("LIGHTER") have no beer cell; "GLUTEN FREE" has "in cans".
        assert len(entries) == 28
        by_name = {e.name: e for e in entries}
        first = entries[0]
        assert (first.name, first.brewery, first.style, first.abv) == (
            "Trident's Up! American Lager",
            "Triceratops Brewing",
            None,
            "4.8%",
        )
        # "Cranberry Spice | 6.1% | 10": a separator before the ABV too.
        assert by_name["Cranberry Spice"].abv == "6.1%"
        # Canned beers are listed without an ABV.
        assert by_name["Kickstep IPA"].abv is None
        events = build_listings(venue, entries, "sheet", LOGGER)
        assert summary(events) == [
            ["Scotch Ale", "winter", "Boundary Bay Brewing · 6.4%"],
            ["Charivari Festbier", "festbier", "E9 Brewing · 5.7%"],
            ["Fake Train FH Pale", "fresh-hop", "Bizarre Brewing · 5.2%"],
            ["Petrichor FH NW IPA", "fresh-hop", "Human People Brewing · 6.8%"],
            ["Easy Being Green FH Hazy IPA", "fresh-hop", "Matchless Brewing · 6.4%"],
            ["FH Hoprissian IPA", "fresh-hop", "Loowit Brewing · 6.4%"],
            ["Moonshake Pumpkin Oat Stout", "pumpkin", "Bizarre Brewing · 5.5%"],
            ["Cranberry Spice", "winter", "Offset Ciderworks · 6.1%"],
        ]

    def test_abv_column_wins_over_the_name_cell(self) -> None:
        entries = parse_sheet_rows(
            "h,h\nBig 10% Stout,7.2\n", {"columns": {"name": 0, "abv": 1}}
        )
        assert (entries[0].name, entries[0].abv) == ("Big 10% Stout", "7.2%")

    def test_outer_planet_tap_cards(self, html_fixtures_dir: Path) -> None:
        venue = VENUES["outer-planet-taps"]
        entries = parse_html_taplist(
            (html_fixtures_dir / "taplist_outer_planet.html").read_text(),
            venue.parser_config or {},
        )
        # Redesigned site (saved 2026-12-02): hashed class names, matched by
        # their endings. No seasonal beers on tap that day.
        assert len(entries) == 10
        assert (entries[0].name, entries[0].style, entries[0].abv) == (
            "Dust Cloud on Mars",
            "Porter",
            "5.5%",
        )
        assert ("Brown Dwarf", "Belgian Dark Mild") in [
            (e.name, e.style) for e in entries
        ]
        assert build_listings(venue, entries, "html", LOGGER) == []

    @pytest.mark.parametrize(
        "key",
        [
            "edway-taps",
            "elysian-capitol-hill-taps",
            "elysian-fields-taps",
            "ghostfish-taps",
        ],
    )
    def test_untappd_embed_venues_have_ids(self, key: str) -> None:
        config = VENUES[key].parser_config or {}
        assert VENUES[key].source_type == "untappd-embed"
        assert isinstance(config["location_id"], int)
        assert isinstance(config["theme_id"], int)


class TestSecondPassVenues:
    """Venues added on 2026-10-14, from cut-down copies of their pages."""

    def test_sound_to_summit_beer_columns_only(self) -> None:
        html = """
        <div class="dmRespCol large-12">
          <div class="dmNewParagraph"><h1>CURRENTLY POURING</h1></div>
          <div class="dmRespColsWrapper">
            <div class="dmRespCol small-12">
              <div class="dmNewParagraph"><h1><span>SNOTOBERFEST MARZEN</span></h1></div>
              <div class="dmNewParagraph"><p>Marzen | 5.7% ABV | 25 IBU</p>
                <p>Rich and malty.</p></div>
            </div>
            <div class="dmRespCol small-12">
              <div class="dmNewParagraph"><h1>APEX IPA</h1></div>
              <div class="dmNewParagraph"><p>West Coast IPA | 6.8% ABV</p>
                <p>Fresh hop season is here!</p></div>
            </div>
            <div class="dmRespCol small-12">
              <div class="dmNewParagraph"><h1>Caprese</h1></div>
              <div class="dmNewParagraph"><p>Fresh mozzarella. $15</p></div>
            </div>
          </div>
        </div>
        """
        for key in ("sound-to-summit-everett-taps", "sound-to-summit-snohomish-taps"):
            venue = VENUES[key]
            entries = parse_html_taplist(html, venue.parser_config or {})
            events = build_listings(venue, entries, "html", LOGGER)

            assert [(e.name, e.abv) for e in entries] == [
                ("SNOTOBERFEST MARZEN", "5.7%"),
                ("APEX IPA", "6.8%"),
            ]
            # A description is matched too (include when unsure).
            assert [[e.title, e.category] for e in events] == [
                ["SNOTOBERFEST MÄRZEN", "festbier"],
                ["APEX IPA", "fresh-hop"],
            ]

    def test_side_hustle_names_styles_and_medals(self) -> None:
        html = """
        <div class="menu-item"><div class="menu-item-title">Festbier
          (German Oktoberfest)</div></div>
        <div class="menu-item"><div class="menu-item-title">Uno Mas (Mexican
          Cerveza) *Gold Medal Winner</div></div>
        <div class="menu-item"><div class="menu-item-title">Woodinville Cider
          Spicy Mama (6.4% abv)</div></div>
        """
        venue = VENUES["side-hustle-taps"]
        entries = parse_html_taplist(html, venue.parser_config or {})
        assert [(e.name, e.style, e.abv) for e in entries] == [
            ("Festbier", "German Oktoberfest", None),
            ("Uno Mas", "Mexican Cerveza", None),
            ("Woodinville Cider Spicy Mama", None, "6.4%"),
        ]

    def test_bellevue_brewing_beer_and_cider_sections_only(self) -> None:
        html = """
        <div class="menu-section"><div class="menu-section-title">Beers</div>
          <div class="menu-item"><div class="menu-item-title">Goofy Boots Fresh
            Hop IPA</div></div></div>
        <div class="menu-section"><div class="menu-section-title">Seltzer &amp;
          Guest Cider</div>
          <div class="menu-item"><div class="menu-item-title">Pumpkin
            Cider</div></div></div>
        <div class="menu-section"><div class="menu-section-title">Cocktails</div>
          <div class="menu-item"><div class="menu-item-title">Pumpkin Spice
            Martini</div></div></div>
        """
        venue = VENUES["bellevue-brewing-taps"]
        entries = parse_html_taplist(html, venue.parser_config or {})
        assert [e.name for e in entries] == [
            "Goofy Boots Fresh Hop IPA",
            "Pumpkin Cider",
        ]

    def test_at_large_google_doc_lines(self) -> None:
        html = """
        <p>AT LARGE BREWING TAP-LIST</p>
        <table><tr><td><p>6</p></td><td><p>PUMP U UP - Pumpkin Ale 5.8%</p></td></tr>
        <tr><td><p>10</p></td><td><p>BOTH BARRELS - Double IPA 9% Hops: Citra,
          Eldorado</p></td></tr>
        <tr><td><p>11</p></td><td><p>DOLCITA FRESH HOP - 6.9</p></td></tr>
        <tr><td><p>16</p></td><td><p>NA ROOT BEER - Diamond Knot $4-pint,
          $2-6oz</p></td></tr></table>
        <p>Sauvignon Blanc 12%</p>
        """
        venue = VENUES["at-large-taps"]
        entries = parse_text_taplist(html, venue.parser_config or {})
        assert [(e.name, e.style, e.abv) for e in entries] == [
            ("PUMP U UP", "Pumpkin Ale", "5.8%"),
            ("BOTH BARRELS", "Double IPA", "9%"),
            ("DOLCITA FRESH HOP", None, None),
        ]
