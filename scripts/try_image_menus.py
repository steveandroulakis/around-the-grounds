"""Read candidate image-menu venues once through the Claude API and print what
came back, to compare against the images by eye before a venue goes live.

    ANTHROPIC_API_KEY=... uv run python scripts/try_image_menus.py [key ...]

Readings are cached like the cron's (IMAGE_MENU_CACHE_DIR, default
~/.cache/around-the-grounds/image-menus), so a rerun on unchanged images is
free and the first cron run after going live reuses them.
"""

import asyncio
import logging
import sys
from typing import Any, Dict, List, Tuple

import aiohttp

from around_the_grounds.models import Venue
from around_the_grounds.parsers.generic.image_taplist import (
    MenuImageReader,
    drinks_to_entries,
    find_menu_images,
)
from around_the_grounds.parsers.generic.listing_common import (
    EmptyTapListError,
    build_listings,
    fetch_listing_bytes,
    fetch_listing_text,
)

CANDIDATES: List[Tuple[str, str, str, Dict[str, Any]]] = [
    (
        "ounces-taps",
        "Ounces Taproom & Beer Garden (West Seattle)",
        "https://www.ounceswestseattle.com/taplist",
        {"image_query": "format=1500w", "venue_type": "taproom"},
    ),
    (
        "halcyon-taps",
        "Halcyon Brewing (Greenwood)",
        "https://www.halcyonbrewingco.com/beer-menu",
        {"image_query": "format=1500w"},
    ),
    (
        "human-people-taps",
        "Human People (Roosevelt)",
        "https://humanpeoplebeer.com/cafe",
        {"image_pattern": "drinkmenu", "image_query": "format=1500w"},
    ),
    (
        "fast-fashion-sodo-taps",
        "Fast Fashion Brewing (SoDo)",
        "https://themasonryseattle.com/fast-fashion/",
        {"images": "#section-4 img"},
    ),
    (
        "fast-fashion-lqa-taps",
        "Fast Fashion Brewing (Lower Queen Anne)",
        "https://themasonryseattle.com/fast-fashion-lqa/",
        {"images": "#section-2 img"},
    ),
    (
        "rosenstadt-taps",
        "Rosenstadt Brewery (Portland)",
        "https://www.rosenstadtbrewery.com/taproom",
        {"image_pattern": "Page_2", "image_query": "format=1500w"},
    ),
]


async def main(keys: List[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    log = logging.getLogger("try")
    reader = MenuImageReader(log)
    headers = {"User-Agent": "Around-the-Grounds Event Scraper"}
    async with aiohttp.ClientSession(headers=headers) as session:
        for key, name, url, config in CANDIDATES:
            if keys and key not in keys:
                continue
            venue = Venue(key, name, url, "image-taplist", config)
            print(f"\n=== {name}\n    {url}")
            try:
                html = await fetch_listing_text(session, url)
                entries = []
                for image_url in find_menu_images(html, url, config):
                    print(f"    image: {image_url}")
                    data = await fetch_listing_bytes(session, image_url)
                    entries += drinks_to_entries(await reader.read(data, image_url))
                for e in entries:
                    print(
                        f"    - {e.name} | {e.brewery or ''} | {e.style or ''} | "
                        f"{e.abv or ''} | {(e.description or '')[:70]}"
                    )
                events = build_listings(venue, entries, "image", log)
                print("    listed:", [(ev.category, ev.title) for ev in events])
            except (ValueError, EmptyTapListError) as e:
                print(f"    FAILED: {e}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
