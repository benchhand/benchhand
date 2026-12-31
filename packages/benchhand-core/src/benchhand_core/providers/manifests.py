# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Reading one provider manifest file: the bytes, the TOML and the contract (spec 010, FR-001).

A manifest is read as a regular file up to a fixed cap, parsed as TOML and validated against the published
manifest schema before anything starts. A manifest that fails is a ``ManifestInvalid`` that holds each problem with
the schema path of the rule that broke, so a finding can name both. The reader opens no other file, imports nothing
and starts nothing (FR-040, FR-074). The repeat of a pinned file's name and a ``requires-python`` that isn't a
PEP 440 specifier set are checks of this module too: the schema can't state either (FR-071, bhn-yy42e).
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import ContractRefusal, ProviderManifest

from benchhand_core.config.oserror import errno_name
from benchhand_core.providers.environments.python_range import NotPep440, parse_specifiers

MANIFEST_FILE = "benchhand-provider.toml"
"""The name of a provider's manifest file, in a built-in provider's folder and in an installed package."""
MAX_MANIFEST_BYTES = 1 << 20
"""A manifest is a few KiB; a file past this is not one, and is refused unread beyond it."""
MAX_PROBLEMS = 10
"""The problems of one manifest that a refusal keeps, so a wrong file can't flood the findings."""


@dataclass(frozen=True)
class ManifestProblem:
    """One reason a manifest was refused, and the schema path of the rule that broke ('' when no schema rule did)."""

    rule: str
    schema_path: str = ""


class ManifestInvalid(Exception):
    """A manifest file that can't be used, with each problem. The message never quotes the file's content."""

    def __init__(self, problems: list[ManifestProblem]) -> None:
        super().__init__("; ".join(problem.rule for problem in problems))
        self.problems = problems
        self.sha256 = ""
        """The sha256 of the bytes that were read and refused, or '' when none were read whole (FR-066)."""


def _invalid(rule: str, schema_path: str = "") -> ManifestInvalid:
    return ManifestInvalid([ManifestProblem(rule, schema_path)])


def _read_bytes(path: Path) -> bytes:
    try:
        if not path.is_file():
            raise _invalid("isn't a regular file")
        with path.open("rb") as handle:
            raw = handle.read(MAX_MANIFEST_BYTES + 1)
    except OSError as error:
        raise _invalid(f"can't be read ({errno_name(error)})") from None
    except ValueError:  # a path the OS can't hold, such as one with a NUL; the message can quote it
        raise _invalid("can't be read (EINVAL)") from None
    if len(raw) > MAX_MANIFEST_BYTES:
        raise _invalid(f"is over {MAX_MANIFEST_BYTES} bytes")
    return raw


def _parse(raw: bytes) -> dict[str, object]:
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise _invalid("isn't valid TOML") from None


def _validate(data: dict[str, object]) -> ProviderManifest:
    try:
        return ProviderManifest.model_validate(data)
    except ContractRefusal as refusal:
        found = refusal.violations[:MAX_PROBLEMS]
        raise ManifestInvalid(
            [
                ManifestProblem(f"{violation.pointer or '/'}: {violation.message}", violation.schema_path)
                for violation in found
            ]
        ) from None


def _repeated_file_names(manifest: ProviderManifest) -> list[str]:
    files = getattr(manifest.environment, "files", None) or []
    seen: set[str] = set()
    repeated: list[str] = []
    for pinned in files:
        if pinned.name in seen and pinned.name not in repeated:
            repeated.append(pinned.name)
        seen.add(pinned.name)
    return repeated


def _unparsable_requires_python(manifest: ProviderManifest) -> str | None:
    """The rule a ``uv`` environment's ``requires-python`` breaks when it isn't a PEP 440 specifier set, as ``>=3.12``
    is: a bare selector such as ``3.12``, which uv takes, would break the intersection with the supported range
    (bhn-yy42e). The empty string is the set that every Python meets."""
    declared = getattr(manifest.environment, "requires_python", None)
    if declared is None:
        return None
    try:
        parse_specifiers(declared)
    except NotPep440:
        return (
            "/environment/requires-python: isn't a PEP 440 version specifier such as '>=3.12,<3.14'; "
            "a bare version such as '3.12' is not one (write '==3.12.*')"
        )
    return None


def read_manifest(path: Path) -> tuple[ProviderManifest, str]:
    """The validated manifest at ``path`` and the sha256 of the exact bytes that were validated, read once, or a
    ``ManifestInvalid`` that says why not, with the sha256 of the bytes it refused when it read them whole (FR-001,
    FR-066). A pinned file name that appears twice in one manifest
    refuses the manifest (FR-071, data-model.md)."""
    raw = _read_bytes(path)
    digest = hashlib.sha256(raw).hexdigest()
    try:
        manifest = _validate(_parse(raw))
        repeated = _repeated_file_names(manifest)
        if repeated:
            names = ", ".join(repeated)
            raise _invalid(f"/environment/files: the pinned file name {names} appears more than once")
        if (rule := _unparsable_requires_python(manifest)) is not None:
            raise _invalid(rule)
    except ManifestInvalid as invalid:
        invalid.sha256 = digest  # the bytes were read, so the call's report names them (FR-066)
        raise
    return manifest, digest


def load_manifest(path: Path) -> ProviderManifest:
    """The validated manifest at ``path``, or a ``ManifestInvalid`` that says why not (FR-001)."""
    return read_manifest(path)[0]
