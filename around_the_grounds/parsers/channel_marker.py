"""
Channel Marker Cider parser.

Reads a Google Sheets CSV export the venue edits by hand. The first three
columns matter: DAY (or DATE), FOOD TRUCK, TIME. Anything to the right is
ignored.

What the first column holds decides how a row behaves, so the venue can switch
formats, or mix them, without any configuration:

* a weekday ("MONDAY", "Tue-Sun", "daily") repeats every week
* a date ("12/25/26") applies to that day only, and overrides weekday rows
* a date range ("11/30/26-11/30/27") applies to every day in it
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import FrozenSet, List, Optional, Sequence, Tuple

import aiohttp

from ..models import Event
from ..utils.schedule_text import (
    TimeSlot,
    is_closed,
    normalize,
    parse_date_span,
    parse_time_slots,
    parse_weekdays,
)
from ..utils.timezone_utils import now_in_pacific_naive
from .base import BaseParser

# The coordinator publishes today through today+7. One spare day covers a
# scrape that straddles midnight.
HORIZON_DAYS = 8

# A date range up to this long is a one-off ("12/24-12/26"); a longer one is a
# standing schedule, which a weekday grid replaces.
MAX_EXCEPTION_DAYS = 31

DAY_HEADERS = {"day", "days", "date", "dates", "day/date", "day of week"}
TRUCK_HEADERS = {"food truck", "food trucks", "truck", "trucks"}
TIME_HEADERS = {"time", "times", "hours"}


@dataclass(frozen=True)
class ScheduleRow:
    """One understood row. Exactly one of weekdays and span is set."""

    title: str
    closed: bool
    slots: Tuple[TimeSlot, ...]
    weekdays: FrozenSet[int] = frozenset()
    span: Optional[Tuple[date, date]] = None

    @property
    def breadth(self) -> int:
        """How many days the row covers; fewer means more specific."""
        if self.span:
            return (self.span[1] - self.span[0]).days + 1
        return len(self.weekdays)

    @property
    def is_exception(self) -> bool:
        """Whether the row overrides the regular weekly schedule."""
        return self.span is not None and (
            self.closed or self.breadth <= MAX_EXCEPTION_DAYS
        )

    def covers(self, day: date) -> bool:
        if self.span:
            return self.span[0] <= day <= self.span[1]
        return day.weekday() in self.weekdays


class ChannelMarkerParser(BaseParser):
    """Parser for Channel Marker Cider food truck schedule."""

    async def parse(self, session: aiohttp.ClientSession) -> List[Event]:
        """Parse food truck events from Google Sheets CSV."""
        try:
            csv_data = await self._fetch_csv(session, self.venue.url)
            if not csv_data:
                raise ValueError("Failed to fetch CSV data")

            rows = list(csv.reader(io.StringIO(csv_data)))
            events = self._parse_rows(rows)

            valid_events = self.filter_valid_events(events)
            self.logger.info(
                f"Parsed {len(valid_events)} valid events from {len(rows)} rows"
            )
            return valid_events

        except Exception as e:
            self.logger.error(f"Error parsing {self.venue.name}: {str(e)}")
            raise ValueError(f"Failed to parse CSV data: {str(e)}")

    async def _fetch_csv(
        self, session: aiohttp.ClientSession, url: str
    ) -> Optional[str]:
        """Fetch CSV data from URL, handling redirects."""
        try:
            self.logger.debug(f"Fetching CSV from: {url}")

            async with session.get(url, allow_redirects=True) as response:
                if response.status == 404:
                    raise ValueError(f"CSV not found (404): {url}")
                elif response.status == 403:
                    raise ValueError(f"Access forbidden (403): {url}")
                elif response.status == 500:
                    raise ValueError(f"Server error (500): {url}")
                elif response.status != 200:
                    raise ValueError(f"HTTP {response.status}: {url}")

                content = await response.text()

                if not content or len(content.strip()) == 0:
                    raise ValueError(f"Empty CSV response from: {url}")

                if str(response.url) != url:
                    self.logger.debug(f"CSV redirected to: {response.url}")

                return content

        except aiohttp.ClientError as e:
            raise ValueError(f"Network error fetching CSV {url}: {str(e)}")
        except Exception as e:
            if isinstance(e, ValueError):
                raise
            raise ValueError(f"Failed to fetch CSV from {url}: {str(e)}")

    def _parse_rows(self, rows: Sequence[Sequence[str]]) -> List[Event]:
        """Turn sheet rows into dated events."""
        today = now_in_pacific_naive().date()
        columns = self._find_columns(rows)

        schedule: List[ScheduleRow] = []
        for row_number, row in enumerate(rows, start=1):
            if self._header_columns(row):
                continue
            day_text, truck, time_text = (
                row[column].strip() if column < len(row) else "" for column in columns
            )
            try:
                parsed = self._parse_row(day_text, truck, time_text, today, row_number)
            except Exception as e:
                self.logger.warning(f"Error parsing row {row_number}: {row} - {e}")
                continue
            if parsed:
                schedule.append(parsed)

        return self._expand(schedule, today)

    def _header_columns(self, row: Sequence[str]) -> Optional[Tuple[int, int, int]]:
        """Return the (day, truck, time) columns if this is a header row."""
        day = truck = time = None
        for index, value in enumerate(row):
            label = normalize(value).strip(" :*.")
            if day is None and label in DAY_HEADERS:
                day = index
            elif truck is None and label in TRUCK_HEADERS:
                truck = index
            elif time is None and label in TIME_HEADERS:
                time = index
        if day is None or truck is None:
            return None
        return day, truck, truck + 1 if time is None else time

    def _find_columns(self, rows: Sequence[Sequence[str]]) -> Tuple[int, int, int]:
        """Locate the columns from the header, wherever it was pasted."""
        for row in rows:
            columns = self._header_columns(row)
            if columns:
                return columns
        return 0, 1, 2

    def _parse_row(
        self, day_text: str, truck: str, time_text: str, today: date, row_number: int
    ) -> Optional[ScheduleRow]:
        """Read one row, or return None when it says nothing.

        Rows without a day are notes. Rows without a truck are placeholders:
        the venue fills in dates (and sometimes times) long before booking.
        """
        slots = parse_time_slots(time_text)
        # "N/A" under TIME is unknown hours; "CLOSED" under TIME is closed.
        closed = is_closed(truck) or (slots is None and is_closed(time_text))
        weekdays = parse_weekdays(day_text)

        if not day_text or not (truck or closed):
            if slots and (truck or weekdays):
                self.logger.warning(
                    f"Row {row_number}: {time_text!r} needs both a day and a truck; "
                    f"found {day_text!r} and {truck!r}"
                )
            return None

        span = None if weekdays else parse_date_span(day_text, today)
        if weekdays is None and span is None:
            self.logger.warning(
                f"Row {row_number}: can't read day {day_text!r}; skipping {truck!r}"
            )
            return None

        if slots is None and not closed:
            self.logger.warning(
                f"Row {row_number}: can't read time {time_text!r}; "
                f"listing {truck!r} without hours"
            )

        return ScheduleRow(
            title=self._title_case(truck),
            closed=closed,
            slots=tuple(slots or ()),
            weekdays=weekdays or frozenset(),
            span=span,
        )

    def _expand(self, schedule: List[ScheduleRow], today: date) -> List[Event]:
        """Resolve rows into events, day by day.

        Single-date rows are always emitted; repeating rows only within the
        horizon, since they have no natural end.
        """
        days = {today + timedelta(days=offset) for offset in range(HORIZON_DAYS + 1)}
        days.update(row.span[0] for row in schedule if row.span and row.breadth == 1)

        events: List[Event] = []
        for day in sorted(days):
            day_events: List[Event] = []
            for row in self._rows_for(schedule, day):
                for event in self._build_events(row, day):
                    if event not in day_events:  # the grid pasted in twice
                        day_events.append(event)
            events.extend(day_events)
        return events

    @staticmethod
    def _rows_for(schedule: List[ScheduleRow], day: date) -> List[ScheduleRow]:
        """Pick the rows that apply to a day.

        Exceptions beat the regular schedule, and within each the narrowest
        row wins, so "SUNDAY" beats "DAILY". CLOSED beats a truck in a tie.
        """
        exceptions = [row for row in schedule if row.is_exception]
        weekly = [row for row in schedule if row.weekdays]
        standing = [row for row in schedule if row.span and not row.is_exception]

        for group in (exceptions, weekly or standing):
            matches = [row for row in group if row.covers(day)]
            if matches:
                narrowest = min(row.breadth for row in matches)
                winners = [row for row in matches if row.breadth == narrowest]
                return [] if any(row.closed for row in winners) else winners
        return []

    def _build_events(self, row: ScheduleRow, day: date) -> List[Event]:
        midnight = datetime(day.year, day.month, day.day)
        slots: Sequence[Tuple[Optional[int], Optional[int]]] = row.slots or (
            (None, None),
        )
        return [
            Event(
                venue_key=self.venue.key,
                venue_name=self.venue.name,
                title=row.title,
                date=midnight,
                start_time=(
                    None if start is None else midnight + timedelta(minutes=start)
                ),
                end_time=None if end is None else midnight + timedelta(minutes=end),
                description=None,
                extraction_method="csv",
            )
            for start, end in slots
        ]

    # A "word" is a run of Unicode letters, optionally joined by straight or
    # curly apostrophes. `[^\W\d_]` is the Unicode-aware letter class, so
    # accented names like "JALAPEÑOS" stay one word rather than splitting at
    # the "Ñ" the way an ASCII-only `[A-Za-z]+` would.
    TITLE_WORD_PATTERN = re.compile(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)*")

    def _title_case(self, name: str) -> str:
        """Title-case an ALL-CAPS name without capitalizing after apostrophes.

        `str.title()` turns "FINN ANTHONY'S" into "Finn Anthony'S".
        """
        return self.TITLE_WORD_PATTERN.sub(
            lambda m: m.group(0).capitalize(), name.strip()
        )
