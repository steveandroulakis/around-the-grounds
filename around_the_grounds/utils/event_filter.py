"""Keep only the beer events of a venue's calendar.

Opt-in per venue with ``"event_filter": true`` in ``parser_config``; every
other venue's events pass through untouched.
"""

import re
from typing import Any, Dict, List, Optional

from ..models import Event
from .listing_matcher import ListingMatcher, as_list, compile_patterns

# Beer events that belong to no seasonal category: festivals, releases,
# tastings, and the like. Checked against the title only; a description
# mentions "release" or "tasting" too freely.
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

_TITLE_INCLUDE = [re.compile(p, re.IGNORECASE) for p in EVENT_INCLUDE]
_TITLE_EXCLUDE = [re.compile(p, re.IGNORECASE) for p in EVENT_EXCLUDE]


def filter_beer_events(
    events: List[Event], parser_config: Optional[Dict[str, Any]]
) -> List[Event]:
    """Keep only beer events when the venue sets ``event_filter``.

    An event is kept when it matches one of the venue's listing categories
    (the listing matchers, with the venue's ``*_include`` / ``*_exclude``
    patterns, but keeping festivals), which also records the first category
    matched, or when it is a beer event of no season: ``EVENT_INCLUDE`` on the
    title, the venue's ``event_include`` on title and description. Notices
    (``EVENT_EXCLUDE`` on the title, the venue's ``event_exclude`` on title and
    description) are dropped. Listings are already filtered by their parsers
    and pass through untouched.
    """
    config = parser_config or {}
    if not config.get("event_filter"):
        return events
    matchers = ListingMatcher.for_venue(config, default_exclude=False)
    venue_include = compile_patterns(
        as_list(config.get("event_include")), "event_include"
    )
    venue_exclude = compile_patterns(
        as_list(config.get("event_exclude")), "event_exclude"
    )
    kept = []
    for event in events:
        if event.kind == "listing":
            kept.append(event)
            continue
        texts = [t for t in (event.title, event.description) if t]
        if any(p.search(event.title) for p in _TITLE_EXCLUDE) or any(
            p.search(t) for p in venue_exclude for t in texts
        ):
            continue
        for matcher in matchers:
            if matcher.matches(event.title, event.description):
                event.category = matcher.category
                kept.append(event)
                break
        else:
            if any(p.search(event.title) for p in _TITLE_INCLUDE) or any(
                p.search(t) for p in venue_include for t in texts
            ):
                kept.append(event)
    return kept
