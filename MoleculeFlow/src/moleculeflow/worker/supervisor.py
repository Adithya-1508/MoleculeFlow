"""Pull supervisor: bounded polling, isolated child, independent renewal.

Contracts: worker-protocol.md claim/execute/cleanup, adapter-protocol.md
supervisor owns process lifetime and lease renewals; renewal never blocks
on child execution and child execution never blocks renewal. A local
monotonic deadline guard stops publication attempts when authority cannot
be confirmed; database fencing remains the correctness authority.

Cleanup invariant: success is returned only after the child's whole
process group is confirmed empty and no renewal can complete afterwards.
Unconfirmed cleanup quarantines the attempt (SupervisorError), never a
successful result a caller could publish from.
"""

import json
import os
import resource
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_OUTPUT_BYTES = 1 << 20
MAX_STDERR_KEPT_BYTES = 65536
RENEW_INTERVAL_SECONDS = 15.0
POLL_INTERVAL_SECONDS = 1.0
IDLE_POLL_INTERVAL_SECONDS = 5.0
# src/ directory containing the moleculeflow package, so the default child
# command resolves regardless of the supervisor's working directory.
_SRC_DIR = str(Path(__file__).resolve().parents[2])


class SupervisorError(RuntimeError):
    pass


class LeaseLost(SupervisorError):
    pass


@dataclass(frozen=True)
class ExecutionResult:
    attempt_id: str
    job_id: str
    manifest_sha256: str
    output: bytes
    renewals: int
    child_pid: int
    cleanup_confirmed: bool


@dataclass
class Supervisor:
    """claim/renew are injected transports returning decoded JSON dicts.

    claim() returns a ClaimResponse dict; renew(grant) returns a
    LeaseReply dict, raises LeaseLost on authoritative rejection, and
    may raise other exceptions for transient transport failure.
    """

    claim: Callable[[], dict[str, Any]]
    renew: Callable[[dict[str, Any]], dict[str, Any]]
    renew_interval: float = RENEW_INTERVAL_SECONDS
    poll_interval: float = POLL_INTERVAL_SECONDS
    idle_poll_interval: float = IDLE_POLL_INTERVAL_SECONDS
    child_command: list[str] = field(
        default_factory=lambda: [sys.executable, "-m", "moleculeflow.adapters.mock"]
    )
    cpu_seconds: int = 60
    memory_bytes: int = 512 << 20
    # Upper bound on waiting for an in-flight renewal transport call when
    # execution finishes; exceeding it quarantines instead of returning
    # while a renewal may still complete behind the caller's back.
    transport_timeout: float = 30.0
    # Transient renewal failures retry until this margin before the
    # known lease expiry; past it authority is unconfirmed = lease lost.
    renew_retry_margin: float = 2.0
    terminate_grace: float = 2.0
    _stop: threading.Event = field(default_factory=threading.Event)

    def stop(self) -> None:
        self._stop.set()

    def run_once(self, *, max_polls: int = 1) -> ExecutionResult | None:
        """Poll (bounded) for one ACTIVE grant and execute it."""
        grant = None
        timing: tuple[float, float] = (0.0, 0.0)
        for poll in range(max_polls):
            sent = time.monotonic()
            response = self.claim()
            timing = (sent, time.monotonic())
            grants = response.get("grants") or []
            if grants:
                if grants[0].get("disposition") != "ACTIVE":
                    raise LeaseLost("grant disposition is not ACTIVE")
                grant = grants[0]
                grant = {**grant, "_server_time": response.get("server_time")}
                break
            if poll + 1 < max_polls:
                delay = min(
                    self.idle_poll_interval,
                    max(
                        self.poll_interval,
                        float(response.get("retry_after_ms", 0)) / 1000,
                    ),
                )
                if self._stop.wait(delay):
                    return None
        if grant is None:
            return None
        return self._execute(grant, timing)

    @staticmethod
    def _moment(value: Any) -> datetime:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))

    @classmethod
    def _budget_mono(
        cls, expiry: Any, server_time: Any, sent: float, received: float
    ) -> float:
        """Monotonic instant of a server expiry, worker-clock independent.

        Remaining budget is expiry - server_time (both server clock),
        minus the full round-trip latency as a conservative bound on
        how stale server_time was at receipt. Missing server_time is a
        contract violation: fail closed, never fall back to wall clock.
        """
        if not server_time:
            raise SupervisorError("reply missing server_time; failing closed")
        remaining = (cls._moment(expiry) - cls._moment(server_time)).total_seconds()
        return received + remaining - (received - sent)

    def _execute(
        self, grant: dict[str, Any], timing: tuple[float, float]
    ) -> ExecutionResult:
        sent, received = timing
        server_time = grant.get("_server_time")
        deadline_mono = self._budget_mono(
            grant["attempt_deadline_at"], server_time, sent, received
        )
        lease_expiry_mono = self._budget_mono(
            grant["lease_expires_at"], server_time, sent, received
        )
        # Known lease expiry is enforced here, not delegated to the
        # renewal thread: an expired grant never launches.
        if time.monotonic() >= lease_expiry_mono:
            raise LeaseLost("lease already expired at claim receipt")
        if time.monotonic() >= deadline_mono:
            raise LeaseLost("attempt deadline already passed")
        manifest = grant["manifest"]
        request = json.dumps(
            {"inputs": manifest["input_artifacts"], "config": manifest["config"]}
        ).encode()
        if len(request) > 262144:
            raise SupervisorError("child request exceeds bound")

        def limits() -> None:
            os.setsid()
            resource.setrlimit(
                resource.RLIMIT_CPU, (self.cpu_seconds, self.cpu_seconds)
            )
            resource.setrlimit(
                resource.RLIMIT_AS, (self.memory_bytes, self.memory_bytes)
            )
            resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
            resource.setrlimit(
                resource.RLIMIT_FSIZE, (MAX_OUTPUT_BYTES, MAX_OUTPUT_BYTES)
            )
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONHASHSEED": "0",
            "PYTHONPATH": _SRC_DIR,
        }
        child = subprocess.Popen(
            self.child_command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            preexec_fn=limits,
        )
        assert child.stdin is not None
        assert child.stdout is not None
        assert child.stderr is not None

        renewals = 0
        lease_lost = threading.Event()
        stop_renewal = threading.Event()
        stderr_tail = bytearray()

        def drain_stderr() -> None:
            # Bounded sink: keep only the tail so a flooding child can
            # neither deadlock on a full pipe nor exhaust memory.
            assert child.stderr is not None
            while True:
                chunk = child.stderr.read1(65536)  # type: ignore[attr-defined]
                if not chunk:
                    return
                stderr_tail.extend(chunk)
                del stderr_tail[:-MAX_STDERR_KEPT_BYTES]

        def renewal_loop() -> None:
            nonlocal renewals, lease_expiry_mono
            while not stop_renewal.wait(self.renew_interval):
                if child.poll() is not None or time.monotonic() >= deadline_mono:
                    return
                while True:
                    renew_sent = time.monotonic()
                    try:
                        reply = self.renew(grant)
                    except LeaseLost:
                        lease_lost.set()
                        return
                    except Exception:
                        # Transient transport failure is not authoritative
                        # rejection: retry while the known lease still
                        # covers us, then declare authority unconfirmed.
                        retry_by = lease_expiry_mono - self.renew_retry_margin
                        if stop_renewal.is_set() or time.monotonic() >= retry_by:
                            if not stop_renewal.is_set():
                                lease_lost.set()
                            return
                        if stop_renewal.wait(
                            min(1.0, self.renew_interval, retry_by - time.monotonic())
                        ):
                            return
                        continue
                    renewals += 1
                    try:
                        lease_expiry_mono = self._budget_mono(
                            reply["lease_expires_at"],
                            reply.get("server_time"),
                            renew_sent,
                            time.monotonic(),
                        )
                    except (SupervisorError, KeyError, ValueError):
                        lease_lost.set()
                        return
                    break

        stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
        stderr_thread.start()
        thread = threading.Thread(target=renewal_loop, daemon=True)
        thread.start()

        def write_request() -> None:
            assert child.stdin is not None
            try:
                child.stdin.write(request)
                child.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        writer = threading.Thread(target=write_request, daemon=True)
        writer.start()

        output = b""
        error: Exception | None = None
        try:
            os.set_blocking(child.stdout.fileno(), False)
            while True:
                if lease_lost.is_set():
                    raise LeaseLost("lease renewal rejected during execution")
                if time.monotonic() >= lease_expiry_mono:
                    # Independent of the renewal thread: a stalled or
                    # dead renewal loop cannot extend authority.
                    raise LeaseLost("known lease expiry reached during execution")
                if self._stop.is_set():
                    raise SupervisorError("supervisor stop requested")
                wait = deadline_mono - time.monotonic()
                if wait <= 0:
                    raise SupervisorError("monotonic attempt deadline exceeded")
                try:
                    chunk = child.stdout.read1(65536)  # type: ignore[attr-defined]
                except (BlockingIOError, InterruptedError):
                    chunk = b""
                if chunk:
                    output += chunk
                    if len(output) > MAX_OUTPUT_BYTES:
                        raise SupervisorError("child output exceeds bound")
                    continue
                if child.poll() is not None:
                    # Drain anything buffered between last read and exit.
                    while True:
                        try:
                            chunk = child.stdout.read1(65536)  # type: ignore[attr-defined]
                        except (BlockingIOError, InterruptedError):
                            break
                        if not chunk:
                            break
                        output += chunk
                        if len(output) > MAX_OUTPUT_BYTES:
                            raise SupervisorError("child output exceeds bound")
                    break
                time.sleep(min(0.01, wait))
            if child.returncode != 0:
                raise SupervisorError(f"child exited with {child.returncode}")
        except Exception as exc:  # noqa: BLE001 - re-raised after cleanup
            error = exc

        cleanup = self._terminate(child)
        stop_renewal.set()
        thread.join(timeout=self.transport_timeout)
        stderr_thread.join(timeout=self.terminate_grace)
        writer.join(timeout=self.terminate_grace)
        if thread.is_alive():
            raise SupervisorError(
                "renewal transport did not settle; attempt quarantined"
            ) from error
        if not cleanup:
            raise SupervisorError(
                "child process group cleanup unconfirmed; attempt quarantined"
            ) from error
        if error is not None:
            raise error
        if lease_lost.is_set():
            raise LeaseLost("lease renewal rejected during execution")
        if time.monotonic() >= lease_expiry_mono:
            raise LeaseLost("known lease expiry reached before return")
        if time.monotonic() >= deadline_mono:
            raise LeaseLost("attempt deadline reached before return")
        return ExecutionResult(
            attempt_id=str(grant["attempt_id"]),
            job_id=str(grant["job_id"]),
            manifest_sha256=str(grant["manifest_sha256"]),
            output=output,
            renewals=renewals,
            child_pid=child.pid,
            cleanup_confirmed=cleanup,
        )

    def _terminate(self, child: subprocess.Popen[bytes]) -> bool:
        """Kill the whole process group, even if the leader already exited.

        Grandchildren inherit the group (setsid in the leader); leader
        exit alone proves nothing about them. Escalate TERM -> KILL and
        confirm the group is empty before returning True.
        """

        def group_alive() -> bool:
            try:
                os.killpg(child.pid, 0)
            except ProcessLookupError:
                return False
            except PermissionError:
                return True
            return True

        def signal_group(sig: int) -> None:
            try:
                os.killpg(child.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass

        if group_alive():
            signal_group(signal.SIGTERM)
            deadline = time.monotonic() + self.terminate_grace
            while group_alive() and time.monotonic() < deadline:
                child.poll()  # reap leader so it leaves the group
                time.sleep(0.01)
        if group_alive():
            signal_group(signal.SIGKILL)
            deadline = time.monotonic() + self.terminate_grace
            while group_alive() and time.monotonic() < deadline:
                child.poll()
                time.sleep(0.01)
        try:
            child.wait(timeout=self.terminate_grace)
        except subprocess.TimeoutExpired:
            return False
        return not group_alive()
