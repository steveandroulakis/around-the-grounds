# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Around the Grounds is a multi-site event aggregator platform. Each site is defined by a JSON config file in `config/sites/` — no new parser code is needed unless the site uses an unsupported platform. This repo is jointly maintained: it produces the original ballardfoodtrucks.com (Vercel-backed, deploys to the `public/` subdir of a dedicated target repo) as well as jredding's Brooklyn music and children's-events sites (GitHub Pages–backed, deploy to the target repo root), and Hal's Seattle Freshies fresh-hop/festbier tap-list site (site key `seattle-freshies`, seattlefreshies.com; published with `--output-dir` from cron, no target repo). These setups coexist via per-site config.

> **If you're merging the multi-site merge into an existing checkout**, read [MIGRATION.md](./MIGRATION.md) first. It covers per-maintainer migration notes, recommended post-pull hygiene, and the remaining latent follow-up work (per-site haiku prompts, per-site weather location, the `extraction_method` template shim, the `scrape_single_venue` timezone gap). The earlier follow-ups for unifying the Temporal deploy path and retiring `breweries.json` are now done.

Key features:
- **Multi-site support** with independent site configs for different event domains (food trucks, music, kids events), independent target repositories, and configurable per-site deploy strategies
- **Generic parser system** with platform-based parsers (WordPress, HTML selector, AJAX/JSON API) plus venue-specific parsers
- **Web interface** with per-site templates and automatic deployment to the configured target host (GitHub Pages or Vercel-via-GitHub)
- **Subscribable calendar feed** — every deploy also emits an `events.ics` (RFC 5545) file next to `data.json`, so users can subscribe in Google/Apple/Outlook Calendar. Output is deterministic so unchanged schedules don't create empty commits
- **Async web scraping** with concurrent processing of multiple venue websites
- **AI vision analysis** using Claude Vision API to extract vendor names from food truck logos/images
- **AI haiku generation** using Claude Sonnet 4.6 with real-time weather grounding (Ballard-specific; other sites opt out via `generate_description: false`)
- **Auto-deployment** with two git strategies selected by `deploy_subdir`: fresh `git init` + force-push (repo root, used by jredding's sites) or clone + scoped add (subdirectory, used by Ballard's Vercel setup)
- **Cloud Run Jobs** with Cloud Scheduler for daily automated site updates (jredding's production setup)
- **Self-hosted Temporal worker** alternative scheduling path (Ballard production setup)
- **Comprehensive error handling** with retry logic, isolation, and graceful degradation
- **Temporal workflow integration** with cloud deployment support (local, Temporal Cloud, custom servers)
- **Extensive test suite** with 1533 tests covering unit, integration, vision analysis, haiku generation, weather, and error scenarios
- **Modern Python tooling** with uv for dependency management and packaging

## Development Commands

### Environment Setup
```bash
uv sync --dev  # Install all dependencies including dev tools
```

### Running the Application
```bash
uv run around-the-grounds              # Run default site (ballard-food-trucks) (~60s)
uv run around-the-grounds --verbose    # Run with verbose logging (~60s)
uv run around-the-grounds --site park-slope-music   # Run a specific site
uv run around-the-grounds --site childrens-events   # Run another site
uv run around-the-grounds --site all                # Run all configured sites
uv run around-the-grounds --config /path/to/config.json  # Use custom config (~60s)
uv run around-the-grounds --preview    # Generate local preview files (~60s)
uv run around-the-grounds --site seattle-freshies --output-dir /var/www/site  # Publish into a web root (atomic; keeps last good copy if every venue fails)
uv run around-the-grounds --deploy     # Run and deploy to GitHub Pages (~90s total)

# With AI features enabled (vision analysis + haiku generation)
export ANTHROPIC_API_KEY="your-api-key"
uv run around-the-grounds --verbose    # Run with AI features enabled (~60-90s)
uv run around-the-grounds --deploy     # Run with AI features and deploy to web (~90s)
```

**⏱️ Execution Times:** CLI operations typically take 60-90 seconds to scrape all venue websites concurrently. Add extra time for AI features (vision analysis, haiku generation) and git operations when using `--deploy`.

### Local Preview & Testing

Before deploying, generate and test web files locally:

```bash
# Generate web files locally for testing (~60s to scrape all sites)
uv run around-the-grounds --preview

# Serve locally and view in browser
cd public && python -m http.server 8000
# Visit: http://localhost:8000

# Automated testing methods:
# Test data.json endpoint
cd public && timeout 10s python -m http.server 8000 > /dev/null 2>&1 & sleep 1 && curl -s http://localhost:8000/data.json | head -20 && pkill -f "python -m http.server" || true

# Test for specific event data (e.g., Sunday events)
cd public && timeout 10s python -m http.server 8000 > /dev/null 2>&1 & sleep 1 && curl -s http://localhost:8000/data.json | grep "2025-07-06" && pkill -f "python -m http.server" || true

# Test full homepage (basic connectivity)
cd public && timeout 10s python -m http.server 8000 > /dev/null 2>&1 & sleep 1 && curl -s http://localhost:8000/ > /dev/null && echo "✅ Homepage loads" && pkill -f "python -m http.server" || echo "❌ Homepage failed"

# Test JavaScript rendering (requires Node.js/puppeteer - optional)
# npm install -g puppeteer-cli
cd public && timeout 15s python -m http.server 8000 > /dev/null 2>&1 & sleep 2 && \
  node -e "
const puppeteer = require('puppeteer');
(async () => {
  const browser = await puppeteer.launch({headless: true});
  const page = await browser.newPage();
  await page.goto('http://localhost:8000');
  await page.waitForSelector('.day-section', {timeout: 5000});
  const dayHeaders = await page.$$eval('.day-header', els => els.map(el => el.textContent));
  console.log('✅ Rendered days:', dayHeaders.slice(0,2).join(', '));
  const eventCount = await page.$$eval('.truck-item', els => els.length);
  console.log('✅ Rendered events:', eventCount);
  await browser.close();
})().catch(e => console.log('❌ JS render test failed:', e.message));
" && pkill -f "python -m http.server" || echo "❌ Install puppeteer for JS testing: npm install -g puppeteer"
```

**What `--preview` does:**
- Scrapes fresh data from all venue websites for the selected site
- Copies site-specific templates from `public_templates/<template>/` to `public/`
- Generates `data.json` with current event data
- Creates complete website in `public/` directory (git-ignored)

This allows you to test web interface changes, verify data accuracy, and debug issues before deploying to production.


### Web Deployment

**IMPORTANT**: Web deployment requires GitHub App authentication setup. See [DEPLOYMENT.MD](./DEPLOYMENT.MD) for configuration details.

```bash
# Deploy fresh data to GitHub Pages (full workflow)
uv run around-the-grounds --deploy

# Deploy a specific site
uv run around-the-grounds --site park-slope-music --deploy

# Deploy all sites
uv run around-the-grounds --site all --deploy

# Deploy to custom repository (overrides site config target_repo)
uv run around-the-grounds --deploy --git-repo https://github.com/username/repo.git

# This command will:
# 1. Scrape all venue websites for fresh event data
# 2. Copy site-specific templates from public_templates/<template>/ to target repo root
# 3. Generate web-friendly JSON data (data.json) in target repo root
# 4. Authenticate using GitHub App credentials
# 5. git init + force push complete website to target repository
# 6. GitHub Pages serves the site automatically
```

### Deployment
See [DEPLOYMENT.MD](./DEPLOYMENT.MD)

### Staging
See [STAGING.md](./STAGING.md). A staging worker (`docker-compose.staging.yml`) runs this checkout on its own task queue with `LOCAL_DEPLOY_DIR` set, so `deploy_to_git` writes the site to `staging/site/` (served on :8090) instead of pushing. Its schedule `hourly-scrape-staging` stays paused; trigger it to refresh.

### Temporal Schedule Management
See [SCHEDULES.md](./SCHEDULES.md)

#### Schedule Features
- **Configurable intervals**: Any number of minutes (5, 30, 60, 120, etc.)
- **Multiple deployment modes**: Works with local, Temporal Cloud, and mTLS
- **Production ready**: Built-in error handling and detailed logging
- **Full lifecycle management**: Create, list, describe, pause, unpause, trigger, update, delete

### Testing
```bash
# Full test suite (1533 tests)
uv run python -m pytest                    # Run all tests
uv run python -m pytest tests/unit/        # Unit tests only
uv run python -m pytest tests/parsers/     # Parser-specific tests
uv run python -m pytest tests/integration/ # Integration tests
uv run python -m pytest tests/unit/test_vision_analyzer.py  # Vision analysis tests
uv run python -m pytest tests/unit/test_haiku_generator.py  # Haiku generation tests
uv run python -m pytest tests/integration/test_vision_integration.py  # Vision integration tests
uv run python -m pytest tests/integration/test_haiku_integration.py   # Haiku integration tests
uv run python -m pytest tests/test_error_handling.py  # Error handling tests

# Test options
uv run python -m pytest -v                 # Verbose output
uv run python -m pytest --cov=around_the_grounds --cov-report=html  # Coverage
uv run python -m pytest -k "test_error"    # Run error-related tests
uv run python -m pytest -k "vision"        # Run vision-related tests
uv run python -m pytest -k "haiku"         # Run haiku-related tests
uv run python -m pytest -x                 # Stop on first failure
```

### Code Quality
```bash
uv run black .             # Format code
uv run isort .             # Sort imports
uv run flake8             # Lint code
uv run mypy around_the_grounds/  # Type checking
```

## Architecture

The project follows a modular architecture with clear separation of concerns:

```
around_the_grounds/
├── config/
│   ├── sites/                     # Per-site JSON configurations
│   │   ├── ballard-food-trucks.json   # Ballard food trucks (9 venues, deploy_subdir="public")
│   │   ├── park-slope-music.json      # Park Slope music venues (2 venues, deploy to repo root)
│   │   ├── childrens-events.json      # Brooklyn children's events (2 venues, deploy to repo root)
│   │   ├── seattle-freshies.json    # Seattle fresh-hop tap lists (81 listing venues; no
│   │   │                              #   event sources; no target_repo → preview-only)
│   │   ├── portland-freshies.json   # Portland-metro tap lists (same template; in progress,
│   │   │                              #   not live yet; see FRESHIES-EXPANSION-PLAN.md)
│   │   └── yakima-freshies.json     # Central Washington tap lists: Yakima Valley, Tri-Cities,
│   │                                  #   Leavenworth, Cashmere, and Wenatchee (same template; in
│   │                                  #   progress, not live yet)
│   ├── loader.py                  # Site config loader (load_site_config, load_all_sites)
│   ├── haiku_prompt.txt           # Weather-grounded haiku prompt template (Ballard-specific)
│   └── settings.py                # Vision analysis and other settings
├── models/
│   ├── __init__.py                # Exports Venue, Event, SiteConfig
│   ├── brewery.py                 # Venue data model (renamed from Brewery; file name retained)
│   ├── schedule.py                # Event data model (renamed from FoodTruckEvent; file name retained)
│   └── site.py                    # SiteConfig data model (includes deploy_subdir field)
├── parsers/
│   ├── __init__.py                # Parser module exports
│   ├── base.py                    # Abstract base parser with error handling
│   ├── generic/                   # Platform-based generic parsers
│   │   ├── wordpress.py           # WordPressParser (REST API)
│   │   ├── html_selector.py       # HtmlSelectorParser (CSS selectors)
│   │   ├── ajax.py                # AjaxParser (JSON API endpoints)
│   │   ├── json_ld.py             # JsonLdParser (schema.org JSON-LD)
│   │   ├── listing_common.py      # Shared tap-list helpers (TapEntry, build_listings, ABV)
│   │   ├── untappd_embed.py       # UntappdEmbedParser (business.untappd.com embed script)
│   │   ├── untappd_venue.py       # UntappdVenueParser (untappd.com venue-page menus)
│   │   ├── sheet_taplist.py       # SheetTaplistParser (public Google Sheet tab as CSV)
│   │   ├── html_taplist.py        # HtmlTaplistParser + CraftpeakWot / DigitalPour / TapHunter presets
│   │   ├── bevwerk.py             # BevwerkParser (Bevwerk public website-menu API)
│   │   ├── canva.py               # CanvaParser (Canva design draft lists; browser User-Agent)
│   │   ├── text_taplist.py        # TextTaplistParser (one beer per line, regex-picked)
│   │   ├── pdf_taplist.py         # PdfTaplistParser (PDF menu text, found via a page link)
│   │   ├── image_taplist.py       # ImageTaplistParser (menu images read by Claude vision;
│   │   │                          #   cached by image hash; needs ANTHROPIC_API_KEY for new images)
│   │   ├── airtable.py            # AirtableParser (shared Airtable interface page rows)
│   │   ├── menu_tools.py          # MenuToolsParser (Menu Tools display JSON)
│   │   ├── firestore_taplist.py   # FirestoreTaplistParser (public Firestore collection)
│   │   ├── square_online.py       # SquareOnlineParser (Square Online ordering-site category)
│   │   ├── tap_rows.py            # TapRowsParser (a bar's own live tap list, served as JSON rows)
│   │   ├── pourwall.py            # PourwallParser (Pourwall digital-menu GraphQL API)
│   │   ├── untappd_board.py       # UntappdBoardParser (Untappd display-board JSON)
│   │   └── squarespace_events.py  # SquarespaceEventsParser (collection ?format=json)
│   ├── stoup_ballard.py           # Stoup Brewing parser (venue-specific)
│   ├── bale_breaker.py            # Bale Breaker parser (venue-specific)
│   ├── obec_brewing.py            # Obec Brewing parser (venue-specific)
│   ├── urban_family.py            # Urban Family parser — WordPress Sugar Calendar primary + Hivey fallback + vision
│   ├── wheelie_pop.py             # Wheelie Pop Brewing parser (venue-specific)
│   ├── chucks_greenwood.py        # Chuck's Hop Shop Greenwood parser (Google Sheets CSV,
│   │                              #   "Greenwood" tab gid=1258996532 — the "GW Mobile"
│   │                              #   tab renders its time columns as "12 AM")
│   ├── salehs_corner.py           # Saleh's Corner parser (Seattle Food Truck API)
│   ├── channel_marker.py          # Channel Marker Cider parser (Google Sheets CSV). Column 1
│   │                              #   decides each row: weekday = weekly, date = that day only
│   │                              #   (overrides weekly), date range = every day in it
│   ├── lucky_envelope.py          # Lucky Envelope Brewing parser (Squarespace embedded JSON)
│   └── registry.py                # Two-tier registry (venue-specific + generic)
├── scrapers/
│   └── coordinator.py             # Async scraping coordinator with error isolation
├── temporal/                      # Temporal workflow integration
│   ├── __init__.py                # Module initialization
│   ├── workflows.py               # FoodTruckWorkflow definition
│   ├── activities.py              # ScrapeActivities and DeploymentActivities
│   ├── config.py                  # Temporal client configuration system
│   ├── schedule_manager.py        # Comprehensive schedule management script
│   ├── shared.py                  # WorkflowParams and WorkflowResult data classes
│   ├── worker.py                  # Production-ready worker with error handling
│   ├── starter.py                 # CLI workflow execution client
│   └── README.md                  # Temporal-specific documentation
├── utils/
│   ├── date_utils.py              # Date/time utilities with validation; also hosts the
│   │                              #   shared MONTH_ABBREVIATIONS / WEEKDAY_ABBREVIATIONS tables
│   ├── github_auth.py             # GitHub App JWT authentication
│   ├── vision_analyzer.py         # AI vision analysis for vendor identification
│   ├── haiku_generator.py         # AI haiku generation (weather-grounded, claude-sonnet-4-6)
│   ├── ics_generator.py           # RFC 5545 .ics calendar feed (deterministic output)
│   ├── listing_matcher.py         # Seasonal-beer include/exclude matcher for tap-list entries
│   ├── event_filter.py            # Opt-in filter keeping only a venue's beer events
│   ├── host_throttle.py           # Per-host request spacing for shared upstream hosts
│   ├── schedule_text.py           # Forgiving readers for hand-typed days, dates, hours, CLOSED
│   └── weather.py                 # Open-Meteo weather fetch (free, no API key)
└── main.py                        # CLI entry point with multi-site, deploy, preview

public_templates/                  # Per-site web interface templates
├── food-trucks/                   # Ballard food trucks template (with brewery-click search)
│   └── index.html
├── music/                         # Park Slope music template
│   └── index.html
├── kids/                          # Brooklyn children's events template
│   └── index.html
└── fresh-hop/                     # Seattle Freshies: 6 pages sharing app.js + styles.css
    │                              #   ({{site_name}}, {{public_url}}, {{domain}}, {{place}},
    │                              #   {{area}}, and {{author_home}} are filled per site at write
    │                              #   time, and {{#name}}…{{/name}} blocks are per-site; see
    │                              #   template_vars)
    ├── index.html                 #   fallback redirect to the in-season list (Apache
    │                              #   302s / there; see deploy/digitalocean/*.conf)
    ├── fresh-hops.html            #   fresh hops at breweries
    ├── festbier.html              #   festbiers/Oktoberfests/Märzens at breweries
    ├── pumpkin.html               #   pumpkin beers at breweries
    ├── winter-beers.html          #   winter seasonals, holiday beers and ciders,
    │                              #   barleywines, and barrel-aged/spiced stouts at breweries
    ├── taprooms.html              #   all four, at bottle shops & taprooms ("Taprooms" tab;
    │                              #   venue_type "taproom")
    ├── events.html                #   upcoming beer events + calendar link
    │                              #   (page, tab, and sitemap entry are left out of a site
    │                              #   with no event sources, which today is every site;
    │                              #   Seattle's former sources are kept in
    │                              #   tests/fixtures/config/seattle_event_sources.json)
    ├── app.js
    ├── analytics.js               #   TelemetryDeck loader; app ID comes from a server-only
    │                              #   analytics-config.js (deploy/digitalocean/*.example.js)
    ├── styles.css
    ├── sitemap.xml                #   static; lists the six pages under public_url
    ├── robots.txt                 #   allows all, points at sitemap.xml
    ├── favicon.svg                #   hop-cone icon
    ├── favicon-32.png, apple-touch-icon.png, favicon.ico
    │                              #   PNGs/ICO rendered by deploy/images/render.py
    └── preferred-source-light.png, preferred-source-dark.png
                                   #   Google's official "Add as a preferred source"
                                   #   badges (English), linked above the tabs to
                                   #   google.com/preferences/source?q={{domain}}

public_templates/_overlays/        # Per-site files copied over a shared template
└── <site key>/                    # seattle-freshies, portland-freshies, yakima-freshies
    └── og-image.png               # Open Graph card (1200x630) with the site's name and
                                   #   domain; rendered by deploy/images/render.py

public/                            # Generated files (git-ignored)
├── data.json                      # Generated web data
├── events.ics                     # Subscribable calendar feed (all sites)
└── index.html                     # Copied from the active template

tests/                             # Comprehensive test suite (1533 tests)
├── conftest.py                    # Shared test fixtures
├── fixtures/
│   ├── csv/                       # CSV samples (channel_marker)
│   ├── html/                      # Real HTML samples from venue websites
│   ├── json/                      # JSON API response fixtures
│   └── config/                    # Test configurations
├── unit/                          # Unit tests for individual components
├── parsers/                       # Parser-specific tests (including generic parsers)
├── integration/                   # End-to-end integration tests
├── temporal/                      # Temporal workflow tests
└── test_error_handling.py         # Comprehensive error scenario tests
```

### Key Components

- **Models**: Data classes for venues and events with validation
  - `Venue`: Represents a data source (renamed from `Brewery`), includes `source_type` for parser selection
  - `Event`: Represents a single event (renamed from `FoodTruckEvent`), includes `extraction_method`
  - `SiteConfig`: Represents a deployable site with venues, template, timezone, target repo, and `deploy_subdir` (see Deployment Strategies below). Optional `template_vars` turns on `{{name}}` placeholder substitution in the site's template (`main.py:_write_site_output`), so one template can serve several sites; sites without it are copied byte for byte. Files in `public_templates/_overlays/<site key>/` are copied on top of the template for that site. Optional `skipped_venues` names places whose beer menus cannot be read (blocked automated access, or a readable menu with no beers); it is published in `data.json` (without the reason) and shown on the fresh-hop list pages as "Unable to read beer menus:" with links
- **Parsers**: Two-tier parser system — venue-specific parsers take precedence, then generic platform parsers
  - `BaseParser`: Abstract base with HTTP error handling, validation, and logging
  - **Generic parsers** (config-driven, no code needed for new sites):
    - `WordPressParser`: Fetches events from WordPress REST API (`source_type: "wordpress"`)
    - `HtmlSelectorParser`: Extracts events via CSS selectors (`source_type: "html"`)
    - `AjaxParser`: Fetches from JSON API endpoints (`source_type: "ajax"`)
    - `JsonLdParser`: Extracts events from schema.org JSON-LD blocks (`source_type: "json-ld"`)
    - **Tap-list ("listing") parsers** for sites that show what is available now rather than dated events: `untappd-embed`, `untappd-venue`, `sheet-taplist`, `html-taplist`, `craftpeak-wot`, `digitalpour`, `bevwerk`, `canva`, `text-taplist`, `pdf-taplist`, `image-taplist`, `airtable`, `taphunter`, `menu-tools`, `firestore-taplist`, `square-online`, `tap-rows`, `pourwall`, `untappd-board`. They keep entries accepted by `utils/listing_matcher.py` in one or more categories (`fresh-hop`, `festbier`, `pumpkin`, `winter`; extendable per venue) and emit `Event(kind="listing", category=...)`, which bypasses the coordinator's 7-day window, is excluded from `events.ics`, and carries `"kind"` in `data.json`/Temporal payloads only when non-default. Any event source can opt into `event_filter` (coordinator keeps only beer events: those matching the venue's listing categories, tagged with the category, plus festivals, releases, and other general beer events; `event_include` / `event_exclude` adjust it) and `event_window_days` (look further ahead than 7 days); both travel in `parser_config`, so the Temporal path honors them too. A tap-list source that yields no entries at all raises `EmptyTapListError` and is reported as a failed venue ("No beers found on the tap list for: …"; pages say "Couldn't check"), never as having nothing on; see ERROR-HANDLING.md. See [ADDING-VENUES.md](./ADDING-VENUES.md)
  - **Venue-specific parsers** (9 for Ballard food trucks): StoupBallard, BaleBreaker, Obec, UrbanFamily, WheeliePop, ChucksGreenwood, SalehsCorner, ChannelMarker, LuckyEnvelope
- **Registry**: Two-tier lookup — by `venue.key` (specific) then by `venue.source_type` (generic)
- **Scrapers**: Async coordinator with concurrent processing, retry logic, and error isolation
- **Temporal**: Workflow orchestration for reliable execution and scheduling. The `FoodTruckWorkflow` resolves a `site_key` (default `"ballard-food-trucks"` when omitted, for back-compat with the persisted hourly schedule), calls a `load_site` activity to fetch the `SiteConfig` from `config/sites/<key>.json`, scrapes per-venue in parallel batches (each venue isolated: an exhausted scrape activity becomes an error entry rather than discarding the run, and the site timezone travels with every venue payload), and delegates `generate_web_data` and `deploy_to_git` to the same `main.py` functions the CLI uses — so both Temporal and CLI runs share one implementation (including optional public_url calendar attribution). Outcome contract: Completed with `WorkflowResult` when at least one venue produced events (partial failures listed in `errors`); Failed with `ApplicationError` (`ScrapeFailed` / `DeployFailed` / `UnexpectedError`) when every venue failed, a requested deploy did not succeed, or an unexpected exception occurred; Cancelled on cancellation, which never leads to a deploy. The CLI mirrors this with exit codes: 1 for a complete scrape failure or a failed deploy/preview, 2 for partial venue failures, 0 clean
- **Config**: Per-site JSON configs in `config/sites/`, loaded by `config/loader.py`
- **Utils**: Date/time utilities, AI vision analysis, weather-grounded haiku generation, Open-Meteo weather fetch, GitHub App auth, `.ics` calendar feed generation
- **Calendar Feed**: `utils/ics_generator.py:build_ics(web_data)` renders the same `web_data` dict the templates consume into an RFC 5545 feed at `events.ics`. It reads `web_data` rather than `List[Event]` because the Temporal `deploy_to_git` activity only receives the dict. Times are emitted in UTC (no VTIMEZONE needed); events with no published hours become all-day entries; UIDs are derived (sha1 of site/venue/date/title) since `Event` has no ID; a second event with the same identity (split hours) gets its own UID. **`DTSTAMP` is intentionally derived from the event, not `datetime.now()`** — a "now" value would make the file differ on every run and defeat the no-op deploy short-circuit
- **Web Interface**: Per-site templates in `public_templates/<template>/` deployed to the site's configured host (GitHub Pages or Vercel-via-GitHub)
- **Web Deployment**: Two git strategies selected by `SiteConfig.deploy_subdir` — see Deployment Strategies below. `deploy_subdir` is validated before authentication (relative, no parent traversal, never `.git`), re-checked against the resolved clone path so a committed symlink cannot redirect writes, and staged with a literal pathspec. Preview and deploy share `_write_site_output` so both emit identical files
- **Scheduling**: Google Cloud Run Jobs with Cloud Scheduler (jredding's sites) OR a self-hosted Temporal worker (Ballard site) OR cron + `--output-dir` on a web host (Seattle Freshies; see `deploy/digitalocean/`). Both paths read the same `SiteConfig` and call the same `main.py:_deploy_with_github_auth` for git operations
- **Tests**: 1533 tests covering all scenarios including generic parsers, error handling, vision analysis, haiku generation, weather fetching, multi-site deploy configuration, the Temporal `load_site` / `generate_web_data` / `deploy_to_git` activity contracts, end-to-end `FoodTruckWorkflow` runs against a real local Temporal server (venue isolation, cancellation, replay of recorded histories in `tests/fixtures/temporal/`), real-Git deployment into temporary bare repositories, and Playwright browser checks of the three event templates (`tests/browser/check_templates.mjs`) and of each Freshies site as published (`tests/browser/check_fresh_hop.mjs`: hostile data, tabs, search, the preferred-source badge in light and dark, phone widths), skipped when Node + Playwright are unavailable

## Deployment Strategies

`SiteConfig.deploy_subdir` (in `config/sites/<key>.json`) selects one of two strategies in `main.py:_deploy_with_github_auth`:

| `deploy_subdir` | Strategy | Git operations | When to use |
|---|---|---|---|
| `""` (default, omitted) | **Root mode** | `git init` fresh → copy template to repo root → `git add .` → **force-push** `HEAD:main` | Target repo is dedicated to this site and served from root by GitHub Pages. Used by `park-slope-music`, `childrens-events`. Rewrites history on every deploy. |
| `"public"` (or any non-empty string) | **Subdir mode** | `git clone` target → copy template into `repo/<subdir>/` → `git add <subdir>/` → no-op short-circuit → normal `push` `HEAD:main` | Target repo has files at root that must be preserved (e.g. a Vercel project whose build output is scoped to `public/`). Used by `ballard-food-trucks`. Preserves history. |

**No `target_repo` → not deployable:** `deploy_to_web` refuses a site without `target_repo` (unless `--git-repo` is passed), and `--site all --deploy` leaves it out before scraping, rather than falling back to `GIT_REPOSITORY_URL` / `DEFAULT_GIT_REPOSITORY` (Steve's Ballard repo), since a root-mode deploy would force-push over it.

**Ballard-specific:** `config/sites/ballard-food-trucks.json` has `deploy_subdir: "public"` and `target_repo: "https://github.com/steveandroulakis/ballard-food-trucks.git"`. A Vercel project watches that repo's `public/` folder and redeploys on every push. The merge must preserve this behavior — changing `deploy_subdir` to `""` would destroy the target repo's structure on first deploy.

### Core Dependencies

**Production:**
- `aiohttp` - Async HTTP client for web scraping with timeout handling
- `beautifulsoup4` - HTML parsing with error tolerance
- `lxml` - Fast XML/HTML parser backend
- `pypdf` - Text extraction from PDF tap-list menus
- `requests` - HTTP library (legacy support)
- `anthropic` - Claude API for AI-powered image analysis and haiku generation
- `temporalio` - Temporal Python SDK for workflow orchestration

**Development & Testing:**
- `pytest` - Test framework with async support
- `pytest-asyncio` - Async test support
- `aioresponses` - HTTP response mocking for tests
- `pytest-mock` - Advanced mocking capabilities
- `freezegun` - Time mocking for date-sensitive tests
- `pytest-cov` - Code coverage reporting

The CLI is configured in `pyproject.toml` with entry point `around-the-grounds = "around_the_grounds.main:main"`.

## Adding New Sites and Venues

See [ADDING-VENUES.md](./ADDING-VENUES.md) for how to add new sites and venues using JSON config files and generic parsers.

## Haiku Generator

The system includes AI-powered haiku generation (`claude-sonnet-4-6` at `temperature=0.85`) that creates contextual, poetic descriptions of daily food truck scenes. Haikus are **grounded in real-time weather data** fetched from Open-Meteo (free, no API key). The prompt incorporates time-of-day awareness, weather-driven sensory imagery, and beer/brewery references while explicitly avoiding invented sensory details.

Weather location defaults to Ballard, Seattle but is overridable via `WEATHER_LOCATION_LAT` / `WEATHER_LOCATION_LON` environment variables. Weather data is **required** — if the fetch fails, no haiku is generated (the system falls back gracefully).

Haiku generation is **per-site opt-in** via `generate_description: true/false` in the site config. Currently only `ballard-food-trucks` opts in; `park-slope-music` and `childrens-events` set it to `false`. The prompt template is also Ballard-specific (mentions Pacific Northwest, breweries) — when adding haiku to other sites, plan to override `haiku_prompt.txt` via `HAIKU_PROMPT_FILE` env var or customize per-site.

See [HAIKU-GENERATOR.md](./HAIKU-GENERATOR.md) for detailed documentation on configuration, usage, and implementation.

## AI Vision Analysis

The system includes AI-powered vision analysis to extract food truck vendor names from logos and images when text-based methods fail. The analyzer uses Claude Vision API as a fallback, with retry logic and graceful degradation.

See [VISION-ANALYSIS.md](./VISION-ANALYSIS.md) for detailed documentation on configuration, usage, and implementation.

## Error Handling Strategy

The application implements comprehensive error handling with error isolation, graceful degradation, and selective retry logic.

See [ERROR-HANDLING.md](./ERROR-HANDLING.md) for the complete error handling strategy guide.

## Code Standards

- **Line length**: 88 characters (Black formatting)
- **Type hints**: Required throughout (`mypy` with `disallow_untyped_defs = true`)
- **Python compatibility**: 3.8+ required
- **Import sorting**: Black profile via isort
- **Async patterns**: async/await for all I/O operations
- **Error handling**: Comprehensive error handling and logging required
- **Testing**: All new code must include unit tests and error scenario tests
- **Logging**: Use class loggers (`self.logger`) with appropriate levels

## Testing Strategy

The project includes a comprehensive test suite with 1533 tests covering unit, integration, generic parsers, vision analysis, haiku generation, weather fetching, and error scenarios.

See [TESTING.md](./TESTING.md) for the complete testing strategy and guide.

## Development Workflow

When working on this project:

1. **Run tests first** to ensure current functionality works
2. **Write failing tests** for new features before implementation
3. **Implement with error handling** - always include try/catch and logging
4. **Test error scenarios** - network failures, invalid data, timeouts
5. **Preview changes locally** using `--preview` flag before deployment
6. **Run full test suite** before committing changes
7. **Update documentation** if adding new parsers or changing architecture

### Local Development Workflow
```bash
# 1. Make code changes
# 2. Test locally with preview
uv run around-the-grounds --preview
cd public && python -m http.server 8000

# 3. Run tests
uv run python -m pytest

# 4. Deploy when ready
uv run around-the-grounds --deploy
```

## Web Deployment Workflow

See [WEB-DEPLOYMENT.md](./WEB-DEPLOYMENT.md) for the complete web deployment workflow guide.

## Type Annotations

The project uses strict type checking with MyPy (`disallow_untyped_defs = true`) and Pylance.

See [TYPE-ANNOTATIONS.md](./TYPE-ANNOTATIONS.md) for the comprehensive type annotation maintenance guide.

## Troubleshooting Common Issues

- **Parser not found**: Check `parsers/registry.py` registration
- **Network timeouts**: Adjust timeout in `ScraperCoordinator` constructor
- **Date parsing issues**: Check `utils/date_utils.py` patterns and add new formats
- **Test failures**: Use `pytest -v -s` for detailed output and debug prints
- **Import errors**: Ensure `__init__.py` files are present and imports are correct