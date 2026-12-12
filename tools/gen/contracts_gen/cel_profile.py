# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each rule scope's environment profile manifest and its cel-go env YAML (ADR-0020, "The environment profile
manifest"; spec 002 FR-006 to FR-009; research R5).

``write_profiles`` takes the scopes and the shared ``profile`` settings of one validated read of the scope file
(``cel_scopes.load_scope_file``) and the folder ``cel_proto.write_descriptor_sets`` wrote, and writes
beside each ``<scope>.binpb``:

- ``<scope>.profile.json``: the ``Cel.Profile.EnvironmentProfile`` manifest, holding the descriptor set's file
  name and the SHA-256 of its exact bytes, each variable with its CEL type (``cel_scopes.declared_variables``),
  and the extensions, options, checkers of record and container of the scope file. It is JSON with two-space
  indents, keys in the contract's order, and a final newline. The profile digest is taken over its RFC 8785
  bytes, not these (FR-009);
- ``<scope>.env.yaml``: the same environment as a ``common/env.Config`` of the cel-go that
  ``checkers_of_record`` pins (``cel.dev/cel-go`` v0.33.4), for tools that read that format. No engine in
  benchhand reads it (ADR-0020). The descriptor set isn't part of that format, so a tool loads
  ``<scope>.binpb`` itself. Each value is a JSON string, which is a YAML double-quoted scalar, so no name reads
  as another YAML type. The mapping:

  ===========================================  ==================================================
  manifest                                     env config
  ===========================================  ==================================================
  ``name``                                     ``name``
  ``container``                                ``container``, left out when empty
  ``extensions``                               ``extensions``, each ``name`` and ``version``, the
                                               version a string as cel-go declares it
  ``variables``                                ``variables``, each ``name`` and ``type_name``
  ``cross_type_numeric_comparisons``           ``features``: ``cel.feature.cross_type_numeric_comparisons``
                                               with ``enabled`` set to the option
  ``homogeneous_aggregate_literals``           ``validators``: ``cel.validator.homogeneous_literals``
                                               when the option is true; nothing when it is false
  ===========================================  ==================================================

Before anything is written, every manifest passes ``benchhand_core.cel.profile.profile_canonical_json``, the
encoder the digest uses, so the generator refuses a manifest with a float, a non-ASCII string or an integer
beyond ±(2^53 - 1) with ``cel.profile.not_canonical`` (FR-009), as the host would. A manifest larger than
``MAX_ARTIFACT_BYTES``, the fixed bound the host and the cel-go tool read it with (FR-048), is refused with
``cel.limit.exceeded``. Either refusal writes no manifest and no env YAML.

``write_declarations`` writes ``<scope>.declaration.json`` beside them: the scope's ``Cel.Scope.ScopeDeclaration``
from the same read of the scope file, with each variable's schema ``$id`` and pointer and the scope's omissions, in
the contract's key order. ``CelHost`` validates each activation by it (``profile.read_scope_declaration``; FR-027),
so no caller supplies one. It is no part of the manifest, so no profile digest depends on it. One larger than
``MAX_ARTIFACT_BYTES`` is refused with ``cel.limit.exceeded``, and then no declaration is written.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts.finding import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.cel.limits import MAX_ARTIFACT_BYTES
from benchhand_core.cel.profile import DECLARATION_SUFFIX, ProfileRefused, profile_canonical_json

from .cel_proto import DESCRIPTOR_SET_SUFFIX
from .cel_scopes import LIMIT_EXCEEDED, ScopeFileRefused, TypedScope, declared_variables
from .sources import GENERATED_NOTICE

MANIFEST_VERSION = 1
PROFILE_SUFFIX = ".profile.json"
ENV_SUFFIX = ".env.yaml"
MANIFEST_DIR = "benchhand_contracts/cel"
"""The folder a manifest's findings name it by: its place in the installed package."""
CROSS_TYPE_FEATURE = "cel.feature.cross_type_numeric_comparisons"
HOMOGENEOUS_VALIDATOR = "cel.validator.homogeneous_literals"

_LIMIT_ACTION = (
    "Declare fewer variables in the scope in contracts/cel/scopes.yaml until its manifest fits, then run "
    "`just contracts`."
)


def manifest_path(scope_name: str) -> str:
    """The path a finding names a scope's manifest by, such as ``benchhand_contracts/cel/flow.gate.profile.json``."""
    return f"{MANIFEST_DIR}/{scope_name}{PROFILE_SUFFIX}"


def declaration_path(scope_name: str) -> str:
    """The path a finding names a scope's packaged declaration by, such as
    ``benchhand_contracts/cel/flow.gate.declaration.json``."""
    return f"{MANIFEST_DIR}/{scope_name}{DECLARATION_SUFFIX}"


# --- the entry point ---------------------------------------------------------------------------------------


def write_profiles(
    scopes: Sequence[TypedScope],
    settings: Mapping[str, Any],
    out_dir: Path,
    *,
    max_artifact_bytes: int = MAX_ARTIFACT_BYTES,
) -> None:
    """Write each scope's manifest and env YAML into ``out_dir``, which holds its descriptor set. ``settings``
    is the scope file's ``profile``. A refused manifest raises ``ScopeFileRefused`` with every finding, and then
    the function writes nothing."""
    outputs: list[tuple[TypedScope, str, str]] = []
    findings: list[Finding] = []
    for scope in scopes:
        descriptor_set = (out_dir / f"{scope.name}{DESCRIPTOR_SET_SUFFIX}").read_bytes()
        manifest = profile_manifest(scope, settings, descriptor_set)
        text = manifest_text(manifest)
        refusal = _refusal(scope.name, manifest, len(text.encode("utf-8")), max_artifact_bytes)
        if refusal is not None:
            findings.append(refusal)
            continue
        outputs.append((scope, text, env_yaml(manifest)))
    if findings:
        raise ScopeFileRefused(findings)
    for scope, text, env in outputs:
        (out_dir / f"{scope.name}{PROFILE_SUFFIX}").write_text(text, encoding="utf-8", newline="\n")
        (out_dir / f"{scope.name}{ENV_SUFFIX}").write_text(env, encoding="utf-8", newline="\n")


def _refusal(scope_name: str, manifest: dict[str, Any], size: int, bound: int) -> Finding | None:
    path = manifest_path(scope_name)
    try:
        profile_canonical_json(manifest, path)
    except ProfileRefused as refused:
        return refused.finding
    if size > bound:
        return Finding(
            code=LIMIT_EXCEEDED,
            severity=Severity.error,
            path=path,
            message=f"the manifest of scope {scope_name} is {size} bytes, past the fixed artifact bound ({bound})",
            action=_LIMIT_ACTION,
        )
    return None


# --- the manifest ------------------------------------------------------------------------------------------


def profile_manifest(scope: TypedScope, settings: Mapping[str, Any], descriptor_set: bytes) -> dict[str, Any]:
    """The manifest of ``scope``, whose descriptor set is the bytes ``descriptor_set``, in the contract's key
    order. It shares no object with ``settings``."""
    return {
        "manifest_version": MANIFEST_VERSION,
        "name": scope.name,
        "descriptor_set": {
            "file": f"{scope.name}{DESCRIPTOR_SET_SUFFIX}",
            "sha256": hashlib.sha256(descriptor_set).hexdigest(),
        },
        "variables": declared_variables(scope),
        "extensions": [{"name": e["name"], "version": e["version"]} for e in settings["extensions"]],
        "options": {
            "cross_type_numeric_comparisons": settings["options"]["cross_type_numeric_comparisons"],
            "homogeneous_aggregate_literals": settings["options"]["homogeneous_aggregate_literals"],
        },
        "checkers_of_record": [dict(checker) for checker in settings["checkers_of_record"]],
        "container": settings["container"],
    }


def manifest_text(manifest: Mapping[str, Any]) -> str:
    return json.dumps(manifest, indent=2) + "\n"


# --- the packaged declaration ------------------------------------------------------------------------------


def write_declarations(
    declarations: Sequence[Mapping[str, Any]],
    out_dir: Path,
    *,
    max_artifact_bytes: int = MAX_ARTIFACT_BYTES,
) -> None:
    """Write each of ``declarations``, the scope file's ``scopes`` entries, as ``<scope>.declaration.json`` into
    ``out_dir``. A declaration past ``max_artifact_bytes`` raises ``ScopeFileRefused`` with every finding, and
    then the function writes nothing."""
    outputs: list[tuple[str, str]] = []
    findings: list[Finding] = []
    for declaration in declarations:
        name = declaration["name"]
        text = manifest_text(scope_declaration(declaration))
        size = len(text.encode("utf-8"))
        if size > max_artifact_bytes:
            findings.append(
                Finding(
                    code=LIMIT_EXCEEDED,
                    severity=Severity.error,
                    path=declaration_path(name),
                    message=(
                        f"the declaration of scope {name} is {size} bytes, past the fixed artifact bound "
                        f"({max_artifact_bytes})"
                    ),
                    action=_LIMIT_ACTION,
                )
            )
            continue
        outputs.append((name, text))
    if findings:
        raise ScopeFileRefused(findings)
    for name, text in outputs:
        (out_dir / f"{name}{DECLARATION_SUFFIX}").write_text(text, encoding="utf-8", newline="\n")


def scope_declaration(declaration: Mapping[str, Any]) -> dict[str, Any]:
    """The ``Cel.Scope.ScopeDeclaration`` of one scope file entry, in the contract's key order. It shares no
    object with ``declaration``."""
    return {
        "name": declaration["name"],
        "slot": declaration["slot"],
        "variables": [
            {"name": v["name"], "schema": v["schema"], "pointer": v["pointer"]}
            for v in declaration["variables"]
        ],
        "omit": [{"variable": o["variable"], "path": o["path"]} for o in declaration["omit"]],
    }


# --- the cel-go env YAML -----------------------------------------------------------------------------------


def env_yaml(manifest: Mapping[str, Any]) -> str:
    """The cel-go ``common/env.Config`` of ``manifest``, by the table of the module docstring."""
    name = manifest["name"]
    lines = [
        f"# {GENERATED_NOTICE}",
        f"# The cel-go env config of rule scope {name}. Its message types are in {manifest['descriptor_set']['file']}.",
        f"name: {_scalar(name)}",
    ]
    if manifest["container"]:
        lines.append(f"container: {_scalar(manifest['container'])}")
    lines += _entries(
        "extensions", [(e["name"], str(e["version"])) for e in manifest["extensions"]], "version"
    )
    lines += _entries("variables", [(v["name"], v["type"]) for v in manifest["variables"]], "type_name")
    options = manifest["options"]
    lines += [
        "features:",
        f"  - name: {_scalar(CROSS_TYPE_FEATURE)}",
        f"    enabled: {'true' if options['cross_type_numeric_comparisons'] else 'false'}",
    ]
    if options["homogeneous_aggregate_literals"]:
        lines += ["validators:", f"  - name: {_scalar(HOMOGENEOUS_VALIDATOR)}"]
    return "\n".join(lines) + "\n"


def _entries(key: str, pairs: list[tuple[str, str]], second: str) -> list[str]:
    """A YAML list ``key`` of ``{name, <second>}`` mappings, or no line when ``pairs`` is empty, as cel-go
    leaves an empty list out."""
    if not pairs:
        return []
    lines = [f"{key}:"]
    for first, value in pairs:
        lines += [f"  - name: {_scalar(first)}", f"    {second}: {_scalar(value)}"]
    return lines


def _scalar(value: str) -> str:
    """``value`` as a JSON string, which YAML reads as a double-quoted string whatever its text."""
    return json.dumps(value)
