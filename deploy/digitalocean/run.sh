#!/usr/bin/env bash
# Refresh one Freshies site: scrape the tap lists and publish the site into
# its Apache document root. Run hourly from cron as the sites' user; see
# README.md.
#
#   run.sh <site key>        seattle-freshies, portland-freshies, or
#                            yakima-freshies (add new sites to SITES below)
#
# The document root defaults to /var/www/<host of the site's public_url>.
# Overridable via environment: REPO_DIR, WEB_ROOT, LOCK_FILE, ENV_FILE
# (secrets; default ~/.config/freshies/env), QUEUE_LOCK, QUEUE_WAIT,
# STATE_DIR (last run's failing venues; default ~/.local/state/freshies),
# RUN_TIMEOUT (seconds before a hung scrape is stopped; default 900),
# HEALTHCHECK_URL (optional healthchecks.io ping URL).
set -uo pipefail

SITES="seattle-freshies portland-freshies yakima-freshies"
SITE_KEY="${1:-}"
REPO_DIR="${REPO_DIR:-$HOME/around-the-grounds}"

now() { date "+%Y-%m-%dT%H:%M:%S%z"; }

known=""
for site in $SITES; do
    [ "$SITE_KEY" = "$site" ] && known=yes
done
if [ -z "$known" ]; then
    [ -n "$SITE_KEY" ] && echo "$(now) not a site key: $SITE_KEY"
    echo "$(now) usage: run.sh <site key>, one of: ${SITES// /, }"
    exit 1
fi

# Secrets for the scrape (ANTHROPIC_API_KEY, which reads image-only menus)
# live in a file only this user can read, not in the crontab.
ENV_FILE="${ENV_FILE:-$HOME/.config/freshies/env}"
if [ -f "$ENV_FILE" ]; then
    set -a
    # shellcheck source=/dev/null
    . "$ENV_FILE"
    set +a
fi

# Published files must be world-readable for Apache.
umask 022
# uv's standalone installer puts it here.
export PATH="$HOME/.local/bin:$PATH"

cd "$REPO_DIR" || { echo "$(now) cannot cd to $REPO_DIR"; exit 1; }

if [ -z "${WEB_ROOT:-}" ]; then
    config="around_the_grounds/config/sites/$SITE_KEY.json"
    domain=$(python3 -c '
import json, sys
from urllib.parse import urlparse
print(urlparse(json.load(open(sys.argv[1])).get("public_url", "")).hostname or "")
' "$config" 2>/dev/null)
    if [ -z "$domain" ]; then
        echo "$(now) $SITE_KEY: no public_url in $REPO_DIR/$config; set WEB_ROOT"
        exit 1
    fi
    WEB_ROOT="/var/www/$domain"
fi
LOCK_FILE="${LOCK_FILE:-/tmp/$SITE_KEY.lock}"
# One scrape at a time across all sites: they share upstream hosts (Untappd,
# Google Sheets), and the scraper only spaces out its own requests. A site
# waits up to QUEUE_WAIT seconds for another site's run to finish.
QUEUE_LOCK="${QUEUE_LOCK:-/tmp/freshies-queue.lock}"
QUEUE_WAIT="${QUEUE_WAIT:-1500}"

echo "$(now) $SITE_KEY: starting refresh into $WEB_ROOT"
# -n: if this site's previous run is still going, skip this one rather than
# pile up (exit 75). --no-sync: never change the environment from cron; run
# `uv sync` after pulls. timeout: a hung scrape would hold the queue lock and
# block every site (exit 124). A normal run takes a few minutes. --foreground
# keeps Ctrl-C working when this is run by hand.
started=$(mktemp)
trap 'rm -f "$started"' EXIT
flock -n -E 75 "$LOCK_FILE" \
    flock -w "$QUEUE_WAIT" -E 75 "$QUEUE_LOCK" \
    timeout --foreground -k 30 "${RUN_TIMEOUT:-900}" \
    uv run --no-sync around-the-grounds \
        --site "$SITE_KEY" --output-dir "$WEB_ROOT"
status=$?
# uv itself exits 2 when it cannot start (no .venv, a broken pyproject.toml),
# the same code as "some venues failed". Only a run that wrote data.json
# published anything.
published=""
if { [ "$status" = 0 ] || [ "$status" = 2 ]; } \
    && [ "$WEB_ROOT/data.json" -nt "$started" ]; then
    published=yes
fi
# Exit codes: 0 clean, 2 some venues failed (site still published),
# 1 nothing published (every venue failed or a write error; last copy kept),
# 124 stopped by the timeout,
# 75 skipped because this site's previous run was still going, or another
# site's run did not finish in time.
echo "$(now) $SITE_KEY: finished with exit code $status"

# Which venues failed this run, from the published data.json ("key<TAB>name"
# per line), compared with the last run that published (kept in STATE_DIR).
# A venue that fails every run (a dead site) alerts once, not hourly.
STATE_DIR="${STATE_DIR:-$HOME/.local/state/freshies}"
state="$STATE_DIR/$SITE_KEY.failed"
failing=""
newly=""
if [ -n "$published" ]; then
    if current=$(python3 -c '
import json, sys
data = json.load(open(sys.argv[1]))
for v in sorted(data.get("failed_venues") or [], key=lambda v: v.get("key", "")):
    print("%s\t%s" % (v.get("key", ""), v.get("name", "")))
' "$WEB_ROOT/data.json" 2>/dev/null); then
        failing=$(printf '%s\n' "$current" | cut -f2 | sed '/^$/d')
        # No state yet (first run after setup): record a baseline, alert
        # nothing.
        if [ -f "$state" ]; then
            newly=$(comm -13 <(LC_ALL=C sort "$state") \
                <(printf '%s\n' "$current" | sed '/^$/d' | LC_ALL=C sort) \
                | cut -f2)
        fi
        mkdir -p "$STATE_DIR" \
            && printf '%s\n' "$current" | sed '/^$/d' > "$state.tmp" \
            && mv "$state.tmp" "$state"
    else
        echo "$(now) $SITE_KEY: could not read $WEB_ROOT/data.json"
    fi
fi
[ -n "$newly" ] && echo "$(now) $SITE_KEY: newly failing: $(printf '%s' "$newly" | paste -sd ';' - | sed 's/;/; /g')"

# healthchecks.io counts any non-zero status as a failure. A skipped run (75)
# is not an outage, and a partial run (2) still published, so both ping as
# success, except that a partial run with a venue that did not fail last time
# pings as a failure: one "down" email naming it, then "up" on the next run
# if nothing else broke. A run that published nothing always alerts. The
# ping body (shown in the check's event log) lists the failing venues.
if [ -n "${HEALTHCHECK_URL:-}" ]; then
    case "$status" in
        75) ping_status=0 ;;
        0 | 2)
            if [ -z "$published" ] || [ -n "$newly" ]; then
                ping_status=fail
            else
                ping_status=0
            fi
            ;;
        *) ping_status=$status ;;
    esac
    body="$SITE_KEY: exit code $status"
    [ -n "$failing" ] && body="$body
failing: $(printf '%s' "$failing" | paste -sd ';' - | sed 's/;/; /g')"
    [ -n "$newly" ] && body="$body
newly failing: $(printf '%s' "$newly" | paste -sd ';' - | sed 's/;/; /g')"
    curl -fsS -m 10 --retry 3 --data-raw "$body" \
        "$HEALTHCHECK_URL/$ping_status" > /dev/null || true
fi
exit "$status"
