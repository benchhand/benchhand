# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conflicts between the project profile and the rest of the record (spec 005, FR-009 and FR-083; research R12).

Each kind of FR-009 is one function of `KINDS`, which `conflicts` runs in turn. A kind gives one `profile.conflict`
for each pair it finds. The finding sits at the record value the profile conflicts with, by its file and JSON
Pointer, with a safe label (a PN, a requirement, interface or case id) as its subject, and its message names the
profile field. Two findings of one code never share a location (FR-083): each requirement, interface, joint, part
operation and case is its own location. A conflict of two profile fields sits at one of them, and one under a
safety-critical service class or the regulated rigor sits at the off or light answer, naming the service class, the
rigor or both. A finding never quotes a record string (FR-082).

The kinds and their names, as the prototype's `flow_profile_gate.conflicts` gave them:

- `fea_off`: FEA off against a requirement whose verification step is `fea`, or an authored FEA case under
  `design/analysis/cases/` (`cases.authored_cases`);
- `stack_up_off`: stack-up off against a critical interface;
- `fea_without_critique`: FEA on against a light or no critique;
- `supports_free`: support-free printing against a part whose FDM operation plans supports;
- `pip_not_offered`, `pip_overhang_unchecked`, `pip_play_too_tight`: a print-in-place joint against declining
  print-in-place, an unchecked overhang over its gap, or a required clearance tighter than a print-in-place
  clearance;
- `safety_off`, `regulated_off`: any off or light answer under a safety-critical service class, or under the
  regulated rigor of design/policy.yaml.

The prototype read an authored case's `case.yaml` to tell an FEA case from a stack-up case, and so does the check
(`cases.authored_cases`, a bounded read): a case whose `contributors` is a list and that names no key of the FEA format
is a stack-up case and conflicts with nothing. A case that can't be told apart, or whose `case.yaml` doesn't read, stays a conflict.
An interface that cites a case as its stack-up case doesn't exempt it, since a stale or mistaken citation would hide an
FEA case.

Every function takes the documents as their files state them (`as_json`) and reads a value of the wrong shape as
absent, so no input crashes it (FR-047)."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.profile.cases import CASES_DIR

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
    """The documents a conflict reads, each as its file states it; a document that didn't read is None. `cases`
    are the authored cases (`cases.authored_cases`): a case folder's id, or None for any other entry."""

    product: Mapping[str, Any]
    requirements: Any = None
    interfaces: Any = None
    parts: Mapping[str, Any] = field(default_factory=dict)
    policy: Any = None
    cases: tuple[str | None, ...] = ()

    @property
    def profile(self) -> Any:
        return at(self.product, *PROFILE)


Where = tuple[str | int, ...]
Place = tuple[str, Where | None]
"""A location: a project path, and the path into that document, or None for the file as a whole."""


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


def _shown(place: Place) -> str:
    path, where = place
    return path if where is None else f"{path} at {pointer(*where)}"


def conflict(
    name: str, place: Place, others: Sequence[Place], why: str, subject: str | None = None
) -> Finding:
    """One conflict of kind `name` at `place`, against each of `others`, which the message names."""
    path, where = place
    message = f"{name}: {why}; it conflicts with {' and '.join(_shown(other) for other in others)}"
    found_at = None if where is None else pointer(*where)
    return error(CONFLICT, path, message, pointer=found_at, subject=subject)


def profile_field(*keys: str) -> Place:
    """The location of the profile field at `keys` below the product."""
    return documents.PRODUCT.path, keys


def _label(item: Mapping[str, Any]) -> str | None:
    """An id the contract gave a pattern, safe to name (FR-082), or None."""
    ident = item.get("id")
    return ident if isinstance(ident, str) else None


def _fea_enabled(record: Record) -> object:
    return at(record.profile, "fea", "enabled")


def fea_off(record: Record) -> Iterator[Finding]:
    """FEA off against each requirement that FEA verifies, and each authored FEA case."""
    if _fea_enabled(record) is not False:
        return
    enabled = profile_field(*PROFILE, "fea", "enabled")
    for index, requirement in items(record.requirements, "requirements"):
        if at(requirement, "verification", "step") == "fea":
            where = ("requirements", index, "verification", "step")
            why = "flow.profile turns FEA off, but a requirement is verified by FEA"
            place = (documents.REQUIREMENTS.path, where)
            yield conflict("fea_off", place, [enabled], why, _label(requirement))
    for path, subject in _fea_cases(record):
        why = "flow.profile turns FEA off, but the record holds an authored FEA case"
        yield conflict("fea_off", (path, None), [enabled], why, subject)


def _fea_cases(record: Record) -> list[tuple[str, str | None]]:
    """The location of each authored case folder, with its id as the subject. Any other authored entry is the
    case folder's, once, since its name isn't safe to show."""
    found = {CASES_DIR if name is None else f"{CASES_DIR}/{name}": name for name in record.cases}
    return sorted(found.items())


def _interfaces(record: Record) -> Iterator[tuple[int, Mapping[str, Any]]]:
    return items(record.interfaces, "interfaces")


def stack_up_off(record: Record) -> Iterator[Finding]:
    """Stack-up off against each interface known to be critical."""
    if at(record.profile, "stack_up") != "off":
        return
    for index, interface in _interfaces(record):
        critical = at(interface, "functional", "critical")
        if at(critical, "status") == "known" and at(critical, "value") is True:
            place = (documents.INTERFACES.path, ("interfaces", index, "functional", "critical"))
            why = "flow.profile turns stack-up off, but an interface is critical"
            yield conflict(
                "stack_up_off", place, [profile_field(*PROFILE, "stack_up")], why, _label(interface)
            )


def fea_without_critique(record: Record) -> Iterator[Finding]:
    """FEA on against a light or no critique, at the FEA setting: a safety-critical conflict can sit at the
    critique."""
    critique = at(record.profile, "critique")
    if _fea_enabled(record) is True and critique in ("light", "off"):
        why = f"flow.profile runs FEA with critique {critique}, so no full review checks its result"
        place = profile_field(*PROFILE, "fea", "enabled")
        yield conflict("fea_without_critique", place, [profile_field(*PROFILE, "critique")], why)


def supports_free(record: Record) -> Iterator[Finding]:
    """Support-free printing against each FDM operation of a part that plans supports."""
    if at(record.product, *FDM, "supports") != "free":
        return
    for pn, part in record.parts.items():
        for index, operation in items(part, "intent", "route"):
            if at(operation, "kind") == "fdm" and at(operation, "supports", "strategy") in PLANNED_SUPPORTS:
                place = (documents.part(pn).path, ("intent", "route", index, "supports", "strategy"))
                why = "flow.profile asks for support-free printing, but a part's FDM operation plans supports"
                yield conflict("supports_free", place, [profile_field(*FDM, "supports")], why, pn)


def _joints(record: Record) -> Iterator[tuple[Where, Mapping[str, Any]]]:
    """Each print-in-place joint of an interface: its path in interfaces.yaml, and its interface."""
    for index, interface in _interfaces(record):
        for joint, _item in items(interface, "functional", "print_in_place"):
            yield ("interfaces", index, "functional", "print_in_place", joint), interface


def pip_not_offered(record: Record) -> Iterator[Finding]:
    """Declining print-in-place, which is the default, against each print-in-place joint."""
    if at(record.product, *FDM, "print_in_place") is True:
        return
    for where, interface in _joints(record):
        why = "flow.profile declines print-in-place, but an interface prints a joint in place"
        place = (documents.INTERFACES.path, where)
        others = [profile_field(*FDM, "print_in_place")]
        yield conflict("pip_not_offered", place, others, why, _label(interface))


def pip_overhang_unchecked(record: Record) -> Iterator[Finding]:
    """An unchecked overhang against the gap features of each print-in-place joint, which are printed over."""
    if at(record.product, *FDM, "overhang_deg") != "off":
        return
    for where, interface in _joints(record):
        why = "flow.profile leaves the overhang unchecked, but an interface prints a joint's gap over it"
        place = (documents.INTERFACES.path, (*where, "gap_features"))
        others = [profile_field(*FDM, "overhang_deg")]
        yield conflict("pip_overhang_unchecked", place, others, why, _label(interface))


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _wider(record: Record, required: float) -> list[tuple[str, float]]:
    """Each axis whose numeric print-in-place clearance is wider than `required`, with that clearance."""
    clearances = ((axis, _number(at(record.product, *FDM, "pip_clearance_mm", axis))) for axis in ("xy", "z"))
    return [
        (axis, clearance) for axis, clearance in clearances if clearance is not None and required < clearance
    ]


def pip_play_too_tight(record: Record) -> Iterator[Finding]:
    """A print-in-place interface whose required clearance is tighter than a numeric print-in-place clearance:
    one finding per interface, naming each axis that is wider."""
    for index, interface in _interfaces(record):
        required = _number(at(interface, "min_clearance_mm"))
        if required is None or not list(items(interface, "functional", "print_in_place")):
            continue
        wider = _wider(record, required)
        if wider:
            widths = " and ".join(f"{axis} of {clearance:g} mm" for axis, clearance in wider)
            verb = "is" if len(wider) == 1 else "are"
            why = (
                f"the print-in-place clearance {widths} {verb} wider than an interface's required clearance "
                f"of {required:g} mm"
            )
            place = (documents.INTERFACES.path, ("interfaces", index, "min_clearance_mm"))
            others = [profile_field(*FDM, "pip_clearance_mm", axis) for axis, _clearance in wider]
            yield conflict("pip_play_too_tight", place, others, why, _label(interface))


def off_answers(record: Record) -> Iterator[tuple[Where, str]]:
    """Each answer of the profile that turns a check off or makes it light: its path from the root, its value. The
    flow activation reads each one as a setting that turns a check off (spec 001, RecordFacts `flow.profile`)."""
    if _fea_enabled(record) is False:
        yield (*PROFILE, "fea", "enabled"), "off"
    for path, value in OFF_ANSWERS:
        if at(record.profile, *path) == value:
            yield (*PROFILE, *path), value


def _strict(record: Record) -> Iterator[tuple[str, Place, str]]:
    """Each reason the record leaves no check off or light: its kind, its location and how a message words it."""
    service = at(record.product, "use_case", "service_class")
    if at(service, "status") == "known" and at(service, "value") == "safety_critical":
        place = (documents.PRODUCT.path, ("use_case", "service_class", "value"))
        yield "safety_off", place, "a safety-critical service class"
    if at(record.policy, "rigor") == "regulated":
        yield "regulated_off", (documents.POLICY.path, ("rigor",)), "the regulated rigor"


def strict_off(record: Record) -> Iterator[Finding]:
    """Each off or light answer under a safety-critical service class, the regulated rigor of design/policy.yaml,
    or both: one finding per answer, at the answer, that names each."""
    reasons = list(_strict(record))
    if not reasons:
        return
    name = " and ".join(kind for kind, _place, _words in reasons)
    words = " and ".join(words for _kind, _place, words in reasons)
    verb = "leaves" if len(reasons) == 1 else "leave"
    for field_at, value in off_answers(record):
        why = (
            f"flow.profile answers {value} at {pointer(*field_at)}, and {words} {verb} no check off or light"
        )
        yield conflict(name, (documents.PRODUCT.path, field_at), [place for _k, place, _w in reasons], why)


KINDS: tuple[tuple[str, Callable[[Record], Iterator[Finding]]], ...] = (
    ("fea_off", fea_off),
    ("stack_up_off", stack_up_off),
    ("fea_without_critique", fea_without_critique),
    ("supports_free", supports_free),
    ("pip_not_offered", pip_not_offered),
    ("pip_overhang_unchecked", pip_overhang_unchecked),
    ("pip_play_too_tight", pip_play_too_tight),
    ("safety_off and regulated_off", strict_off),
)
