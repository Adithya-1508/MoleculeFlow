import os
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

import pytest

from moleculeflow.adapters.mock import mock_output, normalize_config
from moleculeflow.worker.supervisor import LeaseLost, Supervisor, SupervisorError

DIGEST = sha256(b"hello").hexdigest()


def grant(seconds: float = 30) -> dict[str, Any]:
    deadline = datetime.now(UTC) + timedelta(seconds=seconds)
    return {
        "attempt_id": "00000000-0000-4000-8000-000000000001",
        "job_id": "00000000-0000-4000-8000-000000000002",
        "manifest_sha256": "a" * 64,
        "disposition": "ACTIVE",
        "attempt_deadline_at": deadline.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "manifest": {
            "input_artifacts": [{"artifact_id": "x", "sha256": DIGEST}],
            "config": {},
            "seed": 0,
        },
    }


def supervisor(**changes: Any) -> Supervisor:
    values: dict[str, Any] = {
        "claim": lambda: {"grants": [grant()], "retry_after_ms": 0},
        "renew": lambda g: {"lease_expires_at": g["attempt_deadline_at"]},
        "renew_interval": 0.05,
    }
    return Supervisor(**(values | changes))


def test_mock_known_answer_and_order() -> None:
    assert mock_output([DIGEST], {}) == (
        b'{"algorithm":"sha256-input-v1",'
        b'"digest":"eca729b41c28d0d044c041ae7b5ccd658110d6b7be8085a42cf035e9b905589e",'
        b'"iterations":1}'
    )
    other = sha256(b"world").hexdigest()
    assert mock_output([DIGEST, other], {}) != mock_output([other, DIGEST], {})
    assert normalize_config({}) == {"algorithm": "sha256-input-v1", "iterations": 1}
    with pytest.raises(ValueError):
        mock_output([], {})
    with pytest.raises(ValueError):
        mock_output([DIGEST], {"iterations": 0})
    with pytest.raises(ValueError):
        mock_output(["XYZ"], {})


def test_supervisor_executes_child_and_cleans_up() -> None:
    result = supervisor().run_once()
    assert result is not None
    assert result.output == mock_output([DIGEST], {})
    assert result.cleanup_confirmed
    with pytest.raises(ProcessLookupError):
        os.kill(result.child_pid, 0)


def test_supervisor_bounded_polling_empty() -> None:
    polls = 0

    def claim() -> dict[str, Any]:
        nonlocal polls
        polls += 1
        return {"grants": [], "retry_after_ms": 1}

    sup = supervisor(claim=claim, poll_interval=0.01, idle_poll_interval=0.01)
    assert sup.run_once(max_polls=3) is None
    assert polls == 3


def test_supervisor_deadline_kills_child() -> None:
    sup = supervisor(
        claim=lambda: {"grants": [grant(0.3)], "retry_after_ms": 0},
        child_command=[sys.executable, "-c", "import time; time.sleep(30)"],
    )
    with pytest.raises(SupervisorError, match="deadline"):
        sup.run_once()


def test_supervisor_lease_loss_kills_child() -> None:
    def renew(_: dict[str, Any]) -> dict[str, Any]:
        raise LeaseLost("stale")

    sup = supervisor(
        renew=renew,
        child_command=[sys.executable, "-c", "import time; time.sleep(30)"],
    )
    with pytest.raises(LeaseLost):
        sup.run_once()


def test_supervisor_output_bound() -> None:
    sup = supervisor(
        child_command=[
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(b'x' * 2000000)",
        ]
    )
    with pytest.raises(SupervisorError, match="output exceeds|child exited"):
        sup.run_once()


def _grandchild_command(*, ignore_term: bool) -> list[str]:
    handler = (
        "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        if ignore_term
        else ""
    )
    grandchild = handler + "import time; time.sleep(30)"
    child = (
        "import subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}]); "
        "sys.stdout.write('done'); sys.stdout.flush()"
    )
    return [sys.executable, "-c", child]


def test_grandchild_killed_after_leader_exit() -> None:
    sup = supervisor(child_command=_grandchild_command(ignore_term=False))
    result = sup.run_once()
    assert result is not None and result.output == b"done"
    assert result.cleanup_confirmed
    with pytest.raises(ProcessLookupError):
        os.killpg(result.child_pid, 0)


def test_grandchild_ignoring_sigterm_is_sigkilled() -> None:
    sup = supervisor(
        child_command=_grandchild_command(ignore_term=True), terminate_grace=0.3
    )
    result = sup.run_once()
    assert result is not None and result.cleanup_confirmed
    with pytest.raises(ProcessLookupError):
        os.killpg(result.child_pid, 0)


def test_stderr_flood_does_not_deadlock() -> None:
    sup = supervisor(
        claim=lambda: {"grants": [grant(10)], "retry_after_ms": 0},
        child_command=[
            sys.executable,
            "-c",
            "import sys; sys.stderr.buffer.write(b'x' * 300000); "
            "sys.stderr.buffer.flush(); sys.stdout.write('ok')",
        ],
    )
    result = sup.run_once()
    assert result is not None and result.output == b"ok"


def test_slow_renewal_settles_before_result_return() -> None:
    import time

    completed: list[float] = []

    def renew(g: dict[str, Any]) -> dict[str, Any]:
        time.sleep(0.4)
        completed.append(time.monotonic())
        return {"lease_expires_at": g["attempt_deadline_at"]}

    sup = supervisor(renew=renew, renew_interval=0.05)
    result = sup.run_once()
    returned_at = time.monotonic()
    assert result is not None
    assert result.renewals == len(completed) >= 1
    assert all(moment <= returned_at for moment in completed)
    time.sleep(0.5)
    assert len(completed) == result.renewals  # nothing completes afterwards


def test_transient_renewal_failure_retries_within_lease() -> None:
    attempts = 0

    def renew(g: dict[str, Any]) -> dict[str, Any]:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("transport blip")
        return {"lease_expires_at": g["attempt_deadline_at"]}

    sup = supervisor(
        renew=renew,
        renew_interval=0.05,
        child_command=[
            sys.executable,
            "-c",
            "import time; time.sleep(0.6); print('ok')",
        ],
    )
    result = sup.run_once()
    assert result is not None and result.renewals >= 1
    assert attempts >= 3
