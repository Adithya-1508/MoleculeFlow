"""Validate the checked-in planning contracts without accessing the network."""

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Hashable, Iterator
from functools import cache
from pathlib import Path
from typing import Any, NoReturn, cast
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import url2pathname

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from jsonschema_path import SchemaPath
from markdown_it import MarkdownIt
from openapi_spec_validator import OpenAPIV31SpecValidator
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

DRAFT = "https://json-schema.org/draft/2020-12/schema"
MARKDOWN = MarkdownIt("gfm-like", {"linkify": False})
UPSTREAM_README = "docs/architecture/upstream/README.md"
UPSTREAM_LINK_EXCEPTIONS = {
    "./CODE_OF_CONDUCT.md",
    "./CONTRIBUTING.md",
    "./CONTRIBUTING.md#does-spec-kit-use-spec-kit",
    "./spec-driven.md",
}
MANIFEST = "docs/architecture/spec-kit-source-manifest.json"
DERIVED_SCHEMAS = {
    "claim-grant.schema.json": "ClaimGrant",
    "execution-event.schema.json": "ExecutionEvent",
    "job-submit.schema.json": "JobSubmit",
    "job.schema.json": "Job",
    "mock-config.schema.json": "MockConfig",
    "result-manifest.schema.json": "ResultManifest",
    "submission-manifest-v1.schema.json": "SubmissionManifestV1",
}


class ContractViolation(ValueError):
    pass


def require(condition: object, artifact: str, rule: str, detail: str) -> None:
    if not condition:
        raise ContractViolation(f"{artifact}: {rule}: {detail}")


def pointer(parts: tuple[object, ...]) -> str:
    return "".join(
        "/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts
    )


def objects(
    data: Any, parts: tuple[object, ...] = ()
) -> Iterator[tuple[str, dict[str, Any]]]:
    if isinstance(data, dict):
        yield pointer(parts), data
        for key, value in data.items():
            yield from objects(value, (*parts, key))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            yield from objects(value, (*parts, index))


def text(project: Path, artifact: str) -> str:
    try:
        return (project / artifact).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        detail = error.strerror if isinstance(error, OSError) else str(error)
        raise ContractViolation(f"{artifact}: required artifact: {detail}") from error


def json_pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def nonfinite(value: str) -> NoReturn:
    raise ValueError(f"nonfinite JSON number {value}")


class ContractLoader(yaml.SafeLoader):
    def construct_mapping(
        self, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Hashable, Any]:
        items = self.construct_pairs(node, deep=deep)
        if any(not isinstance(key, str) for key, _ in items):
            raise ValueError(f"mapping keys must be strings at {node.start_mark}")
        try:
            return {key: value for key, value in json_pairs(items).items()}
        except ValueError as error:
            raise ValueError(f"{error} at {node.start_mark}") from error


def document(project: Path, artifact: str) -> Any:
    require(
        (project / artifact).resolve().is_relative_to(project),
        artifact,
        "required artifact",
        "path leaves project",
    )
    source = text(project, artifact)
    try:
        return (
            json.loads(source, object_pairs_hook=json_pairs, parse_constant=nonfinite)
            if artifact.endswith(".json")
            else yaml.load(source, Loader=ContractLoader)
        )
    except (ValueError, yaml.YAMLError) as error:
        raise ContractViolation(f"{artifact}: document syntax: {error}") from error


def read_contracts(project: Path) -> tuple[dict[str, Any], Registry[Any]]:
    contract_dir = project / "contracts"
    paths = sorted(
        path
        for path in contract_dir.rglob("*")
        if path.suffix in {".json", ".yaml", ".yml"}
        and not path.is_relative_to(contract_dir / "examples")
    )
    for artifact in (
        "contracts/openapi.yaml",
        "contracts/schemas/schema-bundle.json",
        *(f"contracts/schemas/{name}" for name in sorted(DERIVED_SCHEMAS)),
    ):
        require(
            project / artifact in paths,
            artifact,
            "required artifact",
            "file is missing",
        )
    documents = {}
    for path in paths:
        artifact = path.relative_to(project).as_posix()
        require(
            path.resolve().is_relative_to(contract_dir),
            artifact,
            "reference",
            "path leaves contracts/",
        )
        data = document(project, artifact)
        if artifact.startswith("contracts/schemas/"):
            require(
                isinstance(data, dict) and data.get("$schema") == DRAFT,
                artifact,
                "JSON Schema",
                "/$schema must declare Draft 2020-12",
            )
            check_schema(artifact, data)
        documents[artifact] = data
    registry: Registry[Any] = (
        Registry()
        .with_resources(
            (
                (project / artifact).as_uri(),
                DRAFT202012.create_resource(data),
            )
            for artifact, data in documents.items()
        )
        .crawl()
    )
    return documents, registry


def check_references(
    project: Path, artifact: str, data: Any, registry: Registry[Any]
) -> None:
    root_uri = (project / artifact).as_uri()
    scopes: dict[str, str] = {"": root_uri}
    for location, node in objects(data):
        parents = location.split("/")
        for end in range(len(parents), 0, -1):
            parent = "/".join(parents[:end])
            if parent in scopes:
                base = scopes[parent]
                break
        identifier = node.get("$id")
        if isinstance(identifier, str):
            base = urljoin(base, identifier)
            scopes[location] = base
        for keyword in ("$ref", "$dynamicRef", "operationRef"):
            if keyword not in node:
                continue
            target = node[keyword]
            require(
                isinstance(target, str),
                artifact,
                "reference",
                f"{location}/{keyword} must be a string",
            )
            try:
                registry.resolver(base).lookup(target)
            except Unresolvable as error:
                raise ContractViolation(
                    f"{artifact}: reference: {location}/{keyword} "
                    f"cannot resolve {target!r} offline"
                ) from error


def check_openapi(project: Path, documents: dict[str, Any]) -> dict[str, Any]:
    artifact = "contracts/openapi.yaml"
    api = documents[artifact]
    require(
        isinstance(api, dict) and re.fullmatch(r"3\.1\.\d+", str(api.get("openapi"))),
        artifact,
        "OpenAPI 3.1",
        "/openapi must declare an OpenAPI 3.1 version",
    )

    def local_file(uri: str) -> Any:
        parts = urlsplit(uri)
        if parts.scheme != "file" or parts.netloc or parts.query:
            raise ContractViolation(f"{artifact}: reference: unsupported URI {uri!r}")
        target = Path(url2pathname(parts.path)).resolve()
        if not target.is_relative_to(project):
            raise ContractViolation(
                f"{artifact}: reference: target leaves project: {uri!r}"
            )
        relative = target.relative_to(project).as_posix()
        if relative not in documents:
            raise ContractViolation(
                f"{artifact}: reference: unregistered artifact {relative!r}"
            )
        return documents[relative]

    schema_path = SchemaPath.from_dict(
        api, base_uri=(project / artifact).as_uri(), handlers={"file": local_file}
    )
    try:
        OpenAPIV31SpecValidator(schema_path).validate()
    except ValidationError as error:
        location = pointer(tuple(error.absolute_path)) or "/"
        raise ContractViolation(
            f"{artifact}: OpenAPI 3.1: {location}: {error.message}"
        ) from error
    components = api.get("components", {}).get("schemas")
    require(
        isinstance(components, dict),
        artifact,
        "schema consistency",
        "/components/schemas is required",
    )
    return cast(dict[str, Any], components)


def check_schema(artifact: str, schema: Any, location: str = "") -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as error:
        location += pointer(tuple(error.absolute_path))
        raise ContractViolation(
            f"{artifact}: JSON Schema: {location or '/'}: {error.message}"
        ) from error


def check_definitions(
    artifact: str, actual: dict[str, Any], expected: dict[str, Any], location: str
) -> None:
    for name in sorted(actual.keys() | expected.keys()):
        require(
            name in actual and name in expected and actual[name] == expected[name],
            artifact,
            "schema consistency",
            f"{location}/{name} differs from the shared bundle",
        )


def validate_example(
    artifact: str,
    schema_ref: str,
    instance: Any,
    registry: Registry[Any],
    location: str = "",
) -> None:
    validator = Draft202012Validator(
        {"$ref": schema_ref},
        registry=registry,
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    )
    try:
        validator.validate(instance)
    except ValidationError as error:
        rule = "example format" if error.validator == "format" else "example schema"
        location += pointer(tuple(error.absolute_path))
        raise ContractViolation(
            f"{artifact}: {rule}: {location or '/'}: "
            f"{error.message} (schema {schema_ref.split('#', 1)[-1]})"
        ) from error


def check_examples(
    project: Path, bundle: dict[str, Any], registry: Registry[Any], api: dict[str, Any]
) -> None:
    artifact = "contracts/examples/index.json"
    index = document(project, artifact)
    require(
        isinstance(index, dict) and index,
        artifact,
        "example index",
        "expected a nonempty object",
    )
    local = {path.name for path in (project / "contracts/examples").glob("*.json")} - {
        "index.json"
    }
    require(
        local == index.keys(),
        artifact,
        "example index",
        f"missing or unindexed fixtures: {sorted(local ^ index.keys())}",
    )
    bundle_uri = (project / "contracts/schemas/schema-bundle.json").as_uri()
    api_uri = (project / "contracts/openapi.yaml").as_uri()
    derived = {title: name for name, title in DERIVED_SCHEMAS.items()}
    for name, definition in sorted(index.items()):
        require(
            isinstance(definition, str) and definition in bundle,
            artifact,
            "example index",
            f"{name}: unknown schema {definition!r}",
        )
        filename = f"contracts/examples/{name}"
        example = document(project, filename)
        validate_example(
            filename, f"{bundle_uri}#/$defs/{definition}", example, registry
        )
        validate_example(
            filename, f"{api_uri}#/components/schemas/{definition}", example, registry
        )
        if definition in derived:
            schema = (project / "contracts/schemas" / derived[definition]).as_uri()
            validate_example(filename, schema, example, registry)

    for location, node in objects(api):
        if "schema" not in node:
            continue
        if "example" in node:
            validate_example(
                "contracts/openapi.yaml",
                f"{api_uri}#{location}/schema",
                node["example"],
                registry,
                f"{location}/example",
            )
        if isinstance(node.get("examples"), dict):
            for name, example in sorted(node["examples"].items()):
                if "$ref" in example:
                    example = (
                        registry.resolver(api_uri).lookup(example["$ref"]).contents
                    )
                require(
                    "value" in example,
                    "contracts/openapi.yaml",
                    "example",
                    f"{location}/examples/{name} requires an inline value "
                    "for offline validation",
                )
                validate_example(
                    "contracts/openapi.yaml",
                    f"{api_uri}#{location}/schema",
                    example["value"],
                    registry,
                    f"{location}/examples/{name}/value",
                )


def check_lifecycle(project: Path, bundle: dict[str, Any]) -> None:
    artifact = "contracts/events.md"
    event_types = re.search(
        r"(?m)^Required types: ([A-Z_, ]+)\.", text(project, artifact)
    )
    require(
        event_types is not None,
        artifact,
        "event consistency",
        "Required types declaration is missing",
    )
    assert event_types is not None
    declared = event_types[1].split(", ")
    event_schema = bundle.get("ExecutionEvent", {})
    event_type = event_schema.get("properties", {}).get("type", {})
    enum = event_type.get("enum")
    require(
        isinstance(enum, list) and all(isinstance(name, str) for name in enum),
        artifact,
        "event consistency",
        "ExecutionEvent must declare a type enum",
    )
    drift = sorted(set(declared) ^ set(enum))
    require(
        Counter(declared) == Counter(enum),
        artifact,
        "event consistency",
        f"Required types differ from ExecutionEvent enum: {drift}",
    )

    artifact = "docs/reliability/protocol.md"
    protocol = text(project, artifact).partition("\n## State model\n")[2]
    protocol = protocol.partition("\n## ")[0]
    rows = re.findall(r"(?m)^\| ([A-Z_ /]+|absent) \| ([A-Z_]+) \| (.+) \|$", protocol)
    states = bundle.get("JobState", {}).get("enum")
    require(
        isinstance(states, list) and all(isinstance(state, str) for state in states),
        artifact,
        "lifecycle consistency",
        "JobState must declare a state enum",
    )
    edges = {
        (source, dest): condition
        for sources, dest, condition in rows
        for source in sources.split(" / ")
    }
    seen = {state for edge in edges for state in edge} - {"absent"}
    require(
        seen == set(states),
        artifact,
        "lifecycle consistency",
        f"Transition states differ from JobState: {sorted(seen ^ set(states))}",
    )
    require(
        "LEASE_RENEWED" in edges.get(("RUNNING", "RUNNING"), "")
        and "LEASE_RENEWED" in enum,
        artifact,
        "lifecycle consistency",
        "RUNNING → RUNNING must name the LEASE_RENEWED event",
    )


def normalize_openapi(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: item.replace("#/components/schemas/", "#/$defs/", 1)
            if key == "$ref"
            and isinstance(item, str)
            and item.startswith("#/components/schemas/")
            else normalize_openapi(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [normalize_openapi(item) for item in value]
    return value


def check_contracts(project: Path) -> None:
    documents, registry = read_contracts(project)
    for artifact, data in documents.items():
        check_references(project, artifact, data, registry)

    api_schemas = check_openapi(project, documents)
    for name, schema in sorted(api_schemas.items()):
        check_schema("contracts/openapi.yaml", schema, f"/components/schemas/{name}")
    bundle_path = "contracts/schemas/schema-bundle.json"
    bundle = documents[bundle_path].get("$defs")
    require(
        isinstance(bundle, dict) and bundle,
        bundle_path,
        "schema consistency",
        "/$defs is required",
    )
    check_definitions(
        "contracts/openapi.yaml",
        normalize_openapi(api_schemas),
        bundle,
        "/components/schemas",
    )
    for name, definition in sorted(DERIVED_SCHEMAS.items()):
        artifact = f"contracts/schemas/{name}"
        view = documents[artifact]
        require(
            view.get("title") == definition
            and view.get("$ref") == f"#/$defs/{definition}",
            artifact,
            "schema consistency",
            f"/title and /$ref must select {definition}",
        )
        require(
            isinstance(view.get("$defs"), dict),
            artifact,
            "schema consistency",
            "/$defs is required",
        )
        check_definitions(artifact, view["$defs"], bundle, "/$defs")
    check_examples(project, bundle, registry, documents["contracts/openapi.yaml"])
    check_lifecycle(project, bundle)


def check_links(project: Path) -> None:
    workspace = project.parent
    sources = [
        path
        for path in (workspace / "AGENTS.md", workspace / "README.md")
        if path.exists()
    ] + list(project.glob("*.md"))
    for directory in ("contracts", "docs", "specs", ".specify/memory"):
        sources.extend((project / directory).rglob("*.md"))

    @cache
    def parse(path: Path) -> list[Any]:
        return MARKDOWN.parse(path.read_text(encoding="utf-8"))

    @cache
    def anchors(path: Path) -> set[str]:
        tokens = parse(path)
        ids: set[str] = set()
        for index, token in enumerate(tokens):
            if token.type == "heading_open":
                heading = "".join(
                    part.content
                    if part.type in {"text", "code_inline", "image"}
                    else " "
                    if part.type in {"softbreak", "hardbreak"}
                    else ""
                    for part in tokens[index + 1].children or []
                )
                slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
                unique = slug
                suffix = 0
                while unique in ids:
                    suffix += 1
                    unique = f"{slug}-{suffix}"
                ids.add(unique)
            elif token.type in {"html_block", "inline"}:
                ids.update(
                    re.findall(
                        r"""<a\s[^>]*(?:id|name)=["']([^"']+)["']""", token.content
                    )
                )
        return ids

    for source in sorted(sources):
        artifact = (
            source.relative_to(project).as_posix()
            if source.is_relative_to(project)
            else f"../{source.name}"
        )
        for token in parse(source):
            for child in token.children or []:
                if child.type not in {"link_open", "image"}:
                    continue
                href = child.attrGet("href" if child.type == "link_open" else "src")
                if not isinstance(href, str):
                    continue
                link = urlsplit(href)
                if link.scheme or link.netloc:
                    continue
                if artifact == UPSTREAM_README and href in UPSTREAM_LINK_EXCEPTIONS:
                    continue
                target = (
                    (source.parent / unquote(link.path)).resolve()
                    if link.path
                    else source
                )
                location = f"line {token.map[0] + 1}" if token.map else "link"
                require(
                    target.is_relative_to(workspace) and target.exists(),
                    artifact,
                    "local link",
                    f"{location}: missing target {href!r}",
                )
                if target.suffix.lower() == ".md" and link.fragment:
                    require(
                        unquote(link.fragment) in anchors(target),
                        artifact,
                        "local link",
                        f"{location}: missing anchor in {href!r}",
                    )


REQUIREMENT = r"(?:N?FR)-M\d+-\d+"
TEST = r"TEST-M\d+-\d+"
TASK = r"T\d{3,4}"
CENTRAL_ROW = re.compile(
    rf"^\| \[({REQUIREMENT})\]\(([^)]+)\) \| \[({TEST})\]\(([^)]+)\) "
    rf"\| \[({TASK})\]\(([^)]+)\) \| (.+?) \|$",
    re.MULTILINE,
)


def check_traceability(project: Path) -> None:
    artifact = "TRACEABILITY.md"
    central: dict[str, tuple[str, ...]] = {}
    for (
        requirement,
        spec,
        test,
        quickstart,
        task,
        tasks,
        evidence,
    ) in CENTRAL_ROW.findall(text(project, artifact)):
        require(
            requirement not in central,
            artifact,
            "traceability",
            f"duplicate {requirement}",
        )
        central[requirement] = (spec, test, quickstart, task, tasks, evidence)

    seen = set()
    for spec in sorted((project / "specs").glob("[0-9]*/spec.md")):
        feature = spec.parent.relative_to(project).as_posix()
        mapping = f"{feature}/traceability.csv"
        reqs = set(
            re.findall(
                rf"(?m)^- \*\*({REQUIREMENT})\*\*:", text(project, f"{feature}/spec.md")
            )
        )
        tests = set(
            re.findall(
                rf"(?m)^### ({TEST})\b", text(project, f"{feature}/quickstart.md")
            )
        )
        task_blocks = re.split(
            rf"(?m)^- \[[ x]\] ({TASK})\b", text(project, f"{feature}/tasks.md")
        )
        tasks = {
            task: set(re.findall(rf"(?m)^  - Required test: ({TEST})\b", block))
            for task, block in zip(task_blocks[1::2], task_blocks[2::2], strict=True)
        }
        table = csv.DictReader(text(project, mapping).splitlines())
        require(
            table.fieldnames == ["requirement", "test", "task", "evidence"],
            mapping,
            "traceability",
            "invalid CSV header",
        )
        mapped_reqs, mapped_tests, mapped_tasks = set(), set(), set()
        for row in table:
            req, test, task, evidence = (row[key] for key in table.fieldnames or [])
            require(
                req in reqs
                and test in tests
                and test in tasks.get(task, ())
                and evidence,
                mapping,
                "traceability",
                f"line {table.line_num}: invalid mapping for {req}",
            )
            require(req not in seen, mapping, "traceability", f"duplicate {req}")
            expected = (
                f"{feature}/spec.md",
                test,
                f"{feature}/quickstart.md",
                task,
                f"{feature}/tasks.md",
                evidence,
            )
            require(
                central.get(req) == expected,
                mapping,
                "traceability",
                f"{req} disagrees with TRACEABILITY.md",
            )
            seen.add(req)
            mapped_reqs.add(req)
            mapped_tests.add(test)
            mapped_tasks.add(task)
        for declared, mapped in (
            (reqs, mapped_reqs),
            (tests, mapped_tests),
            (set(tasks), mapped_tasks),
        ):
            require(
                declared == mapped,
                mapping,
                "traceability",
                f"unmapped IDs: {sorted(declared - mapped)}",
            )
    require(
        seen and central.keys() == seen,
        artifact,
        "traceability",
        f"unmapped central IDs: {sorted(central.keys() - seen)}",
    )


def check_upstream(project: Path) -> None:
    manifest = document(project, MANIFEST)
    require(
        isinstance(manifest, dict),
        MANIFEST,
        "upstream integrity",
        "expected manifest object",
    )
    revision = manifest.get("commit", "")
    require(
        isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}", revision),
        MANIFEST,
        "upstream integrity",
        "expected pinned Git revision",
    )
    entries = manifest.get("files")
    require(
        isinstance(entries, list) and entries,
        MANIFEST,
        "upstream integrity",
        "missing pinned files",
    )
    seen = set()
    attributes = text(project, "../.gitattributes")
    pinned = set(
        re.findall(r"(?m)^MoleculeFlow/([^*\s]+) -text -filter -ident\b", attributes)
    )
    for entry in entries:
        require(
            isinstance(entry, dict),
            MANIFEST,
            "upstream integrity",
            "invalid file record",
        )
        name = entry.get("path")
        require(
            isinstance(name, str) and name in pinned and name not in seen,
            MANIFEST,
            "upstream integrity",
            f"unexpected or duplicate file {name!r}",
        )
        source = entry.get("source", "")
        require(
            isinstance(source, str)
            and source.startswith(
                f"https://raw.githubusercontent.com/github/spec-kit/{revision}/"
            ),
            MANIFEST,
            "upstream integrity",
            f"{name}: source is outside the pinned revision",
        )
        path = project / name
        require(
            path.resolve().is_relative_to(project) and path.is_file(),
            name,
            "upstream integrity",
            "pinned file missing or outside project",
        )
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        require(
            actual == entry.get("sha256"),
            name,
            "upstream integrity",
            f"SHA-256 mismatch: got {actual}",
        )
        seen.add(name)
    require(
        seen == pinned,
        MANIFEST,
        "upstream integrity",
        f"missing manifest entries: {sorted(pinned - seen)}",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "project", type=Path, nargs="?", default=Path(__file__).resolve().parents[1]
    )
    project: Path = parser.parse_args(argv).project.resolve()
    try:
        check_contracts(project)
        check_links(project)
        check_traceability(project)
        check_upstream(project)
    except (ContractViolation, OSError, UnicodeError) as error:
        print(error, file=sys.stderr)
        return 1
    print(
        "Passed planning contracts, local links, traceability and upstream integrity."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
