# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A version's derived documents: the entity documents, the ``[build.inputs]`` hashes, the part revisions and the
manifest, ``benchhand.version/2`` (design-v8.7 §§2, 3; contracts ``store/entities`` and ``store/manifest``; bead
bhn-gp6tx.5).

:func:`derive_version` hashes only once :func:`~benchhand_core.project.entities.derive_entities` has found the
capture representable. A part's revision is the sha256 of the RFC 8785 bytes of ``{files, inputs}``: every captured
file under ``parts/<PN>/`` and ``lib/``, and every ``[build.inputs]`` file the part binds, each by its sha256. A
``[build.inputs]`` entry whose file can't be hashed is unrepresentable: the manifest can't bind the version to it."""

from __future__ import annotations

import platform
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    Parser,
    PartRevision,
    VersionInput,
    VersionManifest,
)
from pydantic import JsonValue

from benchhand_core.middleware.digest import canonical_json, canonical_sha256
from benchhand_core.project.entities import KINDS, Entities, Unrepresentable, derive_entities
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.toml import SAVE_INVALID
from benchhand_core.record.finding import error
from benchhand_core.storage.inside import NotRegularFileError, PathOutsideRootError, inside, sha256_regular

VERSION_DIR = ".benchhand/version"
ENTITIES_DIR = f"{VERSION_DIR}/entities"
MANIFEST_FILE = f"{VERSION_DIR}/manifest.json"
MANIFEST_FORMAT = "benchhand.version/2"
LIB_DIR = "lib"


@dataclass(frozen=True)
class DerivedVersion:
    """What a capture derives to before the save names it. ``documents`` holds each entity document's RFC 8785 bytes
    by its path in the version tree; ``findings`` are the contract failures the save records."""

    entities: Entities
    documents: dict[str, bytes]
    parser: Parser
    inputs: dict[str, VersionInput]
    parts: dict[str, PartRevision]

    @property
    def findings(self) -> tuple[Finding, ...]:
        return self.entities.findings


def toml_parser() -> Parser:
    """The TOML parser this host reads source with: ``tomllib``, which is versioned with the interpreter."""
    return Parser(name="tomllib", version=platform.python_version())


def derive_version(root: Path, sources: Collection[str]) -> DerivedVersion | Unrepresentable:
    """The derived documents of the capture ``sources``, project-relative paths of files below ``root``."""
    entities = derive_entities(root, sources)
    if isinstance(entities, Unrepresentable):
        return entities
    hashes = _Hashes(root)
    inputs = _inputs(entities.settings, hashes)
    parts = {pn: _revision(pn, entities, sources, inputs, hashes) for pn in entities.parts}
    if hashes.refusals:
        return Unrepresentable(tuple(hashes.refusals))
    documents = {f"{ENTITIES_DIR}/{kind}.json": canonical_json(entities.kinds[kind]) for kind in KINDS}
    return DerivedVersion(entities, documents, toml_parser(), inputs, parts)


def version_manifest(
    derived: DerivedVersion,
    *,
    project_id: str,
    version: str,
    previous: LineEdge | None = None,
    merged: LineEdge | None = None,
) -> VersionManifest:
    """The manifest of ``derived`` saved as ``version`` of the project ``project_id``."""
    return VersionManifest(
        format=MANIFEST_FORMAT,
        project_id=project_id,
        version=version,
        previous=previous,
        merged=merged,
        parser=derived.parser,
        inputs=derived.inputs,
        parts=derived.parts,
    )


def manifest_bytes(manifest: VersionManifest) -> bytes:
    """``manifest`` as the RFC 8785 bytes of ``manifest.json``."""
    return canonical_json(manifest.model_dump(mode="json", exclude_none=True))


class _Hashes:
    """The sha256 of each project file, hashed once, and the finding of each that can't be."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.refusals: list[Finding] = []
        self._known: dict[str, str | None] = {}

    def of(self, relative: str) -> str | None:
        if relative not in self._known:
            self._known[relative] = self._hash(relative)
        return self._known[relative]

    def _hash(self, relative: str) -> str | None:
        try:
            return sha256_regular(inside(self.root, relative))
        except PathOutsideRootError:
            self._refuse("record.path_refused", relative, f"{relative} resolves outside the project folder")
        except FileNotFoundError:
            self._refuse("record.missing", relative, f"{relative} doesn't exist")
        except NotRegularFileError:
            self._refuse("record.path_refused", relative, f"{relative} isn't a regular file")
        except OSError as refusal:
            self._refuse(
                "record.unreadable", relative, f"{relative} can't be read: {refusal.strerror or 'refused'}"
            )
        return None

    def _refuse(self, code: str, relative: str, message: str) -> None:
        self.refusals.append(error(code, relative, f"{message}, so it can't be hashed for the version"))


def _inputs(settings: dict[str, Any], hashes: _Hashes) -> dict[str, VersionInput]:
    """Each ``[build.inputs]`` entry with its file's sha256. An entry that names no path is refused."""
    build = settings.get("build")
    entries = build.get("inputs", {}) if isinstance(build, dict) else {}
    if not isinstance(entries, dict):
        message = f"build.inputs in {CONFIG_FILE} isn't a table, so its files can't be hashed"
        hashes.refusals.append(error(SAVE_INVALID, CONFIG_FILE, message))
        return {}
    inputs: dict[str, VersionInput] = {}
    for name, path in entries.items():
        if not isinstance(path, str):
            message = f"build.inputs.{name} in {CONFIG_FILE} names no path, so its file can't be hashed"
            hashes.refusals.append(error(SAVE_INVALID, CONFIG_FILE, message, subject=name))
            continue
        digest = hashes.of(path)
        if digest is not None:
            inputs[name] = VersionInput(path=path, sha256=digest)
    return inputs


def _revision(
    pn: str, entities: Entities, sources: Collection[str], inputs: dict[str, VersionInput], hashes: _Hashes
) -> PartRevision:
    folder = f"parts/{pn}/"
    files: dict[str, JsonValue] = {
        path: digest
        for path in sorted(sources)
        if path.startswith((folder, f"{LIB_DIR}/")) and (digest := hashes.of(path)) is not None
    }
    bound: dict[str, JsonValue] = {
        name: inputs[name].sha256
        for key, name in entities.kinds["inputs"].items()
        if key.startswith(f"{pn}/") and isinstance(name, str) and name in inputs
    }
    revision = canonical_sha256({"files": files, "inputs": bound})
    return PartRevision.model_validate({"revision": revision, "files": files, "inputs": bound})
