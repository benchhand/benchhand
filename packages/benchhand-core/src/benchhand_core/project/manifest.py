# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A version's derived documents and its manifest, ``benchhand.version/2`` (design-v8.7 §§2, 3; design-v4 §§2, 3;
contracts ``store/entities`` and ``store/manifest``; bead bhn-gp6tx.5).

:func:`derive_version` reads only the capture, the captured bytes by project-relative path, and hashes only once
:func:`~benchhand_core.project.entities.derive_entities` has found it representable. It gives what the source
alone decides: the entity documents, the sha256 of every captured file and every ``[build.inputs]`` file, each
part's source hash, and ``entities_sha256``. A ``[build.inputs]`` entry whose file the capture doesn't hold is
unrepresentable: the manifest can't bind the version to it. So is one the capture holds as a link: its blob is the
link's target text, not the bytes a build stages, so it is ``save.input_outside``. A link that is no input is
source like any other file.

A part's source hash is the sha256 of the RFC 8785 bytes of ``{files, inputs}``: every captured file under
``parts/<PN>/`` and ``lib/``, and every ``[build.inputs]`` file the part binds, each by its sha256. Its revision
comes from the previous version on the line: ``A`` for a part previous doesn't hold, previous's letter while the
hash is unchanged, and the next letter when it changed (``Z`` gives ``AA``).

:func:`version_manifest` adds what the save decides, :class:`SaveFacts`: the machine snapshots' hashes (M2.5), the
bump (M2.6), and the version, line, message, author and time (M2.8)."""

from __future__ import annotations

import hashlib
import platform
from collections.abc import Container, Mapping
from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    ManifestAuthor,
    ManifestBump,
    Parser,
    PartRevision,
    VersionInput,
    VersionManifest,
)
from pydantic import JsonValue

from benchhand_core.middleware.digest import canonical_json, canonical_sha256
from benchhand_core.project.entities import Entities, Unrepresentable, derive_entities
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.toml import SAVE_INVALID
from benchhand_core.record.finding import error

VERSION_DIR = ".benchhand/version"
ENTITIES_DIR = f"{VERSION_DIR}/entities"
MANIFEST_FILE = f"{VERSION_DIR}/manifest.json"
MANIFEST_FORMAT = "benchhand.version/2"
LIB_DIR = "lib"
FIRST_REV = "A"


@dataclass(frozen=True)
class DerivedVersion:
    """What a capture derives to before the save names it. ``documents`` holds each entity document's RFC 8785
    bytes by its path in the version tree; ``part_sources`` each part's source hash, by PN; ``findings`` are the
    contract failures the save records."""

    entities: Entities
    documents: dict[str, bytes]
    parser: Parser
    source: dict[str, str]
    inputs: dict[str, VersionInput]
    part_sources: dict[str, str]
    entities_sha256: str

    @property
    def findings(self) -> tuple[Finding, ...]:
        return self.entities.findings


@dataclass(frozen=True)
class PreviousVersion:
    """The version a new one follows on its line: its line edge and its manifest's parts."""

    edge: LineEdge
    parts: Mapping[str, PartRevision]


@dataclass(frozen=True)
class SaveFacts:
    """What the save decides about a version: everything in its manifest the source doesn't. ``bump`` is there
    exactly when ``previous`` is, and ``merged`` needs ``previous``."""

    project_id: str
    project: str
    version: str
    line: str
    message: str
    author: ManifestAuthor
    created_at: str
    machines: Mapping[str, str] = field(default_factory=dict)
    previous: PreviousVersion | None = None
    merged: LineEdge | None = None
    bump: ManifestBump | None = None


def toml_parser() -> Parser:
    """The TOML parser this host reads source with: ``tomllib``, which is versioned with the interpreter."""
    return Parser(name="tomllib", version=platform.python_version())


def derive_version(
    capture: Mapping[str, bytes], links: frozenset[str] = frozenset()
) -> DerivedVersion | Unrepresentable:
    """The derived documents of ``capture``, each captured project-relative path with its bytes; ``links`` names
    the paths of it that the capture holds as links."""
    entities = derive_entities(capture)
    if isinstance(entities, Unrepresentable):
        return entities
    refusals: list[Finding] = []
    entries = _input_paths(entities.settings, capture, links, refusals)
    if refusals:
        return Unrepresentable(tuple(refusals))
    source = {path: hashlib.sha256(capture[path]).hexdigest() for path in sorted(capture)}
    inputs = {name: VersionInput(path=path, sha256=source[path]) for name, path in entries.items()}
    parts = {pn: _source_sha256(pn, entities, source, inputs) for pn in entities.parts}
    documents = entity_documents(entities)
    digests: dict[str, JsonValue] = {
        path.removeprefix(f"{ENTITIES_DIR}/"): hashlib.sha256(data).hexdigest()
        for path, data in documents.items()
    }
    return DerivedVersion(
        entities,
        documents,
        toml_parser(),
        source,
        inputs,
        parts,
        canonical_sha256(digests),
    )


def input_refusals(
    entities: Entities, held: Container[str], links: frozenset[str] = frozenset()
) -> tuple[Finding, ...]:
    """The refusals :func:`derive_version` gives for the ``[build.inputs]`` of ``entities``' ``benchhand.toml``, over
    ``held``, the paths a capture holds, and ``links``, those it holds as links; empty when every input is a file the
    capture holds. A read of the live project that keeps no input's bytes checks its inputs as a save does."""
    refusals: list[Finding] = []
    _input_paths(entities.settings, held, links, refusals)
    return tuple(refusals)


def entity_documents(entities: Entities) -> dict[str, bytes]:
    """Each entity document's RFC 8785 bytes, by its path in the version tree."""
    return {
        f"{ENTITIES_DIR}/{path}": canonical_json(entity.document)
        for path, entity in entities.entities.items()
    }


def next_rev(rev: str) -> str:
    """The revision letter after ``rev``: ``A`` to ``Z``, then ``AA``, ``AB`` … ``AZ``, ``BA`` … ``ZZ``, ``AAA``."""
    letters = list(rev)
    for index in range(len(letters) - 1, -1, -1):
        if letters[index] != "Z":
            letters[index] = chr(ord(letters[index]) + 1)
            return "".join(letters)
        letters[index] = FIRST_REV
    return FIRST_REV + "".join(letters)


def part_revisions(
    part_sources: Mapping[str, str], previous: Mapping[str, PartRevision] | None
) -> dict[str, PartRevision]:
    """Each part's revision against ``previous``'s parts: ``A`` for a part they don't hold, their letter when the
    source hash matches, and the next letter when it doesn't."""
    known = previous or {}
    revisions: dict[str, PartRevision] = {}
    for pn, digest in part_sources.items():
        before = known.get(pn)
        if before is None:
            rev = FIRST_REV
        elif before.source_sha256 == digest:
            rev = before.rev
        else:
            rev = next_rev(before.rev)
        revisions[pn] = PartRevision(source_sha256=digest, rev=rev)
    return revisions


def version_manifest(derived: DerivedVersion, save: SaveFacts) -> VersionManifest:
    """The manifest of ``derived`` saved as ``save`` says."""
    previous = save.previous
    if (previous is None) != (save.bump is None) or (save.merged is not None and previous is None):
        raise ValueError("a version's bump and merged edge need its previous, and previous needs a bump")
    return VersionManifest(
        format=MANIFEST_FORMAT,
        version=save.version,
        line=save.line,
        previous=None if previous is None else previous.edge,
        merged=save.merged,
        bump=save.bump,
        message=save.message,
        author=save.author,
        created_at=save.created_at,
        project=save.project,
        project_id=save.project_id,
        parser=derived.parser,
        source=derived.source,
        inputs=derived.inputs,
        parts=part_revisions(derived.part_sources, None if previous is None else previous.parts),
        machines=dict(save.machines),
        entities_sha256=derived.entities_sha256,
    )


def manifest_bytes(manifest: VersionManifest) -> bytes:
    """``manifest`` as the RFC 8785 bytes of ``manifest.json``."""
    return canonical_json(manifest.model_dump(mode="json", by_alias=True, exclude_none=True))


def _input_paths(
    settings: dict[str, Any], capture: Container[str], links: frozenset[str], refusals: list[Finding]
) -> dict[str, str]:
    """Each ``[build.inputs]`` entry's captured path, by input name. An entry that names no path, a path out of the
    project, a link, or a file the capture doesn't hold is refused."""
    build = settings.get("build")
    entries = build.get("inputs", {}) if isinstance(build, dict) else {}
    if not isinstance(entries, dict):
        message = f"build.inputs in {CONFIG_FILE} isn't a table, so its files can't be hashed"
        refusals.append(error(SAVE_INVALID, CONFIG_FILE, message))
        return {}
    paths: dict[str, str] = {}
    for name, path in entries.items():
        refusal = _input_refusal(name, path, capture, links)
        if refusal is None:
            paths[name] = path
        else:
            refusals.append(refusal)
    return paths


def _input_refusal(name: str, path: Any, capture: Container[str], links: frozenset[str]) -> Finding | None:
    if not isinstance(path, str):
        message = f"build.inputs.{name} in {CONFIG_FILE} names no path, so its file can't be hashed"
        return error(SAVE_INVALID, CONFIG_FILE, message, subject=name)
    if path.startswith("/") or ".." in path.split("/"):
        message = f"build.inputs.{name} in {CONFIG_FILE} names {path}, which isn't inside the project folder"
        return error("save.input_outside", CONFIG_FILE, message, subject=name)
    if path in links:
        message = (
            f"build.inputs.{name} in {CONFIG_FILE} names {path}, which is a link, so a build wouldn't stage the bytes "
            "it points to; put the file itself in the project folder"
        )
        return error("save.input_outside", CONFIG_FILE, message, subject=name)
    if path not in capture:
        message = f"build.inputs.{name} names {path}, which the save didn't capture, so it can't be hashed"
        return error("record.missing", CONFIG_FILE, message, subject=name)
    return None


def _source_sha256(
    pn: str, entities: Entities, source: dict[str, str], inputs: dict[str, VersionInput]
) -> str:
    """The sha256 of the RFC 8785 bytes of the part's ``{files, inputs}``."""
    folder = f"parts/{pn}/"
    files: dict[str, JsonValue] = {
        path: digest for path, digest in source.items() if path.startswith((folder, f"{LIB_DIR}/"))
    }
    bindings = entities.of_kind("input")
    named = [binding["input"] for key, binding in bindings.items() if key.startswith(f"{pn}/")]
    bound: dict[str, JsonValue] = {
        name: inputs[name].sha256 for name in named if isinstance(name, str) and name in inputs
    }
    return canonical_sha256({"files": files, "inputs": bound})
