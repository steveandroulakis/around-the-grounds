"""Tests for "listing" events: things available now (e.g. a beer on tap) rather
than scheduled for a date. Listings bypass the 7-day window, stay out of the
calendar feed, and must round-trip through the Temporal activity payloads.
Ordinary events must serialize exactly as before so existing sites' output
does not change."""

import dataclasses
import logging
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from around_the_grounds.config.loader import load_site_config
from around_the_grounds.main import _write_calendar_file, generate_web_data
from around_the_grounds.models import Event, Venue
from around_the_grounds.parsers.generic.listing_common import (
    EmptyTapListError,
    TapEntry,
    build_listings,
)
from around_the_grounds.parsers.registry import ParserRegistry
from around_the_grounds.scrapers.coordinator import (
    EMPTY_TAP_LIST,
    ScraperCoordinator,
)
from around_the_grounds.temporal.activities import (
    DeploymentActivities,
    ScrapeActivities,
)
from around_the_grounds.utils.timezone_utils import now_in_site_timezone_naive
from tests.unit.test_ics_generator import make_web_data, make_web_event, vevents


def _now() -> datetime:
    return now_in_site_timezone_naive("America/Los_Angeles")


def _listing(**overrides: object) -> Event:
    fields = dict(
        venue_key="growler-guys",
        venue_name="The Growler Guys",
        title="Fresh Hop Crikey",
        date=_now(),
        kind="listing",
    )
    fields.update(overrides)
    return Event(**fields)  # type: ignore[arg-type]


class TestEventKind:
    def test_kind_defaults_to_event(self) -> None:
        event = Event("k", "Venue", "Show", _now())
        assert event.kind == "event"

    def test_listing_kind(self) -> None:
        assert _listing().kind == "listing"


class TestCoordinatorWindow:
    def test_listing_outside_window_is_kept(self) -> None:
        coordinator = ScraperCoordinator()
        stale_date = _now() - timedelta(days=30)
        listing = _listing(date=stale_date)
        event = Event("k", "Venue", "Old Show", stale_date)

        result = coordinator._filter_and_sort_events([listing, event])

        assert result == [listing]


class TestMissingTimeWarning:
    @pytest.mark.asyncio
    async def test_listings_do_not_warn_about_missing_times(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        listing = _listing()
        timeless_event = Event("growler-guys", "The Growler Guys", "Trivia", _now())
        venue = Venue("growler-guys", "The Growler Guys", "https://example.com")
        parser = MagicMock()
        parser.return_value.parse = AsyncMock(return_value=[listing, timeless_event])

        with patch(
            "around_the_grounds.scrapers.coordinator.ParserRegistry.get_parser",
            return_value=parser,
        ):
            with caplog.at_level(logging.WARNING):
                events, error = await ScraperCoordinator().scrape_one(venue)

        assert error is None
        assert len(events) == 2
        # Only the timeless ordinary event counts toward the warning.
        assert "1/2 events from The Growler Guys are missing start_time" in caplog.text


class TestEmptyTapList:
    """A tap list with no entries at all is a failed check, not "nothing on"
    (Old Stove Gardens' menu slug changed and the page rendered no items)."""

    VENUE = Venue(
        "gardens-taps",
        "Old Stove Gardens (Ballard)",
        "https://www.oldstove.com/menu?menu=gone",
        "html-taplist",
        {"item": '[data-hook="item.root"]', "name": '[data-hook="item.name"]'},
    )

    def test_no_entries_raises(self) -> None:
        with pytest.raises(EmptyTapListError, match="no entries on the tap list"):
            build_listings(self.VENUE, [], "html", logging.getLogger(__name__))

    def test_entries_without_matches_are_fine(self) -> None:
        entries = [TapEntry("Pilsner", style="Czech Pilsner", abv="4.2%")]
        assert build_listings(self.VENUE, entries, "html", logging.getLogger()) == []

    @pytest.mark.asyncio
    async def test_coordinator_reports_it_as_a_failed_venue(self) -> None:
        page = "<html><body><p>Menu coming soon</p></body></html>"
        with patch(
            "around_the_grounds.parsers.generic.html_taplist.fetch_listing_text",
            AsyncMock(return_value=page),
        ):
            events, error = await ScraperCoordinator().scrape_one(self.VENUE)

        assert events == []
        assert error is not None
        assert error.error_type == EMPTY_TAP_LIST
        assert error.to_user_message() == (
            "No beers found on the tap list for: Old Stove Gardens (Ballard)"
        )

    @pytest.mark.asyncio
    async def test_failed_venues_name_it_so_pages_say_not_checked(self) -> None:
        site = load_site_config("seattle-freshies")
        venue = next(v for v in site.venues if v.key == "old-stove-gardens-taps")
        page = "<html><body></body></html>"
        with patch(
            "around_the_grounds.parsers.generic.html_taplist.fetch_listing_text",
            AsyncMock(return_value=page),
        ):
            _, error = await ScraperCoordinator().scrape_one(venue)
        assert error is not None

        data = await generate_web_data([], site=site, failed_venue_keys=[venue.key])
        assert {"key": venue.key, "name": venue.name} in data["failed_venues"]


class TestWebData:
    @pytest.mark.asyncio
    async def test_ordinary_event_has_no_kind_key(self) -> None:
        data = await generate_web_data([Event("k", "Venue", "Show", _now())])
        assert "kind" not in data["events"][0]

    @pytest.mark.asyncio
    async def test_listing_carries_kind(self) -> None:
        data = await generate_web_data([_listing()])
        assert data["events"][0]["kind"] == "listing"


class TestListingVenues:
    @pytest.mark.asyncio
    async def test_tap_list_site_lists_its_listing_venues(self) -> None:
        site = load_site_config("seattle-freshies")
        data = await generate_web_data([], site=site)

        keys = [v["key"] for v in data["listing_venues"]]
        assert "fair-isle-taps" in keys
        assert all(key.endswith("-taps") for key in keys)  # no event sources
        assert keys == [v.key for v in site.venues if v.key.endswith("-taps")]
        fair_isle = data["listing_venues"][keys.index("fair-isle-taps")]
        assert fair_isle == {
            "key": "fair-isle-taps",
            "name": "Fair Isle Brewing (Ballard)",
            "url": "https://fairislebrewing.com/location/taproom/",
        }

    @pytest.mark.asyncio
    async def test_venue_type_is_passed_through(self) -> None:
        site = load_site_config("seattle-freshies")
        data = await generate_web_data([], site=site)
        by_key = {v["key"]: v for v in data["listing_venues"]}
        assert by_key["chucks-greenwood-taps"]["type"] == "taproom"
        assert "type" not in by_key["stoup-ballard-taps"]

    @pytest.mark.asyncio
    async def test_failed_venues_are_attributed_by_key(self) -> None:
        """Fremont's tap list and its events source share a name."""
        site = load_site_config("seattle-freshies")
        # Seattle's events sources were taken off the site; add Fremont's back.
        site = dataclasses.replace(
            site,
            venues=site.venues
            + [
                Venue(
                    "fremont-events",
                    "Fremont Brewing (Fremont)",
                    "https://www.fremontbrewing.com/events",
                    "squarespace-events",
                    {"event_filter": True},
                )
            ],
        )
        failed = [
            v
            for v in site.venues
            if v.name == "Fremont Brewing (Fremont)" and not v.key.endswith("-taps")
        ]
        assert len(failed) == 1
        data = await generate_web_data([], site=site, failed_venue_keys=[failed[0].key])
        assert data["failed_venues"] == [
            {"key": failed[0].key, "name": "Fremont Brewing (Fremont)"}
        ]
        assert failed[0].key not in [v["key"] for v in data["listing_venues"]]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "site_key", ["ballard-food-trucks", "park-slope-music", "childrens-events"]
    )
    async def test_other_sites_are_unchanged(self, site_key: str) -> None:
        data = await generate_web_data([], site=load_site_config(site_key))
        assert "listing_venues" not in data
        assert "failed_venues" not in data
        assert "skipped_venues" not in data

    @pytest.mark.asyncio
    async def test_skipped_venues_are_published_without_the_reason(self) -> None:
        site = load_site_config("yakima-freshies")
        data = await generate_web_data([], site=site)
        by_name = {v["name"]: v for v in data["skipped_venues"]}
        assert by_name["Cowiche Creek Brewing (Cowiche)"] == {
            "name": "Cowiche Creek Brewing (Cowiche)",
            "url": "https://www.cowichecreekbrewing.com/",
        }
        assert by_name["HopTown Wood-Fired Pizza (Wapato)"]["type"] == "taproom"
        assert len(data["skipped_venues"]) == len(site.skipped_venues)

    @pytest.mark.parametrize(
        "site_key", ["seattle-freshies", "portland-freshies", "yakima-freshies"]
    )
    def test_skipped_venues_are_complete(self, site_key: str) -> None:
        """Every skipped place has a name, a link, and a reason, and none is
        also on the site."""
        site = load_site_config(site_key)
        assert site.skipped_venues
        listed = {v.name for v in site.venues}
        for venue in site.skipped_venues:
            assert set(venue) <= {"name", "url", "type", "reason"}, venue
            assert venue["name"] and venue["reason"], venue
            assert venue["url"].startswith("https://"), venue
            assert venue.get("type", "taproom") == "taproom", venue
            assert venue["name"] not in listed, venue

    def test_only_tap_list_parsers_produce_listings(self) -> None:
        listing_types = {
            "untappd-embed",
            "untappd-venue",
            "sheet-taplist",
            "html-taplist",
            "craftpeak-wot",
            "digitalpour",
            "bevwerk",
            "canva",
            "text-taplist",
            "pdf-taplist",
            "image-taplist",
            "airtable",
            "taphunter",
            "menu-tools",
            "firestore-taplist",
            "square-online",
            "tap-rows",
            "pourwall",
            "untappd-board",
        }
        for source_type, parser in ParserRegistry._generic.items():
            assert parser.PRODUCES_LISTINGS == (
                source_type in listing_types
            ), source_type
        assert not any(p.PRODUCES_LISTINGS for p in ParserRegistry._specific.values())


class TestCategory:
    def test_category_defaults_to_none(self) -> None:
        assert Event("k", "Venue", "Show", _now()).category is None

    @pytest.mark.asyncio
    async def test_category_reaches_data_json_only_when_set(self) -> None:
        data = await generate_web_data(
            [_listing(category="festbier"), Event("k", "Venue", "Show", _now())]
        )
        assert data["events"][0]["category"] == "festbier"
        assert "category" not in data["events"][1]

    @pytest.mark.asyncio
    async def test_category_round_trips_through_activities(self) -> None:
        payload = ScrapeActivities._serialize_event(_listing(category="festbier"))
        assert payload["category"] == "festbier"
        assert "category" not in ScrapeActivities._serialize_event(
            Event("k", "Venue", "Show", _now())
        )

        data = await DeploymentActivities().generate_web_data(
            {"events": [payload], "errors": []}
        )
        assert data["events"][0]["category"] == "festbier"

    @pytest.mark.asyncio
    async def test_event_url_reaches_data_json_only_when_set(self) -> None:
        linked = Event(
            "k", "Venue", "Fest", _now(), url="https://v.example/fest", place="A Pub"
        )
        data = await generate_web_data([linked, Event("k", "Venue", "Show", _now())])
        assert data["events"][0]["url"] == "https://v.example/fest"
        assert data["events"][0]["place"] == "A Pub"
        assert "url" not in data["events"][1]
        assert "place" not in data["events"][1]

    @pytest.mark.asyncio
    async def test_event_url_round_trips_through_activities(self) -> None:
        linked = Event(
            "k", "Venue", "Fest", _now(), url="https://v.example/fest", place="A Pub"
        )
        payload = ScrapeActivities._serialize_event(linked)
        assert payload["url"] == "https://v.example/fest"
        assert payload["place"] == "A Pub"
        plain = ScrapeActivities._serialize_event(Event("k", "Venue", "Show", _now()))
        assert "url" not in plain and "place" not in plain

        data = await DeploymentActivities().generate_web_data(
            {"events": [payload], "errors": []}
        )
        assert data["events"][0]["url"] == "https://v.example/fest"
        assert data["events"][0]["place"] == "A Pub"

    def test_one_beer_can_be_in_two_categories(self) -> None:
        venue = Venue("bar", "Bar", "https://example.com")
        events = build_listings(
            venue, [TapEntry("Fresh Hop Festbier")], "html", logging.getLogger()
        )
        assert [e.category for e in events] == ["fresh-hop", "festbier"]


class TestCalendarFeed:
    def test_listings_are_left_out_of_the_feed(self) -> None:
        listing = make_web_event(title="Fresh Hop Crikey", kind="listing")
        show = make_web_event(title="Woodshop BBQ")

        events = vevents(make_web_data([listing, show]))

        assert [str(e["SUMMARY"]) for e in events] == ["Woodshop BBQ"]

    def test_log_counts_only_calendar_events(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        listing = make_web_event(title="Fresh Hop Crikey", kind="listing")
        shows = [make_web_event(title=t) for t in ("Woodshop BBQ", "Trivia")]

        assert _write_calendar_file(tmp_path, make_web_data([listing, *shows]))

        assert "events.ics with 2 events" in capsys.readouterr().out
        assert (tmp_path / "events.ics").read_bytes().count(b"BEGIN:VEVENT") == 2


class TestTemporalPayloads:
    def test_ordinary_event_payload_is_unchanged(self) -> None:
        payload = ScrapeActivities._serialize_event(Event("k", "Venue", "Show", _now()))
        assert "kind" not in payload

    @pytest.mark.asyncio
    async def test_listing_round_trips_through_activities(self) -> None:
        payload = ScrapeActivities._serialize_event(_listing())
        assert payload["kind"] == "listing"

        data = await DeploymentActivities().generate_web_data(
            {"events": [payload], "errors": []}
        )

        assert data["events"][0]["kind"] == "listing"
