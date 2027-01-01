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
documents give each entity added, removed or changed, field by field, and the files that hold no entity (any file
below ``parts/<PN>/`` but its ``part.toml``, such as its model or a STEP however deep, ``lib/**``, ``assets/**``,
a sketch or any other file of ``explorations/**``, a
``[build.inputs]`` file, ``benchhand.toml``, ``spec.md``, the rule lists) give their own rows. A file that is both
a ``[build.inputs]`` file and a file below a part's folder takes both rows. A project file whose bytes changed
while its entities didn't is a patch, ``semver.format_changed``. Documents and fields are compared by their
RFC 8785 bytes, so ``true`` and ``1`` differ.

**Regroups** are classified by world transforms (design-v4 §4): a ``parent`` change is a patch, as ``at`` is, and
the expanded assembly of each side (:mod:`benchhand_core.project.placement`) adds what the move changed. No
instance of one side is matched to one of the other, so only a regroup that leaves every occurrence's multiset of
world poses, each with its effective role, and every interface end's multiset of parts and world poses as they
were is a plain patch. An occurrence whose instances take each role a different number of times is a minor, as a
role change is, since the product tree and the BOM hold only ``product`` and ``kit``; one with mixed roles whose
poses or roles moved among its placements is a minor the agent confirms, as which placement ships may have
changed. An interface whose ends sit otherwise is ``semver.interface_fit_moved``, a patch the agent confirms. An
assembly either side can't expand, an interface end that names no instance, or more interface-end instances than
the placement budget leaves the move unknown, so a ``parent`` change takes its kind's minor and the interfaces
are asked about.

**Fail closed.** A field the table doesn't list takes its kind's default, the larger bump the kind's changes need,
and a captured file no row names is a minor, so an unlisted change never gives a smaller number than the table's.
A document the entity derivation kept ``raw`` changes as a whole. 0.x bumps apply literally (N2).

**The baseline is read bounded.** ``previous`` comes from a version tree, so before anything is compared its version
must be a valid semver of at most ``VERSION_CAP`` characters, and each of its entity documents a JSON object of at
most ``DOCUMENT_CAP_BYTES`` bytes, nested at most ``NESTING_CAP`` deep, that is its own RFC 8785 encoding, with
the ``key`` its path names and a ``schema`` of its kind, as a save writes it. A number is read as the writer held
it: RFC 8785 writes ``1e16`` as ``10000000000000000``, which reads back as that float. Anything else is
``save.previous_damaged``: a damaged tree is never read as a source edit. A ``previous`` whose bump would pass
``VERSION_NAME_MAX`` is ``save.version_too_long``, so a suggestion is always a name the save can take.

**Ambiguous cases** carry ``ambiguous: true`` for the agent to ask about: ``semver.interface_part_touched`` when a
parameter, an input binding, a bound input file or a file below the folder of a part an interface names (at an
end, or among its ``fasteners``) changed, with the bump of that change; ``semver.fit_material_changed`` for a
material change on a part with a ``fit`` or ``contact`` interface; ``semver.interface_fit_moved``; a role moved
among an occurrence's placements; removing a part no interface names; a machine change; and a decision.
Removing a part an interface names is a major, as v4 has it.

**Not here.** ``capability.changed`` reads ``previous``'s build receipt, and no build is attached before M4.3, so
the rule doesn't apply yet (design-v8.7 §4: without a build of ``previous`` it doesn't). The suggestion says so in
a ``semver.capability_not_assessed`` note, and ``save.no_change`` in its message. A variant line (M6), taken names
(``save.version_taken``) and choosing ``previous`` are the named save's (M2.8).

**The entity diff** (:func:`diff_entities`; design-v8.7 §4, design-v4 §8 ``entity`` level; bead bhn-gp6tx.17) is
the entity side of the same comparison, between the entity documents of two version trees. Each side is read
bounded, as ``previous`` is, and a damaged one is ``version.entities_damaged``. Each change is an entity added or
removed, or one field of an entity both sides hold, or one element of a field that is a vector of numbers on both
sides (design-v4 §8, "vectors per element"), with the values each side holds and the bump reasons the table gives
that change: the reason a whole document takes for one kept ``raw`` or of another schema, a fitted part's material
its ``semver.fit_material_changed`` as well, when the material it holds differs, and a parameter or input binding of
a part an interface names its ``semver.interface_part_touched``. What a change to the assembly moved is the change's
too: a role that changed is a reason of the occurrence's own placing change, and a fit an interface's ends moved or
a role that changed because something else moved is a reason of the changes of the documents that can move the
instances it is about (:class:`~benchhand_core.project.placement.Sources`), so an independent change elsewhere in
the assembly doesn't carry it; one whose sources didn't change or can't be told, and a regroup that couldn't be
expanded, are reasons of each change that places an instance. Each is named by its own subject. The diff's own ``reasons`` are the entity side's reasons of
a suggestion, the regroups classified by world transforms included; the file rows and the machine snapshots are the
manifest's, so they aren't the diff's.

**Damaged documents.** A document is read as a save writes it: bounded RFC 8785 JSON with the schema and key of its
path. One whose schema is one the entity contract (``store/entities``) lists, a ``benchhand.<kind>/1`` or
``benchhand.hints.<process>/1``, must meet that contract too, so a binding without its ``input`` is damaged, not a
removed field. A schema the contract doesn't list, a later version or a kind another parser makes, is read by its
envelope alone, and its change is the whole document's, with its kind's reason and none of a field, even when both
sides hold that schema."""

from __future__ import annotations

import dataclasses
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal

from benchhand_contracts import Finding
from benchhand_contracts.models.store.entities_schema import EntityKindSchema
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    ManifestBump,
    ManifestBumpLevel,
    ManifestBumpReason,
    VersionInput,
    VersionManifest,
)
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations
from pydantic import TypeAdapter, ValidationError

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.entities import is_project_file
from benchhand_core.project.entity_documents import HINTS
from benchhand_core.project.explorations import EXPLORATIONS_DIR, exploration_path, folder_key, round_key
from benchhand_core.project.manifest import ENTITIES_DIR, DerivedVersion
from benchhand_core.project.placement import Fit, Placements, Sources, placements
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.record.finding import error, info

__all__ = [
    "CAPABILITY_NOT_ASSESSED",
    "DOCUMENT_CAP_BYTES",
    "ENTITIES_DAMAGED",
    "FIRST_VERSION",
    "MACHINE_CHANGED",
    "NESTING_CAP",
    "NO_CHANGE",
    "PREVIOUS_DAMAGED",
    "TAG_NAME_MAX",
    "TAG_PREFIX_MAX",
    "VERSION_CAP",
    "VERSION_NAME_MAX",
    "VERSION_ORDER",
    "VERSION_TOO_LONG",
    "Baseline",
    "EntityChange",
    "EntityDiff",
    "Suggestion",
    "chosen_bump",
    "combined",
    "diff_entities",
    "machine_changed",
    "manifest_bump",
    "semver_core",
    "suggest",
    "version_order",
]

NO_CHANGE = "save.no_change"
VERSION_ORDER = "save.version_order"
VERSION_TOO_LONG = "save.version_too_long"
PREVIOUS_DAMAGED = "save.previous_damaged"
ENTITIES_DAMAGED = "version.entities_damaged"
MACHINE_CHANGED = "machine.changed"
EXPLORATION_CHANGED = "exploration.changed"
CAPABILITY_NOT_ASSESSED = "semver.capability_not_assessed"
FIRST_VERSION = "0.1.0"
PROJECT = "."
VERSION_CAP = 256
"""The longest version name read, in characters: a longer one isn't a version, and is refused before any number in it
is converted. It bounds what a tag holds, not what a save makes: see ``VERSION_NAME_MAX``."""
VERSION_NAME_MAX = 32
"""The longest version name a save makes or suggests, in characters: the smallest bound a version name reaches
downstream, ``KernelSheetTitle.revision``'s 32 (``contracts/provider/protocol/kernel/inspect.tsp``), below the
64 of ``CadAppVersionName`` and ``CadAppDocumentMeta.version``. A chosen version past it is ``save.version_order``,
and a ``previous`` whose bump would be longer is ``save.version_too_long``."""
TAG_NAME_MAX = 250
"""The longest tag name, prefix and version together, in bytes: git writes a loose tag through
``refs/tags/<tag>.lock``, and a file name holds 255 bytes, so the tag has 255 less the 5 of ``.lock``. A save names
a tag within it, whatever prefix the project holds (``git.tag_prefix_invalid`` otherwise): a prefix already in a
project is read whatever its length."""
TAG_PREFIX_MAX = TAG_NAME_MAX - VERSION_NAME_MAX
"""The longest ``[git] tag_prefix`` that ``record.edit`` writes, in bytes: the most that leaves room for a version
name of ``VERSION_NAME_MAX``. It binds a new value only; one that is there already is read, and saves within
``TAG_NAME_MAX``."""
DOCUMENT_CAP_BYTES = 16 * 1024 * 1024
"""The largest entity document of ``previous`` read: four times a project file's 4 MiB cap."""
NESTING_CAP = 256
"""The deepest nesting of arrays and objects read in an entity document of ``previous``."""

MAJOR = ManifestBumpLevel.major
MINOR = ManifestBumpLevel.minor
PATCH = ManifestBumpLevel.patch
_RANK = {PATCH: 0, MINOR: 1, MAJOR: 2}
_SEMVER = TypeAdapter(Annotated[str, *LineEdge.model_fields["version"].metadata])
"""A version name as the manifest holds one (contract store/manifest, ManifestSemver)."""
_ENVELOPE = frozenset({"schema", "key"})
_WAIVED = "waived"
_FIT_KINDS = frozenset({"fit", "contact"})
_EXCERPT = 64
_PREFIX = f"{ENTITIES_DIR}/"
_SAFE_INTEGER = 2**53
"""RFC 8785 writes no integer of this magnitude or more, so a number written without a fraction past it is a
float, as the writer held it."""
_SHORT_INTEGER = 17
"""The most characters of an integer converted with ``int``: a longer one is past ``_SAFE_INTEGER`` anyway."""
ENTITIES_SCHEMA = contract_id("store/entities.schema.json")
_CONTRACT_SCHEMAS = frozenset(schema.value for schema in EntityKindSchema)
_CONTRACT_HINTS = re.compile(r"benchhand\.hints\.[a-z][a-z0-9_]*/1")
"""The schema ids the entity contract lists: a document of one is checked against it."""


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
    "operation": _same(_Op("semver.operation_changed", PATCH)),
    "stage": _same(_Op("semver.flow_changed", PATCH)),
    "transition": _same(_Op("semver.flow_changed", PATCH)),
    "flow": _same(_Op("semver.flow_changed", PATCH)),
    "exploration": _same(_Op(EXPLORATION_CHANGED, PATCH)),
    "round": _same(_Op(EXPLORATION_CHANGED, PATCH)),
}
_UNKNOWN_KIND = _Kind(
    _Op("semver.entity_added", MINOR),
    _Op("semver.entity_removed", MINOR),
    _Op("semver.entity_changed", MINOR),
)
"""A kind this table doesn't know, from another parser: a minor, never less."""
_REQUIREMENT_WAIVED = _Op("semver.requirement_changed", MAJOR)
_NAMED_PART_REMOVED = _Op("semver.part_removed", MAJOR)
_FIT_MATERIAL = _Op("semver.fit_material_changed", MINOR, ambiguous=True)
_ROLE_CHANGED = _Op("semver.occurrence_changed", MINOR)
_ROLE_MOVED = _Op("semver.occurrence_changed", MINOR, ambiguous=True)
_FIT_MOVED = _Op("semver.interface_fit_moved", PATCH, ambiguous=True)
_MACHINE = _Op(MACHINE_CHANGED, PATCH, ambiguous=True)
_INPUT = _Op("semver.input_changed", MINOR)
_MODEL = _Op("semver.model_changed", MINOR)
_LIB = _Op("semver.lib_changed", MINOR)
_ASSET = _Op("semver.asset_changed", MINOR)
_SETTINGS = _Op("semver.settings_changed", PATCH)
_SPEC = _Op("semver.spec_changed", PATCH)
_RULES = _Op("semver.flow_changed", PATCH)
_EXPLORATION = _Op(EXPLORATION_CHANGED, PATCH)
_FILE = _Op("semver.file_changed", MINOR)
_FORMAT = _Op("semver.format_changed", PATCH)
_PART_FILES = frozenset({"parameter", "input"})
"""The kinds whose change is to a part's geometry inputs, keyed ``PN/<name>``."""
_LAYOUT = frozenset({"occurrence", "subassembly", "kit_line", "part"})
"""The kinds an expanded assembly is built from: a change to one may move an occurrence or change its role."""
_REGROUP = frozenset({"occurrence", "subassembly"})
_PLACING = frozenset({"at", "rot", "parent", "pn", "sub"})
"""The fields of an occurrence or a subassembly whose change may move an instance or change the part at a pose."""


@dataclass(frozen=True)
class Baseline:
    """``previous`` as its version tree holds it: its version, its manifest's ``source``, ``inputs`` and
    ``machines`` tables, and its entity documents' bytes by their path in the tree. :func:`suggest` reads it
    bounded, and refuses one that isn't what a save writes."""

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
    """The suggested next version: ``bump`` and ``reasons`` are there exactly when ``previous`` is. ``notes`` are
    the info findings about rules the suggestion couldn't apply."""

    previous: str | None
    suggested: str
    bump: ManifestBumpLevel | None
    reasons: tuple[ManifestBumpReason, ...]
    notes: tuple[Finding, ...] = ()


type ChangeOp = Literal["added", "removed", "changed"]


@dataclass(frozen=True)
class EntityChange:
    """One change of the entity diff: the entity ``kind`` and ``key``, and ``field``, the one field of an entity
    both sides hold that changed, or ``None`` for the entity as a whole: added, removed, or changed whole because a
    side kept it ``raw`` or names another schema. ``index`` is the element of a field that is a vector of numbers on
    both sides, or ``None`` for the field whole. ``op`` says what happened to the field, the element or the entity:
    ``before`` is ``None`` for one added and ``after`` for one removed; otherwise each is the JSON value that side
    holds, the whole document for the entity as a whole. ``reasons`` are the bump reasons of this change, each with
    the entity's key as its subject, or with the subject it moved, such as an interface whose fit it moved."""

    kind: str
    key: str
    field: str | None
    op: ChangeOp
    before: Any
    after: Any
    reasons: tuple[ManifestBumpReason, ...]
    index: int | None = None


@dataclass(frozen=True)
class EntityDiff:
    """The entity diff of two version trees: ``changes`` sorted by kind, key and field, the entity as a whole first;
    ``reasons`` the entity side's bump reasons, as a suggestion gives them, and ``bump`` the largest of them, or
    ``None`` when no entity changed."""

    changes: tuple[EntityChange, ...]
    reasons: tuple[ManifestBumpReason, ...]
    bump: ManifestBumpLevel | None


def suggest(
    derived: DerivedVersion, machines: Mapping[str, str], previous: Baseline | None
) -> Suggestion | Finding:
    """The version to suggest for ``derived`` with the snapshot hashes ``machines`` (process to sha256) after
    ``previous``; ``save.previous_damaged`` when ``previous`` isn't what a save writes, and ``save.no_change`` when
    its source and snapshots equal ``previous``'s."""
    if previous is None:
        return Suggestion(None, FIRST_VERSION, None, ())
    before = _read_baseline(previous)
    if isinstance(before, Finding):
        return before
    if dict(previous.source) == derived.source and dict(previous.machines) == dict(machines):
        message = (
            f"the captured source and the machine snapshots equal {previous.version}'s, so nothing changed and "
            "no version is made; no build of it was read, so whether this host has an optional capability that "
            "build lacked isn't assessed"
        )
        return error(NO_CHANGE, PROJECT, message)
    reasons = _Reasons()
    _classify(reasons, derived, machines, previous, before)
    found = reasons.reasons()
    bump = max((reason.bump for reason in found), key=_RANK.__getitem__)
    suggested = _bumped(previous.version, bump)
    if len(suggested) > VERSION_NAME_MAX:
        message = (
            f"a {bump.value} bump of {_excerpt(previous.version)} would be {len(suggested):,} characters, past the "
            f"{VERSION_NAME_MAX} a version name may have, so no version is suggested after it"
        )
        return error(VERSION_TOO_LONG, PROJECT, message, subject=_excerpt(previous.version))
    note = info(
        CAPABILITY_NOT_ASSESSED,
        PROJECT,
        f"no build of {previous.version} was read, so whether this host has an optional capability that build "
        "lacked isn't assessed, and capability.changed isn't applied",
        subject=previous.version,
    )
    return Suggestion(previous.version, suggested, bump, found, (note,))


def diff_entities(before: Mapping[str, bytes], after: Mapping[str, bytes]) -> EntityDiff | Finding:
    """The entity diff from the version tree whose documents are ``before`` to the one whose documents are
    ``after``, each mapping a path in the tree to its bytes, as :class:`Baseline` and a derived version hold them;
    only the paths below ``entities/`` are read. A side whose entity document isn't what a save writes is
    ``version.entities_damaged``, and nothing is compared."""
    old = _read_side(before, "first")
    if isinstance(old, Finding):
        return old
    new = _read_side(after, "second")
    if isinstance(new, Finding):
        return new
    reasons = _Reasons()
    diff = _entity_side(reasons, before, after, old, new)
    for pn, bump in sorted(diff.touched.parts.items()):
        if pn in diff.named:
            reasons.add(_touched(bump), pn)
    rows = _rows(diff)
    changes = sorted(
        (
            change
            for (path, name), ops in rows.items()
            for change in _changes(diff.named, path, name, ops, (old, new))
        ),
        key=lambda each: (
            each.kind,
            each.key,
            each.field is not None,
            each.field or "",
            each.index is not None,
            each.index or 0,
        ),
    )
    found = reasons.reasons()
    bump = max((reason.bump for reason in found), key=_RANK.__getitem__) if found else None
    return EntityDiff(tuple(changes), found, bump)


def _read_side(documents: Mapping[str, bytes], side: str) -> dict[str, dict[str, Any]] | Finding:
    read = _read_documents(documents)
    if not isinstance(read, str):
        return read
    message = (
        f"the entity document {_excerpt(read)} of the {side} version isn't the RFC 8785 JSON object, of at most "
        f"{DOCUMENT_CAP_BYTES:,} bytes nested at most {NESTING_CAP} deep, with the schema and key of its path, that "
        "a save writes, so the versions aren't compared"
    )
    return error(ENTITIES_DAMAGED, PROJECT, message, subject=_excerpt(read))


def _touched(bump: ManifestBumpLevel) -> _Op:
    """``semver.interface_part_touched``, with the bump of the change to the part an interface names."""
    return _Op("semver.interface_part_touched", bump, ambiguous=True)


type _Row = tuple[str, str | None]
"""A change before its values are read: the entity document's path below ``entities/`` and its field, ``None`` for
the document as a whole."""


def _rows(diff: _EntityDiff) -> dict[_Row, list[tuple[_Op, str | None]]]:
    """Each changed document or field with its table rows, each with its subject, ``None`` for the entity's own
    key; and what the assembly's change moved, each on the changes that caused it (:func:`_causes`)."""
    rows: dict[_Row, list[tuple[_Op, str | None]]] = {}
    for path, name, op in diff.changes:
        rows.setdefault((path, name), []).append((op, None))
    for moved in diff.moved:
        for row in _causes(rows, moved):
            rows[row].append((moved.op, moved.subject))
    return rows


def _causes(rows: Mapping[_Row, object], moved: _Moved) -> list[_Row]:
    """The changes that caused what an assembly's change moved: the placing changes of ``moved.owner``, the document
    the reason is of, when it has one; otherwise the changes of the documents that can move what the reason is
    about (``moved.sources``), those that place an instance first, so a change elsewhere in the assembly isn't
    credited with it; and when none of those changed or they can't be told, every change that places an instance
    (``_PLACING``, or an occurrence or a subassembly added, removed or changed whole), and with none, every change of
    a kind the expanded assembly is built from."""
    placing = [row for row in rows if _places(row)]
    own = [row for row in placing if row[0] == moved.owner]
    if own:
        return own
    if moved.sources is not None:
        related = [row for row in rows if row[0] in moved.sources and row[0].split("/", 1)[0] in _LAYOUT]
        if related:
            return [row for row in related if _places(row)] or related
    return placing or [row for row in rows if row[0].split("/", 1)[0] in _LAYOUT]


def _places(row: _Row) -> bool:
    path, name = row
    return path.split("/", 1)[0] in _REGROUP and (name is None or name in _PLACING)


def _changes(
    named: set[str],
    path: str,
    name: str | None,
    ops: list[tuple[_Op, str | None]],
    sides: tuple[Mapping[str, dict[str, Any]], Mapping[str, dict[str, Any]]],
) -> list[EntityChange]:
    """The changes of the entity document ``path``, or of its field ``name``, whose table rows are ``ops``, between
    the two sides' documents: one, or one per element of a field that is a vector of numbers on both sides.
    ``named`` are the PNs any interface names."""
    kind = path.split("/", 1)[0]
    was, now = sides[0].get(path), sides[1].get(path)
    key = _key(path, now if now is not None else was)
    if kind in _PART_FILES and key.split("/", 1)[0] in named:
        ops = [*ops, *((_touched(row.bump), subject) for row, subject in ops if subject is None)]
    reasons = _Reasons()
    for row, subject in ops:
        reasons.add(row, subject or key)
    found = reasons.reasons()
    if name is None or was is None or now is None:
        whole: ChangeOp = "added" if was is None else "removed" if now is None else "changed"
        return [EntityChange(kind, key, None, whole, was, now, found)]
    return _field_changes(
        EntityChange(kind, key, name, "changed", was.get(name), now.get(name), found), was, now
    )


def _field_changes(
    change: EntityChange, was: Mapping[str, Any], now: Mapping[str, Any]
) -> list[EntityChange]:
    """``change`` of the field both documents ``was`` and ``now`` may hold: added, removed, changed whole, or one
    change per element of a vector of numbers on both sides."""
    name = change.field
    if name not in was or name not in now:
        return [dataclasses.replace(change, op="added" if name not in was else "removed")]
    if _vector(change.before) and _vector(change.after):
        return [
            dataclasses.replace(change, op=op, before=old, after=new, index=index)
            for index, op, old, new in _elements(change.before, change.after)
        ]
    return [change]


def _vector(value: Any) -> bool:
    """Whether ``value`` is a vector: a list of numbers, ``true`` and ``false`` not among them."""
    return isinstance(value, list) and all(
        isinstance(item, int | float) and not isinstance(item, bool) for item in value
    )


def _elements(before: list[Any], after: list[Any]) -> Iterator[tuple[int, ChangeOp, Any, Any]]:
    """Each element of two vectors that differs, by its index: changed, or added or removed past the shorter."""
    for index in range(max(len(before), len(after))):
        if index >= len(before):
            yield index, "added", None, after[index]
        elif index >= len(after):
            yield index, "removed", before[index], None
        elif canonical_json(before[index]) != canonical_json(after[index]):
            yield index, "changed", before[index], after[index]


def machine_changed(process: str) -> ManifestBumpReason:
    """The bump reason of a machine snapshot of ``process`` that differs between two versions: the table's machine
    row, ``machine.changed``, a patch the agent confirms."""
    return ManifestBumpReason(code=_MACHINE.code, bump=_MACHINE.bump, subject=process, ambiguous=True)


def combined(
    reasons: Iterable[ManifestBumpReason],
) -> tuple[tuple[ManifestBumpReason, ...], ManifestBumpLevel | None]:
    """``reasons`` as a suggestion gives them, one per code and subject with the largest bump and any ambiguity, in
    the suggestion's order, and the largest bump among them, or None for none."""
    held = _Reasons()
    for reason in reasons:
        held.add(_Op(reason.code, reason.bump, reason.ambiguous is True), reason.subject)
    found = held.reasons()
    return found, max((each.bump for each in found), key=_RANK.__getitem__) if found else None


def version_order(version: str, previous: str | None) -> Finding | None:
    """``save.version_order`` when ``version`` can't follow ``previous`` on the mainline: it isn't a valid semver
    of at most ``VERSION_NAME_MAX`` characters, it carries a pre-release suffix, which no mainline version does, or
    it isn't above ``previous``. A ``previous`` that isn't a valid semver leaves no version to follow."""
    core = _core(version)
    before = None if previous is None else _core(previous)
    if len(version) > VERSION_NAME_MAX:
        problem = f"is {len(version):,} characters, past the {VERSION_NAME_MAX} a version name may have"
    elif core is None:
        problem = "isn't a valid semver"
    elif "-" in version:
        problem = "carries a pre-release suffix, which no mainline version does"
    elif previous is not None and before is None:
        problem = f"can't follow {_excerpt(previous)}, which isn't a valid semver"
    elif before is not None and core <= before:
        problem = f"isn't above {previous}, the version it follows"
    else:
        return None
    if not version:
        return error(
            VERSION_ORDER, PROJECT, f"the chosen version is empty, so it {problem} and no version is made"
        )
    shown = _excerpt(version)
    message = f"version {shown} {problem}, so no version is made"
    return error(VERSION_ORDER, PROJECT, message, subject=shown)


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


def _excerpt(text: str) -> str:
    return text if len(text) <= _EXCERPT else f"{text[:_EXCERPT]}…"


def _read_baseline(previous: Baseline) -> dict[str, dict[str, Any]] | Finding:
    """``previous``'s entity documents by their path below ``entities/``, read bounded, or
    ``save.previous_damaged`` for its version or the first document that isn't what a save writes."""
    if _core(previous.version) is None:
        message = f"the previous version's name {_excerpt(previous.version)} isn't a valid semver"
        return error(PREVIOUS_DAMAGED, PROJECT, f"{message}, so no version is suggested after it")
    documents = _read_documents(previous.documents)
    if isinstance(documents, str):
        message = (
            f"the entity document {_excerpt(documents)} of {previous.version} isn't the RFC 8785 JSON object, of at "
            f"most {DOCUMENT_CAP_BYTES:,} bytes nested at most {NESTING_CAP} deep, with the schema and key of its "
            "path, that a save writes, so no version is suggested after it"
        )
        return error(PREVIOUS_DAMAGED, PROJECT, message, subject=_excerpt(documents))
    return documents


def _read_documents(documents: Mapping[str, bytes]) -> dict[str, dict[str, Any]] | str:
    """The entity documents of a version tree by their path below ``entities/``, read bounded, or the path of the
    first one that isn't what a save writes."""
    read: dict[str, dict[str, Any]] = {}
    for path in sorted(documents):
        if not path.startswith(_PREFIX):
            continue
        document = _read_document(documents[path])
        if document is None or not _enveloped(path.removeprefix(_PREFIX), document) or _breaks(document):
            return path
        read[path.removeprefix(_PREFIX)] = document
    return read


def _read_document(data: bytes) -> dict[str, Any] | None:
    if len(data) > DOCUMENT_CAP_BYTES:
        return None
    try:
        document = _loads(data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict) or not _shallow(document):
        return None
    try:
        return document if canonical_json(document) == data else None
    except (ValueError, TypeError, RecursionError):
        return None


def _loads(data: bytes) -> Any:
    """The JSON value of an entity document's bytes, its numbers read as the writer held them: RFC 8785 writes a
    float with no fraction digits as an integer, and never an integer past ``_SAFE_INTEGER``, so such a number is
    that float. Read back, a document's value gives its own bytes again."""
    return json.loads(data, parse_int=_integer)


def _integer(text: str) -> int | float:
    if len(text) <= _SHORT_INTEGER:
        value = int(text)
        if abs(value) < _SAFE_INTEGER:
            return value
    return float(text)


def _enveloped(path: str, document: dict[str, Any]) -> bool:
    """Whether ``document``, at ``path`` below ``entities/``, holds the key that path names and a schema of its
    kind, ``benchhand.<kind>/<n>``, or for the hints ``PN/<process>``, ``benchhand.hints.<process>/<n>``."""
    kind, _, rest = path.partition("/")
    key, schema = document.get("key"), document.get("schema")
    if not isinstance(key, str) or not isinstance(schema, str) or f"{key}.json" != rest:
        return False
    family = f"{HINTS}.{key.rsplit('/', 1)[-1]}" if kind == HINTS else kind
    return re.fullmatch(rf"benchhand\.{re.escape(family)}/[1-9][0-9]*", schema) is not None


def _read_schema(document: Mapping[str, Any]) -> bool:
    """Whether ``document``'s schema is one the entity contract lists, so this benchhand reads its fields; one of
    another schema, a later version or a kind another parser makes, is read by its envelope alone."""
    schema = document.get("schema")
    return isinstance(schema, str) and (
        schema in _CONTRACT_SCHEMAS or _CONTRACT_HINTS.fullmatch(schema) is not None
    )


def _breaks(document: dict[str, Any]) -> bool:
    """Whether ``document``, of a schema the entity contract lists, breaks that contract. One of another schema is
    read by its envelope alone: a later version, or a kind another parser makes."""
    if not _read_schema(document):
        return False
    try:
        return bool(violations(ENTITIES_SCHEMA, document))
    except RecursionError:
        return True


def _shallow(document: dict[str, Any]) -> bool:
    """Whether ``document`` nests arrays and objects at most ``NESTING_CAP`` deep, checked without recursion."""
    stack: list[tuple[Any, int]] = [(document, 1)]
    while stack:
        value, depth = stack.pop()
        if depth > NESTING_CAP:
            return False
        children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
        stack.extend((child, depth + 1) for child in children if isinstance(child, dict | list))
    return True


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
    reasons: _Reasons,
    derived: DerivedVersion,
    machines: Mapping[str, str],
    previous: Baseline,
    before: dict[str, dict[str, Any]],
) -> None:
    after = {
        path.removeprefix(_PREFIX): _loads(data)
        for path, data in derived.documents.items()
        if path.startswith(_PREFIX)
    }
    diff = _entity_side(reasons, previous.documents, derived.documents, before, after)
    touched = diff.touched
    changed = _changed(previous.source, derived.source)
    _inputs(reasons, touched, _changed(previous.inputs, derived.inputs), _bindings(before, after))
    _files(reasons, touched, changed, (*previous.inputs.values(), *derived.inputs.values()))
    for pn, bump in sorted(touched.parts.items()):
        if pn in diff.named:
            reasons.add(_touched(bump), pn)
    for process in _changed(previous.machines, machines):
        reasons.add(_MACHINE, process)
    if not reasons:
        for path in changed:
            reasons.add(_FORMAT, path)


def _entity_side(
    reasons: _Reasons,
    old: Mapping[str, bytes],
    new: Mapping[str, bytes],
    before: Mapping[str, dict[str, Any]],
    after: Mapping[str, dict[str, Any]],
) -> _EntityDiff:
    """The reasons of each entity document whose bytes differ between the trees ``old`` and ``new``, read as
    ``before`` and ``after``, and of what a changed assembly moved."""
    diff = _EntityDiff(
        reasons, _interface_parts(before, after, None), _interface_parts(before, after, _FIT_KINDS)
    )
    for path in sorted(before.keys() | after.keys()):
        if old.get(_PREFIX + path) != new.get(_PREFIX + path):
            diff.entity(path, before.get(path), after.get(path))
    if diff.layout:
        _placements(diff, before, after)
    return diff


def _files(
    reasons: _Reasons, touched: _Touched, changed: Iterable[str], inputs: Iterable[VersionInput]
) -> None:
    """The rows of each captured file that changed. A ``[build.inputs]`` file has its row already, so it takes
    another only when it is also a file of a part's folder, which is that part's model."""
    declared = {entry.path for entry in inputs}
    for path in changed:
        if path not in declared or _part_file(path) is not None:
            _file(reasons, touched, path)


def _changed(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """The names ``before`` and ``after`` hold different values for, one of them absent included."""
    return sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))


def _differs(before: Mapping[str, Any], after: Mapping[str, Any], name: str) -> bool:
    """Whether the JSON field ``name`` differs, one side absent included, by its RFC 8785 bytes: ``true`` isn't
    ``1``, as Python's equality has it."""
    if (name in before) != (name in after):
        return True
    return name in before and canonical_json(before[name]) != canonical_json(after[name])


@dataclass(frozen=True)
class _Moved:
    """A reason of what an assembly's change moved, ``op`` on ``subject``: ``owner`` is the document it is of, when
    one is, and ``sources`` the documents whose change can cause it, None when they can't be told."""

    op: _Op
    subject: str
    owner: str | None = None
    sources: frozenset[str] | None = None


@dataclass
class _EntityDiff:
    """The entity side of the comparison: ``named`` are the PNs any interface names, ``fitted`` those a fit or
    contact interface names, ``touched`` the parts whose geometry inputs changed, ``layout`` whether a document
    the expanded assembly is built from changed, ``placed`` whether an occurrence or a subassembly was added or
    removed or a field of one that places an instance (``_PLACING``) changed, and ``regrouped`` the occurrences and
    subassemblies whose ``parent`` changed, by kind. ``changes`` are the table rows found, each with the path of
    its document below ``entities/`` and the field it is of, or ``None`` for the document as a whole. ``moved`` are
    the reasons of what the assembly's change moved, each with the document it is of, when one is, and its
    subject."""

    reasons: _Reasons
    named: set[str]
    fitted: set[str]
    touched: _Touched = field(default_factory=lambda: _Touched())
    layout: bool = False
    placed: bool = False
    regrouped: list[tuple[str, str]] = field(default_factory=list)
    changes: list[tuple[str, str | None, _Op]] = field(default_factory=list)
    moved: list[_Moved] = field(default_factory=list)

    def move(
        self, op: _Op, subject: str, owner: str | None = None, sources: frozenset[str] | None = None
    ) -> None:
        """A reason of what the assembly's change moved, on the entity side's reasons and kept for its changes."""
        self.reasons.add(op, subject)
        self.moved.append(_Moved(op, subject, owner, sources))

    def entity(self, path: str, before: dict[str, Any] | None, after: dict[str, Any] | None) -> None:
        """The reasons of one entity document whose bytes changed, ``before`` and ``after`` the change, either
        absent."""
        kind = path.split("/", 1)[0]
        key = _key(path, after if after is not None else before)
        rule = _KINDS.get(kind, _UNKNOWN_KIND)
        self.layout = self.layout or kind in _LAYOUT
        if before is None or after is None:
            found = [(None, self._added_or_removed(kind, key, rule, removed=after is None))]
        else:
            found = self._changed(kind, key, rule, before, after)
        for name, op in found:
            self.reasons.add(op, key)
            self.changes.append((path, name, op))
            if kind in _PART_FILES:
                self.touched.add(key.split("/", 1)[0], op.bump)

    def _added_or_removed(self, kind: str, key: str, rule: _Kind, *, removed: bool) -> _Op:
        """The reason of an entity document added, or removed when ``removed``."""
        self.placed = self.placed or kind in _REGROUP
        if not removed:
            return rule.added
        if kind == "part" and key in self.named:
            return _NAMED_PART_REMOVED
        return rule.removed

    def _changed(
        self, kind: str, key: str, rule: _Kind, before: dict[str, Any], after: dict[str, Any]
    ) -> list[tuple[str | None, _Op]]:
        """The reasons of an entity document both versions hold, field by field."""
        found = [
            (name, self._field(kind, key, name, op)) for name, op in _field_ops(kind, rule, before, after)
        ]
        if (
            kind == "part"
            and key in self.fitted
            and _readable(before, after)
            and _material_differs(before, after)
        ):
            whole = any(name is None for name, _ in found)
            found.append((None if whole else "material", _FIT_MATERIAL))
        return found

    def _field(self, kind: str, key: str, name: str | None, op: _Op) -> _Op:
        if kind in _REGROUP and name in _PLACING:
            self.placed = True
            if name == "parent":
                self.regrouped.append((kind, key))
        return op


_NO_MATERIAL = object()


def _readable(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    """Whether this benchhand reads the fields of both sides' documents (:func:`_read_schema`): no field of one it
    doesn't read is compared, so its change is the whole document's, with no reason of a field."""
    return _read_schema(before) and _read_schema(after)


def _material_differs(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Whether a part's ``material`` differs, one side absent included, by its RFC 8785 bytes, as each side holds
    it: under ``raw`` for a part kept whole there. A ``raw`` that isn't a table holds no material to compare."""
    was, now = _material(before), _material(after)
    if was is None or now is None:
        return False
    if (was is _NO_MATERIAL) != (now is _NO_MATERIAL):
        return True
    return was is not _NO_MATERIAL and canonical_json(was) != canonical_json(now)


def _material(document: dict[str, Any]) -> Any:
    """The ``material`` a part's document holds, ``_NO_MATERIAL`` for none, or None when it can't be read."""
    table: Any = document["raw"] if "raw" in document else document
    if not isinstance(table, dict):
        return None
    return table.get("material", _NO_MATERIAL)


def _key(path: str, document: dict[str, Any] | None) -> str:
    key = None if document is None else document.get("key")
    if isinstance(key, str) and key:
        return key
    return path.split("/", 1)[-1].removesuffix(".json")


def _field_ops(
    kind: str, rule: _Kind, before: dict[str, Any], after: dict[str, Any]
) -> Iterator[tuple[str | None, _Op]]:
    """The bump of each field that changed, by its name. A document kept ``raw`` on either side, or of another
    schema, or of a schema this benchhand doesn't read on either side, even one both sides share, changes as a
    whole, named ``None``."""
    if "raw" in before or "raw" in after or _differs(before, after, "schema") or not _readable(before, after):
        yield None, rule.changed
        return
    for name in sorted(before.keys() | after.keys()):
        if name in _ENVELOPE or not _differs(before, after, name):
            continue
        if kind == "requirement" and name == "status" and after.get(name) == _WAIVED:
            yield name, _REQUIREMENT_WAIVED
        else:
            yield name, rule.fields.get(name, rule.changed)


def _placements(
    diff: _EntityDiff,
    before: Mapping[str, dict[str, Any]],
    after: Mapping[str, dict[str, Any]],
) -> None:
    """The reasons of what the changed assembly moved, judged without matching one version's instances to the
    other's. An occurrence whose instances take each role as often as before, at the same world poses, changed
    nothing; one whose roles are counted otherwise is a minor, and one whose roles are mixed and whose poses or
    roles moved among its placements a minor the agent confirms, as which placement ships may have changed. An
    interface whose ends sit otherwise (:meth:`Fit.moved`) is ``semver.interface_fit_moved``. When either side
    can't be expanded, a ``parent`` change takes its kind's minor and, when a placement changed, every interface
    both sides hold is asked about; so is each interface whose fit is unknown on either side."""
    old, new = placements(before), placements(after)
    shared = sorted(_interfaces(before) & _interfaces(after))
    sources = Sources((before, after))
    if old is None or new is None:
        _unexpanded(diff, shared, sources)
        return
    for op, ident in _roles(old, new):
        diff.move(op, ident, f"occurrence/{ident}.json", sources.of_occurrence(ident))
    for key in shared:
        was, now = _fit(old, key), _fit(new, key)
        moved = diff.placed if was is None or now is None else was.moved(now)
        if moved:
            diff.move(_FIT_MOVED, key, sources=sources.of_interface(key))


def _unexpanded(diff: _EntityDiff, shared: Iterable[str], sources: Sources) -> None:
    """A side that can't be expanded: each ``parent`` change takes its kind's minor and, when a placement changed,
    every interface both sides hold, ``shared``, is asked about."""
    for kind, key in diff.regrouped:
        diff.move(_KINDS[kind].changed, key, f"{kind}/{key}.json")
    if diff.placed:
        for key in shared:
            diff.move(_FIT_MOVED, key, sources=sources.of_interface(key))


def _fit(placed: Placements, key: str) -> Fit | None:
    return None if placed.fits is None else placed.fits.get(key)


def _roles(old: Placements, new: Placements) -> list[tuple[_Op, str]]:
    """The reason of each occurrence whose roles changed, with its id."""
    found: list[tuple[_Op, str]] = []
    for ident in sorted(old.roles.keys() & new.roles.keys()):
        was, now = old.roles[ident], new.roles[ident]
        if was == now:
            continue
        counted = _role_counts(was)
        if counted != _role_counts(now):
            found.append((_ROLE_CHANGED, ident))
        elif len(counted) > 1:
            found.append((_ROLE_MOVED, ident))
    return found


def _role_counts(placed: Counter[tuple[Any, str]]) -> Counter[str]:
    counted: Counter[str] = Counter()
    for (_, role), count in placed.items():
        counted[role] += count
    return counted


def _interfaces(documents: Mapping[str, dict[str, Any]]) -> set[str]:
    return {_key(path, doc) for path, doc in documents.items() if path.startswith("interface/")}


def _interface_parts(
    before: Mapping[str, dict[str, Any]], after: Mapping[str, dict[str, Any]], kinds: frozenset[str] | None
) -> set[str]:
    """The PNs an interface of ``kinds`` (any, when ``None``) names at an end, before or after the change: an
    end's ``occ`` is a PN, or an occurrence of the part it places. Any interface also names, for the named-part
    index (``kinds`` ``None``), the parts its ``fasteners`` place. A ``kind`` that isn't a string, which its schema
    finding reports, is no fit."""
    named: set[str] = set()
    for documents in (before, after):
        parts = {_key(path, doc) for path, doc in documents.items() if path.startswith("part/")}
        placed = {
            _key(path, doc): doc.get("pn")
            for path, doc in documents.items()
            if path.startswith("occurrence/")
        }
        for path, doc in documents.items():
            if not path.startswith("interface/"):
                continue
            kind = doc.get("kind")
            if kinds is None:
                named.update(_placing(_fasteners(doc), parts, placed))
            if kinds is None or (isinstance(kind, str) and kind in kinds):
                named.update(_placing(_ends(doc), parts, placed))
    return named


def _ends(interface: dict[str, Any]) -> Iterator[Any]:
    for end in (interface.get("a"), interface.get("b")):
        yield end.get("occ") if isinstance(end, dict) else None


def _fasteners(interface: dict[str, Any]) -> list[Any]:
    fasteners = interface.get("fasteners")
    return fasteners if isinstance(fasteners, list) else []


def _placing(names: Iterable[Any], parts: set[str], placed: Mapping[str, Any]) -> Iterator[str]:
    """The PN each of ``names`` is, or the PN of the occurrence it is."""
    for occ in names:
        if not isinstance(occ, str):
            continue
        pn = occ if occ in parts else placed.get(occ)
        if isinstance(pn, str):
            yield pn


def _bindings(*sides: Mapping[str, dict[str, Any]]) -> dict[str, set[str]]:
    """The PNs that bind each ``[build.inputs]`` name, on either side, indexed once."""
    bound: dict[str, set[str]] = {}
    for documents in sides:
        for path, doc in documents.items():
            name = doc.get("input")
            if path.startswith("input/") and isinstance(name, str):
                bound.setdefault(name, set()).add(_key(path, doc).split("/", 1)[0])
    return bound


def _inputs(
    reasons: _Reasons, touched: _Touched, changed: Iterable[str], bound: Mapping[str, set[str]]
) -> None:
    """``semver.input_changed`` for each ``[build.inputs]`` entry added, removed, moved or whose bytes changed, and
    each part that binds it, before or after, touched."""
    for name in changed:
        reasons.add(_INPUT, name)
        for pn in bound.get(name, ()):
            touched.add(pn, _INPUT.bump)


def _part_file(path: str) -> str | None:
    """The PN whose folder holds the file ``path``, at any depth below it, as a part's ``model`` and ``step`` may
    be (contract project/part, PartFilePath)."""
    parts = PurePosixPath(path).parts
    return parts[1] if len(parts) >= 3 and parts[0] == "parts" else None


def _file(reasons: _Reasons, touched: _Touched, path: str) -> None:
    """The reason of a captured file that changed, by the row that names it. A project file's change is its
    entities', so it adds none here, but for a file of an exploration: any change there is ``exploration.changed``,
    one that leaves its entity as it was too, such as a comment, under the entity's key."""
    top = PurePosixPath(path).parts[0]
    place = exploration_path(path)
    if place is not None:
        folder, number = place
        reasons.add(
            _EXPLORATION, folder_key(folder) if number is None else round_key(folder_key(folder), number)
        )
    elif path == CONFIG_FILE:
        reasons.add(_SETTINGS, path)
    elif path == "spec.md":
        reasons.add(_SPEC, path)
    elif is_project_file(path):
        return
    elif (pn := _part_file(path)) is not None:
        reasons.add(_MODEL, pn)
        touched.add(pn, _MODEL.bump)
    elif top == "lib":
        reasons.add(_LIB, path)
    elif top == "assets":
        reasons.add(_ASSET, path)
    elif top == "rules":
        reasons.add(_RULES, path)
    elif top == EXPLORATIONS_DIR:
        reasons.add(_EXPLORATION, path)
    else:
        reasons.add(_FILE, path)


def semver_core(version: str) -> tuple[int, int, int] | None:
    """The (major, minor, patch) of ``version``, or None when it isn't a valid semver of at most ``VERSION_CAP``
    characters: the one version parser of the suggester, the save and the tag reader."""
    return _core(version)


def _core(version: str) -> tuple[int, int, int] | None:
    """The core of ``version``, or none when it isn't a valid semver of at most ``VERSION_CAP`` characters; the
    length is checked before the pattern runs or any number is converted."""
    if len(version) > VERSION_CAP:
        return None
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
