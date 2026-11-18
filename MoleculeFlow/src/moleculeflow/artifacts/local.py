import asyncio
import os
import re
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from hashlib import sha256
from pathlib import Path
from time import monotonic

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
    (0, bytes.fromhex("377abcaf271c")),
    (0, bytes.fromhex("526172211a0700")),
    (0, bytes.fromhex("526172211a070100")),
    (257, b"ustar\0"),
    (257, b"ustar "),
    (0, bytes(1024)),
)
PREFIX_SIZE = max(offset + len(value) for offset, value in ARCHIVE_SIGNATURES)
DISK_HEADROOM = 10 << 30


def is_archive(prefix: bytearray) -> bool:
    return any(
        prefix.startswith(signature, offset) for offset, signature in ARCHIVE_SIGNATURES
    )


async def file_io[**P, T](
    operation: Callable[P, T], *args: P.args, **kwargs: P.kwargs
) -> T:
    # Keep the descriptor and its lock alive while the kernel finishes the call.
    task = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except OSError:
                break
        with suppress(OSError, TimeoutError):
            task.result()
        raise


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


def require_headroom(root_fd: int, storage_budget: int) -> None:
    stats = os.fstatvfs(root_fd)
    # Account for reservations that have committed but have yet to consume blocks.
    if stats.f_bavail * stats.f_frsize < DISK_HEADROOM + storage_budget:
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
