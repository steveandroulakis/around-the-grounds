"""The image-taplist parser: menus published only as images, read by Claude
vision through a content-hash cache. The API is never called here; a fake
client stands in, and records what it was sent."""

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional

import aiohttp
import pytest
from aioresponses import aioresponses

from around_the_grounds.models import Venue
from around_the_grounds.parsers.generic import image_taplist
from around_the_grounds.parsers.generic.image_taplist import (
    SCHEMA,
    ImageTaplistParser,
    MenuImageReader,
    drinks_to_entries,
    find_menu_images,
    image_media_type,
)
from around_the_grounds.parsers.registry import ParserRegistry
from around_the_grounds.utils.host_throttle import listing_throttle

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "json"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
OTHER_PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
PAGE = "https://brewery.example/beer-menu"


def _halcyon() -> List[Dict[str, str]]:
    drinks: List[Dict[str, str]] = json.loads(
        (FIXTURES / "image_menu_halcyon.json").read_text()
    )["drinks"]
    return drinks


class FakeMessages:
    def __init__(self, replies: List[Any]):
        self.replies = replies
        self.calls: List[Dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.replies.pop(0)


class FakeClient:
    def __init__(self, *replies: Any):
        self.beta = SimpleNamespace(messages=FakeMessages(list(replies)))

    @property
    def calls(self) -> List[Dict[str, Any]]:
        calls: List[Dict[str, Any]] = self.beta.messages.calls
        return calls


def _reply(
    drinks: Optional[List[Dict[str, str]]] = None,
    stop_reason: str = "end_turn",
    text: Optional[str] = None,
) -> Any:
    body = text if text is not None else json.dumps({"drinks": drinks or []})
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=body),
        ],
        usage=SimpleNamespace(input_tokens=1600, output_tokens=900),
    )


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("IMAGE_MENU_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    saved = listing_throttle.min_interval
    listing_throttle.min_interval = 0
    yield
    listing_throttle.min_interval = saved
    ImageTaplistParser.reader = None


def _venue(**config: Any) -> Venue:
    return Venue("brewery-taps", "A Brewery", PAGE, "image-taplist", config)


def test_source_type_is_registered() -> None:
    assert ParserRegistry.get_parser(_venue()) is ImageTaplistParser
    assert ImageTaplistParser.PRODUCES_LISTINGS is True


class TestFindMenuImages:
    HTML = """
    <img src="/logo.png">
    <div id="menu">
      <img src="https://cdn.example/a/Menu_Page_1.jpg?format=100w"
           data-src="https://cdn.example/a/Menu_Page_1.jpg">
      <img data-image="https://cdn.example/b/Menu_Page_2.jpg"
           data-src="https://cdn.example/b/Menu_Page_2.jpg?format=300w"
           src="https://cdn.example/b/Menu_Page_2.jpg?format=100w">
      <img data-src="https://cdn.example/b/Menu_Page_2.jpg?format=750w">
      <img data-src="/uploads/Menu_Page_3.png">
    </div>"""

    def test_defaults_take_lazy_loaded_images_in_page_order(self) -> None:
        assert find_menu_images(self.HTML, PAGE, {}) == [
            "https://cdn.example/a/Menu_Page_1.jpg",
            "https://cdn.example/b/Menu_Page_2.jpg",
            "https://brewery.example/uploads/Menu_Page_3.png",
        ]

    def test_selector_pattern_limit_and_query(self) -> None:
        config = {
            "images": "#menu img",
            "image_pattern": "page_[23]",
            "max_images": 1,
            "image_query": "format=1500w",
        }
        assert find_menu_images(self.HTML, PAGE, config) == [
            "https://cdn.example/b/Menu_Page_2.jpg?format=1500w"
        ]

    def test_no_image_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="No menu image"):
            find_menu_images("<p>closed</p>", PAGE, {})

    @pytest.mark.parametrize("config", [{"images": "img[[["}, {"image_pattern": "("}])
    def test_bad_config_is_an_error(self, config: Dict[str, Any]) -> None:
        with pytest.raises(ValueError, match="Invalid"):
            find_menu_images(self.HTML, PAGE, config)


@pytest.mark.parametrize(
    "data,media_type",
    [
        (PNG, "image/png"),
        (b"\xff\xd8\xff\xe0rest", "image/jpeg"),
        (b"GIF89arest", "image/gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
    ],
)
def test_media_type_from_content(data: bytes, media_type: str) -> None:
    assert image_media_type(data) == media_type


def test_html_is_not_an_image() -> None:
    with pytest.raises(ValueError, match="Not a PNG"):
        image_media_type(b"<!DOCTYPE html>")


def test_drinks_become_entries() -> None:
    entries = drinks_to_entries(
        [
            {"name": " MSG IN A  BOTTLE", "brewery": "", "style": "Fresh Hop"
             " Pilsner", "abv": "5.4%", "description": "fresh Willamette"},
            {"name": "", "brewery": "", "style": "IPA", "abv": "", "description": ""},
            {"name": "Rye Stout", "brewery": "Flying Lion Brewing", "style": "",
             "abv": "6.0 %", "description": ""},
        ]
    )  # fmt: skip
    assert [(e.name, e.brewery, e.style, e.abv, e.description) for e in entries] == [
        ("MSG IN A BOTTLE", None, "Fresh Hop Pilsner", "5.4%", "fresh Willamette"),
        ("Rye Stout", "Flying Lion Brewing", None, "6%", None),
    ]


class TestMenuImageReader:
    async def test_new_image_is_read_once_then_cached(self, tmp_path: Path) -> None:
        client = FakeClient(_reply(_halcyon()))
        reader = MenuImageReader(client=client)

        first = await reader.read(PNG, "https://cdn.example/menu.png")
        second = await MenuImageReader(client=FakeClient()).read(
            PNG, "https://cdn.example/menu.png?format=1500w"
        )

        assert first == second == _halcyon()
        assert len(client.calls) == 1
        call = client.calls[0]
        assert call["model"] == "claude-opus-5-5"
        image = call["messages"][0]["content"][0]
        assert image["source"]["media_type"] == "image/png"
        assert call["extra_body"]["output_config"]["format"]["schema"] == SCHEMA
        assert call["extra_body"]["fallbacks"] == "default"
        cached = json.loads(next((tmp_path / "cache").glob("*.json")).read_text())
        assert cached["url"] == "https://cdn.example/menu.png"
        assert cached["drinks"] == _halcyon()

    async def test_a_changed_image_is_read_again(self) -> None:
        client = FakeClient(_reply(_halcyon()), _reply([]))
        reader = MenuImageReader(client=client)
        await reader.read(PNG, "u")
        await reader.read(OTHER_PNG, "u")
        assert len(client.calls) == 2

    async def test_new_image_without_api_key_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="needs ANTHROPIC_API_KEY"):
            await MenuImageReader().read(PNG, "u")

    async def test_cached_image_reads_without_api_key(self) -> None:
        await MenuImageReader(client=FakeClient(_reply(_halcyon()))).read(PNG, "u")
        assert await MenuImageReader().read(PNG, "u") == _halcyon()

    @pytest.mark.parametrize(
        "reply,message",
        [
            (_reply(stop_reason="refusal"), "declined"),
            (_reply(stop_reason="max_tokens"), "cut off"),
            (_reply(text="not json"), "Unexpected reply"),
            (_reply(text='{"drinks": {}}'), "Unexpected reply"),
        ],
    )
    async def test_bad_replies_are_errors_and_not_cached(
        self, reply: Any, message: str, tmp_path: Path
    ) -> None:
        with pytest.raises(ValueError, match=message):
            await MenuImageReader(client=FakeClient(reply)).read(PNG, "u")
        assert not list((tmp_path / "cache").glob("*.json"))

    async def test_oversized_image_is_an_error(self) -> None:
        big = PNG + b"\x00" * image_taplist.MAX_IMAGE_BYTES
        with pytest.raises(ValueError, match="over the 5 MB limit"):
            await MenuImageReader(client=FakeClient()).read(big, "u")

    async def test_unreadable_cache_file_is_read_again(self, tmp_path: Path) -> None:
        await MenuImageReader(client=FakeClient(_reply([]))).read(PNG, "u")
        next((tmp_path / "cache").glob("*.json")).write_text("{oops")
        client = FakeClient(_reply(_halcyon()))
        assert await MenuImageReader(client=client).read(PNG, "u") == _halcyon()
        assert len(client.calls) == 1


async def test_parser_reads_each_menu_image() -> None:
    html = """<img data-src="https://cdn.example/menu-1.png">
              <img data-src="https://cdn.example/menu-2.png">"""
    page_2 = [{"name": "Bourbon Barrel Stout", "brewery": "", "style": "",
               "abv": "14%", "description": "Aged in oak for 48 months"}]  # fmt: skip
    client = FakeClient(_reply(_halcyon()), _reply(page_2))
    ImageTaplistParser.reader = MenuImageReader(client=client)
    venue = _venue()

    with aioresponses() as mocked:
        mocked.get(PAGE, body=html)
        mocked.get("https://cdn.example/menu-1.png", body=PNG)
        mocked.get("https://cdn.example/menu-2.png", body=OTHER_PNG)
        async with aiohttp.ClientSession() as session:
            events = await ImageTaplistParser(venue).parse(session)

    assert [(e.category, e.title) for e in events] == [
        ("fresh-hop", "MSG IN A BOTTLE"),
        ("winter", "Bourbon Barrel Stout"),
    ]
    assert {e.extraction_method for e in events} == {"image"}
    assert len(client.calls) == 2


async def test_page_without_menu_image_fails_the_venue() -> None:
    ImageTaplistParser.reader = MenuImageReader(client=FakeClient())
    with aioresponses() as mocked:
        mocked.get(PAGE, body="<p>Menu coming soon</p>")
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ValueError, match="No menu image"):
                await ImageTaplistParser(_venue()).parse(session)


def test_logger_is_quiet_on_import() -> None:
    assert logging.getLogger(image_taplist.__name__).level == logging.NOTSET
