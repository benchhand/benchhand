# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the one normalizer of assembly.yaml `operations`, and their order and closure checks.

A port, unchanged in behaviour, of the prototype's assembly_operations.py (skills/cad-record/scripts at
release.toml reference_commit 412b5d9): `normalize` (:185), `sequence` (:400), `check_order` (:460) and
`access_plan` (:589). Its `check_joints` lives in record/evidence/joints.py. Pure: no file reads, no kernel.

Order model (assembly_operations.py:17). Record order is the assembly sequence; `predecessors` are
constraints that sequence must satisfy. A part an installing step puts in place is absent before it and
present after it, until a `disassemble` removes it. The one occurrence no step installs is present from the
start: the base, which with an inventory is the first such occurrence the sequence names. Any other one fails
`assembly.never_installed`. A `close` step encloses its `closes` parts, so no later step reaches them.
`check_order` judges this declared sequence only; whether a part and its tools can travel to their places is
`assembly.access`, a geometric check this module only plans (`access_plan`).

Builds (spec 006 FR-021 to FR-023, data-model.md "Build" and "State over a step list"; prototype #334 at merge
95999a32). A step with a `sub_build` key belongs to that bench sub-build; every other step is the main build's. Each
build has its own base, steps, occurrences in place and closed set, and each step is judged against its own build's
state. A `bench` step opens a sub-build and names its base as `part`; a #334 sub-build with no `bench` keeps #334's
inferred base. The main build keeps the pin's inferred base over its own steps, so a record without sub-builds is
judged exactly as at the pin. A sub-build owns its subassembly's occurrences and every occurrence its steps name; the
main build owns only what it installs, and an occurrence two builds own fails `assembly.sub_build_shared`. A `place`
or joining step whose `part` is a sub-build id installs that unit: its first install moves the unit's members in place
and its closures into the receiving build (FR-023), and a sub-build id as the part of any other kind is
`assembly.sub_build_part_kind` (FR-024). Existing equipment (`make_buy: existing`, FR-007, FR-008) is in place from the
start of every build and is no build's base or member; only a `place` after a `disassemble`, or a `disassemble`, may
move it, and no `adjust`, `inspect` or `hold` acts on it. Every build shares one view of the existing occurrences and keeps
only the ones it removed, so no build or step copies them (`Present`).

Fail closed (spec 006, data-model.md "Rules that the validator states"). Validate gives findings, not outcome rows, so
a step left `unknown` must still meet an error that blocks the record. Each path that leaves one: a step whose
reference names no single occurrence of a usable inventory gives `assembly.step_reference`, and a bench step whose
base does gives `assembly.bench_misplaced`; a refused inventory (with a sub-build, every step is unknown) has its
own `assembly.occurrence`, `assembly.model_frame` or `assembly.subassembly_cycle` error, and one past the size
budget its `assembly.too_large`, given before any step state; a bench step with no role facts, and a place whose
retained_by or cited interface needs role or interface facts the caller didn't give, is unknown only when
`check_order` is called without them, and validate gives them for every inventory it doesn't refuse, with a role
for each occurrence. Two unknowns meet no error: a hold whose duration is open, zero or negative stays unknown
without a finding (FR-025), and so does a place whose cited interface has an end that is a description, not a part,
and no resolved end that is the placed part (FR-016); the record still validates and its order outcome says why.
Every validate message here is fixed text: an id goes in the finding's `subject` only.

There is no direction-frame check here (FR-028, research R14): a correct model-frame direction and an assembly-frame
literal look the same to the record. A fasten's direction taken into the assembly frame against its joint axis is
the access check's (IR-220, Phase 4).
"""

from __future__ import annotations

# Re-exports: the sections live in `record/rules/steps/`; this module keeps the names other code reads.
from benchhand_core.record.rules.steps.access import _hold_row as _hold_row
from benchhand_core.record.rules.steps.access import access_plan as access_plan
from benchhand_core.record.rules.steps.access import summary as summary
from benchhand_core.record.rules.steps.access import travels as travels
from benchhand_core.record.rules.steps.build_rules import BENCH_MISPLACED as BENCH_MISPLACED
from benchhand_core.record.rules.steps.build_rules import (
    BENCH_SUBASSEMBLY_UNKNOWN as BENCH_SUBASSEMBLY_UNKNOWN,
)
from benchhand_core.record.rules.steps.build_rules import EXISTING_BASE as EXISTING_BASE
from benchhand_core.record.rules.steps.build_rules import EXISTING_INSTALLED as EXISTING_INSTALLED
from benchhand_core.record.rules.steps.build_rules import EXISTING_MEMBER as EXISTING_MEMBER
from benchhand_core.record.rules.steps.build_rules import EXISTING_OPERATED as EXISTING_OPERATED
from benchhand_core.record.rules.steps.build_rules import PLACE_UNRETAINED as PLACE_UNRETAINED
from benchhand_core.record.rules.steps.build_rules import REFUSED_BUILDS as REFUSED_BUILDS
from benchhand_core.record.rules.steps.build_rules import STEP_REFERENCE as STEP_REFERENCE
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_BASE_ABSENT as SUB_BUILD_BASE_ABSENT
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_BASE_REMOVED as SUB_BUILD_BASE_REMOVED
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_JOINT_END as SUB_BUILD_JOINT_END
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_NESTED as SUB_BUILD_NESTED
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_NOT_INSTALLED as SUB_BUILD_NOT_INSTALLED
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_PART_KIND as SUB_BUILD_PART_KIND
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_SHARED as SUB_BUILD_SHARED
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_UNFINISHED as SUB_BUILD_UNFINISHED
from benchhand_core.record.rules.steps.build_rules import SUB_BUILD_UNKNOWN as SUB_BUILD_UNKNOWN
from benchhand_core.record.rules.steps.build_rules import UNDECIDED_BENCH as UNDECIDED_BENCH
from benchhand_core.record.rules.steps.model import CURE_UNSOURCED as CURE_UNSOURCED
from benchhand_core.record.rules.steps.model import HOLD_SHORT as HOLD_SHORT
from benchhand_core.record.rules.steps.model import JOINING as JOINING
from benchhand_core.record.rules.steps.model import KINDS as KINDS
from benchhand_core.record.rules.steps.model import PRODUCT_ORDER as PRODUCT_ORDER
from benchhand_core.record.rules.steps.model import REQUIRED as REQUIRED
from benchhand_core.record.rules.steps.model import SUB_BUILD_ID as SUB_BUILD_ID
from benchhand_core.record.rules.steps.model import UNIT_INSTALLING as UNIT_INSTALLING
from benchhand_core.record.rules.steps.model import AssemblyOperation as AssemblyOperation
from benchhand_core.record.rules.steps.model import AssemblyState as AssemblyState
from benchhand_core.record.rules.steps.model import Build as Build
from benchhand_core.record.rules.steps.model import Operations as Operations
from benchhand_core.record.rules.steps.model import OperationsError as OperationsError
from benchhand_core.record.rules.steps.model import OrderReport as OrderReport
from benchhand_core.record.rules.steps.model import Present as Present
from benchhand_core.record.rules.steps.model import Resolved as Resolved
from benchhand_core.record.rules.steps.model import StepState as StepState
from benchhand_core.record.rules.steps.model import unit_base as unit_base
from benchhand_core.record.rules.steps.normalize import from_record as from_record
from benchhand_core.record.rules.steps.normalize import normalize as normalize
from benchhand_core.record.rules.steps.order import (
    check_order as check_order,
)
from benchhand_core.record.rules.steps.placement import ENVELOPE_CONFLICT as ENVELOPE_CONFLICT
from benchhand_core.record.rules.steps.placement import ENVELOPE_PART_UNKNOWN as ENVELOPE_PART_UNKNOWN
from benchhand_core.record.rules.steps.placement import Placement as Placement
from benchhand_core.record.rules.steps.placement import declared_interference as declared_interference
from benchhand_core.record.rules.steps.placement import envelope_findings as envelope_findings
from benchhand_core.record.rules.steps.placement import envelope_placements as envelope_placements
from benchhand_core.record.rules.steps.placement import placements as placements
from benchhand_core.record.rules.steps.sequence import MAX_STEP_STATE as MAX_STEP_STATE
from benchhand_core.record.rules.steps.sequence import BuildFacts as BuildFacts
from benchhand_core.record.rules.steps.sequence import _Run as _Run
from benchhand_core.record.rules.steps.sequence import _walk as _walk
from benchhand_core.record.rules.steps.sequence import build_facts as build_facts
from benchhand_core.record.rules.steps.sequence import sequence as sequence
from benchhand_core.record.rules.steps.step_rules import (
    _cure_order as _cure_order,
)
from benchhand_core.record.rules.steps.validate import VALIDATE_TEXT as VALIDATE_TEXT
from benchhand_core.record.rules.steps.validate import validator_findings as validator_findings
