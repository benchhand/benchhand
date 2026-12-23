# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version suggester for the mainline (design-v8.7 §4; design-v4 §4; bead bhn-gp6tx.7, M2.6).

:func:`suggest` compares a capture's derived version and its resolved machine snapshots with ``previous``, the
version it follows, and proposes the next version from the highest bump any change needs: ``{previous, suggested,
bump, reasons}``. The first version is ``0.1.0``. When the captured source and the machine snapshots both equal
``previous``'s, nothing changed and the save is refused with ``save.no_change``. When only a snapshot differs, as
after a library edit, the save is a patch with the reason ``machine.changed``.

**The comparison.** Source is compared by the manifest's ``source`` table, the sha256 of every captured file, and
machines by its ``machines`` table, the sha256 of every snapshot. A change is classified twice over: the entity
documents give each entity added, removed or changed, field by field, and the files that hold no entity (a part's
``model.py`` or STEP, ``lib/**``, ``assets/**``, a ``[build.inputs]`` file, ``benchhand.toml``, ``spec.md``, the rule
lists) give their own rows. A project file whose bytes changed while its entities didn't is a patch,
``semver.format_changed``.

**Fail closed.** A field the table doesn't list takes its kind's default, the larger bump the kind's changes need,
and a captured file no row names is a minor, so an unlisted change never gives a smaller number than the table's.
A document the entity derivation kept ``raw`` changes as a whole. 0.x bumps apply literally (N2).

**Ambiguous cases** carry ``ambiguous: true`` for the agent to ask about: ``semver.interface_part_touched`` when a
parameter, an input binding, a bound input file or ``model.py`` of a part an interface names changed, with the bump
of that change; ``semver.fit_material_changed`` for a material change on a part with a ``fit`` or ``contact``
interface; removing a part no interface names; a machine change; and a decision.

**Not here.** ``capability.changed`` reads ``previous``'s build receipt, and no build is attached before M4.3, so
the rule doesn't apply yet (design-v8.7 §4: without a build of ``previous`` it doesn't). A regroup is classified
by its fields, a ``parent`` change being a patch like ``at``, not by world transforms. A variant line (M6), taken
names (``save.version_taken``) and choosing ``previous`` are the named save's (M2.8)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Annotated, Any

from benchhand_contracts import Finding
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    ManifestBump,
    ManifestBumpLevel,
    ManifestBumpReason,
    VersionInput,
    VersionManifest,
)
from pydantic import TypeAdapter, ValidationError

from benchhand_core.project.entities import is_project_file
from benchhand_core.project.manifest import ENTITIES_DIR, DerivedVersion
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.record.finding import error

__all__ = [
    "FIRST_VERSION",
    "MACHINE_CHANGED",
    "NO_CHANGE",
    "VERSION_ORDER",
    "Baseline",
    "Suggestion",
    "chosen_bump",
    "manifest_bump",
    "suggest",
    "version_order",
]

NO_CHANGE = "save.no_change"
VERSION_ORDER = "save.version_order"
MACHINE_CHANGED = "machine.changed"
FIRST_VERSION = "0.1.0"
PROJECT = "."

MAJOR = ManifestBumpLevel.major
MINOR = ManifestBumpLevel.minor
PATCH = ManifestBumpLevel.patch
_RANK = {PATCH: 0, MINOR: 1, MAJOR: 2}
_SEMVER = TypeAdapter(Annotated[str, *LineEdge.model_fields["version"].metadata])
"""A version name as the manifest holds one (contract store/manifest, ManifestSemver)."""
_ENVELOPE = frozenset({"schema", "key"})
_WAIVED = "waived"
_FIT_KINDS = frozenset({"fit", "contact"})


@dataclass(frozen=True)
class _Op:
    """One row of the bump table: the reason's code and the bump it needs."""

    code: str
    bump: ManifestBumpLevel
    ambiguous: bool = False


@dataclass(frozen=True)
class _Kind:
    """How an entity kind's changes bump: adding one, removing one, and changing a field. ``changed`` is the
    default for a field ``fields`` doesn't list and for a document kept ``raw``."""

    added: _Op
    removed: _Op
    changed: _Op
    fields: Mapping[str, _Op] = field(default_factory=dict)


def _same(op: _Op) -> _Kind:
    """A kind whose every change, an entity added or removed included, is ``op``."""
    return _Kind(op, op, op)


_KINDS: Mapping[str, _Kind] = {
    "requirement": _Kind(
        _Op("semver.requirement_added", MAJOR),
        _Op("semver.requirement_removed", MAJOR),
        _Op("semver.requirement_changed", MAJOR),
        {
            "rationale": _Op("semver.requirement_changed", PATCH),
            "status": _Op("semver.requirement_changed", PATCH),
        },
    ),
    "interface": _Kind(
        _Op("semver.interface_added", MAJOR),
        _Op("semver.interface_removed", MAJOR),
        _Op("semver.interface_changed", MAJOR),
    ),
    "part": _Kind(
        _Op("semver.part_added", MINOR),
        _Op("semver.part_removed", MINOR, ambiguous=True),
        _Op("semver.part_changed", MINOR),
        {
            name: _Op("semver.part_changed", PATCH)
            for name in (
                "title",
                "finish",
                "mass_target_g",
                "density_g_cm3",
                "supplier",
                "manufacturer",
                "mpn",
                "designation",
                "sourcing",
                "furnished",
            )
        },
    ),
    "parameter": _Kind(
        _Op("semver.parameter_added", MINOR),
        _Op("semver.parameter_removed", MINOR),
        _Op("semver.parameter_changed", PATCH),
    ),
    "input": _Kind(
        _Op("semver.parameter_added", MINOR),
        _Op("semver.parameter_removed", MINOR),
        _Op("semver.parameter_changed", MINOR),
    ),
    "subassembly": _Kind(
        _Op("semver.subassembly_added", MINOR),
        _Op("semver.subassembly_removed", MINOR),
        _Op("semver.subassembly_changed", MINOR),
        {name: _Op("semver.subassembly_changed", PATCH) for name in ("title", "parent")},
    ),
    "occurrence": _Kind(
        _Op("semver.occurrence_added", MINOR),
        _Op("semver.occurrence_removed", MINOR),
        _Op("semver.occurrence_changed", MINOR),
        {name: _Op("semver.occurrence_changed", PATCH) for name in ("at", "rot", "parent")},
    ),
    "joint": _Kind(
        _Op("semver.joint_added", MINOR),
        _Op("semver.joint_removed", MINOR),
        _Op("semver.joint_changed", MINOR),
        {name: _Op("semver.joint_changed", PATCH) for name in ("origin", "nominal", "range", "mount")},
    ),
    "kit_line": _Kind(
        _Op("semver.kit_line_added", MINOR),
        _Op("semver.kit_line_removed", MINOR),
        _Op("semver.kit_line_changed", MINOR),
        {name: _Op("semver.kit_line_changed", PATCH) for name in ("qty", "note")},
    ),
    "hints": _same(_Op("semver.hints_changed", PATCH)),
    "drawing": _same(_Op("semver.drawing_changed", PATCH)),
    "load_case": _same(_Op("semver.load_case_changed", PATCH)),
    "material": _same(_Op("semver.material_changed", PATCH)),
    "machine": _same(_Op("semver.machine_override_changed", PATCH)),
    "decision": _same(_Op("semver.decision_changed", PATCH, ambiguous=True)),
    "assembly": _same(_Op("semver.operation_changed", PATCH)),
    "stage": _same(_Op("semver.flow_changed", PATCH)),
    "transition": _same(_Op("semver.flow_changed", PATCH)),
    "flow": _same(_Op("semver.flow_changed", PATCH)),
}
_UNKNOWN_KIND = _Kind(
    _Op("semver.entity_added", MINOR),
    _Op("semver.entity_removed", MINOR),
    _Op("semver.entity_changed", MINOR),
)
"""A kind this table doesn't know, from another parser: a minor, never less."""
_REQUIREMENT_WAIVED = _Op("semver.requirement_changed", MAJOR)
_PART_REMOVED = _Op("semver.part_removed", MINOR)
_FIT_MATERIAL = _Op("semver.fit_material_changed", MINOR, ambiguous=True)
_MACHINE = _Op(MACHINE_CHANGED, PATCH, ambiguous=True)
_INPUT = _Op("semver.input_changed", MINOR)
_MODEL = _Op("semver.model_changed", MINOR)
_LIB = _Op("semver.lib_changed", MINOR)
_ASSET = _Op("semver.asset_changed", MINOR)
_SETTINGS = _Op("semver.settings_changed", PATCH)
_SPEC = _Op("semver.spec_changed", PATCH)
_RULES = _Op("semver.flow_changed", PATCH)
_FILE = _Op("semver.file_changed", MINOR)
_FORMAT = _Op("semver.format_changed", PATCH)
_PART_FILES = frozenset({"parameter", "input"})
"""The kinds whose change is to a part's geometry inputs, keyed ``PN/<name>``."""


@dataclass(frozen=True)
class Baseline:
    """``previous`` as its version tree holds it: its version, its manifest's ``source``, ``inputs`` and
    ``machines`` tables, and its entity documents' bytes by their path in the tree."""

    version: str
    source: Mapping[str, str]
    inputs: Mapping[str, VersionInput]
    machines: Mapping[str, str]
    documents: Mapping[str, bytes]

    @classmethod
    def of(cls, manifest: VersionManifest, documents: Mapping[str, bytes]) -> Baseline:
        """The baseline of the version whose manifest is ``manifest`` and whose tree holds ``documents``."""
        return cls(manifest.version, manifest.source, manifest.inputs, manifest.machines, documents)


@dataclass(frozen=True)
class Suggestion:
    """The suggested next version: ``bump`` and ``reasons`` are there exactly when ``previous`` is."""

    previous: str | None
    suggested: str
    bump: ManifestBumpLevel | None
    reasons: tuple[ManifestBumpReason, ...]


def suggest(
    derived: DerivedVersion, machines: Mapping[str, str], previous: Baseline | None
) -> Suggestion | Finding:
    """The version to suggest for ``derived`` with the snapshot hashes ``machines`` (process to sha256) after
    ``previous``, or ``save.no_change`` when its source and snapshots equal ``previous``'s."""
    if previous is None:
        return Suggestion(None, FIRST_VERSION, None, ())
    if dict(previous.source) == derived.source and dict(previous.machines) == dict(machines):
        message = (
            f"the captured source and the machine snapshots equal {previous.version}'s, so nothing changed and "
            "no version is made"
        )
        return error(NO_CHANGE, PROJECT, message)
    reasons = _Reasons()
    _classify(reasons, derived, machines, previous)
    found = reasons.reasons()
    bump = max((reason.bump for reason in found), key=_RANK.__getitem__)
    return Suggestion(previous.version, _bumped(previous.version, bump), bump, found)


def version_order(version: str, previous: str | None) -> Finding | None:
    """``save.version_order`` when ``version`` can't follow ``previous`` on the mainline: it isn't a valid semver,
    it carries a pre-release suffix, which no mainline version does, or it isn't above ``previous``."""
    core = _core(version)
    if core is None:
        problem = "isn't a valid semver"
    elif "-" in version:
        problem = "carries a pre-release suffix, which no mainline version does"
    elif previous is not None and core <= _parsed(previous):
        problem = f"isn't above {previous}, the version it follows"
    else:
        return None
    return error(
        VERSION_ORDER, PROJECT, f"version {version} {problem}, so no version is made", subject=version
    )


def chosen_bump(version: str, previous: str) -> ManifestBumpLevel:
    """The bump ``version`` is over ``previous``, a version ``version_order`` lets it follow."""
    after, before = _parsed(version), _parsed(previous)
    if after[0] != before[0]:
        return MAJOR
    return MINOR if after[1] != before[1] else PATCH


def manifest_bump(suggestion: Suggestion, version: str) -> ManifestBump | None:
    """The manifest's ``bump`` for saving ``suggestion`` as ``version``; none for a line's first version."""
    if suggestion.previous is None or suggestion.bump is None:
        return None
    return ManifestBump(
        suggested=suggestion.bump,
        chosen=chosen_bump(version, suggestion.previous),
        reasons=list(suggestion.reasons),
    )


class _Reasons:
    """The reasons found, one per code and subject, with the largest bump and any ambiguity of the changes."""

    def __init__(self) -> None:
        self._held: dict[tuple[str, str | None], ManifestBumpReason] = {}

    def add(self, op: _Op, subject: str | None, bump: ManifestBumpLevel | None = None) -> None:
        key = (op.code, subject)
        held = self._held.get(key)
        level = bump or op.bump
        if held is not None:
            level = max(level, held.bump, key=_RANK.__getitem__)
        ambiguous = op.ambiguous or (held is not None and held.ambiguous is True)
        self._held[key] = ManifestBumpReason(
            code=op.code, bump=level, subject=subject, ambiguous=True if ambiguous else None
        )

    def __bool__(self) -> bool:
        return bool(self._held)

    def reasons(self) -> tuple[ManifestBumpReason, ...]:
        return tuple(
            sorted(self._held.values(), key=lambda each: (-_RANK[each.bump], each.code, each.subject or ""))
        )


@dataclass
class _Touched:
    """The parts whose geometry inputs changed, with the largest bump of those changes."""

    parts: dict[str, ManifestBumpLevel] = field(default_factory=dict)

    def add(self, pn: str, bump: ManifestBumpLevel) -> None:
        held = self.parts.get(pn, bump)
        self.parts[pn] = max(held, bump, key=_RANK.__getitem__)


def _classify(
    reasons: _Reasons, derived: DerivedVersion, machines: Mapping[str, str], previous: Baseline
) -> None:
    before = _documents(previous.documents)
    after = _documents(derived.documents)
    diff = _EntityDiff(
        reasons, _interface_parts(before, after, None), _interface_parts(before, after, _FIT_KINDS)
    )
    for path in sorted(before.keys() | after.keys()):
        diff.entity(path, before.get(path), after.get(path))
    touched = diff.touched
    changed = _changed(previous.source, derived.source)
    _inputs(reasons, touched, previous.inputs, derived.inputs, (before, after))
    inputs = {entry.path for entry in (*previous.inputs.values(), *derived.inputs.values())}
    for path in changed:
        if path not in inputs:
            _file(reasons, touched, path)
    for pn, bump in sorted(touched.parts.items()):
        if pn in diff.named:
            reasons.add(_Op("semver.interface_part_touched", bump, ambiguous=True), pn)
    for process in _changed(previous.machines, machines):
        reasons.add(_MACHINE, process)
    if not reasons:
        for path in changed:
            reasons.add(_FORMAT, path)


def _documents(documents: Mapping[str, bytes]) -> dict[str, dict[str, Any]]:
    """The entity documents by their path below ``entities/``, parsed. A document that isn't a JSON object, which
    only a damaged tree holds, is kept ``raw`` as ``None``, so it changes as a whole."""
    prefix = f"{ENTITIES_DIR}/"
    return {
        path.removeprefix(prefix): _parsed_document(data)
        for path, data in documents.items()
        if path.startswith(prefix)
    }


def _parsed_document(data: bytes) -> dict[str, Any]:
    try:
        document = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"raw": None}
    return document if isinstance(document, dict) else {"raw": None}


def _changed(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """The names ``before`` and ``after`` hold different values for, one of them absent included."""
    return sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))


@dataclass
class _EntityDiff:
    """The entity side of the comparison: ``named`` are the PNs any interface names, ``fitted`` those a fit or
    contact interface names, and ``touched`` the parts whose geometry inputs changed."""

    reasons: _Reasons
    named: set[str]
    fitted: set[str]
    touched: _Touched = field(default_factory=lambda: _Touched())

    def entity(self, path: str, before: dict[str, Any] | None, after: dict[str, Any] | None) -> None:
        """The reasons of one entity document, ``before`` and ``after`` the change, either absent."""
        if before == after:
            return
        kind = path.split("/", 1)[0]
        key = _key(path, after if after is not None else before)
        rule = _KINDS.get(kind, _UNKNOWN_KIND)
        if before is None or after is None:
            op = rule.added if before is None else rule.removed
            if kind == "part" and after is None and key in self.named:
                op = _PART_REMOVED
            found = [op]
        else:
            found = list(_field_ops(kind, rule, before, after))
            if kind == "part" and key in self.fitted and before.get("material") != after.get("material"):
                found.append(_FIT_MATERIAL)
        for op in found:
            self.reasons.add(op, key)
            if kind in _PART_FILES:
                self.touched.add(key.split("/", 1)[0], op.bump)


def _key(path: str, document: dict[str, Any] | None) -> str:
    key = None if document is None else document.get("key")
    if isinstance(key, str) and key:
        return key
    return path.split("/", 1)[-1].removesuffix(".json")


def _field_ops(kind: str, rule: _Kind, before: dict[str, Any], after: dict[str, Any]) -> Iterator[_Op]:
    """The bump of each field that changed. A document kept ``raw`` on either side, or of another schema, changes
    as a whole."""
    if "raw" in before or "raw" in after or before.get("schema") != after.get("schema"):
        yield rule.changed
        return
    for name in _changed(before, after):
        if name in _ENVELOPE:
            continue
        if kind == "requirement" and name == "status" and after.get(name) == _WAIVED:
            yield _REQUIREMENT_WAIVED
        else:
            yield rule.fields.get(name, rule.changed)


def _interface_parts(
    before: Mapping[str, dict[str, Any]], after: Mapping[str, dict[str, Any]], kinds: frozenset[str] | None
) -> set[str]:
    """The PNs an interface of ``kinds`` (any, when ``None``) names at an end, before or after the change: an
    end's ``occ`` is a PN, or an occurrence of the part it places."""
    named: set[str] = set()
    for documents in (before, after):
        parts = {_key(path, doc) for path, doc in documents.items() if path.startswith("part/")}
        placed = {
            _key(path, doc): doc.get("pn")
            for path, doc in documents.items()
            if path.startswith("occurrence/")
        }
        for path, doc in documents.items():
            if path.startswith("interface/") and (kinds is None or doc.get("kind") in kinds):
                named.update(_ends(doc, parts, placed))
    return named


def _ends(interface: dict[str, Any], parts: set[str], placed: Mapping[str, Any]) -> Iterable[str]:
    for end in (interface.get("a"), interface.get("b")):
        occ = end.get("occ") if isinstance(end, dict) else None
        if not isinstance(occ, str):
            continue
        pn = occ if occ in parts else placed.get(occ)
        if isinstance(pn, str):
            yield pn


def _inputs(
    reasons: _Reasons,
    touched: _Touched,
    before: Mapping[str, VersionInput],
    after: Mapping[str, VersionInput],
    documents: tuple[Mapping[str, dict[str, Any]], ...],
) -> None:
    """``semver.input_changed`` for each ``[build.inputs]`` entry added, removed, moved or whose bytes changed, and
    each part that binds it, before or after, touched."""
    for name in _changed(before, after):
        reasons.add(_INPUT, name)
        for docs in documents:
            for path, doc in docs.items():
                if path.startswith("input/") and doc.get("input") == name:
                    touched.add(_key(path, doc).split("/", 1)[0], _INPUT.bump)


def _file(reasons: _Reasons, touched: _Touched, path: str) -> None:
    """The reason of a captured file that changed, by the row that names it. A project file's change is its
    entities', so it adds none here."""
    parts = PurePosixPath(path).parts
    if path == CONFIG_FILE:
        reasons.add(_SETTINGS, path)
    elif path == "spec.md":
        reasons.add(_SPEC, path)
    elif is_project_file(path):
        return
    elif len(parts) == 3 and parts[0] == "parts":
        reasons.add(_MODEL, parts[1])
        touched.add(parts[1], _MODEL.bump)
    elif parts[0] == "lib":
        reasons.add(_LIB, path)
    elif parts[0] == "assets":
        reasons.add(_ASSET, path)
    elif parts[0] == "rules":
        reasons.add(_RULES, path)
    else:
        reasons.add(_FILE, path)


def _core(version: str) -> tuple[int, int, int] | None:
    try:
        _SEMVER.validate_python(version)
    except ValidationError:
        return None
    return _parsed(version)


def _parsed(version: str) -> tuple[int, int, int]:
    """The core of the valid semver ``version``."""
    major, minor, patch = version.partition("-")[0].split(".")
    return int(major), int(minor), int(patch)


def _bumped(version: str, bump: ManifestBumpLevel) -> str:
    """``version`` bumped by ``bump``, literally in 0.x as in 1.x (N2)."""
    major, minor, patch = _parsed(version)
    if bump is MAJOR:
        return f"{major + 1}.0.0"
    if bump is MINOR:
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"
