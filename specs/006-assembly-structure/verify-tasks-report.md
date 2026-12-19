<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Spec 006 verify-tasks report (bhn-mol-8ao)

VERDICT: GAPS -- tasks, no phantom completion among the 24 tasks; two tasks can't be checked from the repository and four small gaps remain.

Mode: tasks. Checked at `origin/main` `76f3df63`. No subagent tool was available on this host, so the parent ran the speckit-verify tasks procedure itself (file exists, change evidence, content, usage, semantics) with no `bd` access. Task state comes from `specs/006-assembly-structure/tasks.graph.json` and the commit history on main, not from checkboxes.

## Test run

One run, `pytest -q -rf -n 6`, exit 0, of `tests/record/test_assembly_budget.py`, `test_assembly_order.py`, `test_assembly_roles.py`, `test_assembly_steps.py`, `test_assembly_structure.py`, `test_existing_parts.py`, `evidence/test_assembly_evidence.py`, `evidence/test_existing_evidence.py` and `evidence/test_evidence_upgrade.py`. `ruff check` on `record/` in both `src` and `tests` is clean. Every new file read has an SPDX header. The skip and xfail count in those test files is 0.

## Evidence per task

| Task | Verdict | Evidence |
| --- | --- | --- |
| T001 contract | done | Contracts: `contracts/record/part.tsp:22-39,170-205` (`existing`, `purchased_class`, conditionals) and `contracts/record/assembly.tsp:29-33,79-88,103` (`role`, `context_group`, `parent`, `placement`, `final_assembly`).<br>Versions: `docs/contract/versioning.md:221,236` (part 1.3.0, assembly 1.1.0).<br>Tests: `tests/test_part_contract.py`, `tests/test_assembly_contract.py`.<br>Commit `f21bc16d`. |
| T002 nesting | done | `rules/nesting.py:33-35` (`subassembly_parent_unknown`, `subassembly_cycle`, `final_assembly_repeated`); `tests/record/test_assembly_structure.py:50-175` (unknown parent, self and two-node cycle, three-deep placement, second and nested final marker) |
| T003 resolver | done | `rules/roles.py:84-108` (`ResolvedOccurrence`); `tests/record/test_assembly_roles.py:306-355` (stowed), `:430-512` (paths) |
| T004 validate rules | done | `rules/role_checks.py:24-27` (four codes); `rules/bom.py:312-335` (`_quantities` counts `BOM_ROLES`); tests in `test_assembly_roles.py` and `test_record_validate.py` |
| T005 interface guard | done | `rules/interfaces.py:128` (`existing.interface_missing`); `tests/record/test_existing_parts.py:5,97-165` names merge `2ef059f8` |
| T006 existing evidence | done | `evidence/record_decided.py:1-80`; `evidence/packets.py:152` (decided ids skipped as stale); `evidence/fingerprints.py:124,337-347`; `tests/record/evidence/test_existing_evidence.py:144,453-521` |
| T007 order checks | done | `rules/assembly_steps.py:2247` (`check_order`), `:1212` (`OrderReport`); `tests/record/test_assembly_order.py:116,266,435,507` (the four ported classes); `docs/architecture/reference-map.yaml:720` moved the home to `rules/assembly_steps.py` |
| T008 step contract | done | `contracts/record/assembly.tsp:354-623` (13 kinds, `sub_build`, `retained_by`, `instructions`, hold fields, `envelope_part`); `docs/contract/versioning.md:288`; commit `9f08e0ec` |
| T009 bench and build state | done | `assembly_steps.py:698` (`Build`), `:1383-1389` and `:1598` (bench and sub-build codes); `test_assembly_steps.py:156-235`; 100-step timing test at `:509-535` |
| T010 place and retained_by | done | codes `place_interface_end`, `retained_by_unknown`, `retained_by_not_joining`, `place_unretained` in `assembly_steps.py`, each tested in `test_assembly_steps.py` and `test_record_validate.py` |
| T011 declared interference | done | `assembly_steps.py:2584` (`declared_interference`, `heat_set` only); `test_assembly_steps.py:2529-2630` |
| T012 hold rules | done | `cure_unsourced` tested in `test_assembly_steps.py` and `test_record_validate.py` |
| T013 hold_short | done | `assembly_steps.py:84-86,162,1925-1966` call `to_canonical` and `compare` from `record/units.py`; tests in `test_assembly_steps.py`. The graph file still labels the bead `soft-blocked` (gap 4) |
| T014 step evidence rows | done | `evidence/obligations.py:572-599`; `record_decided.py` (place joint reasons, bench, hold); `joints.py:301`; `tests/record/evidence/test_assembly_evidence.py` (25 tests) |
| T015 fingerprints | done | `fingerprints.py:181-193` (`instructions` removed), `:573-607` (retaining steps, `envelope_parts`), `:864`; `test_assembly_evidence.py:535-542` |
| T016 `cad.product_exports` | done, one weak spot | `fingerprints.py:83`; `obligations.py:678`; `lamp_arm_obligations.412b5d9.json:388`; `tests/record/evidence/test_evidence.py:2301-2340` (row, open status, staleness in `occurrences` only). See gap 3 |
| T017 sealed compatibility | done | `tests/record/evidence/test_evidence_upgrade.py:277-393` (`test_a_sealed_assembly_with_a_place_step_and_no_retained_by_reads`); commit `64b22cef` |
| T018 migrate follow-up | not checkable | Its delivery is a note on the epic `bhn-m2vc`. No row was added to `migrate/rules.py` and no splice to `yaml_edit.py`, which matches the task. `docs/phases/phase-2-assembly-structure.md:336` says `bhn-7w98` recorded it. Gap 1 |
| T019 Phase 4 handoff | not checkable | Its delivery is notes on the Phase 4 epics. The phase doc has the owner trace at `:323`. Gap 1 |
| T020 review gate | done | `docs/phases/phase-2-assembly-structure.md` (360 lines: commands and exit codes, containment, timing, case-to-test inventory, reference-map entries, owner trace). Commit `c7201907` made the validate gate strict, which closes its F1. The owner's approval isn't recorded here |
| T021 size budget | done, narrowed by the security cut | The description's five limits are no longer all settings. `rules/assembly.py:34-36,125-250` keeps `assembly.too_large`, with the nesting depth the one tunable (`assembly.max_depth`) and the counts as fixed bounds (commit `32e14964`, S22, ADR-0026). `tests/record/test_assembly_budget.py` (13 tests) matches that. Not a phantom: the code follows the amended rule, and the task text is older |
| T022 tree paths | done | `roles.py:96-106` (`product_path`, `scene_path`); `test_assembly_roles.py:430-512` incl. the `[Final assembly]` label |
| T023 install and existing in builds | done | `assembly_steps.py:833,979,1332,1388-1394`; `sub_build_nested`, `sub_build_part_kind`, `sub_build_shared`, `existing.sub_build_member` are tested through their constants (`test_assembly_steps.py`); `test_existing_parts.py` and `test_record_validate.py` cover the `validate()` path |
| T024 tool envelopes | done | `assembly_steps.py:2767` (`envelope_placements`); `test_assembly_steps.py:2251-2373` |

## Gaps

1. **T018 and T019 have no evidence in the repository** (should-fix, verify by hand). Both deliver epic notes in the bead ledger, which this host can't read (no `bd`). Check that `bhn-m2vc` and the Phase 4 epics (`bhn-ktmb`, `bhn-bqja`, `bhn-b4an`, `bhn-svnu`, `bhn-u6x1`) hold the notes.
2. **#333 selection port and #334 unit-aware access cases are not built** (should-fix, known). `docs/phases/phase-2-assembly-structure.md:88-101` lists them as F3 and F5 and hands them to specs 013 and 31. No Phase 2 task covers them, so they aren't phantom completions, but SC-001's inventory has open rows until those owners land them.
3. **`lamp_arm_acceptance.412b5d9.json` carries no `cad.product_exports` entry** (nit). T016 says the acceptance golden gains the row's open status. The file holds only hashes and an inventory (it has no `product_exports` string). The open status is proved by `test_evidence.py:2312`, not by the golden, so the test covers the intent and the golden doesn't.
4. **`bhn-6eef` (T013) still shows `soft-blocked` in the graph** (nit). `tasks.graph.json:236`. Its producer, `record/units.py`, is on main and the tests pass. The phase doc names this as F7.

## Not checked

- Linux CI and the full suite (this host is shared).
- The live state of the beads, and the owner's approval at the review gate.
- The oracle case-to-test inventory in the phase doc was read, not recomputed against the prototype clone.
