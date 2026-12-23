# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The domains of dependency fingerprints, the families of finding codes that read them and the subject key (see `record.evidence.fingerprints`)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from benchhand_contracts.models.record.assembly_schema import Role

DOMAINS = (
    "use_case",
    "load",
    "environment",
    "material",
    "condition",
    "lot",
    "process",
    "route",
    "capability",
    "setup",
    "orientation",
    "finish",
    "geometry",
    "interface",
    "occurrences",
    "criterion",
    "source",
    "appearance",
)


_EVERYTHING = frozenset(DOMAINS) - {"appearance", "occurrences"}


OPT_IN = frozenset(DOMAINS) - _EVERYTHING


_JUDGED = frozenset({"criterion", "source"})


_MAKING = frozenset(
    {"process", "route", "capability", "setup", "orientation", "finish", "material", "condition"}
)


_ENGINEERING = _JUDGED | {
    "use_case",
    "geometry",
    "material",
    "condition",
    "load",
    "environment",
    "orientation",
    "process",
    "route",
    "finish",
}


# The domains each check family depends on; the longest matching prefix decides (impact.py:101).
FAMILY_DOMAINS: tuple[tuple[str, frozenset[str]], ...] = (
    ("cad.", frozenset({"geometry"})),
    ("cad.glb_step_agreement", frozenset({"geometry", "occurrences"})),
    ("cad.product_exports", frozenset({"geometry", "occurrences"})),
    ("cad.declared_dimensions", frozenset({"occurrences"})),
    ("route.", _JUDGED | _MAKING),
    ("process.", _JUDGED | _MAKING | {"geometry"}),
    ("purchase.", _JUDGED | {"process", "route", "load", "environment", "geometry", "occurrences"}),
    ("optical.", _JUDGED | {"material", "process", "route", "finish"}),
    ("engineering.", _ENGINEERING),
    ("engineering.stop_reaction", _ENGINEERING | {"interface"}),
    ("feature.", _JUDGED | _MAKING | {"geometry", "interface"}),
    (
        "interface.",
        _JUDGED
        | {
            "geometry",
            "interface",
            "material",
            "condition",
            "process",
            "route",
            "capability",
            "finish",
            "load",
        }
        | {"environment"},
    ),
    (
        "contact.",
        _JUDGED | {"geometry", "interface", "material", "condition", "finish", "load", "environment"},
    ),
    ("motion.", _JUDGED | {"geometry", "interface", "material", "finish", "load", "process"}),
    ("assembly.", _JUDGED | {"geometry", "interface"}),
    (
        "function.",
        _JUDGED
        | {"geometry", "material", "condition", "load", "environment", "interface", "process", "finish"},
    ),
    ("export.3mf", frozenset({"geometry", "material", "appearance"})),
    ("requirement.", _EVERYTHING),
    ("policy.", _EVERYTHING),
)


# Obligations the record itself decides, recomputed on every read and never stale (impact.py:135).
RECORD_FAMILIES = ("intent.", "assembly.joint", "existing.")


# A part that records no model_frame is modelled in assembly zero (assembly_data.py:33).
DEFAULT_FRAME = "assembly_zero"


# The item subjects of spec 012's approval scope that are no obligation's subject (spec 012 FR-048): the record's one
# concept and one envelope, each with its kind as its id, and joint:<J-id> for each assembly.yaml joint.
CONCEPT = "concept"


ENVELOPE = "envelope"


JOINT = "joint:"


# The family whose evidence reads the access projection of a step: the parts its tool access cites as envelope join
# the step's members (FR-053), with the composed poses and geometry of the occurrences the access check reads.
# Installation order and closure (assembly.order) read none of them.
ACCESS = "assembly.access"


# The family whose evidence reads the export projection of the product: each shipped occurrence's group, label and frame.
EXPORT = "cad.product_exports"


PRODUCT = "product"


# The part fields a product export groups, labels and places a part by (roles.py `_resolve`, the part's model frame),
# fingerprinted as the record states them only when its occurrences don't resolve (fail closed).
EXPORT_FIELDS = ("make_buy", "purchased_class", "title", "rev", "model_frame")


# The roles whose occurrences a product export ships: context and tooling stay in the scene (FR-041).
SHIPPED = frozenset({Role.product, Role.kit})


# The step fields no product export reads, left out of the product's export projection. A shipped occurrence's
# placement comes from its occurrence and subassembly entries (`rules.assembly.inventory`), its group and label from
# `roles.resolve_occurrences` and the parts, and an exploded view's offsets from the drawing's `explode`. A step's
# travel direction (FR-028) and its retaining steps (FR-018) are read by the order, closure and access checks. The
# export tree's inventory also counts the `retained_by` ids against the assembly size limit, but assessment enforces
# that limit before it judges a ledger entry, so neither field changes the contents of an export that passes it.
# Every other step field stays in the projection: over-stale is the safe side.
EXPORT_UNREAD_STEP_FIELDS = ("direction", "retained_by")


def family_domains(family: str) -> frozenset[str]:
    """impact.py:138: an unlisted family depends on every domain but the opt-in ones."""
    best = max((prefix for prefix, _ in FAMILY_DOMAINS if family.startswith(prefix)), key=len, default=None)
    return dict(FAMILY_DOMAINS)[best] if best is not None else _EVERYTHING


def is_access(family: str | None) -> bool:
    """Whether `family` is assembly.access, the one family that reads a step's access projection (FR-053)."""
    return family is not None and family.startswith(ACCESS)


def reads_projection(family: str | None, key: str) -> bool:
    """Whether evidence of `family` on subject `key` reads that subject's family projection (`access_fingerprints`)
    rather than its shared fingerprints: assembly.access on a step, and cad.product_exports on the product."""
    if family is None:
        return False
    if is_access(family):
        return key.startswith("op:")
    return family.startswith(EXPORT) and key == PRODUCT


def subject_key(subject: Mapping[str, Any]) -> str:
    """The fingerprinted subject: a PN, an IF, op:<id>, a REQ or product (impact.py:144)."""
    if subject.get("PN"):
        return str(subject["PN"])
    if subject.get("interface"):
        return str(subject["interface"])
    if subject.get("assembly_operation"):
        return f"op:{subject['assembly_operation']}"
    if subject.get("requirements"):
        return str(list(subject["requirements"])[0])
    return "product"
