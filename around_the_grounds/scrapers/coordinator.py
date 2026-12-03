import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import aiohttp

try:
    from zoneinfo import ZoneInfo  # type: ignore
except ImportError:
    from backports.zoneinfo import ZoneInfo  # type: ignore

from ..models import Venue, Event
from ..parsers import ParserRegistry
from ..parsers.generic.listing_common import EmptyTapListError
from ..utils.listing_matcher import ListingMatcher

# Beer events that belong to no seasonal category: festivals, releases,
# tastings, and the like. Checked against the title only, for venues with
# ``event_filter``; a description mentions "release" or "tasting" too freely.
EVENT_INCLUDE = [
    r"\bfest(?:ival)?\b",  # Winter Beer Fest, Harvest Fest
    r"\bbeer[\s-]*(?:fest|taste|tasting|dinner|pairing|week|release)",
    r"\breleases?\b",  # Rusty Nail Barrel-Aged Release
    r"\btappings?\b",
    r"\btap[\s-]*takeover\b",
    r"\bbrewer(?:s|'s|’s|y)?[\s-]*night\b",
    r"\bpint[\s-]*night\b",
    r"\banniversary\b",  # Fremont Brewing 17th Anniversary Party
    r"\bcollab(?:oration)?\b",
    r"\bbarrel[\s-]*aged\b",
    r"\b(?:cask|firkin)s?\b",
    r"\bbottle[\s-]*share\b",
    r"\bvertical\b",
    r"\bbarley[\s-]*wine",
]

# Calendar entries that use one of those words without being an event.
# Checked against the title only.
EVENT_EXCLUDE = [
    r"\bclosed\b",  # "Closed for Oktoberfest setup"
    r"\bhours\b",  # "Oktoberfest weekend hours"
]


# A tap-list source that answered with no entries at all (see
# EmptyTapListError); reported like a failure, worded differently.
EMPTY_TAP_LIST = "Empty Tap List"


class ScrapingError:
    """Represents an error that occurred during scraping."""

    def __init__(
        self,
        venue: Venue,
        error_type: str,
        message: str,
        details: Optional[str] = None,
    ) -> None:
        self.venue = venue
        self.error_type = error_type
        self.message = message
        self.details = details
        self.timestamp = datetime.now()

    def __str__(self) -> str:
        return f"{self.error_type}: {self.message}"

    def to_user_message(self) -> str:
        """Create a user-facing summary of the scraping failure."""
        if self.error_type == EMPTY_TAP_LIST:
            return f"No beers found on the tap list for: {self.venue.name}"
        return f"Failed to fetch information for: {self.venue.name}"


class ScraperCoordinator:
    def __init__(
        self, max_concurrent: int = 5, timeout: int = 60, max_retries: int = 3
    ):
        self.max_concurrent = max_concurrent
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.max_retries = max_retries
        self.logger = logging.getLogger(__name__)
        self.errors: List[ScrapingError] = []

    async def scrape_all(
        self,
        venues: List[Venue],
        timezone: str = "America/Los_Angeles",
    ) -> List[Event]:
        """
        Scrape all venues concurrently and return aggregated events.
        Returns events and stores errors for later reporting.
        """
        self.errors = []  # Reset errors for this run
        self._timezone = timezone

        # Build venue order mapping from config list order so that events
        # within the same day are sorted by the venue's position in the
        # site config, matching the reference site's display order.
        venue_order: Dict[str, int] = {v.key: idx for idx, v in enumerate(venues)}
        event_windows = self._event_windows(venues)

        connector = aiohttp.TCPConnector(limit=self.max_concurrent)
        async with aiohttp.ClientSession(
            connector=connector,
            timeout=self.timeout,
            headers={"User-Agent": "Around-the-Grounds Event Scraper"},
        ) as session:
            tasks = []
            for venue in venues:
                task = self._scrape_venue(session, venue)
                tasks.append(task)

            results = await asyncio.gather(*tasks, return_exceptions=True)

            # Aggregate results
            all_events: List[Event] = []
            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    error = ScrapingError(
                        venue=venues[i],
                        error_type="Unexpected Error",
                        message=f"Unexpected error: {str(result)}",
                        details=str(result),
                    )
                    self.errors.append(error)
                    self.logger.error(
                        f"Unexpected error scraping {venues[i].name}: {result}"
                    )
                    continue

                assert isinstance(
                    result, tuple
                ), "Result should be a tuple from _scrape_venue"
                events: List[Event]
                error_opt: Optional[ScrapingError]
                events, error_opt = result
                if error_opt:
                    self.errors.append(error_opt)
                all_events.extend(events)

        # Filter to each venue's window (7 days unless configured) and sort by
        # date, preserving venue config order
        return self._filter_and_sort_events(all_events, venue_order, event_windows)

    async def scrape_one(
        self, venue: Venue, timezone: str = "America/Los_Angeles"
    ) -> Tuple[List[Event], Optional[ScrapingError]]:
        """Scrape a single venue using an isolated HTTP session."""
        self._timezone = timezone
        connector = aiohttp.TCPConnector(limit=1)
        async with aiohttp.ClientSession(
            connector=connector,
            timeout=self.timeout,
            headers={"User-Agent": "Around-the-Grounds Event Scraper"},
        ) as session:
            events, error = await self._scrape_venue(session, venue)

        filtered_events = self._filter_and_sort_events(
            events, event_windows=self._event_windows([venue])
        )
        self.errors = [error] if error else []
        return filtered_events, error

    async def _scrape_venue(
        self, session: aiohttp.ClientSession, venue: Venue
    ) -> Tuple[List[Event], Optional[ScrapingError]]:
        """Scrape a single venue with comprehensive error handling and retry logic."""
        try:
            parser_class = ParserRegistry.get_parser(venue)
            parser = parser_class(venue)
        except (KeyError, ValueError) as e:
            error = ScrapingError(
                venue=venue,
                error_type="Configuration Error",
                message=f"Parser not found for venue key: {venue.key}",
                details=str(e),
            )
            self.logger.error(f"Configuration error for {venue.name}: {str(e)}")
            return [], error

        for attempt in range(self.max_retries):
            try:
                self.logger.info(
                    f"Scraping {venue.name} (attempt {attempt + 1}/{self.max_retries})..."
                )
                events = await parser.parse(session)
                self.logger.info(f"Found {len(events)} events for {venue.name}")
                events = self._apply_event_filter(venue, events)

                # Warn about events missing start_time unless venue opts out.
                # Listings (e.g. beers on tap) never have times.
                config = venue.parser_config or {}
                if not config.get("times_optional", False):
                    no_time = [
                        e
                        for e in events
                        if e.start_time is None and e.kind != "listing"
                    ]
                    if no_time:
                        self.logger.warning(
                            f"{len(no_time)}/{len(events)} events from "
                            f"{venue.name} are missing start_time"
                        )

                return events, None

            except (asyncio.TimeoutError, aiohttp.ServerTimeoutError):
                error_msg = f"Connection timeout after {self.timeout.total}s"
                if attempt == self.max_retries - 1:
                    error = ScrapingError(
                        venue=venue,
                        error_type="Network Timeout",
                        message=error_msg,
                        details=f"Failed after {self.max_retries} attempts",
                    )
                    self.logger.error(f"Timeout scraping {venue.name}: {error_msg}")
                    return [], error
                wait_time = 2**attempt
                self.logger.warning(
                    f"Timeout scraping {venue.name}, retrying in {wait_time}s..."
                )
                await asyncio.sleep(wait_time)

            except aiohttp.ClientError as e:
                error_msg = f"Network error: {str(e)}"
                if attempt == self.max_retries - 1:
                    error = ScrapingError(
                        venue=venue,
                        error_type="Network Error",
                        message=error_msg,
                        details=f"Failed after {self.max_retries} attempts",
                    )
                    self.logger.error(
                        f"Network error scraping {venue.name}: {error_msg}"
                    )
                    return [], error
                wait_time = 2**attempt
                self.logger.warning(
                    f"Network error scraping {venue.name}, retrying in {wait_time}s..."
                )
                await asyncio.sleep(wait_time)

            except EmptyTapListError as e:
                error = ScrapingError(
                    venue=venue,
                    error_type=EMPTY_TAP_LIST,
                    message=str(e),
                    details=str(e),
                )
                self.logger.error(f"Empty tap list: {e}")
                return [], error

            except ValueError as e:
                error = ScrapingError(
                    venue=venue,
                    error_type="Parser Error",
                    message=f"Parsing failed: {str(e)}",
                    details=str(e),
                )
                self.logger.error(f"Parser error for {venue.name}: {str(e)}")
                return [], error

            except Exception as e:
                error_msg = f"Unexpected error: {str(e)}"
                if attempt == self.max_retries - 1:
                    error = ScrapingError(
                        venue=venue,
                        error_type="Unexpected Error",
                        message=error_msg,
                        details=str(e),
                    )
                    self.logger.error(
                        f"Unknown error scraping {venue.name}: {error_msg}"
                    )
                    return [], error
                wait_time = 2**attempt
                self.logger.warning(
                    f"Unknown error scraping {venue.name}, retrying in {wait_time}s..."
                )
                await asyncio.sleep(wait_time)

        return [], None

    @staticmethod
    def _event_windows(venues: List[Venue]) -> Dict[str, int]:
        """Per-venue upcoming-days windows from ``event_window_days``."""
        windows: Dict[str, int] = {}
        for venue in venues:
            days = (venue.parser_config or {}).get("event_window_days")
            if isinstance(days, int) and not isinstance(days, bool) and days > 0:
                windows[venue.key] = days
        return windows

    def _apply_event_filter(self, venue: Venue, events: List[Event]) -> List[Event]:
        """Keep only beer events when the venue sets ``event_filter``.

        An event is kept when it matches one of the venue's listing
        categories (the listing matchers, with the venue's ``*_include`` /
        ``*_exclude`` patterns, but keeping festivals), which also records
        the first category matched, or when it is a beer event of no season:
        ``EVENT_INCLUDE`` on the title, the venue's ``event_include`` on
        title and description. Notices (``EVENT_EXCLUDE`` on the title, the
        venue's ``event_exclude`` on title and description) are dropped.
        Listings are already filtered by their parsers and pass through
        untouched.
        """
        config = venue.parser_config or {}
        if not config.get("event_filter"):
            return events
        matchers = ListingMatcher.for_venue(config, default_exclude=False)
        title_include = [re.compile(p, re.IGNORECASE) for p in EVENT_INCLUDE]
        title_exclude = [re.compile(p, re.IGNORECASE) for p in EVENT_EXCLUDE]
        venue_include = ListingMatcher._compile(
            ListingMatcher._as_list(config.get("event_include")), "event_include"
        )
        venue_exclude = ListingMatcher._compile(
            ListingMatcher._as_list(config.get("event_exclude")), "event_exclude"
        )
        kept = []
        for e in events:
            if e.kind == "listing":
                kept.append(e)
                continue
            texts = [t for t in (e.title, e.description) if t]
            if any(p.search(e.title) for p in title_exclude) or any(
                p.search(t) for p in venue_exclude for t in texts
            ):
                continue
            for matcher in matchers:
                if matcher.matches(e.title, e.description):
                    e.category = matcher.category
                    kept.append(e)
                    break
            else:
                if any(p.search(e.title) for p in title_include) or any(
                    p.search(t) for p in venue_include for t in texts
                ):
                    kept.append(e)
        self.logger.info(
            f"{venue.name}: {len(kept)} of {len(events)} events match event_filter"
        )
        return kept

    def _filter_and_sort_events(
        self,
        events: List[Event],
        venue_order: Optional[Dict[str, int]] = None,
        event_windows: Optional[Dict[str, int]] = None,
    ) -> List[Event]:
        """
        Filter events to next 7 days and sort by (date, venue config order, start_time).
        Uses the site timezone to ensure events are filtered correctly.
        Within each day, events are ordered by the venue's position in the site
        config file, matching the reference site's display order.
        """
        tz_name = getattr(self, "_timezone", "America/Los_Angeles")
        try:
            site_tz = ZoneInfo(tz_name)
        except Exception:
            site_tz = ZoneInfo("America/Los_Angeles")

        now = datetime.now(site_tz)
        windows = event_windows or {}

        def in_window(event: Event) -> bool:
            last_day = now + timedelta(days=windows.get(event.venue_key, 7))
            return now.date() <= event.date.date() <= last_day.date()

        filtered_events = [
            event for event in events if event.kind == "listing" or in_window(event)
        ]

        # Default venue_order: sort alphabetically by venue_key when no
        # config order is provided (e.g. scrape_one).
        _venue_order = venue_order or {}

        # Normalize to naive datetimes for sorting to avoid TypeError when
        # mixing timezone-aware (e.g. JSON-LD, dateutil) and naive dates.
        def _sort_key(ev: Event) -> tuple:
            d = ev.date.replace(tzinfo=None)
            v = _venue_order.get(ev.venue_key, 999)
            st = ev.start_time.replace(tzinfo=None) if ev.start_time else d
            return (d, v, st)

        filtered_events.sort(key=_sort_key)

        return filtered_events

    def get_errors(self) -> List[ScrapingError]:
        """Get list of errors that occurred during scraping."""
        return self.errors

    def has_errors(self) -> bool:
        """Check if any errors occurred during scraping."""
        return len(self.errors) > 0
