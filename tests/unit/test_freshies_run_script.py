"""deploy/digitalocean/run.sh: which site it refreshes, and into which web root.

Runs the real script with stub ``flock`` and ``uv`` commands on PATH, so no
scrape happens and the test works on machines without flock (macOS).
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

import pytest

from around_the_grounds.config.loader import load_all_sites

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy" / "digitalocean"
SCRIPT = DEPLOY / "run.sh"

# Like flock(1): skip the options and the lock file, then run the command.
FLOCK_STUB = """#!/usr/bin/env bash
echo "flock $*" >> "$CALLS"
while [[ "$1" == -* ]]; do
    case "$1" in
        -E|-w) shift 2 ;;
        *) shift ;;
    esac
done
shift
exec "$@"
"""
# Like timeout(1), which macOS lacks: skip the options and the duration.
TIMEOUT_STUB = """#!/usr/bin/env bash
echo "timeout $*" >> "$CALLS"
while [[ "$1" == -* ]]; do
    case "$1" in
        -k) shift 2 ;;
        *) shift ;;
    esac
done
shift
exec "$@"
"""
UV_STUB = """#!/usr/bin/env bash
echo "uv $*" >> "$CALLS"
if [ -n "${ANTHROPIC_API_KEY:-}" ]; then echo "key $ANTHROPIC_API_KEY" >> "$CALLS"; fi
# Like a publish: write data.json into the web root (--output-dir's value).
if [ -n "${DATA_JSON:-}" ]; then
    out="${@: -1}"
    mkdir -p "$out" && printf '%s' "$DATA_JSON" > "$out/data.json"
fi
exit "${UV_EXIT:-0}"
"""
# Records each healthchecks.io ping: its URL, then its body.
CURL_STUB = """#!/usr/bin/env bash
body=""
while [ $# -gt 1 ]; do
    if [ "$1" = "--data-raw" ]; then body="$2"; shift; fi
    shift
done
printf '%s\\n%s\\n---\\n' "$1" "$body" >> "$PINGS"
"""

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("python3") is None,
    reason="needs bash and python3",
)


@pytest.fixture
def fake_repo(tmp_path: Path) -> Path:
    """A checkout holding just the site configs run.sh reads."""
    sites = tmp_path / "repo" / "around_the_grounds" / "config" / "sites"
    sites.mkdir(parents=True)
    (sites / "seattle-freshies.json").write_text(
        json.dumps({"public_url": "https://seattlefreshies.com"})
    )
    (sites / "portland-freshies.json").write_text(
        json.dumps({"public_url": "https://www.hoptown.example:8443/path/"})
    )
    (sites / "yakima-freshies.json").write_text(json.dumps({"key": "no-url"}))
    return tmp_path / "repo"


def _run(
    tmp_path: Path, fake_repo: Path, args: List[str], env: Optional[Dict[str, str]]
) -> "subprocess.CompletedProcess[str]":
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    stubs = {
        "flock": FLOCK_STUB,
        "timeout": TIMEOUT_STUB,
        "uv": UV_STUB,
        "curl": CURL_STUB,
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    full_env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        # run.sh puts $HOME/.local/bin first on PATH; keep a real uv out of it.
        "HOME": str(tmp_path / "home"),
        "REPO_DIR": str(fake_repo),
        "CALLS": str(tmp_path / "calls.txt"),
        "PINGS": str(tmp_path / "pings.txt"),
    }
    full_env.update(env or {})
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=full_env,
        timeout=30,
    )


def _calls(tmp_path: Path) -> List[str]:
    path = tmp_path / "calls.txt"
    return path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize("env", [None, {"SITE_KEY": "seattle-freshies"}])
def test_site_key_argument_is_required(
    tmp_path: Path, fake_repo: Path, env: Optional[Dict[str, str]]
) -> None:
    result = _run(tmp_path, fake_repo, [], env)

    assert result.returncode == 1
    assert "usage: run.sh <site key>, one of: seattle-freshies, " in result.stdout
    assert "not a site key" not in result.stdout
    assert _calls(tmp_path) == []


def test_seattle_keeps_its_existing_paths(tmp_path: Path, fake_repo: Path) -> None:
    result = _run(tmp_path, fake_repo, ["seattle-freshies"], None)

    assert result.returncode == 0, result.stdout + result.stderr
    calls = _calls(tmp_path)
    assert calls[-1] == (
        "uv run --no-sync around-the-grounds --site seattle-freshies "
        "--output-dir /var/www/seattlefreshies.com"
    )
    assert calls[0].startswith("flock -n -E 75 /tmp/seattle-freshies.lock ")


def test_a_hung_scrape_is_stopped(tmp_path: Path, fake_repo: Path) -> None:
    """Inside the locks, so that stopping it frees them for the other sites."""
    _run(tmp_path, fake_repo, ["seattle-freshies"], {"RUN_TIMEOUT": "60"})

    calls = _calls(tmp_path)
    assert [c.split()[0] for c in calls] == ["flock", "flock", "timeout", "uv"]
    assert calls[2].startswith("timeout --foreground -k 30 60 uv run ")


def test_site_key_argument_picks_the_site_and_its_web_root(
    tmp_path: Path, fake_repo: Path
) -> None:
    result = _run(tmp_path, fake_repo, ["portland-freshies"], None)

    assert result.returncode == 0, result.stdout + result.stderr
    calls = _calls(tmp_path)
    assert calls[-1] == (
        "uv run --no-sync around-the-grounds --site portland-freshies "
        "--output-dir /var/www/www.hoptown.example"
    )
    assert calls[0].startswith("flock -n -E 75 /tmp/portland-freshies.lock ")
    assert "portland-freshies: starting refresh" in result.stdout


def test_sites_queue_on_one_shared_lock(tmp_path: Path, fake_repo: Path) -> None:
    """Sites share upstream hosts, so only one scrapes at a time."""
    _run(tmp_path, fake_repo, ["seattle-freshies"], None)
    _run(tmp_path, fake_repo, ["portland-freshies"], None)

    queue = [c for c in _calls(tmp_path) if c.startswith("flock -w ")]
    assert len(queue) == 2
    assert {c.split()[5] for c in queue} == {"/tmp/freshies-queue.lock"}


def test_environment_overrides(tmp_path: Path, fake_repo: Path) -> None:
    env = {"WEB_ROOT": "/srv/hops", "LOCK_FILE": "/tmp/mine.lock"}
    result = _run(tmp_path, fake_repo, ["portland-freshies"], env)

    assert result.returncode == 0, result.stdout + result.stderr
    calls = _calls(tmp_path)
    assert calls[-1].endswith("--site portland-freshies --output-dir /srv/hops")
    assert calls[0].startswith("flock -n -E 75 /tmp/mine.lock ")


def test_site_without_a_public_url_fails_before_scraping(
    tmp_path: Path, fake_repo: Path
) -> None:
    result = _run(tmp_path, fake_repo, ["yakima-freshies"], None)

    assert result.returncode == 1
    assert "set WEB_ROOT" in result.stdout
    assert _calls(tmp_path) == []


@pytest.mark.parametrize(
    "key",
    [
        "ballard-food-trucks",
        "not-a-site",
        "../../etc/passwd",
        "seattle-freshies portland-freshies",
        "a;b",
    ],
)
def test_rejects_keys_that_are_not_freshies_sites(
    tmp_path: Path, fake_repo: Path, key: str
) -> None:
    result = _run(tmp_path, fake_repo, [key], None)

    assert result.returncode == 1
    assert "not a site key" in result.stdout
    assert _calls(tmp_path) == []


def test_scrape_exit_code_is_passed_through(tmp_path: Path, fake_repo: Path) -> None:
    result = _run(tmp_path, fake_repo, ["seattle-freshies"], {"UV_EXIT": "2"})

    assert result.returncode == 2
    assert "finished with exit code 2" in result.stdout


def test_real_site_configs_give_run_sh_a_web_root(tmp_path: Path) -> None:
    """Every fresh-hop site is one run.sh accepts, and resolves to
    /var/www/<its domain> from the real repo."""
    for site in load_all_sites():
        if site.template != "fresh-hop":
            continue
        (tmp_path / "calls.txt").unlink(missing_ok=True)
        result = _run(tmp_path, REPO, [site.key], None)
        assert result.returncode == 0, result.stdout + result.stderr
        host = site.public_url.split("://", 1)[1].split("/", 1)[0]
        assert _calls(tmp_path)[-1].endswith(f"--output-dir /var/www/{host}")


def test_apache_conf_is_one_template_for_every_site() -> None:
    conf = (DEPLOY / "freshies-site.conf").read_text()
    body = conf[conf.index("<VirtualHost") :]
    assert "ServerName SITEDOMAIN\n" in body
    assert "DocumentRoot /var/www/SITEDOMAIN\n" in body
    assert "seattlefreshies" not in body


def test_crontab_example_names_the_site_on_each_line() -> None:
    lines = [
        line.lstrip("# ")
        for line in (DEPLOY / "crontab.example").read_text().splitlines()
        if "run.sh" in line and "* * * *" in line
    ]
    assert lines
    keys = {site.key for site in load_all_sites()}
    minutes = {}
    for line in lines:
        key = line.split("run.sh ", 1)[1].split()[0]
        assert f">> $HOME/logs/{key}.log" in line
        minutes.setdefault(key, line.split()[0])
        if not line.startswith(minutes[key]):
            pytest.fail(f"{key} has two different minutes")
    assert minutes == {
        "seattle-freshies": "7",
        "portland-freshies": "22",
        "yakima-freshies": "37",
    }
    assert set(minutes) <= keys


HC = "https://hc-ping.com/test-uuid"


def _pings(tmp_path: Path) -> List[List[str]]:
    """Each ping as [url, body lines...]."""
    path = tmp_path / "pings.txt"
    if not path.exists():
        return []
    return [
        [line for line in chunk.strip("\n").split("\n")]
        for chunk in path.read_text().split("---\n")
        if chunk.strip()
    ]


def _published(*failed: str) -> str:
    venues = [{"key": f"{name.lower()}-taps", "name": name} for name in failed]
    return json.dumps({"events": [], "failed_venues": venues})


def _hc_run(
    tmp_path: Path, fake_repo: Path, status: int, *failed: str
) -> "subprocess.CompletedProcess[str]":
    env = {
        "HEALTHCHECK_URL": HC,
        "WEB_ROOT": str(tmp_path / "www"),
        "UV_EXIT": str(status),
        "DATA_JSON": _published(*failed),
    }
    return _run(tmp_path, fake_repo, ["seattle-freshies"], env)


class TestHealthchecks:
    def test_known_failures_ping_success_with_details(
        self, tmp_path: Path, fake_repo: Path
    ) -> None:
        # First run: a baseline, so a venue already down does not alert.
        _hc_run(tmp_path, fake_repo, 2, "Uber")
        _hc_run(tmp_path, fake_repo, 2, "Uber")

        assert [p[0] for p in _pings(tmp_path)] == [f"{HC}/0", f"{HC}/0"]
        assert _pings(tmp_path)[1][1:] == [
            "seattle-freshies: exit code 2",
            "failing: Uber",
        ]

    def test_a_newly_failing_venue_alerts_once(
        self, tmp_path: Path, fake_repo: Path
    ) -> None:
        _hc_run(tmp_path, fake_repo, 2, "Uber")
        result = _hc_run(tmp_path, fake_repo, 2, "Uber", "Outer")
        _hc_run(tmp_path, fake_repo, 2, "Uber", "Outer")

        pings = _pings(tmp_path)
        assert [p[0] for p in pings] == [f"{HC}/0", f"{HC}/fail", f"{HC}/0"]
        assert pings[1][1:] == [
            "seattle-freshies: exit code 2",
            "failing: Outer; Uber",
            "newly failing: Outer",
        ]
        assert "newly failing: Outer" in result.stdout
        assert result.returncode == 2

    def test_a_venue_that_recovers_and_breaks_again_alerts_again(
        self, tmp_path: Path, fake_repo: Path
    ) -> None:
        _hc_run(tmp_path, fake_repo, 2, "Outer")
        _hc_run(tmp_path, fake_repo, 0)
        _hc_run(tmp_path, fake_repo, 2, "Outer")

        assert [p[0] for p in _pings(tmp_path)] == [
            f"{HC}/0",
            f"{HC}/0",
            f"{HC}/fail",
        ]

    @pytest.mark.parametrize("status,ping", [(1, "1"), (75, "0"), (3, "3")])
    def test_other_exit_codes(
        self, tmp_path: Path, fake_repo: Path, status: int, ping: str
    ) -> None:
        _hc_run(tmp_path, fake_repo, 2, "Uber")
        _hc_run(tmp_path, fake_repo, status, "Uber", "Outer")

        assert _pings(tmp_path)[-1][0] == f"{HC}/{ping}"

    @pytest.mark.parametrize("status", [0, 2])
    def test_a_run_that_wrote_nothing_is_a_failure(
        self, tmp_path: Path, fake_repo: Path, status: int
    ) -> None:
        """uv exits 2 when it cannot start, the code for a partial scrape."""
        _hc_run(tmp_path, fake_repo, 2, "Uber")
        env = {
            "HEALTHCHECK_URL": HC,
            "WEB_ROOT": str(tmp_path / "www"),
            "UV_EXIT": str(status),
        }
        _run(tmp_path, fake_repo, ["seattle-freshies"], env)

        assert _pings(tmp_path)[-1][0] == f"{HC}/fail"

    def test_unpublished_runs_keep_the_last_state(
        self, tmp_path: Path, fake_repo: Path
    ) -> None:
        # A run that published nothing (1) or was skipped (75) says nothing
        # about which venues fail; the next partial run compares with the
        # last one that published.
        _hc_run(tmp_path, fake_repo, 2, "Uber")
        _hc_run(tmp_path, fake_repo, 75, "Uber", "Outer")
        _hc_run(tmp_path, fake_repo, 2, "Uber", "Outer")

        assert _pings(tmp_path)[-1][0] == f"{HC}/fail"

    def test_without_a_url_nothing_is_pinged_but_state_is_kept(
        self, tmp_path: Path, fake_repo: Path
    ) -> None:
        env = {
            "WEB_ROOT": str(tmp_path / "www"),
            "UV_EXIT": "2",
            "DATA_JSON": _published("Uber"),
        }
        result = _run(tmp_path, fake_repo, ["seattle-freshies"], env)

        assert result.returncode == 2
        assert _pings(tmp_path) == []
        state = tmp_path / "home" / ".local" / "state" / "freshies"
        assert (state / "seattle-freshies.failed").read_text() == "uber-taps\tUber\n"


def test_env_file_is_loaded_for_the_scrape(tmp_path: Path, fake_repo: Path) -> None:
    """Secrets such as ANTHROPIC_API_KEY come from a private file, not cron."""
    env_file = tmp_path / "freshies.env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-test-from-file\n")
    env = {"ENV_FILE": str(env_file)}
    result = _run(tmp_path, fake_repo, ["seattle-freshies"], env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _calls(tmp_path)[-1] == "key sk-test-from-file"


def test_missing_env_file_is_fine(tmp_path: Path, fake_repo: Path) -> None:
    env = {"ENV_FILE": str(tmp_path / "absent.env")}
    result = _run(tmp_path, fake_repo, ["seattle-freshies"], env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not any(c.startswith("key ") for c in _calls(tmp_path))
