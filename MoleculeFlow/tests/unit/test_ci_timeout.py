"""CI budget guard: the full suite outgrew the old 180s pytest cap.

PR #17 CI died with exit 124 (timeout) mid-suite while the same suite
completes locally with no hang. The job limit is 10 minutes; the pytest
cap must leave headroom for suite growth instead of silently expiring.
"""

import re
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]


def test_pytest_timeout_budget_at_least_300s() -> None:
    script = (PROJECT / "scripts/verify_postgres.sh").read_text()
    match = re.search(r"timeout --kill-after=10s (\d+)s .*pytest", script)
    assert match is not None
    assert int(match.group(1)) >= 300
