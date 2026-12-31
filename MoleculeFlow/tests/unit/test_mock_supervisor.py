import os
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

import pytest

from moleculeflow.adapters.mock import mock_output, normalize_config
from moleculeflow.worker.supervisor import LeaseLost, Supervisor, SupervisorError

DIGEST = sha256(b"hello").hexdigest()


def _fmt(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def grant(
    seconds: float = 30,
    *,
    lease_seconds: float | None = None,
    server_now: datetime | None = None,
) -> dict[str, Any]:
    base = server_now or datetime.now(UTC)
    deadline = base + timedelta(seconds=seconds)
    return {
        "attempt_id": "00000000-0000-4000-8000-000000000001",
        "job_id": "00000000-0000-4000-8000-000000000002",
        "manifest_sha256": "a" * 64,
        "disposition": "ACTIVE",
        "attempt_deadline_at": _fmt(deadline),
        "lease_expires_at": _fmt(
            base
            + timedelta(seconds=seconds if lease_seconds is None else lease_seconds)
        ),
        "manifest": {
            "input_artifacts": [{"artifact_id": "x", "sha256": DIGEST}],
            "config": {},
            "seed": 0,
        },
    }


def supervisor(**changes: Any) -> Supervisor:
    values: dict[str, Any] = {
        "claim": lambda: {
            "grants": [grant()],
            "retry_after_ms": 0,
            "server_time": _fmt(datetime.now(UTC)),
        },
        "renew": lambda g: {
            "lease_expires_at": g["attempt_deadline_at"],
            "server_time": _fmt(datetime.now(UTC)),
        },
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
        return {
            "grants": [],
            "retry_after_ms": 1,
            "server_time": _fmt(datetime.now(UTC)),
        }

    sup = supervisor(claim=claim, poll_interval=0.01, idle_poll_interval=0.01)
    assert sup.run_once(max_polls=3) is None
    assert polls == 3


def test_supervisor_deadline_kills_child() -> None:
    sup = supervisor(
        claim=lambda: {
            "grants": [grant(0.3)],
            "retry_after_ms": 0,
            "server_time": _fmt(datetime.now(UTC)),
        },
        child_command=[sys.executable, "-c", "import time; time.sleep(30)"],
    )
    with pytest.raises(SupervisorError, match="deadline|lease expiry"):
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
        claim=lambda: {
            "grants": [grant(10)],
            "retry_after_ms": 0,
            "server_time": _fmt(datetime.now(UTC)),
        },
        child_command=[
            sys.executable,
            "-c",
            "import sys; sys.stderr.buffer.write(b'x' * 300000); "
            "sys.stderr.buffer.flush(); sys.stdout.write('ok')",
        ],
    )
    result = sup.run_once()
    assert result is not None and result.output == b"ok"


def test_slow_renewal_settles_before_result_return(tmp_path: Any) -> None:
    # Deterministic synchronization, no sleep-based assumptions: the
    # child exits only after the renewal has entered, and the renewal
    # completes only when the test releases it. run_once therefore
    # cannot return before the renewal settles, on any scheduler.
    import threading

    entered = threading.Event()
    release = threading.Event()
    completed: list[int] = []
    marker = tmp_path / "renewal-entered"

    def renew(g: dict[str, Any]) -> dict[str, Any]:
        marker.write_text("entered")
        entered.set()
        assert release.wait(timeout=10)
        completed.append(1)
        return {
            "lease_expires_at": g["attempt_deadline_at"],
            "server_time": _fmt(datetime.now(UTC)),
        }

    child = (
        "import os, sys, time\n"
        f"while not os.path.exists({str(marker)!r}): time.sleep(0.005)\n"
        "sys.stdout.write('ok')\n"
    )
    sup = supervisor(
        renew=renew,
        renew_interval=0.01,
        child_command=[sys.executable, "-c", child],
    )
    outcome: dict[str, Any] = {}

    def run() -> None:
        outcome["result"] = sup.run_once()

    runner = threading.Thread(target=run)
    runner.start()
    assert entered.wait(timeout=10)
    # Child exits once marker exists; renewal still blocked, so the
    # supervisor must still be settling, not returned.
    runner.join(timeout=0.5)
    assert runner.is_alive()
    assert completed == []
    release.set()
    runner.join(timeout=10)
    assert not runner.is_alive()
    result = outcome["result"]
    assert result is not None and result.output == b"ok"
    assert result.renewals == len(completed) == 1


def test_expired_lease_grant_never_launches(tmp_path: Any) -> None:
    marker = tmp_path / "launched"
    now = datetime.now(UTC)
    sup = supervisor(
        claim=lambda: {
            "grants": [grant(30, lease_seconds=-1, server_now=now)],
            "retry_after_ms": 0,
            "server_time": _fmt(now),
        },
        child_command=[
            sys.executable,
            "-c",
            f"open({str(marker)!r}, 'w').write('x')",
        ],
    )
    with pytest.raises(LeaseLost, match="lease already expired"):
        sup.run_once()
    assert not marker.exists()


def test_renewal_stall_across_lease_expiry_kills_execution() -> None:
    import threading

    release = threading.Event()
    # Stalled transport released only after lease expiry (0.4s), so the
    # execution loop itself must enforce expiry, then settle cleanly.
    threading.Timer(1.0, release.set).start()
    now = datetime.now(UTC)

    def renew(_: dict[str, Any]) -> dict[str, Any]:
        release.wait(timeout=10)
        return {
            "lease_expires_at": _fmt(datetime.now(UTC) + timedelta(seconds=30)),
            "server_time": _fmt(datetime.now(UTC)),
        }

    sup = supervisor(
        claim=lambda: {
            "grants": [grant(30, lease_seconds=0.4, server_now=now)],
            "retry_after_ms": 0,
            "server_time": _fmt(now),
        },
        renew=renew,
        renew_interval=0.05,
        child_command=[sys.executable, "-c", "import time; time.sleep(30)"],
    )
    try:
        with pytest.raises(LeaseLost, match="known lease expiry"):
            sup.run_once()
    finally:
        release.set()


@pytest.mark.parametrize("skew_seconds", [3600, -3600])
def test_worker_clock_skew_does_not_change_budgets(skew_seconds: float) -> None:
    # Server clock is an hour ahead of / behind the worker wall clock;
    # budgets derive from server_time, so execution is unaffected.
    server_now = datetime.now(UTC) + timedelta(seconds=skew_seconds)
    sup = supervisor(
        claim=lambda: {
            "grants": [grant(30, server_now=server_now)],
            "retry_after_ms": 0,
            "server_time": _fmt(server_now),
        },
        renew=lambda g: {
            "lease_expires_at": g["attempt_deadline_at"],
            "server_time": _fmt(server_now),
        },
    )
    result = sup.run_once()
    assert result is not None and result.output == mock_output([DIGEST], {})


def test_skewed_server_expired_lease_never_launches(tmp_path: Any) -> None:
    # Lease expired on the server clock even though the worker wall
    # clock thinks it has an hour left.
    marker = tmp_path / "launched"
    server_now = datetime.now(UTC) + timedelta(seconds=3600)
    sup = supervisor(
        claim=lambda: {
            "grants": [grant(30, lease_seconds=-1, server_now=server_now)],
            "retry_after_ms": 0,
            "server_time": _fmt(server_now),
        },
        child_command=[
            sys.executable,
            "-c",
            f"open({str(marker)!r}, 'w').write('x')",
        ],
    )
    with pytest.raises(LeaseLost, match="lease already expired"):
        sup.run_once()
    assert not marker.exists()


def test_transient_renewal_failure_retries_within_lease() -> None:
    attempts = 0

    def renew(g: dict[str, Any]) -> dict[str, Any]:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("transport blip")
        return {
            "lease_expires_at": g["attempt_deadline_at"],
            "server_time": _fmt(datetime.now(UTC)),
        }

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
