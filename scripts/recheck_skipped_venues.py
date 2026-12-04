"""Recheck the skipped venues that are blocked (Cloudflare and other bot
challenges), from wherever this runs. Meant for the droplet, whose address
some hosts block when they don't block a home connection.

    cd ~/around-the-grounds && uv run --no-sync python scripts/recheck_skipped_venues.py

Each venue's page is fetched once, with the scraper's own User-Agent and no
retries. Links on it to the menu hosts that blocked us before (untappd.com,
Toast, Taplist.io, checkle.menu) are fetched once too. Requests go one at a
time, a couple of seconds apart. Nothing is changed; it only reports.

A line marked OPEN answered 200 with no challenge page: worth a closer look.
"""

import asyncio
import glob
import json
import re
import sys
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import aiohttp
from bs4 import BeautifulSoup

USER_AGENT = "Around-the-Grounds Event Scraper"
GAP_SECONDS = 2.0
BLOCK_WORDS = re.compile(
    r"droplet|untappd|taplist\.io|toast|cloudflare|challenge|incapsula|"
    r"bot challenge|\b40[39]\b|\b429\b",
    re.I,
)
MENU_HOSTS = ("untappd.com", "toasttab.com", "taplist.io", "checkle.menu")
CHALLENGE = re.compile(
    r"just a moment|cf-chl|challenge-platform|attention required|"
    r"_incapsula_|incapsula incident|vercel security checkpoint|captcha",
    re.I,
)
ABV = re.compile(r"\d+(?:\.\d+)?\s*%")


async def fetch(session: aiohttp.ClientSession, url: str) -> Tuple[str, Optional[str]]:
    """One GET: (summary line, body if it was a readable 200)."""
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=25)) as r:
            body = await r.text(errors="replace")
            challenged = bool(
                r.headers.get("cf-mitigated") or CHALLENGE.search(body[:20000])
            )
            final = str(r.url)
            moved = f" -> {final}" if final.rstrip("/") != url.rstrip("/") else ""
            text = re.sub(r"(?is)<(script|style).*?</\1>|<[^>]+>", " ", body)
            if r.status == 200 and not challenged:
                verdict = "OPEN"
            elif challenged:
                verdict = "CHALLENGE"
            else:
                verdict = "BLOCKED"
            line = (
                f"{verdict:9} {r.status} {len(body):>7}B "
                f"abv-mentions={len(ABV.findall(text))}{moved}"
            )
            return line, body if verdict == "OPEN" else None
    except Exception as e:  # report every failure; this is a survey
        return f"ERROR     {type(e).__name__}: {str(e)[:100]}", None


def menu_links(body: str, base: str) -> List[str]:
    """Links, frames, and scripts on the page that point at a menu host."""
    links: List[str] = []
    soup = BeautifulSoup(body, "html.parser")
    for tag in soup.find_all(["a", "iframe", "script"]):
        raw = tag.get("href") or tag.get("src")  # type: ignore[union-attr]
        if not raw:
            continue
        url = urljoin(base, str(raw))
        host = urlparse(url).hostname or ""
        if any(host == h or host.endswith("." + h) for h in MENU_HOSTS):
            if url not in links:
                links.append(url)
    return links[:3]


async def main() -> None:
    venues = []
    for path in sorted(glob.glob("around_the_grounds/config/sites/*-freshies.json")):
        site = path.rsplit("/", 1)[-1].replace("-freshies.json", "")
        for venue in json.load(open(path)).get("skipped_venues") or []:
            if BLOCK_WORDS.search(venue.get("reason", "")):
                venues.append((site, venue["name"], venue["url"]))
    if not venues:
        sys.exit("No skipped venues found; run this from the repo directory.")

    done = set()
    headers = {"User-Agent": USER_AGENT}
    async with aiohttp.ClientSession(headers=headers) as session:
        for site, name, url in venues:
            print(f"[{site}] {name}")
            if url in done:
                print(f"    (same page as above) {url}")
                continue
            done.add(url)
            line, body = await fetch(session, url)
            print(f"    {line}  {url}")
            await asyncio.sleep(GAP_SECONDS)
            for link in menu_links(body, url) if body else []:
                if link in done:
                    continue
                done.add(link)
                line, _ = await fetch(session, link)
                print(f"      {line}  {link}")
                await asyncio.sleep(GAP_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
