import json
from hashlib import sha256
from pathlib import Path

import pytest

pytestmark = pytest.mark.m1


def test_rfc8785_numeric_and_utf16_golden_bytes() -> None:
    from src.moleculeflow.submission_manifest import canonical_bytes

    value = {
        "\ue000": -0.0,
        "\U00010000": [5e-324, 1e30, 1e-6, 333333333.33333329],
        "a": "e\u0301\n",
    }
    # RFC 8785 section 3.2.3 and Appendix B. Constructed without the library.
    expected = (
        '{"a":"e\u0301\\n","\U00010000":[5e-324,1e+30,0.000001,333333333.3333333],'
        '"\ue000":0}'
    )
    assert canonical_bytes(value) == expected.encode()


@pytest.mark.parametrize(
    "source",
    [
        b'{"a":1,"a":2}',
        b'{"a":{"b":1,"b":1}}',
        b'{"a":Infinity}',
        b'{"a":1e999}',
        b'{"a":9007199254740992}',
        b'{"a":"\\ud800"}',
    ],
)
def test_invalid_canonicalization_input(source: bytes) -> None:
    from src.moleculeflow.submission_manifest import parse_json

    with pytest.raises(ValueError):
        parse_json(source)


def test_submission_manifest_golden_vector() -> None:
    from src.moleculeflow.submission_manifest import canonical_bytes, make_manifest

    root = Path("contracts/examples")
    request = json.loads((root / "job-submit.json").read_text())
    manifest = json.loads((root / "submission-manifest-v1.json").read_text())
    reply = json.loads((root / "job.json").read_text())
    request["priority"] = 2
    generated = make_manifest(
        request,
        manifest["model_sha256"],
        manifest["adapter_sha256"],
        manifest["config_schema_id"],
        manifest["resources"],
    )
    assert json.loads(generated) == manifest
    assert sha256(generated).hexdigest() == reply["manifest_sha256"]
    assert generated == canonical_bytes(dict(reversed(list(manifest.items()))))


def test_effective_defaults_and_timestamp_offsets_are_equivalent() -> None:
    from src.moleculeflow.submission_manifest import (
        JobSubmit,
        canonical_bytes,
        normalize,
    )

    request = json.loads(Path("contracts/examples/job-submit.json").read_text())
    minimal = {key: request[key] for key in ("model_version_id", "inputs")}
    first = JobSubmit.model_validate(
        minimal | {"config": {}, "deadline_at": "2026-11-18T09:30:00.01000000+05:30"}
    )
    second = JobSubmit.model_validate(
        request | {"priority": 2, "deadline_at": "2026-11-18T04:00:00.01Z"}
    )
    left, right = (normalize(item, "mock-config-v1", 60) for item in (first, second))
    assert left == right
    assert left["deadline_at"] == "2026-11-18T04:00:00.01Z"
    assert canonical_bytes(left) == canonical_bytes(right)


def test_manifest_is_sensitive_to_immutable_provenance_and_input_order() -> None:
    from src.moleculeflow.submission_manifest import make_manifest

    manifest = json.loads(
        Path("contracts/examples/submission-manifest-v1.json").read_text()
    )
    request = {
        key: manifest[key]
        for key in (
            "model_version_id",
            "inputs",
            "config",
            "seed",
            "priority",
            "max_runtime_seconds",
        )
    }
    first = request["inputs"][0]
    second = first | {"sha256": "a" * 64}
    request["inputs"] = [first, second]
    resources = manifest["resources"]
    args = (
        manifest["model_sha256"],
        manifest["adapter_sha256"],
        "mock-config-v1",
        resources,
    )
    baseline = make_manifest(request, *args)
    changes = [
        request | {"inputs": [second, first]},
        request | {"inputs": [first, second | {"sha256": "b" * 64}]},
        request | {"model_version_id": "33333333-3333-4333-8333-333333333333"},
        request | {"config": request["config"] | {"iterations": 2}},
        request | {"seed": 1},
        request | {"max_runtime_seconds": 59},
        request | {"priority": 1},
    ]
    for changed in changes:
        assert make_manifest(changed, *args) != baseline
    assert make_manifest(request, "c" * 64, *args[1:]) != baseline
    assert make_manifest(request, args[0], "c" * 64, *args[2:]) != baseline
    assert (
        make_manifest(request, *args[:3], resources | {"memory_bytes": 512}) != baseline
    )
