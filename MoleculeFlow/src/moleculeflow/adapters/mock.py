"""Deterministic mock adapter (contracts/adapter-protocol.md).

Model `mock-sha256-v1`, CPU only. Output is RFC 8785 JSON with keys
algorithm, digest, iterations and no trailing newline. The seed is
recorded in the manifest but does not alter the output.
"""

import json
import re
import sys
from hashlib import sha256
from typing import Any

import rfc8785

ALGORITHM = "sha256-input-v1"
RESULT_NAME = "prediction.json"
MEDIA_TYPE = "application/json"
_DIGEST = re.compile(r"^[a-f0-9]{64}$")


def normalize_config(config: dict[str, Any]) -> dict[str, Any]:
    if set(config) - {"algorithm", "iterations"}:
        raise ValueError("unknown mock config keys")
    algorithm = config.get("algorithm", ALGORITHM)
    iterations = config.get("iterations", 1)
    if algorithm != ALGORITHM:
        raise ValueError("unsupported mock algorithm")
    if (
        not isinstance(iterations, int)
        or isinstance(iterations, bool)
        or not 1 <= iterations <= 1000
    ):
        raise ValueError("iterations must be an integer in 1..1000")
    return {"algorithm": ALGORITHM, "iterations": iterations}


def mock_output(input_sha256: list[str], config: dict[str, Any]) -> bytes:
    normalized = normalize_config(config)
    if not input_sha256:
        raise ValueError("at least one input is required")
    for digest in input_sha256:
        if _DIGEST.fullmatch(digest) is None:
            raise ValueError("input digest must be lowercase sha256 hex")
    payload = b"MoleculeFlow/mock/v1\n" + b"".join(
        digest.encode("ascii") + b"\n" for digest in input_sha256
    )
    raw = sha256(payload).digest()
    for _ in range(normalized["iterations"] - 1):
        raw = sha256(raw).digest()
    return rfc8785.dumps(
        {
            "algorithm": ALGORITHM,
            "digest": raw.hex(),
            "iterations": normalized["iterations"],
        }
    )


def main() -> int:
    """Child entry point: one JSON request on stdin, result bytes on stdout."""
    request = json.loads(sys.stdin.buffer.read(262144))
    digests = [str(item["sha256"]) for item in request["inputs"]]
    sys.stdout.buffer.write(mock_output(digests, dict(request.get("config") or {})))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
