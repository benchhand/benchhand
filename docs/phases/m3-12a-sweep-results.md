<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.12a: the sweep's per-check results and the report's sweep section

Bead bhn-ni4ib.33, split from bhn-ni4ib.13. Design-v8.7 §2 (Expected set, Requirements), §6 (Motion sweeps) and §14 (M3.12). It maps M3.11's `joint_sweep` reply to check results. It leaves the reuse-in-build case, the request the host sends and the dispatch to bhn-ni4ib.13, and the verdict on a requirement to M4.5 (`requirements_met`).

## What landed

- **Expected set** (`checks/expected.py`). `joint_sweep` is no longer one deferred pair on the project. A record with a revolute or prismatic joint expects `<joint>/low` and `<joint>/high` for each one, still `check.not_built` until the dispatch lands, and each fixed joint by its id, declared inapplicable with `joint.fixed`. A record with only fixed joints expands the same way, so its kernel results are never unexpected. A flow list that names `joint_sweep` for a record with no moving joint still gets the one pair on the project.
- **Results** (`checks/sweep.py`, `sweep_results`). One `CheckResult` per kernel subject, read against the record's joint table:
  - `pass` carries `measured` as `travel` in the joint's unit, the authored travel;
  - `fail` with `sweep.collision` carries `measured` as the travel certified clear, and its message and report name the pose and the pair;
  - `unknown` with `sweep.clearance_unbounded` or `sweep.fit_boundary` carries no `measured`, and lists the intervals or samples in its report;
  - a fixed joint is `not_applicable` with `joint.fixed`.
  A reply that contradicts the record is `unknown` with `sweep.reply_inconsistent` and credits nothing: a joint the record lacks, a fixed joint swept or a moving one left out as fixed, a unit that isn't the joint's, a `pass` whose travel isn't exactly the side's authored travel (no tolerance: the kernel and the adapter subtract the same endpoints), a `fail` whose pose lies beyond that travel or whose clear travel passes its pose. A side the reply omits is `check.not_run` once the build ran the sweep (`ExpectedSet.built("joint_sweep")`), and `check.not_built` while nothing dispatched it.
- **Requirement rules** (`project/checks/requirements.py`). `travel` was already in the registry, `joint_sweep` established it, and `deg` was already a plane-angle unit. A `travel` limit is now judged against the joints its `joint_sweep` pairs name: `deg` or `rad` on a revolute joint, `mm` on a prismatic one, else `requirement.unit_mismatch`. Only a subject of the exact form `<joint>/<low|high>` drives the dimension: a bare joint id, a misspelt side or a longer path judges nothing. `travel` bound to `no_interference` was already `requirement.check_mismatch`, and now has a test.
- **Report** (`contracts/report/report.tsp`, 0.1.0 to 0.2.0). `sweeps` holds the matched `joint_sweep` result of each joint side, in the record's joint order, with the page and the PDF showing each beside its travel. The report reads the record's joints from its assembly: the result on `project` is the placeholder of a listed check only while the record has no joint, and a fixed joint named `project` keeps its `joint`. A result for no joint of the record refuses the report.

## Departures from the design text

- A fixed joint's reason is `joint.fixed`, not `fixed_joint`. A `CheckResult` reason is a finding code, which has a dot. The kernel's own reason, `fixed_joint`, is the host's `joint.fixed`.
- A fixed joint's subject is its id, with no side. The design gives it no subject.
- The bead's acceptance on a requirement being *measured, met* or `fail` is M4.5's, so no test here judges one. The sweep result carries the value that M4.5 reads.

## Known gaps

- Nothing dispatches a sweep yet, so a build reads each side `check.not_built`. The request the host builds from the scene, and the reuse of parts across a changed joint range, are bhn-ni4ib.13's.
- The tests parse the replies M3.11 records for the hinge fixtures, and don't run the kernel: a sweep of a fixture takes seconds in OCCT and python-fcl is in the build123d environment only.
