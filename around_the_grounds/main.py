"""Main entry point for around-the-grounds CLI."""

import argparse
import asyncio
import json
import logging
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Dict, List, Optional
from urllib.parse import urlsplit

# Load environment variables from .env file
try:
    from dotenv import load_dotenv

    load_dotenv(override=True)
except ImportError:
    # dotenv is optional, fall back to os.environ
    pass

from .config.loader import load_all_sites, load_site_config, load_site_from_path
from .config.settings import get_git_repository_url
from .models import Event, SiteConfig, Venue
from .parsers import ParserRegistry
from .scrapers.coordinator import ScraperCoordinator, ScrapingError
from .utils.github_auth import _sanitize_url
from .utils.haiku_generator import HaikuGenerator
from .utils.ics_generator import build_ics
from .utils.timezone_utils import (
    format_time_with_site_timezone,
    get_timezone_full_name,
    get_timezone_label,
    now_in_site_timezone_naive,
)

logger = logging.getLogger(__name__)


def format_events_output(
    events: List[Event], errors: Optional[List[ScrapingError]] = None
) -> str:
    """Format events and errors for display."""
    output = []

    # Show events
    if events:
        output.append(f"Found {len(events)} events:")
        output.append("")

        current_date = None
        for event in events:
            event_date = event.date.strftime("%A, %B %d, %Y")

            if current_date != event_date:
                if current_date is not None:
                    output.append("")
                output.append(f"📅 {event_date}")
                current_date = event_date

            time_str = ""
            if event.start_time:
                time_str = f" {event.start_time.strftime('%I:%M %p')}"
                if event.end_time:
                    time_str += f" - {event.end_time.strftime('%I:%M %p')}"

            # Check if this is an error event (fallback)
            if "Check Instagram" in event.title or "check Instagram" in (
                event.description or ""
            ):
                output.append(f"  ❌ {event.title} @ {event.venue_name}{time_str}")
                if event.description:
                    output.append(f"     {event.description}")
            else:
                if event.extraction_method == "ai-vision":
                    output.append(
                        f"  🎫 {event.title} 🖼️🤖 @ {event.venue_name}{time_str}"
                    )
                else:
                    output.append(f"  🎫 {event.title} @ {event.venue_name}{time_str}")
                if event.description:
                    output.append(f"     {event.description}")

    # Show errors
    if errors:
        user_messages = [error.to_user_message() for error in errors]
        user_messages = list(dict.fromkeys(user_messages))
        if events:
            output.append("")
            output.append("⚠️  Processing Summary:")
            output.append(f"✅ {len(events)} events found successfully")
            output.append(f"❌ {len(errors)} venues failed")
        else:
            output.append("❌ No events found - all venues failed")

        output.append("")
        output.append("❌ Errors:")
        for message in user_messages:
            output.append(f"  • {message}")

    if not events and not errors:
        output.append("No events found for the next 7 days.")

    return "\n".join(output)


async def _generate_description_for_today(
    events: List[Event], site: SiteConfig
) -> Optional[str]:
    """Generate a haiku for today's events (only if site.generate_description is True)."""
    if not site.generate_description:
        return None

    if not os.environ.get("ANTHROPIC_API_KEY"):
        logger.warning(
            "ANTHROPIC_API_KEY not set — skipping haiku generation. "
            "Set the environment variable to enable AI haiku descriptions."
        )
        return None

    try:
        today_local = now_in_site_timezone_naive(site.timezone)
        today = today_local.date()

        today_events = [event for event in events if event.date.date() == today]

        if not today_events:
            logger.debug("No events for today to generate haiku")
            return None

        haiku_generator = HaikuGenerator()
        haiku = await haiku_generator.generate_haiku(
            today_local, today_events, max_retries=2, site_name=site.name
        )

        return haiku

    except Exception as e:
        logger.warning("Haiku generation failed: %s", e, exc_info=True)
        return None


async def _generate_haiku_for_today(events: List[Event]) -> Optional[str]:
    """Backward-compat wrapper: generate haiku without site context."""
    from .models.site import SiteConfig

    dummy_site = SiteConfig(
        key="default",
        name="Food Trucks",
        template="food-trucks",
        timezone="America/Los_Angeles",
        venues=[],
        generate_description=True,
    )
    return await _generate_description_for_today(events, dummy_site)


async def generate_web_data(
    events: List[Event],
    error_messages: Optional[List[str]] = None,
    site: Optional[SiteConfig] = None,
    failed_venue_keys: Optional[List[str]] = None,
) -> dict:
    """Generate web-friendly JSON data from events."""
    web_events = []
    site_name = site.name if site else "Events"
    site_key = site.key if site else "events"
    site_tz = site.timezone if site else "America/Los_Angeles"
    tz_label = get_timezone_label(site_tz)
    tz_full = get_timezone_full_name(site_tz)
    tz_note = f"All event times are in {tz_full} ({tz_label})."

    venue_urls = {venue.key: venue.url for venue in site.venues} if site else {}

    for event in events:
        web_event = {
            "date": event.date.isoformat(),
            "title": event.title,
            "venue": event.venue_name,
            "venue_key": event.venue_key,
            "venue_url": venue_urls.get(event.venue_key),
            "start_time": (
                format_time_with_site_timezone(
                    event.start_time, site_tz, include_timezone=True
                )
                if event.start_time
                else None
            ),
            "end_time": (
                format_time_with_site_timezone(
                    event.end_time, site_tz, include_timezone=True
                )
                if event.end_time
                else None
            ),
            "start_time_raw": (
                event.start_time.strftime("%I:%M %p").lstrip("0")
                if event.start_time
                else None
            ),
            "end_time_raw": (
                event.end_time.strftime("%I:%M %p").lstrip("0")
                if event.end_time
                else None
            ),
            # Lossless site-local timestamps. The display fields above are
            # formatted strings; the calendar feed needs the real values, and
            # the Temporal deploy activity only ever sees this dict.
            "start_iso": event.start_time.isoformat() if event.start_time else None,
            "end_iso": event.end_time.isoformat() if event.end_time else None,
            "description": event.description,
            # Emit "vision" (not "ai-vision") in the public JSON so downstream
            # templates that key off extraction_method === "vision" keep working.
            # This matches the contract established by the pre-merge Ballard
            # site; venue-specific parsers still use "ai-vision" internally.
            "extraction_method": (
                "vision"
                if event.extraction_method == "ai-vision"
                else event.extraction_method
            ),
            # Legacy keys for backward compat with existing templates
            "vendor": (
                f"{event.title} 🖼️🤖"
                if event.extraction_method == "ai-vision"
                else event.title
            ),
            "location": event.venue_name,
        }
        # Only emitted for non-default kinds so existing sites' data.json is
        # unchanged.
        if event.kind != "event":
            web_event["kind"] = event.kind
        if event.category:
            web_event["category"] = event.category
        if event.url:
            web_event["url"] = event.url
        if event.place:
            web_event["place"] = event.place
        web_events.append(web_event)

    unique_error_messages = list(dict.fromkeys(error_messages or []))

    # Generate description if site opts in
    description = None
    if site:
        description = await _generate_description_for_today(events, site)
    else:
        # Legacy path: try to generate haiku without site context
        try:
            today_local = now_in_site_timezone_naive(site_tz)
            today = today_local.date()
            today_events = [e for e in events if e.date.date() == today]
            if today_events:
                haiku_generator = HaikuGenerator()
                description = await haiku_generator.generate_haiku(
                    today_local, today_events, max_retries=2
                )
        except Exception as e:
            logger.warning("Haiku generation failed: %s", e, exc_info=True)

    web_data = {
        "events": web_events,
        "updated": datetime.now(timezone.utc).isoformat(),
        "total_events": len(web_events),
        "site_name": site_name,
        "public_url": site.public_url if site else "",
        "calendar_max_timed_hours": site.calendar_max_timed_hours if site else None,
        "site_key": site_key,
        "timezone": site_tz,
        "timezone_label": tz_label,
        "timezone_note": tz_note,
        "errors": unique_error_messages,
        "haiku": description,
    }
    # Tap-list sites also list every venue they check, so a page can say
    # which places had nothing matching. Omitted when there are none, so
    # other sites' data.json is unchanged.
    listing_venues = _listing_venues(site) if site else []
    if listing_venues and site:
        web_data["listing_venues"] = listing_venues
        # Venue names are not unique (a brewery can be both a tap-list venue
        # and an event source), so pages attribute failures by key.
        failed = set(failed_venue_keys or [])
        web_data["failed_venues"] = [
            {"key": venue.key, "name": venue.name}
            for venue in site.venues
            if venue.key in failed
        ]
    # Placeholder values for a template shared between sites. Omitted when the
    # site sets none, so other sites' data.json is unchanged; carried here
    # because the Temporal deploy activity only ever sees this dict.
    if site and site.template_vars:
        web_data["template_vars"] = _site_template_vars(site)
    # Places whose beer menus cannot be read, named on the pages with links. Omitted when there are none, so other
    # sites' data.json is unchanged.
    if site and site.skipped_venues:
        web_data["skipped_venues"] = _skipped_venues(site)
    return web_data


def _skipped_venues(site: SiteConfig) -> List[dict]:
    """The published part of *site*'s skipped venues: name, url, and type."""
    skipped = []
    for venue in site.skipped_venues:
        entry = {"name": venue["name"], "url": venue["url"]}
        if venue.get("type"):
            entry["type"] = venue["type"]
        skipped.append(entry)
    return skipped


def _site_template_vars(site: SiteConfig) -> Dict[str, str]:
    """A site's template values, plus the ones worked out from its venues.

    ``events`` is set for a site with at least one event source, so a shared
    template can leave its events tab and page out of a site that only lists
    what is on tap. A site can set ``events`` itself to override this.
    """
    values = dict(site.template_vars)
    if len(site.venues) > len(_listing_venues(site)):
        values.setdefault("events", "yes")
    return values


def _listing_venues(site: SiteConfig) -> List[dict]:
    """Venues of *site* whose parser emits listings, in config order."""
    venues = []
    for venue in site.venues:
        try:
            parser_class = ParserRegistry.get_parser(venue)
        except ValueError:
            continue
        if getattr(parser_class, "PRODUCES_LISTINGS", False):
            entry = {"key": venue.key, "name": venue.name, "url": venue.url}
            # Optional grouping for templates, e.g. "taproom" (bottle shops and taprooms) vs breweries.
            venue_type = (venue.parser_config or {}).get("venue_type")
            if venue_type:
                entry["type"] = venue_type
            venues.append(entry)
    return venues


async def deploy_to_web(
    events: List[Event],
    errors: Optional[List[ScrapingError]] = None,
    git_repo_url: Optional[str] = None,
    site: Optional[SiteConfig] = None,
) -> bool:
    """Generate web data and deploy to Vercel via git."""
    # Never let a site without a target repo fall through to GIT_REPOSITORY_URL /
    # DEFAULT_GIT_REPOSITORY: a root-mode deploy force-pushes, which would
    # overwrite another site's repository. (The CLI leaves such sites out before
    # scraping; this guards other callers.)
    if site and not site.target_repo and not git_repo_url:
        print(
            f"❌ Not deploying: site '{site.key}' has no target_repo "
            "(set one in its config or pass --git-repo)"
        )
        return False

    try:
        # Determine target repo
        repo_url = git_repo_url
        if not repo_url and site and site.target_repo:
            repo_url = site.target_repo
        repository_url = get_git_repository_url(repo_url)

        error_messages = [error.to_user_message() for error in errors or []]
        error_messages = list(dict.fromkeys(error_messages))
        web_data = await generate_web_data(
            events, error_messages, site, [error.venue.key for error in errors or []]
        )

        print(f"✅ Generated web data: {len(events)} events")
        print(f"📍 Target repository: {repository_url}")

        # Determine template directory
        if site:
            template_dir_name = site.template
        else:
            template_dir_name = "food-trucks"

        deploy_subdir = site.deploy_subdir if site else ""

        return _deploy_with_github_auth(
            web_data, repository_url, template_dir_name, deploy_subdir
        )

    except subprocess.CalledProcessError as e:
        print(f"❌ Deployment failed: {e}")
        return False
    except Exception as e:
        print(f"❌ Error during deployment: {e}")
        return False


def _write_calendar_file(target_dir: Path, web_data: dict) -> bool:
    """Write the subscribable ``events.ics`` feed next to ``data.json``.

    Failures are logged and swallowed: a broken calendar feed must never take
    down a deploy, matching the graceful-degradation policy used for the
    vision and haiku features.
    """
    try:
        ics_bytes = build_ics(web_data)
        with open(target_dir / "events.ics", "wb") as f:
            f.write(ics_bytes)
        # Count what the feed holds: listings (beers on tap) are left out.
        count = ics_bytes.count(b"BEGIN:VEVENT")
        print(f"📅 Generated events.ics with {count} event{'' if count == 1 else 's'}")
        return True
    except Exception as e:
        logger.warning("Calendar feed generation failed: %s", e, exc_info=True)
        print(f"⚠️  Skipped calendar feed generation: {e}")
        return False


def _resolve_template_dir(template_dir_name: str) -> Path:
    """Return the template directory path for *template_dir_name*.

    Raises ValueError if the name would escape ``public_templates/`` via path
    traversal (e.g. ``../../etc``).  Falls back to the legacy ``public_template``
    directory when the per-template subdirectory does not exist.
    """
    cwd = Path.cwd()
    multi = cwd / "public_templates" / template_dir_name
    # Validate before the exists() check so a crafted name is rejected even
    # when the traversal target does not exist on disk.
    templates_root = (cwd / "public_templates").resolve()
    resolved = multi.resolve()
    if (
        not str(resolved).startswith(str(templates_root) + os.sep)
        and resolved != templates_root
    ):
        raise ValueError(
            f"Template path escapes public_templates/: {template_dir_name!r}"
        )
    return multi if multi.exists() else cwd / "public_template"


# Template files that may carry {{name}} placeholders.
_PLACEHOLDER_SUFFIXES = {".html", ".js", ".xml", ".txt"}
_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
# A block kept only for sites that set the named value: a {{#name}} line, the
# block, and a {{/name}} line. The marker lines themselves never reach output.
_SECTION = re.compile(
    r"^[ \t]*\{\{#(\w+)\}\}[ \t]*\n(.*?)^[ \t]*\{\{/\1\}\}[ \t]*\n",
    re.M | re.S,
)
_SECTION_MARKER = re.compile(r"\{\{[#/]\w*\}\}")
# Values land in HTML text and attributes, XML, JSON, and JavaScript strings
# without escaping, so anything that is markup or a delimiter in one of those
# is refused rather than escaped four different ways.
_PLACEHOLDER_UNSAFE = re.compile(r"[<>&\"'`\\{}\r\n]")


def _placeholder_values(web_data: dict) -> Dict[str, str]:
    """Values for a template's {{name}} placeholders, or {} when the site has none.

    Only a site that sets ``template_vars`` gets substitution, so templates of
    other sites are copied byte for byte. ``site_name``, ``public_url``, and
    ``domain`` (the host name in ``public_url``, such as ``seattlefreshies.com``)
    come from the site itself and cannot be overridden.
    """
    custom = web_data.get("template_vars") or {}
    if not custom:
        return {}
    public_url = (web_data.get("public_url") or "").rstrip("/")
    values = {
        "site_name": web_data.get("site_name") or "",
        "public_url": public_url,
        "domain": urlsplit(public_url).hostname or "",
    }
    for name, value in custom.items():
        if name in values:
            raise ValueError(f"template_vars cannot override {name!r}")
        if not isinstance(value, str):
            raise ValueError(f"template_vars[{name!r}] must be a string")
        values[name] = value
    for name, value in values.items():
        if _PLACEHOLDER_UNSAFE.search(value):
            raise ValueError(
                f"Template value {name!r} has a character that is not plain "
                f"text: {value!r}"
            )
    return values


def _render_placeholders(template_dir: Path, values: Dict[str, str]) -> Dict[Path, str]:
    """Fill {{name}} placeholders in *template_dir*'s text files.

    Returns the filled text by path relative to the template, for the files
    that have placeholders. Raises ValueError for a placeholder with no value,
    so a site is never published with a raw ``{{name}}`` showing. A block
    between ``{{#name}}`` and ``{{/name}}`` lines is kept when the site sets
    that value and dropped when it does not; a file left empty that way is a
    page the site does not have, and the caller leaves it out.
    """
    rendered: Dict[Path, str] = {}
    for path in sorted(template_dir.rglob("*")):
        if not path.is_file() or path.suffix not in _PLACEHOLDER_SUFFIXES:
            continue
        text = path.read_bytes().decode("utf-8")
        relative = path.relative_to(template_dir)

        def fill(match: "re.Match[str]") -> str:
            value = values.get(match.group(1))
            if not value:
                raise ValueError(
                    f"No value for {match.group(0)} in template file {relative}"
                )
            return value

        # Repeated, so a block inside a kept block is handled in its turn.
        filled, previous = text, None
        while filled != previous:
            previous = filled
            filled = _SECTION.sub(
                lambda m: m.group(2) if values.get(m.group(1)) else "", filled
            )
        stray = _SECTION_MARKER.search(filled)
        if stray:
            raise ValueError(
                f"Unmatched {stray.group(0)} in template file {relative}; section "
                "markers go on their own lines, in pairs"
            )
        filled = _PLACEHOLDER.sub(fill, filled)
        if filled != text:
            rendered[relative] = filled
    return rendered


def _site_overlay_dir(template_dir: Path, web_data: dict) -> Optional[Path]:
    """Directory of files that belong to one site of a shared template, if any.

    ``public_templates/_overlays/<site key>/`` holds what cannot live in a
    template several sites share (e.g. an Open Graph card with the site's
    name on it). Keys that are not a plain slug never reach the filesystem.
    """
    site_key = web_data.get("site_key") or ""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", site_key):
        return None
    overlay = template_dir.parent / "_overlays" / site_key
    return overlay if overlay.is_dir() else None


def _write_site_output(target_dir: Path, template_dir: Path, web_data: dict) -> None:
    """Write a complete site (template + data.json + events.ics) into target_dir.

    Shared by preview and deploy so both emit byte-identical output. The
    calendar feed is written last and its failures are swallowed by
    _write_calendar_file, matching the graceful-degradation policy.
    """
    import shutil

    # Before anything is written, so a bad placeholder leaves target_dir alone.
    values = _placeholder_values(web_data)
    rendered = _render_placeholders(template_dir, values) if values else {}

    print(f"📋 Copying template files from {template_dir}...")
    shutil.copytree(template_dir, target_dir, dirs_exist_ok=True)
    for relative, text in rendered.items():
        if text.strip():
            (target_dir / relative).write_bytes(text.encode("utf-8"))
        else:
            # A file that is one dropped {{#name}} block (a page this site
            # does not have) is not published at all.
            (target_dir / relative).unlink()
    overlay = _site_overlay_dir(template_dir, web_data)
    if overlay:
        shutil.copytree(overlay, target_dir, dirs_exist_ok=True)

    with open(target_dir / "data.json", "w") as f:
        json.dump(web_data, f, indent=2)
    print(f"📝 Updated data.json with {web_data.get('total_events', 0)} events")

    _write_calendar_file(target_dir, web_data)


def _validate_deploy_subdir(deploy_subdir: str) -> str:
    """Normalize ``deploy_subdir`` and reject values that escape the repo.

    Returns "" for root mode, otherwise a clean relative POSIX path such as
    ``public`` or ``site/public``. Raises ValueError for absolute or
    drive-qualified paths, parent traversal, root-equivalent values (``.``),
    and anything touching Git metadata. Runs before authentication so a bad
    config never mints a token or writes a file.
    """
    if not deploy_subdir:
        return ""

    raw = deploy_subdir.strip()
    if not raw:
        return ""

    if raw.startswith(("/", "\\")) or PureWindowsPath(raw).drive:
        raise ValueError(f"deploy_subdir must be relative: {deploy_subdir!r}")

    parts = [part for part in re.split(r"[\\/]+", raw) if part not in ("", ".")]
    if not parts:
        raise ValueError(
            f"deploy_subdir must name a subdirectory, not the root: {deploy_subdir!r}"
        )
    for part in parts:
        if part == "..":
            raise ValueError(
                f"deploy_subdir must not traverse upward: {deploy_subdir!r}"
            )
        if part.lower() == ".git":
            raise ValueError(
                f"deploy_subdir must not touch Git metadata: {deploy_subdir!r}"
            )

    return "/".join(parts)


def _authenticated_repo_url(repository_url: str) -> str:
    """Mint a GitHub App token and return the authenticated push/clone URL.

    Kept separate so deployment tests can substitute a local repository path
    and exercise the real Git commands without network or credentials.
    """
    from .utils.github_auth import GitHubAppAuth

    auth = GitHubAppAuth(repository_url)
    access_token = auth.get_access_token()
    return (
        f"https://x-access-token:{access_token}@github.com/"
        f"{auth.repo_owner}/{auth.repo_name}.git"
    )


def _deploy_with_github_auth(
    web_data: dict,
    repository_url: str,
    template_dir_name: str = "food-trucks",
    deploy_subdir: str = "",
) -> bool:
    """Deploy web data to git repository using GitHub App authentication.

    Two strategies, selected by ``deploy_subdir``:

    - Empty (default): fresh ``git init`` + force-push to repo root. Used by
      GitHub Pages–served targets that own the whole repo.
    - Non-empty: clone the repo, write files into that subdirectory, scoped
      ``git add <subdir>/``, and a normal (non-force) push. Used when the
      target repo has other files at root that must be preserved (e.g. a
      Vercel project consuming ``public/``).
    """
    import tempfile

    try:
        print("🔐 Using GitHub App authentication for deployment...")

        public_templates_dir = _resolve_template_dir(template_dir_name)
        deploy_subdir = _validate_deploy_subdir(deploy_subdir)

        # Mint GitHub App access token once and build the authenticated URL upfront
        # so it can be used for both clone (subdir mode) and push (both modes).
        authenticated_url = _authenticated_repo_url(repository_url)

        with tempfile.TemporaryDirectory() as temp_dir:
            repo_dir = Path(temp_dir) / "repo"

            if deploy_subdir:
                # Subdir mode: clone the existing repo so files outside the
                # subdir (e.g. vercel.json, README.md) survive the update.
                print(f"📥 Cloning {repository_url}...")
                subprocess.run(
                    ["git", "clone", authenticated_url, str(repo_dir)],
                    check=True,
                    capture_output=True,
                )
            else:
                # Root mode: fresh init. Avoids clone failures on empty/new
                # target repos; history gets rewritten by the force-push below.
                repo_dir.mkdir()
                subprocess.run(
                    ["git", "init"], cwd=repo_dir, check=True, capture_output=True
                )
                subprocess.run(
                    ["git", "remote", "add", "origin", authenticated_url],
                    cwd=repo_dir,
                    check=True,
                    capture_output=True,
                )

            subprocess.run(
                ["git", "config", "user.email", "bot@around-the-grounds.app"],
                cwd=repo_dir,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Around the Grounds Bot"],
                cwd=repo_dir,
                check=True,
                capture_output=True,
            )

            target_public_dir = repo_dir / deploy_subdir if deploy_subdir else repo_dir
            if deploy_subdir:
                # A symlink committed to the target repo could redirect the
                # subdir outside the clone; check the resolved location.
                repo_root = repo_dir.resolve()
                resolved_target = target_public_dir.resolve()
                if (
                    resolved_target != repo_root
                    and repo_root not in resolved_target.parents
                ):
                    raise ValueError(
                        f"deploy_subdir resolves outside the repository: {deploy_subdir!r}"
                    )
                if (
                    resolved_target == repo_root
                    or ".git" in resolved_target.relative_to(repo_root).parts
                ):
                    raise ValueError(
                        f"deploy_subdir resolves to a protected location: {deploy_subdir!r}"
                    )
            target_public_dir.mkdir(parents=True, exist_ok=True)

            # All files (including the feed) are written before `git add` so
            # they participate in the no-op short-circuit below.
            _write_site_output(target_public_dir, public_templates_dir, web_data)

            if deploy_subdir:
                # Scoped add: only touch the subdir we own. "--" terminates
                # options and ":(literal)" disables glob magic so a name like
                # "site[1]" stages exactly that directory.
                subprocess.run(
                    ["git", "add", "--", f":(literal){deploy_subdir}/"],
                    cwd=repo_dir,
                    check=True,
                    capture_output=True,
                )
                # In subdir mode (clone), short-circuit no-op updates so the
                # bot doesn't create empty commits when events haven't changed.
                diff_check = subprocess.run(
                    ["git", "diff", "--staged", "--quiet"],
                    cwd=repo_dir,
                    capture_output=True,
                )
                if diff_check.returncode == 0:
                    print("ℹ️  No changes to deploy")
                    return True
            else:
                subprocess.run(
                    ["git", "add", "."],
                    cwd=repo_dir,
                    check=True,
                    capture_output=True,
                )

            site_name = web_data.get("site_name", "Events")
            commit_msg = (
                f"📅 Update {site_name} - {datetime.now().strftime('%Y-%m-%d %H:%M')}"
            )
            subprocess.run(
                ["git", "commit", "-m", commit_msg],
                cwd=repo_dir,
                check=True,
                capture_output=True,
            )

            print(f"🚀 Pushing to {repository_url}...")
            push_cmd = (
                ["git", "push", "origin", "HEAD:main"]
                if deploy_subdir
                else ["git", "push", "--force", "origin", "HEAD:main"]
            )
            subprocess.run(push_cmd, cwd=repo_dir, check=True, capture_output=True)
            print("✅ Deployed successfully! Changes will be live shortly.")

            return True

    except subprocess.CalledProcessError as e:
        raw = e.stderr.decode("utf-8") if e.stderr else str(e)
        print(f"❌ Git operation failed: {_sanitize_url(raw)}")
        return False
    except Exception as e:
        print(f"❌ Error during deployment: {e}")
        return False


def _deploy_to_local_dir(
    web_data: dict,
    target_dir: str,
    template_dir_name: str = "food-trucks",
) -> bool:
    """Write the site into a local directory instead of pushing to git.

    Used by staging workers (``LOCAL_DEPLOY_DIR``) so a run can be viewed from
    a local web server without touching the site's production target repo.
    The directory is updated in place rather than recreated because it is
    typically a bind mount that a web server is already serving.
    """
    try:
        public_templates_dir = _resolve_template_dir(template_dir_name)
        if not public_templates_dir.exists():
            print(f"❌ Template directory not found: {public_templates_dir}")
            return False

        output_dir = Path(target_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        _write_site_output(output_dir, public_templates_dir, web_data)
        print(f"✅ Wrote site to local directory {output_dir}")
        return True

    except Exception as e:
        print(f"❌ Error during local deployment: {e}")
        return False


async def preview_locally(
    events: List[Event],
    errors: Optional[List[ScrapingError]] = None,
    site: Optional[SiteConfig] = None,
) -> bool:
    """Generate web files locally in public/ directory for preview."""
    import shutil

    try:
        error_messages = [error.to_user_message() for error in errors or []]
        error_messages = list(dict.fromkeys(error_messages))
        web_data = await generate_web_data(
            events, error_messages, site, [error.venue.key for error in errors or []]
        )

        # Determine template directory
        if site:
            template_dir_name = site.template
        else:
            template_dir_name = "food-trucks"

        public_templates_dir = _resolve_template_dir(template_dir_name)

        local_public_dir = Path.cwd() / "public"

        if not public_templates_dir.exists():
            print(f"❌ Template directory not found: {public_templates_dir}")
            return False

        if local_public_dir.exists():
            shutil.rmtree(local_public_dir)
        local_public_dir.mkdir()

        _write_site_output(local_public_dir, public_templates_dir, web_data)

        print(f"✅ Generated local preview: {len(events)} events")
        print(f"📁 Preview files in: {local_public_dir}")
        print("🌐 To serve locally: cd public && python -m http.server 8000")
        print("🔗 Then visit: http://localhost:8000")

        return True

    except Exception as e:
        print(f"❌ Error during local preview generation: {e}")
        return False


def _replace_tree(staging: Path, target: Path) -> None:
    """Move every file under *staging* into *target*, one atomic rename each.

    Files already in *target* that the site does not produce (a Search Console
    verification file, .htaccess, certbot's .well-known/) are left alone.
    """
    for source in sorted(staging.rglob("*")):
        if source.is_dir():
            continue
        destination = target / source.relative_to(staging)
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, destination)


async def publish_to_directory(
    events: List[Event],
    errors: Optional[List[ScrapingError]],
    site: SiteConfig,
    output_dir: Path,
) -> bool:
    """Write the site into *output_dir* (e.g. a web server's document root).

    The site is built in a hidden staging directory inside *output_dir* (same
    filesystem) and each file is then swapped in with ``os.replace``, so
    visitors never see a half-written ``data.json``. When every venue failed,
    nothing is written and the last good copy stays up.
    """
    import shutil
    import tempfile

    failed = {error.venue.key for error in errors or []}
    if site.venues and failed >= {venue.key for venue in site.venues}:
        print(f"⏭️  Not publishing: every venue failed; keeping {output_dir} as is")
        return False

    staging: Optional[Path] = None
    try:
        output_dir = output_dir.resolve()
        if not output_dir.is_dir():
            print(f"❌ Output directory does not exist: {output_dir}")
            return False
        template_dir = _resolve_template_dir(site.template)
        if not template_dir.exists():
            print(f"❌ Template directory not found: {template_dir}")
            return False

        error_messages = [error.to_user_message() for error in errors or []]
        error_messages = list(dict.fromkeys(error_messages))
        web_data = await generate_web_data(
            events, error_messages, site, [error.venue.key for error in errors or []]
        )

        staging = Path(tempfile.mkdtemp(prefix=".atg-staging-", dir=output_dir))
        _write_site_output(staging, template_dir, web_data)
        _replace_tree(staging, output_dir)
        print(f"✅ Published {len(events)} events to {output_dir}")
        return True
    except Exception as e:
        print(f"❌ Error publishing to {output_dir}: {e}")
        return False
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


async def scrape_site(site: SiteConfig) -> tuple:
    """Scrape events for a given site config."""
    if not site.venues:
        return [], []

    coordinator = ScraperCoordinator()
    events = await coordinator.scrape_all(site.venues, timezone=site.timezone)
    errors = coordinator.get_errors()

    return events, errors


async def async_main(args: argparse.Namespace) -> int:
    """Async main entry point."""
    site_key: Optional[str] = getattr(args, "site", None)
    config_path: Optional[str] = getattr(args, "config", None)

    # Determine which sites to run
    sites: List[SiteConfig] = []

    if config_path:
        # --config path: load a SiteConfig from the given path
        try:
            sites = [load_site_from_path(Path(config_path))]
        except (FileNotFoundError, KeyError) as e:
            print(f"❌ Config file invalid or not found: {e}")
            return 1
    elif site_key == "all":
        sites = load_all_sites()
        if not sites:
            print("No site configs found in config/sites/")
            return 1
    elif site_key:
        try:
            sites = [load_site_config(site_key)]
        except FileNotFoundError:
            print(f"❌ Site '{site_key}' not found in config/sites/")
            return 1
    else:
        # Default: ballard-food-trucks
        try:
            sites = [load_site_config("ballard-food-trucks")]
        except FileNotFoundError:
            print("❌ Default site 'ballard-food-trucks' not found")
            return 1

    if args.deploy and not getattr(args, "git_repo", None):
        # Sites published some other way (e.g. --output-dir) have nowhere to
        # deploy to. Scraping them anyway would cost minutes and let their
        # venue failures set the exit code for the sites that do deploy.
        skipped = [site.key for site in sites if not site.target_repo]
        if skipped:
            print(f"⏭️  No target_repo, not deployed: {', '.join(skipped)}")
        sites = [site for site in sites if site.target_repo]
        if not sites:
            print("❌ Nothing to deploy: set target_repo or pass --git-repo")
            return 1

    output_dir = getattr(args, "output_dir", None)
    if output_dir and len(sites) != 1:
        print("❌ --output-dir publishes one site; choose it with --site")
        return 1

    # Exit code contract (consumed by Cloud Run Jobs / Cloud Scheduler):
    #   1 = any site scraped nothing, or a requested deploy/preview failed
    #   2 = every site produced output but at least one venue failed
    #   0 = clean run
    # Every site is processed regardless of earlier failures.
    any_failure = False
    any_partial = False
    for site in sites:
        if len(sites) > 1:
            print(f"\n{'='*50}")
            print(f"🌐 {site.name}")
            print("=" * 50)

        events, errors = await scrape_site(site)
        output = format_events_output(events, errors)
        print(output)

        output_ok = True
        if args.deploy:
            if events:
                deployed = await deploy_to_web(
                    events, errors, getattr(args, "git_repo", None), site=site
                )
                output_ok = output_ok and deployed
            else:
                print("⏭️  Skipping deploy: no events to publish")

        if args.preview:
            previewed = await preview_locally(events, errors, site=site)
            output_ok = output_ok and previewed

        if output_dir:
            published = await publish_to_directory(
                events, errors, site, Path(output_dir)
            )
            output_ok = output_ok and published

        # A tap-list site with nothing in season still publishes a page, and
        # publish_to_directory fails by itself when every venue failed.
        scraped_nothing = bool(errors) and not events and not output_dir
        if scraped_nothing or not output_ok:
            any_failure = True
        elif errors:
            any_partial = True

    if any_failure:
        return 1
    if any_partial:
        return 2
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    """Main entry point for the CLI."""
    parser = argparse.ArgumentParser(
        description="Track event schedules across multiple sites"
    )
    parser.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    parser.add_argument(
        "--site",
        "-s",
        help=(
            'Site key to run (e.g. "ballard-food-trucks", "park-slope-music"). '
            'Use "all" to run all configured sites. Default: ballard-food-trucks'
        ),
    )
    parser.add_argument(
        "--config", "-c", help="Path to site or venue configuration JSON file"
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="Enable verbose logging"
    )
    parser.add_argument(
        "--deploy",
        "-d",
        action="store_true",
        help="Deploy results to web (generate JSON and push to git)",
    )
    parser.add_argument(
        "--git-repo",
        help="Git repository URL for deployment override",
    )
    parser.add_argument(
        "--preview",
        "-p",
        action="store_true",
        help="Generate web files locally in public/ directory for preview",
    )
    parser.add_argument(
        "--output-dir",
        help=(
            "Publish the site's files into this existing directory (e.g. a web "
            "server document root), replacing each file atomically"
        ),
    )

    args = parser.parse_args(argv)

    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=log_level, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )

    print("🌐 Around the Grounds - Event Tracker")
    print("=" * 50)

    try:
        return asyncio.run(async_main(args))
    except Exception as e:
        print(f"Critical Error: {e}")
        if args.verbose:
            import traceback

            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
