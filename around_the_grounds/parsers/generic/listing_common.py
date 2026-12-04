"""Shared pieces for tap-list ("listing") parsers.

A tap-list parser extracts every entry it can find as a ``TapEntry``, then
``build_listings`` keeps the ones the venue's ``ListingMatcher`` accepts and
turns them into ``kind="listing"`` events.
"""

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

import aiohttp

from ...models import Event, Venue
from ...utils.host_throttle import listing_throttle
from ...utils.listing_matcher import ListingMatcher
from ...utils.timezone_utils import now_in_site_timezone_naive
from ..base import EmptyTapListError

DEFAULT_TIMEZONE = "America/Los_Angeles"

# One ABV number: "6.5", "7,9" (decimal comma), "11+".
_NUM = r"(?<![\d.])(?<!\d,)(\d{1,2}(?:[.,]\d+)?)\+?"
# Numbers marked both "%" and "ABV" come first, so that a neighbouring IBU
# ("IBU 35 ABV 6.5%", "5.4% ABV 35 IBU") is not read as the ABV.
_ABV_PATTERNS = [
    re.compile(rf"{_NUM}\s*%\s*ABV", re.I),  # "6.5% ABV"
    re.compile(rf"ABV[:\s|]*{_NUM}[\s|]*%", re.I),  # "ABV: 6.80%", "ABV | 6 | %"
    re.compile(rf"{_NUM}\s*ABV\b", re.I),  # "4.8 abv  20 ibu"
    # "ABV 7.2 IBU 51"; not "xx% ABV 20 IBU", where 20 is the IBU
    re.compile(rf"(?<!%)(?<!%\s)ABV[:\s|]*{_NUM}", re.I),
    re.compile(rf"{_NUM}\s*%"),
]
# Almost nothing on a beer list is stronger; a larger number is something else
# ("50% wheat").
_MAX_ABV = 25.0

# "MARZEN - 5.8%", "Hazy IPA, 6.5% ABV": an ABV at the end of a style.
_TRAILING_ABV = re.compile(r"\s*[-–—,|/·]?\s*(\d+(?:\.\d+)?)\s*%(?:\s*ABV)?\s*$", re.I)

# "Marzen" / "Maerzen" in any case; the vowel is respelled "ä".
_MARZEN = re.compile(r"(m)(ae?)(rzen)", re.I)
# "11. Volcano Envy", "2. 🌿Fresh Hop Cumulus": a tap number set before the name.
_TAP_NUMBER = re.compile(r"^\d{1,3}\.\s+(?=\S)")
# Left lowercase by title_case unless first ("Fest and Ten").
_MINOR_WORDS = frozenset(
    "a an and as at but by for in of on or the to vs w/ with".split()
)


@dataclass
class TapEntry:
    name: str
    brewery: Optional[str] = None
    style: Optional[str] = None
    abv: Optional[str] = None
    # Extra text (e.g. a description) consulted for matching but not shown.
    match_text: Optional[str] = None
    # The beer's description, consulted only when the other fields don't
    # match, and only for each category's core words
    # (ListingMatcher.matches_description).
    description: Optional[str] = None


def normalize_abv(text: Optional[str]) -> Optional[str]:
    """Find an ABV in *text* and format it as "6.8%" (no trailing zeros)."""
    if not text:
        return None
    for pattern in _ABV_PATTERNS:
        for match in pattern.finditer(text):
            value = float(match.group(1).replace(",", "."))
            if value <= _MAX_ABV:
                return f"{value:g}%"
    return None


def clean_text(value: Any) -> Optional[str]:
    """*value* with whitespace collapsed; None for anything but non-empty text."""
    if not isinstance(value, str):
        return None
    return " ".join(value.split()) or None


def strip_symbols(text: str) -> str:
    """Trim whitespace and symbol characters (emoji, ZWJ, variation selectors)."""

    def is_decoration(ch: str) -> bool:
        return ch.isspace() or unicodedata.category(ch) in ("So", "Sk", "Cf", "Mn")

    start, end = 0, len(text)
    while start < end and is_decoration(text[start]):
        start += 1
    while end > start and is_decoration(text[end - 1]):
        end -= 1
    return text[start:end]


def strip_tap_number(name: str) -> str:
    """Drop a leading tap number ("11. ") and any symbols left in front."""
    stripped = _TAP_NUMBER.sub("", name, count=1)
    return strip_symbols(stripped) if stripped != name else name


def strip_trailing_abv(style: Optional[str], abv: Optional[str]) -> Optional[str]:
    """Drop an ABV ending *style* when it repeats *abv* ("MARZEN - 5.8%").

    Here Today's menu sets style and ABV in one element, so the listing would
    otherwise read "MÄRZEN - 5.8% · 5.8%". A different number is kept.
    """
    if not style or not abv:
        return style
    match = _TRAILING_ABV.search(style)
    if not match or f"{float(match.group(1)):g}%" != normalize_abv(abv):
        return style
    return style[: match.start()].strip() or None


def spell_marzen(name: str) -> str:
    """Respell "Marzen" and "Maerzen" in *name* as "Märzen", keeping case."""
    return _MARZEN.sub(
        lambda m: m.group(1) + ("Ä" if m.group(2).isupper() else "ä") + m.group(3),
        name,
    )


def title_case(text: str) -> str:
    """Capitalize the all-lowercase words of *text* ("hoo’s on first").

    Words with a capital already ("IPA", "MMIW", "McMenamins") are kept, and
    so are minor words after the first ("Hoo’s on First"). Unlike
    ``str.title`` it leaves "hoo’s" as "Hoo’s", not "Hoo’S".
    """
    words = text.split(" ")
    for index, word in enumerate(words):
        if not word or not word[0].isalpha() or word != word.lower():
            continue
        if index and word in _MINOR_WORDS:
            continue
        words[index] = word[0].upper() + word[1:]
    return " ".join(words)


async def _fetch_listing(
    session: aiohttp.ClientSession,
    url: str,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Any] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[bytes, str]:
    await listing_throttle.wait(url)
    if json_body is None:
        request = session.get(url, params=params, headers=headers)
    else:
        request = session.post(url, params=params, json=json_body, headers=headers)
    try:
        async with request as response:
            # Cloudflare marks bot challenges with this header; name them
            # explicitly since they depend on the client's IP/fingerprint.
            if response.headers.get("cf-mitigated", "").lower() == "challenge":
                raise ValueError(
                    f"Blocked by Cloudflare bot challenge "
                    f"(HTTP {response.status}): {url}"
                )
            if response.status == 404:
                raise ValueError(f"Page not found (404): {url}")
            if response.status == 403:
                raise ValueError(f"Access forbidden (403): {url}")
            if response.status == 429:
                raise ValueError(f"Rate limited (429): {url}")
            if response.status != 200:
                raise ValueError(f"HTTP {response.status}: {url}")
            body = await response.read()
            encoding = response.get_encoding()
    except aiohttp.ClientError as e:
        raise ValueError(f"Network error fetching {url}: {e}") from e
    if not body.strip():
        raise ValueError(f"Empty response from: {url}")
    return body, encoding


async def fetch_listing_text(
    session: aiohttp.ClientSession,
    url: str,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Any] = None,
    headers: Optional[Dict[str, str]] = None,
) -> str:
    """Fetch *url* politely and return its body, raising ValueError on failure.

    With *json_body*, POSTs it as JSON (for GraphQL APIs) instead of a GET.
    *headers* override the session's for this request.
    """
    body, encoding = await _fetch_listing(session, url, params, json_body, headers)
    text = body.decode(encoding, errors="replace")
    if not text.strip():
        raise ValueError(f"Empty response from: {url}")
    return text


async def fetch_listing_bytes(session: aiohttp.ClientSession, url: str) -> bytes:
    """Like ``fetch_listing_text``, for binary bodies (PDF menus)."""
    body, _ = await _fetch_listing(session, url)
    return body


def listing_date(venue: Venue) -> datetime:
    """Today's date (midnight, site-local) for a listing.

    Day granularity keeps generated output stable within a day, so an
    unchanged tap list does not trigger a new deploy.
    """
    tz_name = (venue.parser_config or {}).get("timezone", DEFAULT_TIMEZONE)
    return now_in_site_timezone_naive(tz_name).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def build_listings(
    venue: Venue,
    entries: Iterable[TapEntry],
    extraction_method: str,
    logger: logging.Logger,
) -> List[Event]:
    """Keep entries matching any of the venue's categories as listing events.

    Raises EmptyTapListError when there are no entries at all, so the venue
    is reported as not checked rather than as having nothing on.

    An entry matching several categories (a "Fresh Hop Festbier") yields one
    listing per category. Exact repeats are dropped; style is part of an
    entry's identity because a venue can pour two beers with the same name
    (Ravenna's "Wet Season: Amarillo" IPA and Hazy IPA).
    """
    matchers = ListingMatcher.for_venue(venue.parser_config)
    titled = bool((venue.parser_config or {}).get("title_case"))
    date = listing_date(venue)
    events: List[Event] = []
    seen = set()
    total = 0
    for entry in entries:
        total += 1
        name = spell_marzen(strip_tap_number(entry.name))
        style = strip_trailing_abv(entry.style, entry.abv)
        style = spell_marzen(style) if style else style
        brewery = entry.brewery
        if titled:
            # Shown as written otherwise; a menu typed in lowercase opts in.
            name = title_case(name)
            style = title_case(style) if style else style
            brewery = title_case(brewery) if brewery else brewery
        details = [d for d in (brewery, style, entry.abv) if d]
        for matcher in matchers:
            fields = (entry.name, entry.style, entry.match_text)
            if not matcher.matches(*fields) and not matcher.matches_description(
                entry.description, *fields
            ):
                continue
            identity = tuple(
                (field or "").casefold()
                for field in (name, brewery, style, matcher.category)
            )
            if identity in seen:
                continue
            seen.add(identity)
            events.append(
                Event(
                    venue_key=venue.key,
                    venue_name=venue.name,
                    title=name,
                    date=date,
                    description=" · ".join(details) or None,
                    extraction_method=extraction_method,
                    kind="listing",
                    category=matcher.category,
                )
            )
    if total == 0:
        raise EmptyTapListError(
            f"{venue.name}: no entries on the tap list (has the menu moved?)"
        )
    logger.info(f"{venue.name}: {len(events)} listings from {total} tap-list entries")
    return events
