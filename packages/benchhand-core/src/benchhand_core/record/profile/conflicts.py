# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conflicts between the project profile and the rest of the record (spec 005, FR-009; research R12).

Each kind of FR-009 is one function of `KINDS`, which `conflicts` runs in turn. A kind gives one `profile.conflict`
for each pair it finds: the profile field, as the finding's path and pointer, and the record value it conflicts
with, which the message names by its file and JSON Pointer, with a safe label (a PN, a requirement or interface id)
as its subject. A finding never quotes a record string (FR-082).

The kinds and their names, as the prototype's `flow_profile_gate.conflicts` gave them:

- `fea_off`: FEA off against a requirement whose verification step is `fea`;
- `stack_up_off`: stack-up off against a critical interface;
- `fea_without_critique`: FEA on against a light or no critique;
- `supports_free`: support-free printing against a part whose FDM operation plans supports;
- `pip_not_offered`, `pip_overhang_unchecked`, `pip_play_too_tight`: a print-in-place joint against declining
  print-in-place, an unchecked overhang, or a required clearance tighter than a print-in-place clearance;
- `safety_off`, `regulated_off`: any off or light answer under a safety-critical service class, or under the
  regulated rigor of design/policy.yaml.

The prototype's FEA-off conflict also held against an authored FEA case (`hw/analysis/cases/<ID>/case.yaml`). Record
version 3 has no FEA case file, contract or reader yet, so that half isn't checked here.

Every function takes the documents as their files state them (`as_json`) and reads a value of the wrong shape as
absent, so no input crashes it (FR-047)."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, pointer

CONFLICT = "profile.conflict"
PROFILE = ("flow", "profile")
FDM = (*PROFILE, "processes", "fdm")
OFF_ANSWERS = (
    (("stack_up",), "off"),
    (("critique",), "light"),
    (("critique",), "off"),
    *(
        (("processes", "fdm", name), "off")
        for name in ("supports", "overhang_deg", "bridge_mm", "min_wall_mm", "min_feature_mm", "warp")
    ),
)
"""Each answer below `flow.profile` that turns a check off or makes it light, by its path and value."""
PLANNED_SUPPORTS = frozenset({"reachable_noncritical", "finished_critical"})


@dataclass(frozen=True)
class Record:
    """The documents a conflict reads, each as its file states it; a document that didn't read is None."""

    product: Mapping[str, Any]
    requirements: Any = None
    interfaces: Any = None
    parts: Mapping[str, Any] = field(default_factory=dict)
    policy: Any = None

    @property
    def profile(self) -> Any:
        return at(self.product, *PROFILE)


Where = tuple[str | int, ...]


def conflicts(record: Record) -> list[Finding]:
    """Every `profile.conflict` of `record`, kind by kind. A product with no profile conflicts with nothing."""
    if not isinstance(record.profile, Mapping):
        return []
    return [finding for _name, kind in KINDS for finding in kind(record)]


def at(node: Any, *keys: str | int) -> Any:
    """The value at `keys` below `node`, or None where a step is missing or of the wrong shape."""
    for key in keys:
        if isinstance(key, int):
            node = node[key] if isinstance(node, list) and 0 <= key < len(node) else None
        elif isinstance(node, Mapping):
            node = node.get(key)
        else:
            return None
    return node


def items(node: Any, *keys: str) -> Iterator[tuple[int, Mapping[str, Any]]]:
    """Each mapping of the list at `keys` below `node`, with its index; a list of another shape counts as empty."""
    found = at(node, *keys)
    if isinstance(found, list):
        yield from ((index, item) for index, item in enumerate(found) if isinstance(item, Mapping))


def conflict(
    name: str, field_at: Where, other: tuple[str, Where], why: str, subject: str | None = None
) -> Finding:
    """One conflict of kind `name`: the profile field at `field_at` against the value at `other`, a project path
    and the path into that document."""
    path, where = other
    message = f"{name}: {why}; it conflicts with {path} at {pointer(*where)}"
    return error(CONFLICT, documents.PRODUCT.path, message, pointer=pointer(*field_at), subject=subject)


def _label(item: Mapping[str, Any]) -> str | None:
    """An id the contract gave a pattern, safe to name (FR-082), or None."""
    ident = item.get("id")
    return ident if isinstance(ident, str) else None


def _fea_enabled(record: Record) -> object:
    return at(record.profile, "fea", "enabled")


def fea_off(record: Record) -> Iterator[Finding]:
    """FEA off against each requirement that FEA verifies."""
    if _fea_enabled(record) is not False:
        return
    for index, requirement in items(record.requirements, "requirements"):
        if at(requirement, "verification", "step") == "fea":
            where = ("requirements", index, "verification", "step")
            why = "flow.profile turns FEA off, but a requirement is verified by FEA"
            yield conflict(
                "fea_off",
                (*PROFILE, "fea", "enabled"),
                (documents.REQUIREMENTS.path, where),
                why,
                _label(requirement),
            )


def stack_up_off(record: Record) -> Iterator[Finding]:
    """Stack-up off against each interface known to be critical."""
    if at(record.profile, "stack_up") != "off":
        return
    for index, interface in items(record.interfaces, "interfaces"):
        critical = at(interface, "functional", "critical")
        if at(critical, "status") == "known" and at(critical, "value") is True:
            where = ("interfaces", index, "functional", "critical")
            why = "flow.profile turns stack-up off, but an interface is critical"
            yield conflict(
                "stack_up_off",
                (*PROFILE, "stack_up"),
                (documents.INTERFACES.path, where),
                why,
                _label(interface),
            )


def fea_without_critique(record: Record) -> Iterator[Finding]:
    """FEA on against a light or no critique."""
    critique = at(record.profile, "critique")
    if _fea_enabled(record) is True and critique in ("light", "off"):
        why = f"flow.profile runs FEA with critique {critique}, so no full review checks its result"
        other = (documents.PRODUCT.path, (*PROFILE, "fea", "enabled"))
        yield conflict("fea_without_critique", (*PROFILE, "critique"), other, why)


def supports_free(record: Record) -> Iterator[Finding]:
    """Support-free printing against each FDM operation of a part that plans supports."""
    if at(record.product, *FDM, "supports") != "free":
        return
    for pn, part in record.parts.items():
        for index, operation in items(part, "intent", "route"):
            if at(operation, "kind") == "fdm" and at(operation, "supports", "strategy") in PLANNED_SUPPORTS:
                where = ("intent", "route", index, "supports", "strategy")
                why = "flow.profile asks for support-free printing, but a part's FDM operation plans supports"
                yield conflict("supports_free", (*FDM, "supports"), (documents.part(pn).path, where), why, pn)


def _joints(record: Record) -> Iterator[tuple[Where, Mapping[str, Any]]]:
    """Each print-in-place joint of an interface: its path in interfaces.yaml, and its interface."""
    for index, interface in items(record.interfaces, "interfaces"):
        for joint, _item in items(interface, "functional", "print_in_place"):
            yield ("interfaces", index, "functional", "print_in_place", joint), interface


def pip_not_offered(record: Record) -> Iterator[Finding]:
    """Declining print-in-place, which is the default, against each print-in-place joint."""
    if at(record.product, *FDM, "print_in_place") is True:
        return
    for where, interface in _joints(record):
        why = "flow.profile declines print-in-place, but an interface prints a joint in place"
        other = (documents.INTERFACES.path, where)
        yield conflict("pip_not_offered", (*FDM, "print_in_place"), other, why, _label(interface))


def pip_overhang_unchecked(record: Record) -> Iterator[Finding]:
    """An unchecked overhang against each print-in-place joint, whose gap is printed over."""
    if at(record.product, *FDM, "overhang_deg") != "off":
        return
    for where, interface in _joints(record):
        why = "flow.profile leaves the overhang unchecked, but an interface prints a joint in place"
        other = (documents.INTERFACES.path, where)
        yield conflict("pip_overhang_unchecked", (*FDM, "overhang_deg"), other, why, _label(interface))


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def pip_play_too_tight(record: Record) -> Iterator[Finding]:
    """A print-in-place interface whose required clearance is tighter than a numeric print-in-place clearance."""
    for index, interface in items(record.interfaces, "interfaces"):
        required = _number(at(interface, "min_clearance_mm"))
        if required is None or not list(items(interface, "functional", "print_in_place")):
            continue
        for axis in ("xy", "z"):
            clearance = _number(at(record.product, *FDM, "pip_clearance_mm", axis))
            if clearance is not None and required < clearance:
                why = (
                    f"the print-in-place clearance {axis} of {clearance:g} mm is wider than an interface's "
                    f"required clearance of {required:g} mm"
                )
                other = (documents.INTERFACES.path, ("interfaces", index, "min_clearance_mm"))
                field_at = (*FDM, "pip_clearance_mm", axis)
                yield conflict("pip_play_too_tight", field_at, other, why, _label(interface))


def _off_answers(record: Record) -> Iterator[tuple[Where, str]]:
    """Each answer of the profile that turns a check off or makes it light: its path from the root, its value."""
    if _fea_enabled(record) is False:
        yield (*PROFILE, "fea", "enabled"), "off"
    for path, value in OFF_ANSWERS:
        if at(record.profile, *path) == value:
            yield (*PROFILE, *path), value


def _strict(name: str, record: Record, other: tuple[str, Where], reason: str) -> Iterator[Finding]:
    for field_at, value in _off_answers(record):
        why = (
            f"flow.profile answers {value} at {pointer(*field_at)}, and {reason} leaves no check off or light"
        )
        yield conflict(name, field_at, other, why)


def safety_off(record: Record) -> Iterator[Finding]:
    """Each off or light answer under a safety-critical service class."""
    service = at(record.product, "use_case", "service_class")
    if at(service, "status") == "known" and at(service, "value") == "safety_critical":
        other = (documents.PRODUCT.path, ("use_case", "service_class", "value"))
        yield from _strict("safety_off", record, other, "a safety-critical service class")


def regulated_off(record: Record) -> Iterator[Finding]:
    """Each off or light answer under the regulated rigor of design/policy.yaml."""
    if at(record.policy, "rigor") == "regulated":
        other = (documents.POLICY.path, ("rigor",))
        yield from _strict("regulated_off", record, other, "the regulated rigor")


KINDS: tuple[tuple[str, Callable[[Record], Iterator[Finding]]], ...] = (
    ("fea_off", fea_off),
    ("stack_up_off", stack_up_off),
    ("fea_without_critique", fea_without_critique),
    ("supports_free", supports_free),
    ("pip_not_offered", pip_not_offered),
    ("pip_overhang_unchecked", pip_overhang_unchecked),
    ("pip_play_too_tight", pip_play_too_tight),
    ("safety_off", safety_off),
    ("regulated_off", regulated_off),
)
