import asyncio
import sys
from pathlib import Path

import pytest

from src.moleculeflow.artifacts import local

pytestmark = pytest.mark.m1


@pytest.mark.parametrize(
    "prefix",
    [
        bytearray(bytes.fromhex("28b52ffd") + b"rest"),  # zstd
        bytearray(bytes.fromhex("04224d18") + b"rest"),  # lz4 frame
        bytearray(b"plain text input"),
    ],
)
def test_archive_signatures(prefix: bytearray) -> None:
    assert local.is_archive(prefix) is (not prefix.startswith(b"plain"))


@pytest.mark.skipif(sys.platform != "linux", reason="flock semantics are Linux-only")
def test_download_lease_blocks_discard(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    root.mkdir()
    (root / "0123456789abcdef0123456789abcdef").write_bytes(b"payload")

    async def scenario() -> None:
        async with local.FileWorkers(1) as workers:
            lease = await workers.acquire(asyncio.BoundedSemaphore(1))
            try:
                fd = await lease.run(
                    lease.open_input, root, "0123456789abcdef0123456789abcdef"
                )
                assert fd >= 0
                with pytest.raises(BlockingIOError):
                    local.discard_input(root, "0123456789abcdef0123456789abcdef")
            finally:
                lease.close()
                await workers.drained.wait()
        local.discard_input(root, "0123456789abcdef0123456789abcdef")
        assert not (root / "0123456789abcdef0123456789abcdef").exists()

    asyncio.run(scenario())
