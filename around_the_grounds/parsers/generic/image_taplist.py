"""Tap lists published only as an image (a photo or export of the menu board).

The venue ``url`` is a web page. Its menu images are found with a CSS
selector, read by Claude vision into name / brewery / style / ABV /
description rows, and matched like any other tap list.

Reading an image costs an API call (a few cents), and a misread would go
straight onto the site, so:

- Each image's reading is cached by the image's content (SHA-256), with the
  model and prompt version in the key. The hourly cron calls the API only
  when a venue uploads a new menu; an unchanged image is read from the cache.
- The model is asked to transcribe exactly what is printed and never to
  guess; rows come back through a JSON schema (structured outputs).
- Without ``ANTHROPIC_API_KEY`` a cached image still reads; a new one makes
  the venue fail ("Couldn't check") rather than show nothing on.

Config (``source_type: "image-taplist"``)::

    "parser_config": {
      "images": "#section-4 img",   # CSS selector for the menu <img>s
                                    #   (default "img[data-src]")
      "image_pattern": "Page_2",    # optional regex the image URL must match
      "max_images": 2,              # optional, default 3
      "image_query": "format=1500w" # optional: replaces the URL's query
                                    #   (Squarespace resizes on request)
    }

An image's URL is taken from ``data-image``, then ``data-src``, then
``src`` (sites put a small thumbnail in ``src`` and load the full image
later). Images are kept in page order and repeats are dropped.

The cache lives in ``$IMAGE_MENU_CACHE_DIR`` (default
``~/.cache/around-the-grounds/image-menus``), one small JSON file per image.
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse, urlunparse

import aiohttp
import anthropic
from bs4 import BeautifulSoup, Tag

from ...models import Event
from ..base import BaseParser
from .listing_common import (
    TapEntry,
    build_listings,
    fetch_listing_bytes,
    fetch_listing_text,
    normalize_abv,
)

MODEL = "claude-opus-5-5"
# Bump when the prompt or schema changes, so cached readings are redone.
PROMPT_VERSION = "1"
# The API's per-image limit is 5 MB of image data.
MAX_IMAGE_BYTES = 5 * 1024 * 1024
DEFAULT_SELECTOR = "img[data-src]"
DEFAULT_MAX_IMAGES = 3

PROMPT = """\
This image is a bar or brewery's drink menu or tap list. Transcribe every \
beer, cider, mead, and hard seltzer on it. Skip food, wine, spirits, \
cocktails, soft drinks, and prices.

For each drink give:
- name: the drink's own name, spelled exactly as printed. If the menu names \
the brewery and then the beer ("SEAPINE BREWING / MUNICH MIST HELLES \
LAGER"), the name is the beer's.
- brewery: the brewery or cidery if the menu names one for this drink, \
else "".
- style: the style as printed ("West Coast IPA", "Fresh Hop Pilsner"), \
else "". If the printed name runs into a style ("MUNICH MIST HELLES \
LAGER"), split them only when the split is plain.
- abv: the ABV as printed ("6.5%"), else "".
- description: any tasting notes, hops, or other text printed for this \
drink, else "".

Where the menu prints words in all capitals, write them in title case \
("Munich Mist", "West Coast IPA"), keeping acronyms and initials in \
capitals ("IPA", "DDH", "MSG"); otherwise keep the printed capitalization. \
Copy text; never guess, correct, or complete it. Leave out anything you \
cannot read with confidence. If the image is not a drink menu, return no \
drinks."""

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "drinks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "brewery": {"type": "string"},
                    "style": {"type": "string"},
                    "abv": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["name", "brewery", "style", "abv", "description"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["drinks"],
    "additionalProperties": False,
}

_SIGNATURES = [
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
]


def image_media_type(data: bytes) -> str:
    """The image's MIME type from its first bytes (headers are unreliable)."""
    for signature, media_type in _SIGNATURES:
        if data.startswith(signature):
            return media_type
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("Not a PNG, JPEG, GIF, or WebP image")


def find_menu_images(html: str, base_url: str, config: Dict[str, Any]) -> List[str]:
    """URLs of the page's menu images, in page order, without repeats."""
    selector = config.get("images") or DEFAULT_SELECTOR
    pattern: Optional["re.Pattern[str]"] = None
    if config.get("image_pattern"):
        try:
            pattern = re.compile(config["image_pattern"], re.IGNORECASE)
        except (re.error, TypeError) as e:
            raise ValueError(f"Invalid image_pattern: {e}") from e
    max_images = int(config.get("max_images") or DEFAULT_MAX_IMAGES)
    query = config.get("image_query")

    soup = BeautifulSoup(html, "html.parser")
    try:
        found = soup.select(selector)
    except Exception as e:  # soupsieve raises its own SelectorSyntaxError
        raise ValueError(f"Invalid images selector {selector!r}: {e}") from e
    urls: List[str] = []
    seen = set()
    for img in found:
        if not isinstance(img, Tag):
            continue
        raw = img.get("data-image") or img.get("data-src") or img.get("src")
        if not raw:
            continue
        url = urljoin(base_url, str(raw).strip())
        parts = urlparse(url)
        if parts.scheme not in ("http", "https"):
            continue
        identity = (parts.netloc, parts.path)
        if identity in seen or (pattern and not pattern.search(url)):
            continue
        seen.add(identity)
        if query is not None:
            url = urlunparse(parts._replace(query=str(query), fragment=""))
        urls.append(url)
        if len(urls) >= max_images:
            break
    if not urls:
        raise ValueError(f"No menu image found on: {base_url}")
    return urls


def cache_dir() -> Path:
    configured = os.environ.get("IMAGE_MENU_CACHE_DIR")
    if configured:
        return Path(configured)
    return Path.home() / ".cache" / "around-the-grounds" / "image-menus"


def cache_key(data: bytes) -> str:
    digest = hashlib.sha256()
    digest.update(f"{MODEL}\n{PROMPT_VERSION}\n".encode())
    digest.update(data)
    return digest.hexdigest()


def _clean(value: Any) -> Optional[str]:
    text = " ".join(str(value or "").split())
    return text or None


def drinks_to_entries(drinks: List[Dict[str, Any]]) -> List[TapEntry]:
    entries = []
    for drink in drinks:
        name = _clean(drink.get("name"))
        if not name:
            continue
        abv = _clean(drink.get("abv"))
        entries.append(
            TapEntry(
                name=name,
                brewery=_clean(drink.get("brewery")),
                style=_clean(drink.get("style")),
                abv=normalize_abv(abv) if abv else None,
                description=_clean(drink.get("description")),
            )
        )
    return entries


class MenuImageReader:
    """Reads a menu image into drink rows, through the content-hash cache."""

    def __init__(
        self,
        logger: Optional[logging.Logger] = None,
        client: Optional[Any] = None,
    ):
        self.logger = logger or logging.getLogger(__name__)
        self._client = client

    def _cached(self, path: Path) -> Optional[List[Dict[str, Any]]]:
        try:
            data = json.loads(path.read_text())
            drinks = data["drinks"]
            if isinstance(drinks, list):
                return drinks
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.logger.warning(f"Ignoring unreadable cache file {path}: {e}")
        return None

    def _store(self, path: Path, url: str, drinks: List[Dict[str, Any]]) -> None:
        record = {
            "model": MODEL,
            "prompt_version": PROMPT_VERSION,
            "url": url,
            "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "drinks": drinks,
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, indent=1, ensure_ascii=False))
            tmp.replace(path)
        except OSError as e:
            # Not fatal: the reading is still used, just paid for again.
            self.logger.warning(f"Could not cache menu reading in {path}: {e}")

    async def read(self, data: bytes, url: str) -> List[Dict[str, Any]]:
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError(
                f"Menu image is {len(data) // 1024} KB, over the 5 MB limit "
                f"(set image_query to ask for a smaller size): {url}"
            )
        media_type = image_media_type(data)
        path = cache_dir() / f"{cache_key(data)}.json"
        cached = self._cached(path)
        if cached is not None:
            self.logger.debug(f"Menu image unchanged, using cached reading: {url}")
            return cached
        drinks = await self._ask_claude(data, media_type, url)
        self._store(path, url, drinks)
        return drinks

    def _get_client(self) -> Any:
        if self._client is None:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise ValueError(
                    "A menu image not read before needs ANTHROPIC_API_KEY"
                )
            self._client = anthropic.AsyncAnthropic()
        return self._client

    async def _ask_claude(
        self, data: bytes, media_type: str, url: str
    ) -> List[Dict[str, Any]]:
        client = self._get_client()
        try:
            message = await client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": media_type,
                                    "data": base64.standard_b64encode(data).decode(),
                                },
                            },
                            {"type": "text", "text": PROMPT},
                        ],
                    }
                ],
                # Not yet typed in the pinned SDK; sent as-is.
                extra_body={
                    "output_config": {
                        "effort": "medium",
                        "format": {"type": "json_schema", "schema": SCHEMA},
                    },
                    "fallbacks": "default",
                },
            )
        except anthropic.APIConnectionError as e:
            raise ValueError(f"Could not reach the Claude API: {e}") from e
        except anthropic.APIStatusError as e:
            raise ValueError(
                f"Claude API error {e.status_code} reading {url}: {e.message}"
            ) from e

        stop = getattr(message, "stop_reason", None)
        if stop == "refusal":
            raise ValueError(f"Claude declined to read the menu image: {url}")
        if stop == "max_tokens":
            raise ValueError(f"Menu image reading was cut off: {url}")
        text = next(
            (
                getattr(b, "text", "")
                for b in message.content
                if getattr(b, "type", None) == "text"
            ),
            "",
        )
        try:
            drinks = json.loads(text)["drinks"]
            if not isinstance(drinks, list):
                raise TypeError("drinks is not a list")
        except (ValueError, KeyError, TypeError) as e:
            raise ValueError(f"Unexpected reply reading {url}: {e}") from e
        usage = getattr(message, "usage", None)
        self.logger.info(
            f"Read menu image ({len(drinks)} drinks; "
            f"{getattr(usage, 'input_tokens', '?')} in / "
            f"{getattr(usage, 'output_tokens', '?')} out tokens): {url}"
        )
        return drinks


class ImageTaplistParser(BaseParser):
    PRODUCES_LISTINGS = True

    # Shared by every venue in a run, so concurrent venues don't race to
    # build clients; tests replace it.
    reader: Optional[MenuImageReader] = None

    async def parse(self, session: aiohttp.ClientSession) -> List[Event]:
        config = self.venue.parser_config or {}
        html = await fetch_listing_text(session, self.venue.url)
        reader = self.reader or MenuImageReader(self.logger)
        entries: List[TapEntry] = []
        for url in find_menu_images(html, self.venue.url, config):
            data = await fetch_listing_bytes(session, url)
            drinks = await reader.read(data, url)
            entries.extend(drinks_to_entries(drinks))
            await asyncio.sleep(0)
        return build_listings(self.venue, entries, "image", self.logger)
