"""Tests for the forgiving hand-typed schedule readers."""

import time
from datetime import date
from typing import List, Optional, Tuple

import pytest

from around_the_grounds.utils.schedule_text import (
    is_closed,
    parse_date,
    parse_date_span,
    parse_time_slots,
    parse_weekdays,
)

TODAY = date(2026, 11, 30)  # a Monday


def at(hour: int, minute: int = 0) -> int:
    """Minutes after midnight. Hours of 24+ are the next calendar day."""
    return hour * 60 + minute


TEN_TO_NINE = [(at(10), at(21))]


class TestTimeSlots:
    @pytest.mark.parametrize(
        "text",
        [
            "10AM-9PM",
            "10am-9pm",
            "10AM - 9PM",
            "  10 AM  -  9 PM  ",
            "10AM–9PM",  # en dash
            "10AM—9PM",  # em dash
            "10AM−9PM",  # minus sign
            "10AM - 9PM",  # non-breaking spaces
            "10AM / 9PM",
            "10AM/9PM",
            "10AM to 9PM",
            "10am until 9pm",
            "10am til 9pm",
            "10am 'til 9pm",
            "10am thru 9pm",
            "10AM ~ 9PM",
            "10AM > 9PM",
            "10AM → 9PM",
            "10AM | 9PM",
            "10AM, 9PM",
            "10AM 9PM",
            "10 a.m. - 9 p.m.",
            "10 A.M. to 9 P.M",
            "10A-9P",
            "10a - 9p",
            "10:00AM-9:00PM",
            "10:00:00 AM - 9:00:00 PM",
            "10.00am-9.00pm",
            "1000am-900pm",
            "10-9PM",
            "10AM-9",
            "10-9",
            "10 - 9",
            "10 to 9",
            "10:00-21:00",
            "10:00 - 21:00",
            "from 10am to 9pm",
            "open 10am-9pm",
            "Hours: 10am-9pm",
            "(10AM-9PM)",
            "10AM-9PM daily",
            "10AM-9PM.",
            "10AM-9PM PT",
            "10AM--9PM",
        ],
    )
    def test_spellings_of_ten_to_nine(self, text: str) -> None:
        assert parse_time_slots(text) == TEN_TO_NINE

    @pytest.mark.parametrize(
        "text, expected",
        [
            # Formats the sheet has always used
            ("5PM-8PM", [(at(17), at(20))]),
            ("11AM-3PM", [(at(11), at(15))]),
            ("5:30PM-8PM", [(at(17, 30), at(20))]),
            ("11:15AM-2:45PM", [(at(11, 15), at(14, 45))]),
            ("5-8PM", [(at(17), at(20))]),
            ("11-3PM", [(at(11), at(15))]),
            # Minutes
            ("10.30am-2.15pm", [(at(10, 30), at(14, 15))]),
            ("530pm-8pm", [(at(17, 30), at(20))]),
            ("5:30-8", [(at(17, 30), at(20))]),
            # Noon and midnight
            ("NOON-9PM", [(at(12), at(21))]),
            ("12 noon to 9pm", [(at(12), at(21))]),
            ("11am-noon", [(at(11), at(12))]),
            ("12PM-3PM", [(at(12), at(15))]),
            ("12-3PM", [(at(12), at(15))]),
            ("9PM-MIDNIGHT", [(at(21), at(24))]),
            # Past midnight lands on the next day, never before the start
            ("5PM-12AM", [(at(17), at(24))]),
            ("5PM-1AM", [(at(17), at(25))]),
            ("5-12AM", [(at(17), at(24))]),
            ("5PM-12", [(at(17), at(24))]),
            ("8PM-1", [(at(20), at(25))]),
            # Missing AM/PM: assume it ends PM
            ("5-9", [(at(17), at(21))]),
            ("11-2", [(at(11), at(14))]),
            ("9-11", [(at(21), at(23))]),
            ("5PM-9", [(at(17), at(21))]),
            ("9AM-11", [(at(9), at(23))]),
            ("10AM-12", [(at(10), at(12))]),
            # 24-hour
            ("17:00-21:30", [(at(17), at(21, 30))]),
            ("09:00-17:00", [(at(9), at(17))]),
            ("5PM-21:00", [(at(17), at(21))]),
        ],
    )
    def test_ranges(self, text: str, expected: List[Tuple[int, int]]) -> None:
        assert parse_time_slots(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "11AM-2PM, 5PM-9PM",
            "11AM-2PM / 5PM-9PM",
            "11AM-2PM & 5PM-9PM",
            "11am-2pm and 5pm-9pm",
            "11AM-2PM\n5PM-9PM",
            "11-2, 5-9PM",
            "11-2 / 5-9",
        ],
    )
    def test_split_hours(self, text: str) -> None:
        assert parse_time_slots(text) == [(at(11), at(14)), (at(17), at(21))]

    @pytest.mark.parametrize(
        "text",
        [
            "5PM",
            "5 p.m.",
            "5:00 PM",  # what a US-locale sheet turns "5pm" into
            "17:00",
            "5PM-LATE",
            "5pm - close",
            "5PM til sold out",
            "5pm onwards",
            "5PM+",
            "from 5pm",
            "5PM-",
        ],
    )
    def test_start_only(self, text: str) -> None:
        assert parse_time_slots(text) == [(at(17), None)]

    @pytest.mark.parametrize("text", ["5PM-9PM or sold out", "5PM-9PM (kitchen open)"])
    def test_clear_range_inside_other_words(self, text: str) -> None:
        assert parse_time_slots(text) == [(at(17), at(21))]

    @pytest.mark.parametrize(
        "text", ["", "   ", "TBD", "tba", "?", "N/A", "-", "varies"]
    )
    def test_hours_deliberately_unknown(self, text: str) -> None:
        assert parse_time_slots(text) == []

    @pytest.mark.parametrize(
        "text",
        [
            "sometime",
            "usually 10ish, call ahead",
            "5:99PM-8PM",
            "13PM-9PM",
            "25:00-26:00",
            "10",  # AM or PM?
            "10:30",
            "5-12",  # noon or midnight?
            "until 9PM",  # end only
            "10AM-2PM-9PM",
            "10PM-9PM",  # 23 hours: almost certainly a typo
            "9AM-9AM",
            "lunch and dinner",
            "bingo 7-9PM, truck 5PM-8PM",  # which one is the truck?
        ],
    )
    def test_unreadable_or_ambiguous_hours_are_not_guessed(self, text: str) -> None:
        assert parse_time_slots(text) is None


class TestWeekdays:
    @pytest.mark.parametrize(
        "text, expected",
        [
            ("MONDAY", {0}),
            ("monday", {0}),
            ("  Monday ", {0}),
            ("Mon", {0}),
            ("Mon.", {0}),
            ("MONDAYS", {0}),
            ("Monday:", {0}),
            ("every Monday", {0}),
            ("Tue", {1}),
            ("Tues.", {1}),
            ("weds", {2}),
            ("Thu", {3}),
            ("Thur", {3}),
            ("thurs", {3}),
            ("thursdays", {3}),
            ("Th", {3}),
            ("FRI", {4}),
            ("Sat", {5}),
            ("SUNDAY", {6}),
            # Typos
            ("WENSDAY", {2}),
            ("Wendesday", {2}),
            ("Thrusday", {3}),
            ("Saterday", {5}),
            # Ranges
            ("MON-FRI", {0, 1, 2, 3, 4}),
            ("Mon – Fri", {0, 1, 2, 3, 4}),
            ("Monday thru Friday", {0, 1, 2, 3, 4}),
            ("Tues to Sun", {1, 2, 3, 4, 5, 6}),
            ("SAT-MON", {5, 6, 0}),  # wraps the week
            # Lists
            ("Sat & Sun", {5, 6}),
            ("SAT/SUN", {5, 6}),
            ("Mon, Wed and Fri", {0, 2, 4}),
            ("Tue-Thu, Sat", {1, 2, 3, 5}),
            # Groups
            ("DAILY", set(range(7))),
            ("Every day", set(range(7))),
            ("everyday", set(range(7))),
            ("7 days", set(range(7))),
            ("7 days a week", set(range(7))),
            ("weekdays", {0, 1, 2, 3, 4}),
            ("Weekends", {5, 6}),
        ],
    )
    def test_readable(self, text: str, expected: set) -> None:
        assert parse_weekdays(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "-",
            "DAY",
            "DATE",
            "11/30/26",
            "someday",
            "holiday",
            "today",
            "MON-",
            "-FRI",
            "Make 'Food Truck' CLOSED to exclude it for that day",
        ],
    )
    def test_not_weekdays(self, text: str) -> None:
        assert parse_weekdays(text) is None


class TestDates:
    @pytest.mark.parametrize(
        "text",
        [
            "12/25/26",
            "12/25/2026",
            " 12 / 25 / 26 ",
            "12-25-26",
            "12.25.2026",
            "2026-12-25",
            "Dec 25",
            "Dec. 25, 2026",
            "December 25th",
            "25 Dec 2026",
            "Fri 12/25/26",
            "Friday, December 25",
            "12/25",
        ],
    )
    def test_spellings_of_christmas(self, text: str) -> None:
        assert parse_date(text, TODAY) == date(2026, 12, 25)

    def test_old_sheet_formats(self) -> None:
        assert parse_date("3/31/26", TODAY) == date(2026, 3, 31)
        assert parse_date("4/29", date(2026, 3, 30)) == date(2026, 4, 29)

    def test_missing_year_means_the_nearest_one(self) -> None:
        # A holiday closure typed in late November.
        assert parse_date("1/1", TODAY) == date(2027, 1, 1)
        # Last month's row, read just after New Year.
        assert parse_date("12/25", date(2027, 1, 2)) == date(2026, 12, 25)

    def test_leap_day_without_a_year(self) -> None:
        assert parse_date("2/29", date(2028, 2, 1)) == date(2028, 2, 29)
        assert parse_date("2/29", date(2026, 2, 1)) is None

    @pytest.mark.parametrize(
        "text",
        ["", "not-a-date", "13/1/26", "1/32/26", "2/30/26", "MONDAY", "Marathon 5"],
    )
    def test_invalid(self, text: str) -> None:
        assert parse_date(text, TODAY) is None


class TestDateSpans:
    @pytest.mark.parametrize(
        "text",
        [
            "11/30/26-11/30/27",  # exactly what Channel Marker typed
            "11/30/26 - 11/30/27",
            "11/30/26 – 11/30/27",
            "11/30/26 to 11/30/27",
            "11/30/2026 thru 11/30/2027",
        ],
    )
    def test_standing_year(self, text: str) -> None:
        assert parse_date_span(text, TODAY) == (date(2026, 11, 30), date(2027, 11, 30))

    def test_single_date_is_a_one_day_span(self) -> None:
        christmas = date(2026, 12, 25)
        assert parse_date_span("12/25/26", TODAY) == (christmas, christmas)
        assert parse_date_span("12-25-26", TODAY) == (christmas, christmas)

    def test_yearless_span_across_new_year(self) -> None:
        expected = (date(2026, 12, 24), date(2027, 1, 2))
        assert parse_date_span("12/24-1/2", TODAY) == expected

    @pytest.mark.parametrize(
        "text", ["", "MON-FRI", "11/30/27-11/30/26", "12/24-", "soon to later"]
    )
    def test_invalid(self, text: str) -> None:
        assert parse_date_span(text, TODAY) is None


class TestClosed:
    @pytest.mark.parametrize(
        "text",
        [
            "CLOSED",
            "closed",
            " Closed ",
            "CLOSED!",
            "(closed)",
            "*CLOSED*",
            "Closed for Thanksgiving",
            "CLOSED - holiday",
            "close",
            "no truck",
            "No food truck",
            "no trucks today",
            "none",
            "N/A",
            "n/a",
            "na",
            "off",
            "-",
            "—",
        ],
    )
    def test_closed(self, text: str) -> None:
        assert is_closed(text)

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "TACOS AND BURGERS EXPRESS",
            "Close Encounters Tacos",
            "No Bones About It",
            "NOW MAKE ME A SANDWICH",
            "Off The Rez",
            "Nana's Kitchen",
            "Nonesuch BBQ",
        ],
    )
    def test_real_names_are_not_closed(self, text: str) -> None:
        assert not is_closed(text)


def test_never_raises_on_junk() -> None:
    junk: List[Optional[str]] = ["﻿", "​", "🌮", "=A1", "#REF!", "9" * 50]
    for text in junk:
        assert text is not None
        parse_time_slots(text)
        parse_weekdays(text)
        parse_date(text, TODAY)
        parse_date_span(text, TODAY)
        is_closed(text)


@pytest.mark.parametrize(
    "text",
    ["mon-" * 12000, "1/" * 25000, "to " * 16000 + "x"],
    ids=["days", "dates", "times"],
)
def test_huge_cells_are_rejected_quickly(text: str) -> None:
    """Sheets allows 50,000 characters in a cell; don't stall the scrape on one."""
    started = time.perf_counter()
    assert parse_time_slots(text) is None
    assert parse_weekdays(text) is None
    assert parse_date_span(text, TODAY) is None
    assert not is_closed(text)
    assert time.perf_counter() - started < 1
