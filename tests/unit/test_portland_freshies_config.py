"""Guards for the portland-freshies site config.

What every Freshies site must satisfy is in test_freshies_sites.py, which
runs for this site too. This file holds what is true of Portland only.
"""

import pytest

from around_the_grounds.config.loader import load_site_config
from around_the_grounds.models import SiteConfig


@pytest.fixture(scope="module")
def site() -> SiteConfig:
    return load_site_config("portland-freshies")


def test_site_basics(site: SiteConfig) -> None:
    assert site.name == "Portland Freshies"
    assert site.public_url == "https://portlandfreshies.com"
    assert site.template == "fresh-hop"
    # The author lives in Seattle; the Ballard food-truck line is Seattle's.
    assert site.template_vars == {
        "place": "Portland",
        "area": "Portland area",
        "author_home": "Seattle",
        "sister_sites_portland": "yes",
    }


def test_covers_the_metro_area_on_both_sides_of_the_river(site: SiteConfig) -> None:
    names = " ".join(v.name for v in site.venues)
    for area in ("Vancouver", "Beaverton", "Hillsboro", "Gresham"):
        assert f"({area})" in names, area


def test_deschutes_is_the_portland_pub_not_bend(site: SiteConfig) -> None:
    deschutes = [v for v in site.venues if "deschutes" in v.key]
    assert [v.parser_config["location_id"] for v in deschutes] == [32868]


def test_dead_untappd_embeds_stay_out(site: SiteConfig) -> None:
    # The Civic Taproom's, Raindrop Taphouse's, and Von Ebert Beaverton's
    # pages still carry an Untappd embed, but Untappd answers 404 for all
    # three (checked 2026-10-12 and 2026-10-13).
    ids = {(v.parser_config or {}).get("location_id") for v in site.venues}
    assert not ids & {33211, 28431, 34690}


def test_no_venue_uses_the_canva_parser(site: SiteConfig) -> None:
    # The canva parser sends a browser User-Agent, which Hal approves venue by
    # venue. Migration was approved, but its Canva designs are food and
    # catering menus with no beer list, so it is not here.
    assert [v.key for v in site.venues if v.source_type == "canva"] == []


def test_treebeerds_taphouses_are_their_own_embeds(site: SiteConfig) -> None:
    """Treebeerd's Corvallis and Portland taphouses each have an Untappd menu."""
    by_key = {v.key: v for v in site.venues}
    embeds = {
        key: (by_key[key].parser_config or {})
        for key in ("treebeerds-corvallis-taps", "treebeerds-portland-taps")
    }
    assert {k: (c["location_id"], c["theme_id"]) for k, c in embeds.items()} == {
        "treebeerds-corvallis-taps": (27404, 105214),
        "treebeerds-portland-taps": (38860, 150959),
    }
    assert all(c["venue_type"] == "taproom" for c in embeds.values())


def test_function_pdx_is_not_listed(site: SiteConfig) -> None:
    # Hal, 2026-10-14: skipped, since Cloudflare challenged the scraper on the
    # droplet. 2026-12-02: removed; Function moved to Boise and Garden City,
    # Idaho (functionpdx.com redirects to functionfx.co).
    assert not [v.key for v in site.venues if "function-pdx" in v.key]
    assert "Function PDX (Alberta)" not in [v["name"] for v in site.skipped_venues]
