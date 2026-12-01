"""Tests for Channel Marker Cider parser."""

import csv
import io
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List

import aiohttp
import pytest
from aioresponses import aioresponses
from freezegun import freeze_time

from around_the_grounds.models import Event, Venue
from around_the_grounds.parsers.channel_marker import ChannelMarkerParser


class TestChannelMarkerParser:
    """Test the ChannelMarkerParser class."""

    @pytest.fixture
    def venue(self) -> Venue:
        """Create a test venue for Channel Marker."""
        return Venue(
            key="channel-marker",
            name="Channel Marker Cider",
            url="https://docs.google.com/spreadsheets/d/e/2PACX-1vRaaJmiJ4YrKmvwiFdsHYij1kLUVP6394gMrTPpgHwu1zTtM5aoIy9JfLyeK4WrLLDDiHcFRAtbZci_/pub?output=csv",
            parser_config={
                "note": "Google Sheets CSV export with food truck schedule",
                "csv_direct": True,
            },
        )

    @pytest.fixture
    def parser(self, venue: Venue) -> ChannelMarkerParser:
        """Create a parser instance."""
        return ChannelMarkerParser(venue)

    @pytest.fixture
    def sample_csv(self, csv_fixtures_dir: Path) -> str:
        """Load sample CSV fixture."""
        fixture_path = csv_fixtures_dir / "channel_marker_sample.csv"
        return fixture_path.read_text()

    # SUCCESS CASES

    @pytest.mark.asyncio
    @freeze_time("2026-03-30")
    async def test_parse_sample_csv_data(
        self, parser: ChannelMarkerParser, sample_csv: str
    ) -> None:
        """Test parsing the sample CSV data."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=sample_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)

                assert len(events) > 0
                assert all(event.venue_key == "channel-marker" for event in events)
                assert all(
                    event.venue_name == "Channel Marker Cider" for event in events
                )
                assert all(event.title.strip() != "" for event in events)
                assert all(event.date is not None for event in events)

                event_names = [event.title for event in events]
                assert "Where Ya At, Matt?" in event_names
                assert "La Rivera Maya" in event_names
                assert "La Costenita" in event_names
                assert "Now Make Me A Sandwich" in event_names
                assert "Birrieria Pepe El Toro" in event_names
                assert "Kaosamai" in event_names
                assert "El Pachi Empanadas" in event_names

    @pytest.mark.asyncio
    @freeze_time("2026-03-30")
    async def test_skips_rows_without_food_truck(
        self, parser: ChannelMarkerParser, sample_csv: str
    ) -> None:
        """Test that rows without a food truck name are skipped."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=sample_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)

                # Sample has 18 data rows but only 11 have food truck names
                assert len(events) == 11

    @pytest.mark.asyncio
    @freeze_time("2026-03-30")
    async def test_parse_times(
        self, parser: ChannelMarkerParser, sample_csv: str
    ) -> None:
        """Test that times are parsed correctly."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=sample_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)

                # Find the LA COSTENITA event (5PM-9PM)
                costenita = [e for e in events if e.title == "La Costenita"][0]
                assert costenita.start_time is not None
                assert costenita.start_time.hour == 17
                assert costenita.end_time is not None
                assert costenita.end_time.hour == 21

                # Find a 5PM-8PM event
                maya = [e for e in events if e.title == "La Rivera Maya"][0]
                assert maya.start_time is not None
                assert maya.start_time.hour == 17
                assert maya.end_time is not None
                assert maya.end_time.hour == 20

    @pytest.mark.asyncio
    @freeze_time("2026-03-30")
    async def test_parse_times_with_minutes(
        self, parser: ChannelMarkerParser, sample_csv: str
    ) -> None:
        """Half-hour starts like '5:30PM-8PM' must not drop the whole range."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=sample_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)

                seoul = [e for e in events if e.title == "Heart In Seoul"][0]
                assert seoul.start_time is not None
                assert (seoul.start_time.hour, seoul.start_time.minute) == (17, 30)
                assert seoul.end_time is not None
                assert (seoul.end_time.hour, seoul.end_time.minute) == (20, 0)

    @pytest.mark.asyncio
    @freeze_time("2026-03-30")
    async def test_blank_time_column_still_yields_event(
        self, parser: ChannelMarkerParser, sample_csv: str
    ) -> None:
        """A truck with no published hours is kept, just without times."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=sample_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)

                barelas = [e for e in events if e.title == "Cocina Barelas"][0]
                assert barelas.start_time is None
                assert barelas.end_time is None

    @pytest.mark.asyncio
    @freeze_time("2026-03-30")
    async def test_apostrophe_names_not_mangled(
        self, parser: ChannelMarkerParser, sample_csv: str
    ) -> None:
        """str.title() would render "FINN ANTHONY'S" as "Finn Anthony'S"."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=sample_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)

                assert "Finn Anthony's" in [e.title for e in events]

    @pytest.mark.asyncio
    @freeze_time("2026-03-30")
    async def test_parse_dates(
        self, parser: ChannelMarkerParser, sample_csv: str
    ) -> None:
        """Test that dates are parsed correctly."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=sample_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)

                matt = [e for e in events if e.title == "Where Ya At, Matt?"][0]
                assert matt.date.year == 2026
                assert matt.date.month == 3
                assert matt.date.day == 31

    @pytest.mark.asyncio
    @freeze_time("2026-03-30")
    async def test_parse_with_redirect(
        self, parser: ChannelMarkerParser, sample_csv: str
    ) -> None:
        """Test parsing with Google CDN redirect."""
        redirect_url = "https://doc-0s-3s-sheets.googleusercontent.com/pub/example/csv"

        with aioresponses() as m:
            m.get(parser.venue.url, status=307, headers={"Location": redirect_url})
            m.get(redirect_url, status=200, body=sample_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)
                assert len(events) > 0

    # ERROR HANDLING TESTS

    @pytest.mark.asyncio
    async def test_parse_empty_csv(self, parser: ChannelMarkerParser) -> None:
        """Test parsing when CSV is empty."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body="")

            async with aiohttp.ClientSession() as session:
                with pytest.raises(ValueError, match="Failed to parse CSV data"):
                    await parser.parse(session)

    @pytest.mark.asyncio
    async def test_parse_header_only_csv(self, parser: ChannelMarkerParser) -> None:
        """Test parsing when CSV has only headers."""
        header_only_csv = "DATE,FOOD TRUCK,TIME,EVENT"

        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=header_only_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)
                assert len(events) == 0

    @pytest.mark.asyncio
    async def test_parse_network_error(self, parser: ChannelMarkerParser) -> None:
        """Test handling of network errors."""
        with aioresponses() as m:
            m.get(parser.venue.url, exception=aiohttp.ClientError("Network error"))

            async with aiohttp.ClientSession() as session:
                with pytest.raises(ValueError, match="Failed to parse CSV data"):
                    await parser.parse(session)

    @pytest.mark.asyncio
    async def test_parse_http_error(self, parser: ChannelMarkerParser) -> None:
        """Test handling of HTTP errors."""
        with aioresponses() as m:
            m.get(parser.venue.url, status=404)

            async with aiohttp.ClientSession() as session:
                with pytest.raises(ValueError, match="Failed to parse CSV data"):
                    await parser.parse(session)

    @pytest.mark.asyncio
    async def test_parse_malformed_csv(self, parser: ChannelMarkerParser) -> None:
        """Test handling of malformed CSV data."""
        malformed_csv = """Incomplete row,missing
Another,incomplete"""

        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=malformed_csv)

            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)
                assert len(events) == 0

    # TITLE CASE TESTS

    def test_title_case_preserves_apostrophes(
        self, parser: ChannelMarkerParser
    ) -> None:
        """Title-casing must not capitalize the letter after an apostrophe."""
        assert parser._title_case("FINN ANTHONY'S") == "Finn Anthony's"
        assert parser._title_case("WHERE YA AT, MATT?") == "Where Ya At, Matt?"
        assert parser._title_case("  CHUCK'S HOP SHOP  ") == "Chuck's Hop Shop"

    def test_title_case_handles_curly_apostrophes(
        self, parser: ChannelMarkerParser
    ) -> None:
        """Google Sheets may emit a curly apostrophe (U+2019) instead of '."""
        assert parser._title_case("FINN ANTHONY\u2019S") == "Finn Anthony\u2019s"

    def test_title_case_handles_accented_letters(
        self, parser: ChannelMarkerParser
    ) -> None:
        """Accented letters are part of the word, not a boundary."""
        assert parser._title_case("JALAPEÑOS") == "Jalapeños"
        assert parser._title_case("JOSÉ'S TACOS") == "José's Tacos"
        assert parser._title_case("CAFÉ CRÊPE") == "Café Crêpe"

    # OLD DATED FORMAT, ROW BY ROW

    @freeze_time("2026-03-30")
    def test_dated_row(self, parser: ChannelMarkerParser) -> None:
        events = parser._parse_rows(
            [["3/31/26", "WHERE YA AT, MATT?", "5PM-8PM", "MUSIC BINGO (7-9PM)"]]
        )
        assert len(events) == 1
        event = events[0]
        assert event.venue_key == "channel-marker"
        assert event.venue_name == "Channel Marker Cider"
        assert event.title == "Where Ya At, Matt?"
        assert event.date == datetime(2026, 3, 31)
        assert event.start_time == datetime(2026, 3, 31, 17)
        assert event.end_time == datetime(2026, 3, 31, 20)
        assert event.extraction_method == "csv"

    @freeze_time("2026-03-30")
    def test_dated_row_without_truck(self, parser: ChannelMarkerParser) -> None:
        assert parser._parse_rows([["4/7/26", "", "", "MUSIC BINGO (7-9PM)"]]) == []

    @freeze_time("2026-03-30")
    def test_dated_row_without_time_column(self, parser: ChannelMarkerParser) -> None:
        events = parser._parse_rows([["3/31/26", "Some Truck"]])
        assert [e.title for e in events] == ["Some Truck"]
        assert events[0].start_time is None

    def test_empty_row(self, parser: ChannelMarkerParser) -> None:
        assert parser._parse_rows([["", "", "", ""], []]) == []


# A Monday, 10AM Pacific.
MONDAY = "2026-11-30 18:00:00"
TRUCK = "TACOS AND BURGERS EXPRESS"


def by_date(events: List[Event]) -> Dict[date, List[Event]]:
    grouped: Dict[date, List[Event]] = {}
    for event in events:
        grouped.setdefault(event.date.date(), []).append(event)
    return grouped


def hours(events: List[Event]) -> List[str]:
    """Render times as '10:00-21:00' strings for readable assertions."""
    rendered = []
    for event in events:
        start = f"{event.start_time:%H:%M}" if event.start_time else "?"
        end = f"{event.end_time:%H:%M}" if event.end_time else "?"
        rendered.append(f"{start}-{end}")
    return rendered


class TestWeeklyFormat:
    """The permanent-truck format: one row per weekday, repeating."""

    @pytest.fixture
    def parser(self) -> ChannelMarkerParser:
        return ChannelMarkerParser(
            Venue(
                key="channel-marker",
                name="Channel Marker Cider",
                url="https://example.com/sheet.csv",
            )
        )

    @pytest.fixture
    def weekly_csv(self, csv_fixtures_dir: Path) -> str:
        """The example sheet sent to Channel Marker, notes and all."""
        return (csv_fixtures_dir / "channel_marker_weekly.csv").read_text()

    @staticmethod
    def grid(**overrides: str) -> List[List[str]]:
        """Seven weekday rows, 10AM-9PM, with 'truck|time' overrides by day."""
        rows = [["DAY", "FOOD TRUCK", "TIME"]]
        for day in (
            "MONDAY",
            "TUESDAY",
            "WEDNESDAY",
            "THURSDAY",
            "FRIDAY",
            "SATURDAY",
            "SUNDAY",
        ):
            truck, _, time = overrides.get(day.lower(), f"{TRUCK}|10AM-9PM").partition(
                "|"
            )
            rows.append([day, truck, time])
        return rows

    @pytest.mark.asyncio
    @freeze_time(MONDAY)
    async def test_example_sheet_end_to_end(
        self, parser: ChannelMarkerParser, weekly_csv: str
    ) -> None:
        with aioresponses() as m:
            m.get(parser.venue.url, status=200, body=weekly_csv)
            async with aiohttp.ClientSession() as session:
                events = await parser.parse(session)

        days = by_date(events)
        assert date(2026, 11, 30) not in days  # Monday CLOSED
        for offset in range(1, 6):  # Tue-Sat
            assert hours(days[date(2026, 11, 30) + timedelta(days=offset)]) == [
                "10:00-21:00"
            ]
        assert hours(days[date(2026, 12, 6)]) == ["11:00-18:00"]  # Sunday
        assert {e.title for e in events} == {"Tacos And Burgers Express"}
        assert {e.extraction_method for e in events} == {"csv"}

    @freeze_time(MONDAY)
    def test_example_sheet_is_read_without_warnings(
        self,
        parser: ChannelMarkerParser,
        weekly_csv: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        parser._parse_rows([line.split(",") for line in weekly_csv.splitlines()])
        assert caplog.records == []

    @freeze_time(MONDAY)
    def test_covers_the_whole_site_window(self, parser: ChannelMarkerParser) -> None:
        """The coordinator keeps today through today+7 inclusive."""
        days = by_date(parser._parse_rows(self.grid()))
        for offset in range(0, 8):
            assert date(2026, 11, 30) + timedelta(days=offset) in days
        assert min(days) == date(2026, 11, 30)

    @freeze_time("2026-12-01 07:30:00")  # still Monday 11:30PM in Seattle
    def test_today_is_pacific_not_utc(self, parser: ChannelMarkerParser) -> None:
        days = by_date(parser._parse_rows(self.grid()))
        assert min(days) == date(2026, 11, 30)

    @freeze_time("2026-12-28 18:00:00")
    def test_rolls_over_new_year(self, parser: ChannelMarkerParser) -> None:
        days = by_date(parser._parse_rows(self.grid()))
        assert date(2026, 12, 31) in days
        assert date(2027, 1, 1) in days

    @freeze_time("2027-03-12 18:00:00")  # spring forward is Sun 3/14/27
    def test_wall_clock_hours_hold_across_dst(
        self, parser: ChannelMarkerParser
    ) -> None:
        days = by_date(parser._parse_rows(self.grid()))
        assert hours(days[date(2027, 3, 13)]) == ["10:00-21:00"]
        assert hours(days[date(2027, 3, 14)]) == ["10:00-21:00"]

    @freeze_time(MONDAY)
    def test_output_is_deterministic(self, parser: ChannelMarkerParser) -> None:
        assert parser._parse_rows(self.grid()) == parser._parse_rows(self.grid())

    @pytest.mark.parametrize(
        "cell",
        [
            "CLOSED|",
            "CLOSED|10AM-9PM",
            "closed!|",
            "no truck|",
            "N/A|",
            "|",
            f"{TRUCK}|CLOSED",
            "|CLOSED",
        ],
    )
    @freeze_time(MONDAY)
    def test_closed_days(self, parser: ChannelMarkerParser, cell: str) -> None:
        days = by_date(parser._parse_rows(self.grid(wednesday=cell)))
        assert date(2026, 12, 2) not in days
        assert date(2026, 12, 1) in days
        assert date(2026, 12, 3) in days

    @freeze_time(MONDAY)
    def test_blank_time_lists_truck_without_hours(
        self, parser: ChannelMarkerParser
    ) -> None:
        days = by_date(parser._parse_rows(self.grid(wednesday=f"{TRUCK}|")))
        assert hours(days[date(2026, 12, 2)]) == ["?-?"]

    @pytest.mark.parametrize("unknown", ["N/A", "n/a", "-", "TBD", "?"])
    @freeze_time(MONDAY)
    def test_unknown_time_is_not_closed(
        self, parser: ChannelMarkerParser, unknown: str
    ) -> None:
        days = by_date(parser._parse_rows(self.grid(wednesday=f"{TRUCK}|{unknown}")))
        assert hours(days[date(2026, 12, 2)]) == ["?-?"]

    @pytest.mark.parametrize(
        "row", [["WEDNESDAY", "", "10AM-9PM"], ["", TRUCK, "10AM-9PM"]]
    )
    @freeze_time(MONDAY)
    def test_half_filled_row_warns(
        self,
        parser: ChannelMarkerParser,
        row: List[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Merged cells export as blanks, so don't drop these silently."""
        assert parser._parse_rows([row]) == []
        assert "Row 1" in caplog.text

    @freeze_time(MONDAY)
    def test_unreadable_time_keeps_truck_and_warns(
        self, parser: ChannelMarkerParser, caplog: pytest.LogCaptureFixture
    ) -> None:
        rows = self.grid(wednesday=f"{TRUCK}|10ish, call ahead")
        days = by_date(parser._parse_rows(rows))
        assert hours(days[date(2026, 12, 2)]) == ["?-?"]
        assert "10ish, call ahead" in caplog.text

    @freeze_time(MONDAY)
    def test_unreadable_day_warns_but_keeps_the_rest(
        self, parser: ChannelMarkerParser, caplog: pytest.LogCaptureFixture
    ) -> None:
        rows = self.grid() + [["blursday", TRUCK, "10AM-9PM"]]
        assert len(by_date(parser._parse_rows(rows))) >= 8
        assert "blursday" in caplog.text

    @freeze_time(MONDAY)
    def test_different_trucks_on_different_days(
        self, parser: ChannelMarkerParser
    ) -> None:
        days = by_date(parser._parse_rows(self.grid(friday="KAOSAMAI|5PM-9PM")))
        assert [e.title for e in days[date(2026, 12, 4)]] == ["Kaosamai"]

    @freeze_time(MONDAY)
    def test_past_midnight_ends_the_next_day(self, parser: ChannelMarkerParser) -> None:
        days = by_date(parser._parse_rows(self.grid(friday=f"{TRUCK}|5PM-1AM")))
        event = days[date(2026, 12, 4)][0]
        assert event.start_time == datetime(2026, 12, 4, 17)
        assert event.end_time == datetime(2026, 12, 5, 1)

    @freeze_time(MONDAY)
    def test_split_hours_in_one_cell(self, parser: ChannelMarkerParser) -> None:
        rows = self.grid(friday=f"{TRUCK}|11AM-2PM, 5PM-9PM")
        days = by_date(parser._parse_rows(rows))
        assert hours(days[date(2026, 12, 4)]) == ["11:00-14:00", "17:00-21:00"]

    @freeze_time(MONDAY)
    def test_split_hours_in_two_rows(self, parser: ChannelMarkerParser) -> None:
        rows = self.grid(friday=f"{TRUCK}|11AM-2PM") + [["FRI", TRUCK, "5PM-9PM"]]
        days = by_date(parser._parse_rows(rows))
        assert hours(days[date(2026, 12, 4)]) == ["11:00-14:00", "17:00-21:00"]

    @freeze_time(MONDAY)
    def test_day_ranges(self, parser: ChannelMarkerParser) -> None:
        days = by_date(
            parser._parse_rows(
                [
                    ["Tues-Fri", TRUCK, "10am to 9pm"],
                    ["Sat & Sun", TRUCK, "noon - 6"],
                ]
            )
        )
        assert date(2026, 11, 30) not in days
        assert hours(days[date(2026, 12, 1)]) == ["10:00-21:00"]
        assert hours(days[date(2026, 12, 4)]) == ["10:00-21:00"]
        assert hours(days[date(2026, 12, 6)]) == ["12:00-18:00"]

    @freeze_time(MONDAY)
    def test_specific_day_beats_daily(self, parser: ChannelMarkerParser) -> None:
        days = by_date(
            parser._parse_rows(
                [
                    ["DAILY", TRUCK, "10AM-9PM"],
                    ["SUNDAY", TRUCK, "11AM-6PM"],
                    ["MONDAY", "CLOSED", ""],
                ]
            )
        )
        assert date(2026, 11, 30) not in days
        assert hours(days[date(2026, 12, 1)]) == ["10:00-21:00"]
        assert hours(days[date(2026, 12, 6)]) == ["11:00-18:00"]

    # LAYOUT SLIPS

    @freeze_time(MONDAY)
    def test_header_missing_does_not_lose_the_first_row(
        self, parser: ChannelMarkerParser
    ) -> None:
        days = by_date(parser._parse_rows(self.grid()[1:]))
        assert date(2026, 11, 30) in days

    @freeze_time(MONDAY)
    def test_pasted_one_cell_over_and_down(self, parser: ChannelMarkerParser) -> None:
        shifted = [["", "", "", ""]] + [[""] + row for row in self.grid()]
        assert parser._parse_rows(shifted) == parser._parse_rows(self.grid())

    @freeze_time(MONDAY)
    def test_pasted_twice_does_not_duplicate(self, parser: ChannelMarkerParser) -> None:
        assert parser._parse_rows(self.grid() * 2) == parser._parse_rows(self.grid())

    @freeze_time(MONDAY)
    def test_old_four_column_header_still_works(
        self, parser: ChannelMarkerParser
    ) -> None:
        rows = [["DATE", "FOOD TRUCK", "TIME", "EVENT"]]
        rows += [row + ["TRIVIA (7-9PM)"] for row in self.grid()[1:]]
        assert parser._parse_rows(rows) == parser._parse_rows(self.grid())

    @freeze_time(MONDAY)
    def test_byte_order_mark_on_header(self, parser: ChannelMarkerParser) -> None:
        rows = self.grid()
        rows[0][0] = "﻿DAY"
        assert parser._parse_rows(rows) == parser._parse_rows(self.grid())


class TestSwitchingFormats:
    """Dated, ranged and weekday rows can appear in any mix."""

    @pytest.fixture
    def parser(self) -> ChannelMarkerParser:
        return ChannelMarkerParser(
            Venue(
                key="channel-marker",
                name="Channel Marker Cider",
                url="https://example.com/sheet.csv",
            )
        )

    WEEKLY = [["DAILY", TRUCK, "10AM-9PM"]]

    @freeze_time(MONDAY)
    def test_weekly_pasted_below_old_dated_rows(
        self, parser: ChannelMarkerParser, csv_fixtures_dir: Path
    ) -> None:
        sample = (csv_fixtures_dir / "channel_marker_sample.csv").read_text()
        old = list(csv.reader(io.StringIO(sample)))
        days = by_date(parser._parse_rows(old + self.WEEKLY))
        assert hours(days[date(2026, 12, 1)]) == ["10:00-21:00"]

    @freeze_time(MONDAY)
    def test_dated_closure_beats_weekly(self, parser: ChannelMarkerParser) -> None:
        days = by_date(parser._parse_rows(self.WEEKLY + [["12/3/26", "CLOSED", ""]]))
        assert date(2026, 12, 3) not in days
        assert date(2026, 12, 4) in days

    @freeze_time(MONDAY)
    def test_dated_hours_beat_weekly(self, parser: ChannelMarkerParser) -> None:
        days = by_date(
            parser._parse_rows(self.WEEKLY + [["12/3/26", TRUCK, "10AM-3PM"]])
        )
        assert hours(days[date(2026, 12, 3)]) == ["10:00-15:00"]

    @freeze_time(MONDAY)
    def test_blank_dated_row_falls_through_to_weekly(
        self, parser: ChannelMarkerParser
    ) -> None:
        """The old sheet is full of blank placeholder rows."""
        rows = self.WEEKLY + [["12/3/26", " ", " ", "TRIVIA (7-9PM)"]]
        days = by_date(parser._parse_rows(rows))
        assert hours(days[date(2026, 12, 3)]) == ["10:00-21:00"]

    @freeze_time("2026-12-21 18:00:00")
    def test_closed_date_range_beats_weekly(self, parser: ChannelMarkerParser) -> None:
        days = by_date(
            parser._parse_rows(self.WEEKLY + [["12/24-12/26", "CLOSED", ""]])
        )
        assert date(2026, 12, 23) in days
        for day in (24, 25, 26):
            assert date(2026, 12, day) not in days
        assert date(2026, 12, 27) in days

    @freeze_time("2026-12-21 18:00:00")
    def test_single_date_beats_a_range_around_it(
        self, parser: ChannelMarkerParser
    ) -> None:
        days = by_date(
            parser._parse_rows(
                [
                    ["12/24-12/26", "CLOSED", ""],
                    ["12/24", TRUCK, "10AM-2PM"],
                ]
            )
        )
        assert hours(days[date(2026, 12, 24)]) == ["10:00-14:00"]
        assert date(2026, 12, 25) not in days

    # THE ROW CHANNEL MARKER IMPROVISED

    RANGE_ROW = ["11/30/26-11/30/27", "Tacos and Burgers Express", "10am-9pm", ""]

    @freeze_time(MONDAY)
    def test_improvised_range_row_reads_as_daily(
        self, parser: ChannelMarkerParser
    ) -> None:
        days = by_date(parser._parse_rows([self.RANGE_ROW]))
        for offset in range(0, 8):
            assert hours(days[date(2026, 11, 30) + timedelta(days=offset)]) == [
                "10:00-21:00"
            ]

    @freeze_time("2027-11-28 18:00:00")
    def test_range_row_stops_at_its_end(self, parser: ChannelMarkerParser) -> None:
        days = by_date(parser._parse_rows([self.RANGE_ROW]))
        assert max(days) == date(2027, 11, 30)

    @freeze_time("2026-11-25 18:00:00")
    def test_range_row_waits_for_its_start(self, parser: ChannelMarkerParser) -> None:
        days = by_date(parser._parse_rows([self.RANGE_ROW]))
        assert min(days) == date(2026, 11, 30)

    @freeze_time(MONDAY)
    def test_weekly_grid_replaces_a_leftover_long_range(
        self, parser: ChannelMarkerParser
    ) -> None:
        """A forgotten year-long row must not undo 'MONDAY CLOSED'."""
        rows = [
            self.RANGE_ROW,
            ["MONDAY", "CLOSED", ""],
            ["TUESDAY", TRUCK, "11AM-7PM"],
        ]
        days = by_date(parser._parse_rows(rows))
        assert set(days) == {date(2026, 12, 1), date(2026, 12, 8)}
        assert hours(days[date(2026, 12, 1)]) == ["11:00-19:00"]
