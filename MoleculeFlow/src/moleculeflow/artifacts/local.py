from __future__ import annotations

import asyncio
import logging
import os
import re
import stat
import sys
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
from hashlib import sha256
from pathlib import Path
from time import monotonic
from types import TracebackType
from typing import Any, Self

if sys.platform == "linux":
    import fcntl

STORAGE_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
WRITER_KEY = re.compile(r"[a-f0-9]{32}", re.ASCII)
ARCHIVE_SIGNATURES = (
    (0, bytes.fromhex("504b0304")),
    (0, bytes.fromhex("504b0506")),
    (0, bytes.fromhex("504b0708")),
    (0, bytes.fromhex("504b3030")),
    (0, bytes.fromhex("1f8b")),
    (0, b"BZh"),
    (0, bytes.fromhex("fd377a585a00")),
    (0, bytes.fromhex("28b52ffd")),  # zstd
    (0, bytes.fromhex("04224d18")),  # lz4 frame
    (0, bytes.fromhex("377abcaf271c")),
    (0, bytes.fromhex("526172211a0700")),
    (0, bytes.fromhex("526172211a070100")),
    (257, b"ustar\0"),
    (257, b"ustar "),
    (0, bytes(1024)),
)
PREFIX_SIZE = max(offset + len(value) for offset, value in ARCHIVE_SIGNATURES)
DISK_HEADROOM = 10 << 30
logger = logging.getLogger(__name__)


def is_archive(prefix: bytearray) -> bool:
    return any(
        prefix.startswith(signature, offset) for offset, signature in ARCHIVE_SIGNATURES
    )


class FileWorkers:
    def __init__(self, capacity: int) -> None:
        self.executor = ThreadPoolExecutor(
            max_workers=capacity, thread_name_prefix="artifact"
        )
        self.slots = asyncio.BoundedSemaphore(capacity)
        self.drained = asyncio.Event()
        self.drained.set()
        self.active = 0
        self.closing = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.closing = True
        await self.drained.wait()
        self.executor.shutdown(wait=False)

    async def acquire(self, limit: asyncio.BoundedSemaphore) -> FileLease:
        if self.closing or self.slots.locked() or limit.locked():
            raise BlockingIOError("artifact I/O capacity exhausted")
        await self.slots.acquire()
        await limit.acquire()
        self.active += 1
        self.drained.clear()
        return FileLease(self, limit)

    def release(self, limit: asyncio.BoundedSemaphore) -> None:
        self.slots.release()
        limit.release()
        self.active -= 1
        if not self.active:
            self.drained.set()


class FileLease:
    def __init__(self, workers: FileWorkers, limit: asyncio.BoundedSemaphore) -> None:
        self.workers = workers
        self.limit = limit
        self.loop = asyncio.get_running_loop()
        self.files = ExitStack()
        self.pending: Future[Any] | None = None
        self.closed = False

    async def run[**P, T](
        self, operation: Callable[P, T], *args: P.args, **kwargs: P.kwargs
    ) -> T:
        if self.closed or (self.pending is not None and not self.pending.done()):
            raise RuntimeError("artifact I/O lease already in use")
        work = self.workers.executor.submit(operation, *args, **kwargs)
        self.pending = work
        result = asyncio.wrap_future(work)
        result.add_done_callback(
            lambda future: future.exception() if not future.cancelled() else None
        )
        return await asyncio.shield(result)

    def close(self, after: Callable[[], Awaitable[None]] | None = None) -> None:
        if self.closed:
            return
        self.closed = True

        def release() -> None:
            if after is None:
                self.workers.release(self.limit)
                return

            async def finish() -> None:
                try:
                    await after()
                except Exception as error:
                    logger.warning(
                        "Artifact post-I/O cleanup failed: %s", type(error).__name__
                    )
                finally:
                    self.workers.release(self.limit)

            self.loop.create_task(finish())

        def cleanup() -> None:
            try:
                self.files.close()
            except Exception as error:
                logger.warning("Artifact I/O cleanup failed: %s", type(error).__name__)
            finally:
                with suppress(RuntimeError):
                    self.loop.call_soon_threadsafe(release)

        if self.pending is not None and not self.pending.done():
            self.pending.add_done_callback(
                lambda _: self.workers.executor.submit(cleanup)
            )
        else:
            self.workers.executor.submit(cleanup)

    def open_input(self, root: Path, key: str) -> int:
        # Hold the shared directory lock for the lease lifetime so the
        # reconciler's exclusive discard cannot unlink mid-download.
        root_fd = self.files.enter_context(directory(root, exclusive=False))
        fd = open_input(root_fd, key)
        self.files.callback(os.close, fd)
        return fd

    def open_writer(self, root: Path) -> int:
        return self.files.enter_context(directory(root, exclusive=False))

    def open_stage(self, root_fd: int, key: str) -> int:
        return self.files.enter_context(stage(root_fd, key))


def discard_input(root: Path, key: str) -> None:
    with directory(root, exclusive=True) as root_fd:
        discard(root_fd, key)


@contextmanager
def directory(root: Path, *, exclusive: bool | None = None) -> Iterator[int]:
    if (
        sys.platform != "linux"
        or root.anchor != "/"
        or len(root.parts) < 2
        or ".." in root.parts
    ):
        raise OSError("Linux-local absolute artifact root required")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for component in root.parts[1:]:
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        if exclusive is not None:
            mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def require_headroom(root_fd: int, pending_bytes: int) -> None:
    stats = os.fstatvfs(root_fd)
    # Account for reservations that have committed but have yet to consume blocks.
    if stats.f_bavail * stats.f_frsize < DISK_HEADROOM + pending_bytes:
        raise OSError("artifact volume is below safe disk headroom")


def temporary_name(key: str) -> str:
    if WRITER_KEY.fullmatch(key) is None:
        raise OSError("invalid upload storage identity")
    return f".{key}.upload"


@contextmanager
def stage(root_fd: int, key: str) -> Iterator[int]:
    fd = os.open(
        temporary_name(key),
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
        dir_fd=root_fd,
    )
    try:
        yield fd
    finally:
        os.close(fd)


def write_all(fd: int, data: memoryview, deadline: float) -> None:
    while data:
        if monotonic() >= deadline:
            raise TimeoutError
        written = os.write(fd, data)
        if written == 0:
            raise OSError("empty write")
        data = data[written:]


def publish(root_fd: int, fd: int, key: str, deadline: float) -> None:
    staging = temporary_name(key)
    os.fchmod(fd, 0o400)
    os.fsync(fd)
    if monotonic() >= deadline:
        raise TimeoutError
    os.link(staging, key, src_dir_fd=root_fd, dst_dir_fd=root_fd, follow_symlinks=False)
    linked = os.stat(key, dir_fd=root_fd, follow_symlinks=False)
    written = os.fstat(fd)
    if not os.path.samestat(linked, written):
        raise OSError("published artifact identity changed")
    os.unlink(staging, dir_fd=root_fd)
    os.fsync(root_fd)


def discard(root_fd: int, key: str) -> None:
    for name in (temporary_name(key), key):
        with suppress(FileNotFoundError):
            os.unlink(name, dir_fd=root_fd)
    os.fsync(root_fd)


def open_input(root_fd: int, key: str) -> int:
    if STORAGE_KEY.fullmatch(key) is None:
        raise OSError("invalid local storage identity")
    return os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)


def read_input(fd: int, size: int) -> bytes:
    return os.read(fd, size)


def verify(fd: int, size: int, expected: str, chunk_size: int, deadline: float) -> None:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
        raise OSError("invalid artifact size or file type")
    digest = sha256()
    remaining = size
    while remaining:
        if monotonic() >= deadline:
            raise TimeoutError
        chunk = os.read(fd, min(remaining, chunk_size))
        if not chunk:
            raise OSError("artifact truncated")
        digest.update(chunk)
        remaining -= len(chunk)
    if os.read(fd, 1) or digest.hexdigest() != expected:
        raise OSError("artifact integrity check failed")
    os.lseek(fd, 0, os.SEEK_SET)
