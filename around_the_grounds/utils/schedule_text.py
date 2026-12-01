"""Forgiving readers for schedule text that people type by hand.

Venues that keep their own spreadsheet write "10AM-9PM", "10 a.m. to 9", and
"noon / 9" interchangeably. These helpers read whatever is clear and return
``None`` for anything that isn't: publishing no hours beats publishing wrong
ones. None of them raise on bad input.
"""

import difflib
import re
import unicodedata
from datetime import date
from typing import FrozenSet, List, NamedTuple, Optional, Set, Tuple

# Minutes after midnight. An end past midnight exceeds 24 * 60 rather than
# wrapping, so it always sorts after its start. ``None`` means open-ended.
TimeSlot = Tuple[int, Optional[int]]

DAY_MINUTES = 24 * 60

# A longer shift than this is a typo ("10PM-9PM"), not a schedule.
MAX_SHIFT_MINUTES = 16 * 60

# Anything longer is prose, and some patterns below slow down on huge input.
MAX_TEXT_LENGTH = 200

WEEKDAY_NAMES = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
MONTH_NAMES = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)

_DASHES = re.compile("[‐-―−]")
_INVISIBLE = re.compile("[​-‍⁠﻿]")


def normalize(text: str) -> str:
    """Lower-case, with plain spaces, dashes and apostrophes.

    Overlong text comes back as a single unreadable character.
    """
    if len(text) > MAX_TEXT_LENGTH:
        return "\ufffd"
    text = unicodedata.normalize("NFKC", _INVISIBLE.sub("", text)).lower()
    text = _DASHES.sub("-", text).replace("‘", "'").replace("’", "'")
    return " ".join(text.split())


# --------------------------------------------------------------------------
# Closed markers
# --------------------------------------------------------------------------

_CLOSED = re.compile(
    r"closed\b.*|close|off|none|no|n/?a|-+|no (?:food )?trucks?(?: .*)?"
)


def is_closed(text: str) -> bool:
    """Whether *text* says nobody is there, e.g. "CLOSED!" or "no truck"."""
    return bool(_CLOSED.fullmatch(normalize(text).strip(" !.,:;*()[]\"'")))


# --------------------------------------------------------------------------
# Weekdays
# --------------------------------------------------------------------------

_WEEKDAY_ALIASES = {
    **{name: index for index, name in enumerate(WEEKDAY_NAMES)},
    **{name[:3]: index for index, name in enumerate(WEEKDAY_NAMES)},
    **{name[:2]: index for index, name in enumerate(WEEKDAY_NAMES)},
    "tues": 1,
    "weds": 2,
    "thur": 3,
    "thurs": 3,
}
_WEEKDAY_GROUPS = {
    "daily": range(7),
    "weekday": range(5),
    "weekdays": range(5),
    "weekend": range(5, 7),
    "weekends": range(5, 7),
}
_EVERY_DAY = re.compile(
    r"every ?day|all (?:week|days)|(?:7|seven) days(?: (?:a|per) week)?"
)
_RANGE_WORDS = {"-", "~", "to", "thru", "through", "until", "till", "til"}
_LIST_WORDS = {",", "/", "&", "+", ";", "|", "and"}


def _weekday_index(word: str) -> Optional[int]:
    for candidate in (word, word[:-1] if word.endswith("s") else word):
        if candidate in _WEEKDAY_ALIASES:
            return _WEEKDAY_ALIASES[candidate]
    if len(word) >= 6:  # "wensday"; short words are too easy to mistake
        close = difflib.get_close_matches(word, WEEKDAY_NAMES, n=1, cutoff=0.8)
        if close:
            return _WEEKDAY_ALIASES[close[0]]
    return None


def parse_weekdays(text: str) -> Optional[FrozenSet[int]]:
    """Read "MONDAY", "Tues-Fri", "Sat & Sun" or "daily" (Monday == 0)."""
    text = normalize(text).replace(".", " ").replace("'", "").strip(" :;,")
    if _EVERY_DAY.fullmatch(text):
        return frozenset(range(7))
    text = re.sub(r"^(?:every|each|on) ", "", text)

    days: Set[int] = set()
    previous: Optional[int] = None
    in_range = False
    for word in re.findall(r"[a-z]+|\d+|[^\w\s]", text):
        if word in _RANGE_WORDS:
            if previous is None or in_range:
                return None
            in_range = True
            continue
        if word in _LIST_WORDS:
            if in_range:
                return None
            previous = None
            continue
        if word in _WEEKDAY_GROUPS and not in_range:
            days.update(_WEEKDAY_GROUPS[word])
            previous = None
            continue

        index = _weekday_index(word)
        if index is None:
            return None
        if in_range and previous is not None:
            length = (index - previous) % 7
            days.update((previous + step) % 7 for step in range(length + 1))
            previous, in_range = None, False
        else:
            days.add(index)
            previous = index

    if in_range or not days:
        return None
    return frozenset(days)


# --------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------

_SLASH_DATE = re.compile(r"(\d{1,2}) ?/ ?(\d{1,2})(?: ?/ ?(\d{4}|\d{2}))?")
_DASH_DATE = re.compile(r"(\d{1,2})[-.](\d{1,2})[-.](\d{4}|\d{2})")
_ISO_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_MONTH_FIRST = re.compile(r"([a-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?")
_DAY_FIRST = re.compile(r"(\d{1,2})(?:st|nd|rd|th)? ([a-z]{3,9})\.?(?:,? (\d{4}))?")
_SPAN_SEPARATOR = re.compile(r"-| (?:to|thru|through|until|till|til) ")


def _month_index(word: str) -> Optional[int]:
    if word == "sept":
        return 9
    for index, name in enumerate(MONTH_NAMES, start=1):
        if name.startswith(word):
            return index
    return None


def _build_date(
    year: Optional[str], month: int, day: int, today: date
) -> Optional[date]:
    """Build a date, choosing the nearest year when none was written."""
    if year:
        years = [int(year) + (2000 if len(year) == 2 else 0)]
    else:
        years = [today.year - 1, today.year, today.year + 1]

    candidates = []
    for candidate_year in years:
        try:
            candidates.append(date(candidate_year, month, day))
        except ValueError:
            continue
    if not candidates:
        return None
    return min(candidates, key=lambda candidate: abs((candidate - today).days))


def parse_date(text: str, today: date) -> Optional[date]:
    """Read one date: "12/25/26", "12/25", "Dec 25", "2026-12-25"."""
    text = normalize(text)
    prefix = re.match(r"([a-z]+)\.?,? +(?=\S)", text)
    if prefix and _weekday_index(prefix.group(1)) is not None:
        text = text[prefix.end() :]

    match = _SLASH_DATE.fullmatch(text) or _DASH_DATE.fullmatch(text)
    if match:
        return _build_date(
            match.group(3), int(match.group(1)), int(match.group(2)), today
        )
    match = _ISO_DATE.fullmatch(text)
    if match:
        return _build_date(
            match.group(1), int(match.group(2)), int(match.group(3)), today
        )
    match = _MONTH_FIRST.fullmatch(text)
    if match:
        month, day, year = match.group(1), match.group(2), match.group(3)
    else:
        match = _DAY_FIRST.fullmatch(text)
        if not match:
            return None
        day, month, year = match.group(1), match.group(2), match.group(3)
    month_number = _month_index(month)
    if month_number is None:
        return None
    return _build_date(year, month_number, int(day), today)


def parse_date_span(text: str, today: date) -> Optional[Tuple[date, date]]:
    """Read "11/30/26-11/30/27" inclusively. A single date spans itself."""
    single = parse_date(text, today)
    if single:
        return single, single

    text = normalize(text)
    for separator in _SPAN_SEPARATOR.finditer(text):
        right = text[separator.end() :].strip()
        start = parse_date(text[: separator.start()].strip(), today)
        end = parse_date(right, today)
        if start is None or end is None:
            continue
        if end < start and not re.search(r"\d/\d+/\d|\d{4}", right):
            end = _build_date(str(end.year + 1), end.month, end.day, today)
        if end is not None and start <= end:
            return start, end
    return None


# --------------------------------------------------------------------------
# Times
# --------------------------------------------------------------------------


class _Clock(NamedTuple):
    hour: int
    minute: int
    period: Optional[str]  # "a", "p" or None when not written
    military: bool  # Unmistakably 24-hour: "17:00", "09:00"

    def options(self) -> List[int]:
        """Every minute-of-day this could mean; empty when impossible."""
        if self.minute > 59:
            return []
        if self.period:
            if not 1 <= self.hour <= 12:
                return []
            offset = 12 if self.period == "p" else 0
            return [(self.hour % 12 + offset) * 60 + self.minute]
        if self.military:
            if self.hour > 24 or (self.hour == 24 and self.minute):
                return []
            return [self.hour % 24 * 60 + self.minute]
        return [
            self.hour % 12 * 60 + self.minute,
            (self.hour % 12 + 12) * 60 + self.minute,
        ]


_CLOCK = re.compile(
    r"(?<![\d:.a-z])"
    r"(?P<hour>\d{1,2})(?:[:.](?P<minute>\d{2})(?::\d{2})?)?"
    r"(?:\s*(?P<period>[ap])(?:\.?\s?m)?\.?(?![a-z]))?"
    r"(?![a-z\d:])"
)
_COMPACT_CLOCK = re.compile(r"\b(\d{1,2})([0-5]\d)(?=\s*[ap](?:\.?\s?m)?\b)")
_NOON = re.compile(r"(?:\b12\s*)?\b(?:noon|midday)\b")
_MIDNIGHT = re.compile(r"(?:\b12\s*)?\bmidnight\b")

_OPEN_END = r"late|close|closing|onwards?|(?:we )?(?:sold|sell) ?out|sellout"
_BEFORE = re.compile(r"(?:[\s(\[:]|\b(?:from|open|hours|hrs|starts?|starting|at)\b)*")
_BETWEEN = re.compile(
    r"(?:[\s\-~〜/|>→,;&+'.)(]" r"|\b(?:to|til|till|until|thru|through|and)\b)*"
)
_AFTER = re.compile(
    r"(?:[\s\-~/,;.!*+)\]']"
    r"|\b(?:to|til|till|until|or|daily|every ?day|pt|pst|pdt)\b"
    rf"|\b(?:{_OPEN_END})\b)*"
)
_HOURS_UNKNOWN = re.compile(
    r"|-+|\?+|n/?a|tb[dac]|unknown|(?:hours |times? )?var(?:y|ies)"
)

# Last resort for a range buried in other words: "5PM-8PM (kitchen open)". The
# end must carry AM/PM, which keeps unrelated number pairs from matching.
_BURIED_RANGE = re.compile(
    r"(?<![\d:.])\d{1,2}(?::\d{2})?\s*(?:[ap]m)?\s*-\s*\d{1,2}(?::\d{2})?\s*[ap]m\b"
)


def _read_clocks(text: str) -> Tuple[List[_Clock], bool]:
    """Find the clock times in *text*, and whether it holds nothing else."""
    clocks: List[_Clock] = []
    only_times = True
    position = 0
    for match in _CLOCK.finditer(text):
        allowed = _BETWEEN if clocks else _BEFORE
        if not allowed.fullmatch(text[position : match.start()]):
            only_times = False
        hour, minute = match.group("hour"), match.group("minute")
        period = match.group("period")
        padded = len(hour) == 2 and hour.startswith("0") and minute is not None
        clocks.append(
            _Clock(
                hour=int(hour),
                minute=int(minute or 0),
                period=period,
                military=not period and (int(hour) == 0 or int(hour) > 12 or padded),
            )
        )
        position = match.end()
    if not clocks or not _AFTER.fullmatch(text[position:]):
        only_times = False
    return clocks, only_times


def _shift(start: int, end: int) -> int:
    """Minutes from start to end, rolling past midnight when needed."""
    return (end - start) % DAY_MINUTES or DAY_MINUTES


def _resolve_range(start: _Clock, end: _Clock) -> Optional[TimeSlot]:
    """Work out AM/PM for a range, or None when it's unclear or impossible."""
    if not start.period and not end.period and (start.military or end.military):
        start = start._replace(military=True)
        end = end._replace(military=True)

    starts, ends = start.options(), end.options()
    if not starts or not ends:
        return None

    if len(ends) == 1:
        end_minute = ends[0]
        start_minute = min(starts, key=lambda s: _shift(s, end_minute))
    elif len(starts) == 1:
        # Assume the end is PM, unless that is already behind the start.
        start_minute = starts[0]
        end_minute = ends[1] if ends[1] > start_minute else ends[0]
    else:
        if end.hour == 12:
            return None  # "5-12": noon and midnight are both plausible
        end_minute = ends[1]
        start_minute = min(starts, key=lambda s: _shift(s, end_minute))

    length = _shift(start_minute, end_minute)
    if length > MAX_SHIFT_MINUTES:
        return None
    return start_minute, start_minute + length


def parse_time_slots(text: str) -> Optional[List[TimeSlot]]:
    """Read opening hours.

    Returns one slot per shift, ``[]`` when the hours are blank or explicitly
    unknown, and ``None`` when there is text that can't be read confidently.
    """
    text = normalize(text)
    if _HOURS_UNKNOWN.fullmatch(text):
        return []
    text = _MIDNIGHT.sub("12am", _NOON.sub("12pm", text))
    text = _COMPACT_CLOCK.sub(r"\1:\2", text)

    clocks, only_times = _read_clocks(text)
    if not only_times:
        buried = _BURIED_RANGE.findall(text)
        if len(buried) != 1:
            return None
        clocks, _ = _read_clocks(buried[0])

    if len(clocks) == 1:
        options = clocks[0].options()
        return [(options[0], None)] if len(options) == 1 else None
    if len(clocks) % 2:
        return None

    slots: List[TimeSlot] = []
    for start, end in zip(clocks[::2], clocks[1::2]):
        slot = _resolve_range(start, end)
        if slot is None:
            return None
        slots.append(slot)
    return slots
