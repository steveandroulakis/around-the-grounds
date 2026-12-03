"""Tap lists published through Bevwerk website menus.

Bevwerk-hosted sites (Watershed Pub) place a ``<bw-website-menu-root
taplist-id="…">`` element on the page; its script fetches the menu from
Bevwerk's public REST endpoint (``backend.bevwerk.com/public/v1/menus/<id>``)
with just that id. This parser makes the same request and reads the taps,
skipping any "up next" category. (Until late 2026 the menu came from a
GraphQL endpoint at hasura.bevwerk.com, which no longer resolves; its items
carried a status, and one other than ``ON_TAP`` is still skipped.) The venue
``url`` is the bar's own menu page, for people; it is not fetched.

Config (``source_type: "bevwerk"``)::

    "parser_config": {"taplist_id": "3670c864-6020-4ec6-9088-53bd97020edd"}
"""

import json
from typing import Any, Dict, List, Optional, Set
from urllib.parse import quote

import aiohttp

from ...models import Event
from ..base import BaseParser
from .listing_common import TapEntry, build_listings, fetch_listing_text

MENU_URL = "https://backend.bevwerk.com/public/v1/menus/{taplist_id}"


def _clean(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _up_next_ids(taplist: Dict[str, Any]) -> Set[str]:
    """Ids of the company's "up next" menu categories.

    The taps' own ``menu_category`` no longer says whether it is up next;
    the company's category list does.
    """
    company = (taplist.get("location") or {}).get("location_company") or {}
    return {
        category["id"]
        for category in company.get("company_menu_categories") or []
        if isinstance(category, dict)
        and category.get("is_up_next")
        and category.get("id")
    }


def _tap_entry(tap: Dict[str, Any], up_next: Set[str]) -> Optional[TapEntry]:
    item = tap.get("on_tap_item") or {}
    if item.get("status") not in (None, "ON_TAP"):
        return None
    inventory = item.get("inventory_type") or {}
    category = inventory.get("menu_category") or {}
    if category.get("is_up_next") or inventory.get("menu_category_id") in up_next:
        return None
    product = inventory.get("product") or {}
    name = _clean(product.get("display_name")) or _clean(product.get("title"))
    if not name:
        return None
    producer = product.get("producer") or {}
    abv = _clean(product.get("abv"))
    return TapEntry(
        name=name,
        brewery=_clean(producer.get("display_name")) or _clean(producer.get("title")),
        style=_clean(product.get("style")),
        abv=f"{abv}%" if abv and not abv.endswith("%") else abv,
        description=_clean(product.get("description")),
    )


def parse_bevwerk_menu(payload: Dict[str, Any]) -> List[TapEntry]:
    """TapEntries for the taps in a public menu response."""
    if not isinstance(payload, dict):
        raise ValueError("Bevwerk response is not an object")
    if payload.get("error"):
        raise ValueError(f"Bevwerk API error: {payload['error']}")
    taplist = payload.get("taplist_by_pk")
    if not isinstance(taplist, dict):
        raise ValueError("Bevwerk response has no taplist_by_pk")
    up_next = _up_next_ids(taplist)
    taps = sorted(taplist.get("taps") or [], key=lambda t: t.get("index") or 0)
    entries = (_tap_entry(tap, up_next) for tap in taps)
    return [entry for entry in entries if entry is not None]


class BevwerkParser(BaseParser):
    PRODUCES_LISTINGS = True

    async def parse(self, session: aiohttp.ClientSession) -> List[Event]:
        taplist_id = (self.venue.parser_config or {}).get("taplist_id")
        if not taplist_id:
            raise ValueError(f"{self.venue.key}: bevwerk needs taplist_id")
        body = await fetch_listing_text(
            session, MENU_URL.format(taplist_id=quote(str(taplist_id), safe=""))
        )
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as e:
            raise ValueError(f"Bevwerk returned invalid JSON: {e}") from e
        entries = parse_bevwerk_menu(payload)
        if not entries:
            self.logger.warning(f"{self.venue.name}: no taps on the Bevwerk menu")
        return build_listings(self.venue, entries, "bevwerk", self.logger)
