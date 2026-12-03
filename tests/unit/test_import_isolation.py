"""One site's dependencies must not stop the other sites from running."""

import subprocess
import sys


def test_worker_imports_without_pypdf() -> None:
    """Only PDF menus need pypdf.

    A worker running new code on an image built before pypdf was added (the
    staging worker mounts the checkout) still has to serve every other site.
    """
    code = (
        "import sys; sys.modules['pypdf'] = None; "
        "import around_the_grounds.temporal.worker, around_the_grounds.main"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
