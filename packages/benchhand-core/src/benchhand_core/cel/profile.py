# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The profile digest (spec 002, FR-009; ADR-0020, "The JCS digest"): the SHA-256 of an environment profile
manifest's RFC 8785 bytes. The generator and the host both take it from here, through spec 011's
``middleware.digest`` encoder, and the committed vector under ``tests/fixtures/cel/jcs-vector/`` fixes its output.

A manifest must stay inside the subset whose canonical bytes every adapter writes alike: plain JSON values only
(``dict``, ``list``, ``str``, ``int``, ``bool`` and ``None``, never a subclass), no float, no string or object key
that isn't ASCII, and no integer beyond ±(2^53 - 1). One outside it is refused with ``cel.profile.not_canonical``.
A manifest nested deeper than its bound is refused with ``cel.limit.exceeded`` (FR-048). Both refusals come from
one iterative scan, before the recursive encoder sees the manifest.

``read_scope_profile`` reads a scope's packaged manifest and descriptor set and verifies them before the host
builds any environment (FR-023, FR-038): the descriptor set's bytes must match the manifest's SHA-256, and every
extension version and checker option must be one the host's engine can set. ``read_scope_declaration`` reads the
scope's packaged declaration the same way, so the schema node of each variable comes from the package, never from
a caller (FR-027).

Input is plain JSON values as produced by ``json.loads``. Objects with hostile ``__eq__``, metaclasses or
overridden dunders beyond these type checks are outside the threat model (single-user, spec 003 FR-063)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from types import MappingProxyType
from typing import IO

from benchhand_contracts.models.cel.profile_schema import (
    BenchhandCelEnvironmentProfileManifestProvisional as EnvironmentProfile,
)
from benchhand_contracts.models.cel.scope_schema import ScopeDeclaration
from benchhand_contracts.validation import json_pointer, violations
from pydantic import JsonValue

from benchhand_core.cel.findings import (
    DESCRIPTOR_SET_MISMATCH,
    EXTENSION_UNSUPPORTED,
    LIMIT_EXCEEDED,
    NOT_CANONICAL,
    OPTION_UNSUPPORTED,
    PROFILE_INVALID,
    packaged_file,
    profile_finding,
)
from benchhand_core.cel.limits import MAX_ARTIFACT_BYTES, MAX_JSON_DEPTH
from benchhand_core.middleware.digest import canonical_json, canonical_sha256
from benchhand_core.middleware.parse import nests_deeper_than
from benchhand_core.record.finding import Finding, error

PROFILE_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/cel/profile.schema.json"
MAX_PROFILE_INTEGER = 2**53 - 1
"""The largest magnitude of an integer in a manifest: I-JSON's safe range, which RFC 8785 (Appendix B, note 1)
recommends and ``middleware.digest`` enforces. 2^53 itself is refused, since a double can't tell it from
2^53 + 1."""

_PLAIN_TYPES = (dict, list, str, int, bool, type(None))
"""The exact types of a manifest value. A subclass could override ``isascii``, ``__abs__`` or ``__int__``, so the
scan and the encoder would read different values. Each is matched by identity, never by ``==``, which a
metaclass could override."""


def _is_plain(value: object) -> bool:
    return any(type(value) is plain for plain in _PLAIN_TYPES)


def _is_container(value: object) -> bool:
    return type(value) is dict or type(value) is list


class ProfileRefused(ValueError):
    """A manifest the digest refuses. ``finding`` is ``cel.profile.not_canonical``, which places the first value
    outside the FR-009 subset by its JSON pointer, or ``cel.limit.exceeded``, which names only the depth
    bound. Neither quotes a value of the manifest."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding.model_copy(deep=True)


def profile_canonical_json(manifest: JsonValue, path: str, max_json_depth: int = MAX_JSON_DEPTH) -> bytes:
    """The RFC 8785 bytes of the environment profile manifest ``manifest``, with no trailing newline. ``path``
    is the manifest's file, which a refusal names. Raises ``ProfileRefused`` for a manifest outside the FR-009
    subset or nested deeper than ``max_json_depth``, and ``ValueError`` for a bound that isn't an int of at least
    1."""
    _refuse(manifest, path, max_json_depth)
    return canonical_json(manifest)


def profile_digest(manifest: JsonValue, path: str, max_json_depth: int = MAX_JSON_DEPTH) -> str:
    """The profile digest of ``manifest``: the SHA-256 of its RFC 8785 bytes, as 64 lowercase hex digits.
    Raises as ``profile_canonical_json`` does."""
    _refuse(manifest, path, max_json_depth)
    return canonical_sha256(manifest)


@dataclass(frozen=True)
class _Member:
    """A value met on the scan: its path, whether it is an object member and under which key, and its nesting
    level, counted in containers. A key that isn't a string is None in ``parts``, which ends the pointer at its
    object: a pointer would read an integer key as an array index."""

    parts: tuple[str | int | None, ...]
    has_key: bool
    key: object
    value: object
    depth: int


@dataclass(frozen=True)
class _Outside:
    """The first value outside the subset: its pointer and what it is, in fixed text."""

    pointer: str
    reason: str


_TOO_DEEP = _Outside("", "a nesting deeper than its bound")
"""The scan's result for a manifest past the depth bound, which ``_refuse`` reports as ``cel.limit.exceeded``."""


def _refuse(manifest: JsonValue, path: str, max_json_depth: int) -> None:
    if type(max_json_depth) is not int or max_json_depth < 1:
        raise ValueError("max_json_depth must be an int of at least 1")
    found = _first_refusal(manifest, max_json_depth)
    if found is None:
        return
    if found is _TOO_DEEP:
        message = (
            f"The profile manifest is nested deeper than {max_json_depth} levels, the fixed bound "
            "MAX_JSON_DEPTH (FR-048)."
        )
        raise ProfileRefused(error(LIMIT_EXCEEDED, path, message))
    message = (
        f"The profile manifest holds {found.reason}. Its canonical JSON (RFC 8785) may hold only plain JSON "
        "values, ASCII strings and integers no larger in magnitude than 2^53 - 1, so that every adapter writes "
        "the same bytes (FR-009)."
    )
    raise ProfileRefused(error(NOT_CANONICAL, path, message, pointer=found.pointer))


def _first_refusal(manifest: JsonValue, max_json_depth: int) -> _Outside | None:
    """The first refusal in document order: each member's key, then its value, then the members below it. The
    scan keeps its own stack and stops at the depth bound, so no depth can exhaust Python's stack."""
    stack = [_Member((), False, None, manifest, 0)]
    while stack:
        member = stack.pop()
        outside = _key_outside_subset(member) or _value_outside_subset(member)
        if outside is not None:
            return outside
        if _is_container(member.value):
            if member.depth + 1 > max_json_depth:
                return _TOO_DEEP
            stack.extend(reversed(_children(member)))
    return None


def _children(member: _Member) -> list[_Member]:
    depth = member.depth + 1
    value = member.value
    if type(value) is dict:
        return [
            _Member((*member.parts, _segment(key)), True, key, child, depth) for key, child in value.items()
        ]
    if type(value) is list:
        return [
            _Member((*member.parts, index), False, None, child, depth) for index, child in enumerate(value)
        ]
    return []


def _segment(key: object) -> str | None:
    """``key`` as a pointer segment, exactly as the manifest spells it. A key that isn't a string is None, which
    ends the pointer at the object that holds it (``json_pointer``); no member name is made up."""
    return key if type(key) is str else None


def _key_outside_subset(member: _Member) -> _Outside | None:
    """An object key that isn't a plain ASCII string."""
    key = member.key
    if not member.has_key:
        return None
    if type(key) is not str:
        return _Outside(_pointer(member), "an object key that isn't a string")
    if not str.isascii(key):
        return _Outside(_pointer(member), "an object key that isn't ASCII")
    return None


def _value_outside_subset(member: _Member) -> _Outside | None:
    value = member.value
    if type(value) is float:
        return _Outside(_pointer(member), "a number that isn't an integer")
    if not _is_plain(value):
        return _Outside(_pointer(member), "a value that isn't a plain JSON value")
    if type(value) is int and not -MAX_PROFILE_INTEGER <= value <= MAX_PROFILE_INTEGER:
        return _Outside(_pointer(member), "an integer larger in magnitude than 2^53 - 1")
    if type(value) is str and not str.isascii(value):
        return _Outside(_pointer(member), "a string that isn't ASCII")
    return None


def _pointer(member: _Member) -> str:
    return json_pointer(member.parts)


# --- the packaged profile of a scope (FR-023, FR-038) -----------------------------------------------------

PROFILE_SUFFIX = ".profile.json"
DECLARATION_SUFFIX = ".declaration.json"
"""The suffix of a scope's packaged ``Cel.Scope.ScopeDeclaration``, beside its manifest."""
SCOPE_DECLARATION_SCHEMA_ID = (
    "https://benchhand.github.io/benchhand/contracts/cel/scope.schema.json#/$defs/ScopeDeclaration"
)

EXTENSION_INVENTORY: Mapping[str, frozenset[int]] = MappingProxyType(
    {
        "math": frozenset({0, 1, 2}),
        "optional": frozenset({0, 1, 2}),
        "lists": frozenset({0, 1, 2}),
        "sets": frozenset({0}),
        "strings": frozenset({0, 1, 2, 3, 4}),
        "encoders": frozenset({0}),
    }
)
"""The extension versions, in cel-go's numbering, that cel-expr-python 0.1.4 implements (research R5). For a
version it lacks, the engine builds the environment without an error and the functions are missing, so the host
refuses any version outside this table (ADR-0020)."""
OPTION_INVENTORY: Mapping[str, frozenset[bool]] = MappingProxyType(
    {
        "cross_type_numeric_comparisons": frozenset({False}),
        "homogeneous_aggregate_literals": frozenset({False}),
    }
)
"""The checker options the host can honour, with the values it can set. cel-expr-python's ``Options`` sets
neither, so each takes only the value its checker has without one (research R9)."""

_SCOPE_NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ScopeRefused(ValueError):
    """A scope whose packaged profile the host refuses, before it builds any environment. ``findings`` holds
    every refusal found at the step that refused."""

    def __init__(self, findings: Sequence[Finding]) -> None:
        super().__init__("; ".join(finding.message for finding in findings))
        self.findings = tuple(finding.model_copy(deep=True) for finding in findings)


@dataclass(frozen=True)
class ScopeProfile:
    """A scope's verified profile: its manifest, its descriptor set's bytes, which match the manifest's SHA-256,
    its profile digest, and the manifest's bytes as read, which a compile hands the tool (FR-046)."""

    manifest: EnvironmentProfile
    descriptor_set: bytes
    profile_digest: str
    manifest_bytes: bytes


FileOpener = Callable[[str], IO[bytes]]
"""Opens a file of the packaged profile folder by its name, for reading. The host passes one that reads through the
caller's opener (FR-046); without one the file is read from the folder's own ``Traversable``."""


def read_scope_profile(
    root: Traversable,
    scope: str,
    *,
    max_artifact_bytes: int = MAX_ARTIFACT_BYTES,
    open_file: FileOpener | None = None,
) -> ScopeProfile:
    """Read and verify the profile of ``scope`` from ``root``, the folder of the packaged profiles, in this
    order: the manifest's size, its JSON, its FR-009 subset and profile digest, its extensions and options
    against the host's inventory, its contract, and the descriptor set's size and SHA-256. Raises
    ``ScopeRefused`` at the first step that refuses, and ``ValueError`` for a ``scope`` that isn't a scope
    name or a bound that isn't an int of at least 1. Each file is opened once, through ``open_file`` when given."""
    _check_arguments(scope, max_artifact_bytes)
    opened = open_file or (lambda name: root.joinpath(name).open("rb"))
    manifest_file = f"{scope}{PROFILE_SUFFIX}"
    data = _read_bounded(opened, manifest_file, scope, max_artifact_bytes)
    document = _parsed(data, scope, manifest_file)
    digest = _digest(document, scope, manifest_file)
    unsupported = _inventory_refusals(document, scope, manifest_file)
    if unsupported:
        raise ScopeRefused(unsupported)
    manifest = _validated(document, scope, manifest_file)
    descriptor_file = manifest.descriptor_set.file
    descriptor_set = _read_bounded(opened, descriptor_file, scope, max_artifact_bytes)
    if hashlib.sha256(descriptor_set).hexdigest() != manifest.descriptor_set.sha256:
        message = (
            f"{packaged_file(descriptor_file)}: the descriptor set's SHA-256 differs from the one its manifest "
            f"{packaged_file(manifest_file)} records, so its types can't be trusted"
        )
        raise ScopeRefused([profile_finding(DESCRIPTOR_SET_MISMATCH, scope, message)])
    return ScopeProfile(manifest, descriptor_set, digest, data)


def read_scope_declaration(
    root: Traversable,
    scope: str,
    *,
    max_artifact_bytes: int = MAX_ARTIFACT_BYTES,
    open_file: FileOpener | None = None,
) -> ScopeDeclaration:
    """Read the packaged ``Cel.Scope.ScopeDeclaration`` of ``scope`` from ``root``, the folder of the packaged
    profiles, as ``read_scope_profile`` reads a manifest: its size, its JSON, its contract, and its name. The
    generator writes it from ``contracts/cel/scopes.yaml``; no caller supplies one. Raises ``ScopeRefused`` at the
    first step that refuses, and ``ValueError`` as ``read_scope_profile`` does. The file is opened once, through
    ``open_file`` when given."""
    _check_arguments(scope, max_artifact_bytes)
    file = f"{scope}{DECLARATION_SUFFIX}"
    opened = open_file or (lambda name: root.joinpath(name).open("rb"))
    data = _read_bounded(opened, file, scope, max_artifact_bytes)
    document = _parsed(data, scope, file, "declaration")
    found = violations(SCOPE_DECLARATION_SCHEMA_ID, document)
    if found:
        at = found[0].pointer or "/"
        message = f"the declaration breaks its contract Cel.Scope.ScopeDeclaration at {at}"
        raise _refused(PROFILE_INVALID, scope, file, message)
    declaration = ScopeDeclaration.model_validate(document)
    if declaration.name != scope:
        raise _refused(PROFILE_INVALID, scope, file, "the declaration names another scope")
    return declaration


def _check_arguments(scope: str, max_artifact_bytes: int) -> None:
    if not _SCOPE_NAME.fullmatch(scope):
        raise ValueError("not a scope name")
    if type(max_artifact_bytes) is not int or max_artifact_bytes < 1:
        raise ValueError("max_artifact_bytes must be an int of at least 1")


def manifest_digest(scope: str, data: bytes) -> str:
    """The profile digest of the manifest bytes ``data`` of ``scope``, read as the host reads a packaged manifest.
    Raises ``ScopeRefused`` for bytes that aren't JSON or a manifest outside the FR-009 subset."""
    manifest_file = f"{scope}{PROFILE_SUFFIX}"
    return _digest(_parsed(data, scope, manifest_file), scope, manifest_file)


def _refused(code: str, scope: str, file: str, message: str) -> ScopeRefused:
    return ScopeRefused([profile_finding(code, scope, f"{packaged_file(file)}: {message}")])


def _read_bounded(opened: FileOpener, file: str, scope: str, bound: int) -> bytes:
    try:
        with opened(file) as stream:
            data = stream.read(bound + 1)
    except OSError:
        raise _refused(PROFILE_INVALID, scope, file, "the file isn't in the installed distribution") from None
    if len(data) > bound:
        message = f"the file is larger than {bound} bytes, the fixed bound MAX_ARTIFACT_BYTES (FR-048)"
        raise _refused(LIMIT_EXCEEDED, scope, file, message)
    return data


def _parsed(data: bytes, scope: str, file: str, what: str = "manifest") -> JsonValue:
    """The ``what`` (a manifest or a declaration) ``data`` decoded, after a scan that refuses nesting past
    ``MAX_JSON_DEPTH`` before the decoder recurses into it. An object that repeats a key is refused, so that no
    member is dropped before the digest is taken (RFC 8785, section 3.1)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _refused(PROFILE_INVALID, scope, file, f"the {what} isn't UTF-8 JSON") from None
    if nests_deeper_than(text, MAX_JSON_DEPTH):
        message = f"the {what} is nested deeper than {MAX_JSON_DEPTH} levels, the fixed bound MAX_JSON_DEPTH (FR-048)"
        raise _refused(LIMIT_EXCEEDED, scope, file, message)
    try:
        return json.loads(text, object_pairs_hook=_unique_members)
    except _DuplicateKey:
        raise _refused(PROFILE_INVALID, scope, file, f"the {what} repeats a key in one object") from None
    except (ValueError, RecursionError):
        raise _refused(PROFILE_INVALID, scope, file, f"the {what} isn't JSON") from None


class _DuplicateKey(ValueError):
    """An object of the manifest repeats a key."""


def _unique_members(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    members: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in members:
            raise _DuplicateKey
        members[key] = value
    return members


def _digest(document: JsonValue, scope: str, file: str) -> str:
    try:
        return profile_digest(document, packaged_file(file))
    except ProfileRefused as refused:
        raise _refused(refused.finding.code, scope, file, refused.finding.message) from None


def _inventory_refusals(document: JsonValue, scope: str, file: str) -> list[Finding]:
    """The extensions and options of the raw manifest that the host can't set. A part that isn't shaped as
    the contract says is left to the contract check."""
    if type(document) is not dict:
        return []
    refusals = [_extension_refusal(extension, scope, file) for extension in _list(document.get("extensions"))]
    options = document.get("options")
    if type(options) is dict:
        refusals += [_option_refusal(name, value, scope, file) for name, value in options.items()]
    return [refusal for refusal in refusals if refusal is not None]


def _list(value: object) -> list[object]:
    return value if type(value) is list else []


def _extension_refusal(extension: object, scope: str, file: str) -> Finding | None:
    if type(extension) is not dict:
        return None
    name, version = extension.get("name"), extension.get("version")
    if type(name) is not str or type(version) is not int:
        return None
    if version in EXTENSION_INVENTORY.get(name, frozenset()):
        return None
    shown = name if _NAME.fullmatch(name) else "an extension"
    message = (
        f"{packaged_file(file)}: extension {shown} at version {version} isn't in cel-expr-python's inventory, "
        "so the host can't build the environment the manifest names"
    )
    return profile_finding(EXTENSION_UNSUPPORTED, scope, message)


def _option_refusal(name: object, value: object, scope: str, file: str) -> Finding | None:
    if type(name) is str and type(value) is bool and value in OPTION_INVENTORY.get(name, frozenset()):
        return None
    shown = name if type(name) is str and _NAME.fullmatch(name) else "an option"
    message = f"{packaged_file(file)}: checker option {shown} can't be set to that value on cel-expr-python"
    return profile_finding(OPTION_UNSUPPORTED, scope, message)


def _validated(document: JsonValue, scope: str, file: str) -> EnvironmentProfile:
    found = violations(PROFILE_SCHEMA_ID, document)
    if found:
        at = found[0].pointer or "/"
        raise _refused(PROFILE_INVALID, scope, file, f"the manifest breaks its contract Cel.Profile at {at}")
    manifest = EnvironmentProfile.model_validate(document)
    if manifest.name != scope:
        raise _refused(PROFILE_INVALID, scope, file, "the manifest names another scope")
    return manifest
