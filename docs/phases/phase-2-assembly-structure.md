# Phase 2: assembly structure review gate

Status: gate run done on 2026-12-17 against `main` at `63a103e13`. It waits for the owner's review. The run changes no product code. A rerun of 2026-12-19 exercised all three FR-031 conversions: see [Rerun](#rerun-all-three-fr-031-conversions-required-bead-bhn-mol-5927).

The one review gate of spec 006 (`specs/006-assembly-structure`) is bead `bhn-956u`. It follows the [kinds design](phase-2-assembly-kinds.md) and exercises its "Test project outcome". The owner ruled that cuts don't wait for owner sign-off, so the gate has no sign-off step before the next cut.

The run used a copy of the local test project in a `mktemp -d` folder. The run only read the original. No part number, step id, record text or count of the project is on this page (critique C9).

## Verdict

- **The assembly document validates clean on a hand-edited copy**, with 0 assembly errors and 0 findings of any other kind on the assembly document, apart from unmigrated decision references. The negative control shows the check can fail: removing one `retained_by` from the copy gives `assembly.place_unretained`.
- **The command in the bead passes for the wrong reason.** On the copy as it stands, its `0` comes from a record that doesn't read. [F1](#findings) gives the stricter command that this run used.
- **Three oracle groups have no Phase 2 test.** See [F3 to F5](#findings): #333's selection cases, one #333 fact check, and #334's unit-aware access cases. Since the run, tests hold F3's and F4's cases (the #333 inventory), and F5 stays with spec 31.
- **`just check` did not run**, by the lead's override for this run. The suites that hold the inventory's tests ran instead.
- **The original's tree hash is unchanged.**

## Commands and exit codes

Every command ran from the repository root. `contained` is the function in the bead (`quickstart.md` section 6). `$COPY` is a `mktemp -d` folder, deleted at the end of the run.

| # | Command | Exit | Result |
| --- | --- | --- | --- |
| 1 | synthetic escape case: `contained "$NEG/escape"` (a link to `/`), status checked by value | 1 | printed `1` |
| 2 | synthetic dangling case: `contained "$NEG/dangling"`, status checked by value | 1 | stopped on the unresolvable link with a traceback |
| 3 | `rm -r -- "$NEG"`, only after both statuses were checked | 0 | |
| 4 | tree hash before: `find hw -type f -print0 \| sort -z \| xargs -0 shasum -a 256 \| shasum -a 256` on the original | 0 | `41d401cd7be7…` |
| 5 | `cp -RP "$TEST_PROJECT" "$COPY"` | 0 | about nine minutes, because the project folder is large |
| 6 | `contained "$COPY"` | 0 | printed `0` |
| 7 | hand edits on `$COPY` only (below) | 0 | |
| 8 | the bead's validate one-liner, unedited copy, as written | 0 | `record.missing`: 0 assembly errors, and nothing was judged ([F1](#findings)) |
| 9 | the same with `legacy_record=True`, unedited copy | 0 | 0 assembly errors; the assembly document doesn't read (one schema finding, two skipped checks) |
| 10 | strict gate (below), unedited assembly document | 1 | 0 assembly errors, 3 findings on the assembly document |
| 11 | strict gate (below), edited copy | 0 | 0 assembly errors, 0 findings on the assembly document |
| 12 | negative control: one `retained_by` removed on the copy, then restored | 1 | `assembly.place_unretained` once |
| 13 | tree hash after: the same command as 4 | 0 | `41d401cd7be7…`, equal to 4 |
| 14 | `diff` of the two hashes | 0 | no difference |
| 15 | `just check` | not run | the lead's override: run only the suites touched, with `-n 4` at most |

Commands 1 to 3 ran under `set -eu`. The dangling case fails closed through an uncaught `FileNotFoundError` from `os.path.realpath(strict=True)`, which still exits 1.

### The strict gate

The bead's one-liner counts only findings whose code starts with `assembly` or `existing`. A record whose assembly document fails to read never reaches those rules, so it counts 0. The strict gate adds a second condition: no finding of any kind at the assembly document, except `decision.reference`. It leaves that code out because the project's decision records are in the prototype layout. That is a record-migration matter, not a spec 006 one.

```python
fs = validate(Path(root), legacy_record=True)
asm = [
    f.code for f in fs if f.severity is Severity.error and f.code.split(".")[0] in ("assembly", "existing")
]
doc = [f.code for f in fs if str(f.path or "").endswith("assembly.yaml") and f.code != "decision.reference"]
print("assembly_errors", len(asm), "assembly_document_findings", len(doc))
sys.exit(1 if asm or doc else 0)
```

It exits 0 only when both lists are empty.

### Other documents of the copy

The copy still has findings on other documents: the product record version, the verification matrix columns, the BOM columns, the decision records and the interface limits. Migrate is deprecated (owner decision 003-Q4), so nothing here converts those. They are outside the assembly gate. They don't stop the assembly rules from running: no skipped check on the edited copy is an assembly rule. One skipped check is a spec 006 rule, though: the BOM-row check, which holds `bom.quantity` (FR-048's BOM half, `bhn-3c8x`), is skipped because the project's BOM file doesn't read in the current layout. That rule was not exercised on the real record ([F8](#findings)).

### Hand edits on the copy

The edits follow the kinds design's "Test project outcome" and the three conversions of FR-031. The project had moved on since that design was read, so each edit was found by running validate and reading the finding.

1. **FR-031 `assembly-bench-sub-build`** (the conversion row is `assembly-bench-unit`; `assembly-bench-sub-build` is the refusal row; see docs/contract/record-migration.md). Each `bench` step gets its `sub_build`, and every step of its unit joins that unit. A step that installs a finished unit takes the sub-build id as its `part`. Each unit also becomes a subassembly nested in the main one, because the bench rule needs a subassembly of that id.
2. **FR-031 `assembly-place-retained-by`.** The snapshot had no scalar `retained_by` to convert: each one is a list already.
3. **FR-031 `assembly-install-place`.** The snapshot had no `install` kind to convert.
4. **Existing equipment.** The customer-furnished parts are recorded `make_buy: existing`, with a known dimension range, a basis and a source, and without the procurement and intent keys the contract refuses.
5. **The customer's own steps.** A step that fits one customer part into another is removed, because that part is present from the start. The customer taking a part off gets a `disassemble` before the product goes on, so that the later `place` of that part follows it (D4, `assembly.installed_twice`). A second customer part, laid on the product and held by the product's own ties, needed the same `disassemble`. The kinds design didn't list that one.
6. **The stowed tool.** Its `place` gets `retained_by: {status: not_applicable, reason: ...}`.
7. **The unit join.** A `join` that installs a unit needs `verify_joint` naming a record joint whose child is the unit's base. The record had no such joint, so one was added ([F2](#findings)).

The edits are the author's or the user's call in a real project. They exist here to show that the record validates once someone has made them.

## Rerun: all three FR-031 conversions required (bead `bhn-mol-592.7`)

The first run's copy had no scalar `retained_by` and no `install` kind, so only the sub-build conversion ran. [F2](#findings) says the other two found nothing to convert. This rerun builds a copy in which each of the three conversions is needed. It ran on 2026-12-19 against `main` at `2a46e6abc`, and it changes no product code. Like the first run, it holds no part number, step id, value or file content of the record: it names folder kinds and counts of the edits only.

### How the copy was made

- `$W` is a `mktemp -d` folder, deleted at the end. The copy holds `hw/` of the test project only. It was made with `rsync -a --exclude versions --exclude checks --exclude releases --exclude .cad`, which took about 5 s (F6's advice).
- Before any edit, `shasum -a 256` was taken of every file of the original `hw/` tree and of every file of three sealed fixture trees: the replay fixture (`tests/fixtures/replay/hw`), the lamp-arm example (`reference/examples/lamp-arm/hw`) and the recheck verify-project fixture (`reference/skills/cad-recheck/tests/fixtures/verify-project/hw`). The gate doc names no single fixture file, so these three trees stand for the sealed snapshots of the fixtures that `test_evidence_upgrade.py` reads.
- The copy differed from the original in `assembly.yaml` alone: a `diff` of the two hash lists gave one removed and one added line.
- The edits were made with throwaway scripts that touched the copy's `assembly.yaml` only. The scripts followed the membership rule of the kinds design for the sub-build conversion.

### The edits that put each old shape in place

| Conversion (FR-031) | Old shape added to the copy | Edit |
| --- | --- | --- |
| `assembly-place-retained-by` | one `retained_by` written as a scalar | one existing list of one id on a `place` step became the bare id |
| `assembly-install-place` | one step of `kind: install` | one unit-installing `place` step had its kind set to `install` |
| `assembly-bench-sub-build` | already in the record: 4 `bench` steps with no `sub_build`, and 4 unit installs whose `part` is the base | none |

### The conversions and what each one needed

1. **Old shapes in, gate run.** Strict gate: exit 1, 0 assembly errors, 3 findings on the assembly document (one `record.schema`, two skipped checks). The schema finding names one field at a time, so it showed the first refused shape and then the next.
2. **`assembly-bench-sub-build`.** Each `bench` step and every step of its unit gets `sub_build`: 24 steps in all. Each of the 4 unit installs takes its sub-build id as `part`. Strict gate after: exit 1, still 3 findings, the schema finding now on the scalar `retained_by`.
3. **`assembly-place-retained-by`.** The scalar became a one-id list. Strict gate after: exit 1, the schema finding now on the `install` step.
4. **`assembly-install-place`.** `kind: install` became `kind: place`. The assembly document now reads, so the assembly rules run for the first time: 8 assembly errors (4 `assembly.bench_subassembly_unknown`, 3 `assembly.place_unretained`, 1 `assembly.sub_build_joint_end`). Strict gate: exit 1.
5. **The other hand edits, as in the first run's list.** Four subassemblies, one per sub-build and each nested in the main one, with the unit's parts moved into them. One fixed record joint whose child is the base of the unit that a `join` installs, named by that step's `verify_joint`. A `not_applicable` `retained_by` with a reason on 3 `place` steps: the stowed tool and two customer-side parts. Strict gate: exit 0, 0 assembly errors, 0 findings on the assembly document.

The customer-furnished parts weren't changed to `make_buy: existing`, and no customer step was removed (edits 4 and 5 of the first run's list). The gate passes without them. A real project would still make that call.

Each conversion is required: from the converted copy, putting back one old shape alone gives exit 1 with a `record.schema` finding. Removing the sub-build keys alone gives `'sub_build' is a required property`. The converted copy was restored after each check, and a last gate run gave exit 0.

### Commands and exit codes

Every command ran from the repository root.

| # | Command | Exit | Result |
| --- | --- | --- | --- |
| 16 | `shasum -a 256` of every file of the original `hw/` and of the three fixture trees, before the edits | 0 | hash lists saved in `$W` |
| 17 | `rsync -a --exclude versions --exclude checks --exclude releases --exclude .cad "$SRC/" "$W/copy/hw/"` | 0 | about 5 s |
| 18 | the smoke run and `contained "$W/copy"` of `quickstart.md` section 6 | 0 | both synthetic cases exited 1; the real copy printed `0` |
| 19 | strict gate on the unedited copy | 1 | 0 assembly errors, 3 findings on the assembly document (`sub_build` required) |
| 20 | strict gate with the two new old shapes in place | 1 | 0 assembly errors, 3 findings (`record.schema` on the scalar) |
| 21 | strict gate after `assembly-bench-sub-build` | 1 | 0 assembly errors, 3 findings |
| 22 | strict gate after `assembly-place-retained-by` | 1 | 0 assembly errors, 3 findings (`record.schema` on the `install` step) |
| 23 | strict gate after `assembly-install-place` | 1 | 8 assembly errors, 8 findings on the assembly document |
| 24 | strict gate after the other hand edits | 0 | 0 assembly errors, 0 findings on the assembly document |
| 25 | the same gate with one old shape put back, three runs (`sub_build` removed; scalar `retained_by`; `kind: install`) | 1 | 0 assembly errors and 3 findings each, the first a `record.schema` finding |
| 26 | `uv run pytest packages/benchhand-core/tests/record/evidence/test_evidence_upgrade.py` (the sealed compatibility suite) | 0 | all tests pass |
| 27 | `shasum -a 256` of the same files, after | 0 | see below |

Command 24 used the strict gate above, unchanged, with `$W/copy` as the root:

```sh
uv run python gate.py "$W/copy"   # the snippet of "The strict gate", with its imports
```

### Hash check

- The original `hw/` hash list is identical before and after (`cmp`, exit 0), and so is each of the three fixture lists.
- The copy held no symlink that resolves outside it (command 18).
- `git status` of the repository was clean after the run, so no sealed fixture changed on disk.

### Findings of this rerun

- **No honest-input failure.** Each of the three conversions ran on the real record's form, and the strict gate passed with exit 0 after them and the other hand edits.
- **R1: the three old shapes hide the assembly rules.** While any old shape remains, the assembly document doesn't read, so the schema finding is the only one and it names one field. The 8 assembly errors show after the last conversion, so a user who applies the conversions sees them in a second round. A future migrate apply should run the three rows together and then validate once.
- **R2: the conversions alone aren't enough.** After all three, the record still needs the subassembly, joint and retention edits of step 5. This confirms F2, and it adds that the sub-build rows leave no subassembly of the unit behind.

## Timings and the lamp-arm result

- **100-step validate:** measured at about 0.15 s, then 0.18 s twice on reruns, on this Mac. `test_validate_on_a_hundred_step_record_finds_nothing_in_its_operations` in `tests/record/test_assembly_steps.py` checks the findings and no longer times the call. Three runs gave the range; no budget applies.
- **Validate on the edited copy:** about 1 s wall, including start-up.
- **Lamp-arm:** `test_the_lamp_arm_record_validates_with_no_findings` passes (exit 0). The public record gains no finding (`quickstart.md` section 7).

## Suites run

The run didn't touch code, so it ran the suites that hold the inventory's tests, with `-n 4`:

- `tests/record/test_assembly_order.py`, `test_assembly_steps.py`, `test_assembly_roles.py`, `test_assembly_structure.py`, `test_existing_parts.py`, `test_assembly_budget.py`, `evidence/test_existing_evidence.py`, `evidence/test_assembly_evidence.py`, `evidence/test_joints.py` and the two root contract tests `tests/test_part_contract.py` and `tests/test_assembly_contract.py`: exit 0.
- `evidence/test_evidence.py`, `evidence/test_evidence_upgrade.py` (the sealed compatibility suite, `quickstart.md` section 6), `impact/test_compare.py` and `test_record_validate.py`: exit 0.

## Findings

Each is a finding of this gate run. None is fixed here.

| # | Finding | Where | Suggested follow-up |
| --- | --- | --- | --- |
| F1 | The bead's validate one-liner passes on a record it didn't read. Without `legacy_record=True` the project, which has no `design/`, gives `record.missing` and no assembly finding. With the flag, an assembly document that fails its schema gives `record.schema` and skipped checks, and still counts 0 assembly errors. The gate needs the strict form above. | `packages/benchhand-core/src/benchhand_core/record/validate.py:157` to `:165` (the legacy branch); `specs/006-assembly-structure/tasks.graph.json`, node `T020` | Replace the one-liner in `quickstart.md` section 6 and in the task text with the strict gate |
| F2 | The kinds design's "Test project outcome" is out of date. It doesn't list the second customer part that needs a `disassemble`, or the record joint that a unit-installing `join` needs. Its three FR-031 conversions found nothing to convert in the current record. | `docs/phases/phase-2-assembly-kinds.md` ("Test project outcome"); `packages/benchhand-core/src/benchhand_core/record/rules/assembly_steps.py:1720` to `:1750` (`_unit_joint_end`) | Record the two extra edits where the future migrate apply reads them (`bhn-m2vc`) |
| F3 | #333's selection behaviour has no port and no spec 006 task: `selection.assess` should drop existing parts and any candidate left empty, and a recorded recommendation that names a dropped candidate should block. Seven oracle cases hold it (inventory, #333). `record/selection/` has no existing-part handling. | `packages/benchhand-core/src/benchhand_core/record/selection/assess.py:95` (`assess_record`); `docs/phases/prototype-port-331-341.md:89` | A selection bead for the owner of spec 013. Since held: `record/selection/test_existing_equipment.py` (the #333 inventory) |
| F4 | #333's `test_existing_dimensions_are_checked_like_any_fact` (a reversed range, an undeclared assumption, a missing cited artifact on an existing part's dimensions) has no named test. The schema tests cover the range's shape. Whether the generic assumption and artifact checks reach `existing.dimensions` is untested here. | `packages/benchhand-core/tests/test_part_contract.py` (no case) | A small test in `tests/record/test_existing_parts.py`. Since held: `record/test_fact_checks.py` (the #333 inventory) |
| F5 | #334's unit-aware access plan isn't ported: a unit's moving part and its obstacles per build, a removed base's unknown path, and the `not_assessed` advisory for an uncited tool. `access_plan` is the pin's (FR-014). `test_the_cure_hold_sees_only_its_sub_build` is ported (bhn-fj1ch). The handoff to spec 31 covers the rest (F4b, F4c). | `packages/benchhand-core/src/benchhand_core/record/rules/assembly_steps.py:2848` (`access_plan`) | Spec 31 writes them from `bhn-bqja`'s note |
| F6 | Copying the project takes about nine minutes, because its folder holds a large work area that validate never reads. | brief command `cp -RP "$TEST_PROJECT" "$COPY"` | Copy `hw/` only, and say so in the gate text |
| F7 | `bhn-6eef` still carries the `soft-blocked` label in the graph file, though its producer is on `main` and its tests pass. | `specs/006-assembly-structure/tasks.graph.json`, node `T013`; `packages/benchhand-core/src/benchhand_core/record/units.py:81` and `:105` | The lead checks the live bead and clears the label |
| F8 | The BOM quantity rule wasn't exercised on the real record, because the BOM file is in the prototype column layout and doesn't read. `test_record_validate.py` covers it on synthetic records only. | `packages/benchhand-core/tests/record/test_record_validate.py:722` and `:2404` | Rerun the gate once a migrated BOM exists |

## Case-to-test inventory (FR-057, SC-001)

The oracle is read from the local prototype clone `/Users/sjors/personal/dev/cad-agent`, which has all four revisions. No fetch was run against it, and no prototype code was run. For the pin, every test of `skills/cad-record/tests/test_assembly_operations.py` at `412b5d9` is listed. For #333, #334 and #337, each test the merge commit adds or changes in a `tests/` folder is listed (fixture files aren't).

Paths starting `tests/` are at the repository root. The others are under `packages/benchhand-core/tests/`. A cell that names a test means that test holds the case or its named equivalent. A cell that starts `handoff` names the Phase 4 owner spec whose `bhn-inqx` note holds the fixture and the expected result, because the oracle case runs on a file, a drawing, the viewer or a geometric check that no Phase 2 code builds. Each `handoff` row also lists the Phase 2 test that holds its resolver or record half, where there is one. `GAP` rows are findings.

| Revision | Cases | Held by a test | `handoff` only | `GAP` | Not a case |
| --- | --- | --- | --- | --- | --- |
| `412b5d9` | 31 | 31 | 0 | 0 | 0 |
| `2ef059f8` (PR 333) | 23 | 22 | 1 | 0 | 0 |
| `95999a32` (PR 334) | 30 | 27 | 2 | 0 | 1 |
| `2e840b64` (PR 337) | 67 | 27 | 40 | 0 | 0 |

The pin's `JointTests` map to `evidence/joints.py`: its cases pass in `evidence/test_joints.py` and `evidence/test_evidence.py`, as `test_assembly_order.py`'s module docstring lists. The mapping was checked mechanically: every test named below exists in its file, and every oracle case has a row.


### The pin, `412b5d9`: `test_assembly_operations.py`

31 cases.

| Oracle case | Held by |
| --- | --- |
| `NormalizeTests.test_operations_normalize_from_the_top_level_list` | `record/test_assembly_order.py` `TestNormalize::test_operations_normalize_from_the_top_level_list` |
| `NormalizeTests.test_drawing_operations_are_refused_beside_or_instead_of_the_top_level_list` | `record/test_assembly_order.py` `TestNormalize::test_drawing_operations_are_refused_beside_or_instead_of_the_top_level_list` |
| `NormalizeTests.test_unknown_or_absent_operations_stay_unknown` | `record/test_assembly_order.py` `TestNormalize::test_unknown_or_absent_operations_stay_unknown` |
| `NormalizeTests.test_malformed_operations_are_refused` | `record/test_assembly_order.py` `TestNormalize::test_malformed_operations_are_refused` |
| `NormalizeTests.test_a_tool_envelope_names_its_solid_only_when_its_fact_cites_one` | `record/test_assembly_order.py` `TestNormalize::test_a_tool_envelope_names_its_solid_only_when_its_fact_cites_one` |
| `NormalizeTests.test_a_normalized_record_reads_the_same_operations` | `record/test_assembly_order.py` `TestNormalize::test_a_normalized_record_reads_the_same_operations` |
| `NormalizeTests.test_a_declared_insertion_path_arrives_along_the_direction` | `record/test_assembly_order.py` `TestNormalize::test_a_declared_insertion_path_arrives_along_the_direction` |
| `JointTests.test_a_press_fit_without_retention_evidence_stays_unknown` | `record/evidence/test_joints.py` `test_a_press_fit_without_retention_evidence_stays_unknown` |
| `JointTests.test_a_host_softening_in_service_fails_the_joint` | `record/evidence/test_evidence.py` `test_a_joint_temperature_needs_a_valid_temperature` |
| `JointTests.test_an_unknown_service_temperature_or_limit_stays_unknown` | `record/evidence/test_evidence.py` `test_record_obligations_come_from_the_record`<br>`record/evidence/test_evidence.py` `test_a_joint_temperature_needs_a_valid_temperature` |
| `JointTests.test_a_host_that_resolves_to_no_part_keeps_the_joint_unknown` | `record/evidence/test_joints.py` `test_a_host_that_resolves_to_no_part_keeps_the_joint_unknown` |
| `JointTests.test_an_estimated_host_limit_can_fail_a_joint_but_never_pass_it` | `record/evidence/test_joints.py` `test_an_estimated_host_limit_can_fail_a_joint_but_never_pass_it` |
| `JointTests.test_a_guideline_sourced_host_limit_never_passes_a_joint` | `record/evidence/test_joints.py` `test_a_guideline_sourced_host_limit_never_passes_a_joint` |
| `JointTests.test_a_fastener_needs_sourced_engagement_torque_and_edge_distance` | `record/evidence/test_joints.py` `test_a_fastener_needs_sourced_engagement_torque_and_edge_distance` |
| `JointTests.test_the_edge_distance_is_judged_against_its_criterion` | `record/evidence/test_joints.py` `test_the_edge_distance_is_judged_against_its_criterion` |
| `JointTests.test_a_strict_edge_distance_criterion_is_refused_never_read_as_a_minimum` | `record/evidence/test_joints.py` `test_a_strict_edge_distance_criterion_is_refused_never_read_as_a_minimum` |
| `NeverInstalledTests.test_an_occurrence_no_operation_names_fails_the_product_order` | `record/test_assembly_order.py` `TestNeverInstalled::test_an_occurrence_no_operation_names_fails_the_product_order` |
| `NeverInstalledTests.test_every_occurrence_installed_or_receiving_passes` | `record/test_assembly_order.py` `TestNeverInstalled::test_every_occurrence_installed_or_receiving_passes` |
| `NeverInstalledTests.test_each_missing_installer_is_named` | `record/test_assembly_order.py` `TestNeverInstalled::test_each_missing_installer_is_named` |
| `NeverInstalledTests.test_a_receiver_nobody_installs_is_a_second_base` | `record/test_assembly_order.py` `TestNeverInstalled::test_a_receiver_nobody_installs_is_a_second_base` |
| `NeverInstalledTests.test_a_part_only_closed_over_is_a_second_base` | `record/test_assembly_order.py` `TestNeverInstalled::test_a_part_only_closed_over_is_a_second_base` |
| `NeverInstalledTests.test_occurrences_whose_ids_differ_only_by_dash_or_underscore_get_distinct_finding_ids` | `record/test_assembly_order.py` `TestNeverInstalled::test_occurrences_whose_ids_differ_only_by_dash_or_underscore_get_distinct_finding_ids` |
| `NeverInstalledTests.test_one_base_plus_installed_parts_is_clean` | `record/test_assembly_order.py` `TestNeverInstalled::test_one_base_plus_installed_parts_is_clean` |
| `NeverInstalledTests.test_an_empty_known_sequence_over_two_parts_leaves_one_floating` | `record/test_assembly_order.py` `TestNeverInstalled::test_an_empty_known_sequence_over_two_parts_leaves_one_floating` |
| `NeverInstalledTests.test_an_empty_known_sequence_over_one_part_is_its_base` | `record/test_assembly_order.py` `TestNeverInstalled::test_an_empty_known_sequence_over_one_part_is_its_base` |
| `NeverInstalledTests.test_without_an_inventory_there_is_no_occurrence_to_miss` | `record/test_assembly_order.py` `TestNeverInstalled::test_without_an_inventory_there_is_no_occurrence_to_miss` |
| `NeverInstalledPacketTests.test_the_product_order_obligation_is_required_and_fails_a_missing_installer` | `record/test_assembly_order.py` `TestNeverInstalledPacket::test_the_product_order_obligation_is_required_and_fails_a_missing_installer` |
| `NeverInstalledPacketTests.test_removing_the_sole_installer_of_a_two_part_assembly_fails_the_product_order` | `record/test_assembly_order.py` `TestNeverInstalledPacket::test_removing_the_sole_installer_of_a_two_part_assembly_fails_the_product_order` |
| `NeverInstalledPacketTests.test_a_complete_sequence_passes_the_product_order_obligation` | `record/test_assembly_order.py` `TestNeverInstalledPacket::test_a_complete_sequence_passes_the_product_order_obligation` |
| `SchemaParity.test_the_schema_kinds_are_the_modules_kinds` | `record/test_assembly_order.py` `TestSchemaParity::test_the_schema_kinds_are_the_modules_kinds` |
| `SchemaParity.test_the_schema_requires_per_kind_what_the_module_requires` | `record/test_assembly_order.py` `TestSchemaParity::test_the_schema_requires_per_kind_what_the_module_requires` |

### PR 333 at `2ef059f8`

23 cases.

| Oracle case | Held by |
| --- | --- |
| `WallScanTests.test_existing_equipment_has_no_form_check` | `record/evidence/test_existing_evidence.py` `test_an_existing_part_has_five_not_applicable_rows_each_naming_its_role`<br>handoff spec 31 `bhn-bqja`: the wall scan itself (providers/checks-process); the row decided here is `existing.form` |
| `ExistingJointTests.test_existing_shaft_shank_in_a_product_bore_passes_and_a_missing_cylinder_fails` | handoff spec 31 `bhn-bqja`: the joint-bore geometry check; the survey replaces #333's branch with #341's joint rule |
| `ExistingEquipmentTests.test_existing_equipment_gets_no_outcome` | `record/evidence/test_existing_evidence.py` `test_an_existing_part_has_five_not_applicable_rows_each_naming_its_role` |
| `NeverInstalledTests.test_existing_receivers_are_present_from_the_start` | `record/test_assembly_steps.py` `test_existing_equipment_is_never_the_main_builds_inferred_base`<br>`record/test_existing_parts.py` `test_existing_installed_equipment_receives_a_part_but_is_never_installed` |
| `NeverInstalledTests.test_existing_equipment_does_not_take_the_products_one_base` | `record/test_assembly_steps.py` `test_existing_equipment_is_never_the_main_builds_inferred_base` |
| `SelectionGate.test_a_recorded_recommendation_of_a_dropped_candidate_blocks_even_while_exploring` | `record/selection/test_existing_equipment.py` `test_the_assessment_reports_the_recorded_choice_of_a_dropped_candidate` |
| `ExistingEquipmentStaleness.test_a_changed_range_stales_cad_and_interface_evidence_and_no_purchase_check` | `record/evidence/test_existing_evidence.py` `test_a_changed_range_stales_geometry_and_interface_evidence_but_not_the_rows` |
| `ExistingEquipmentStaleness.test_a_changed_range_stales_an_interface_that_names_the_part_by_occurrence` | `record/evidence/test_existing_evidence.py` `test_a_changed_range_stales_an_interface_that_names_the_part_by_occurrence` |
| `ExistingEquipmentStaleness.test_a_changed_range_source_artifact_is_a_source_change` | `record/evidence/test_existing_evidence.py` `test_a_changed_cited_source_changes_only_the_source_digest` |
| `RequiredChecks.test_existing_equipment_carries_no_obligation_of_its_own` | `record/evidence/test_existing_evidence.py` `test_an_existing_part_has_five_not_applicable_rows_each_naming_its_role`<br>`record/evidence/test_existing_evidence.py` `test_an_existing_part_keeps_its_interface_and_assembly_obligations` |
| `RequiredChecks.test_a_route_on_existing_equipment_is_not_judged_as_a_catalogue_buy` | `record/evidence/test_existing_evidence.py` `test_an_existing_part_has_five_not_applicable_rows_each_naming_its_role` |
| `RequiredChecks.test_a_non_string_candidate_part_number_is_read_without_raising` | `record/selection/test_existing_equipment.py` `test_a_candidate_part_number_that_is_no_string_is_one_schema_finding_and_no_crash` |
| `RequiredChecks.test_existing_dimensions_are_checked_like_any_fact` | `record/test_fact_checks.py` `test_existing_dimensions_a_reversed_range_is_intent_number`<br>`record/test_fact_checks.py` `test_existing_dimensions_an_undeclared_assumption_is_intent_reference`<br>`record/test_fact_checks.py` `test_existing_dimensions_a_missing_cited_artifact_is_intent_source_artifact` |
| `RecordDocuments.test_existing_equipment_states_a_sourced_dimension_range_and_nothing_to_buy_or_make` | `tests/test_part_contract.py` `test_an_existing_part_with_a_range_its_basis_and_sources_validates`<br>`tests/test_part_contract.py` `test_an_existing_part_with_sourcing_or_manufacturing_fields_is_refused` |
| `ExistingEquipmentIsNotSelected.test_a_candidate_naming_existing_equipment_proposes_nothing_for_it` | `record/selection/test_existing_equipment.py` `test_a_candidate_naming_existing_equipment_proposes_nothing_for_it` |
| `ExistingEquipmentIsNotSelected.test_a_candidate_of_only_existing_equipment_is_never_recommended` | `record/selection/test_existing_equipment.py` `test_a_candidate_of_only_existing_equipment_is_never_recommended` |
| `ExistingEquipmentIsNotSelected.test_a_recorded_final_choice_of_an_existing_only_candidate_blocks` | `record/selection/test_existing_equipment.py` `test_a_recorded_final_choice_of_an_existing_only_candidate_blocks` |
| `ExistingEquipmentIsNotSelected.test_a_non_string_recommendation_role_with_no_candidates_is_not_assessed` | `record/selection/test_existing_equipment.py` `test_a_recommendation_role_that_is_no_string_with_no_candidates_is_not_assessed` |
| `ExistingEquipmentIsNotSelected.test_a_stale_profile_on_an_existing_equipment_row_is_ignored` | `record/selection/test_existing_equipment.py` `test_a_stale_profile_on_an_existing_equipment_row_is_ignored` |
| `ExistingEquipment.test_existing_equipment_on_a_product_interface_passes` | `record/test_existing_parts.py` `test_interface_missing_existing_equipment_on_a_product_interface_passes` |
| `ExistingEquipment.test_existing_equipment_needs_an_interface_with_a_product_part` | `record/test_existing_parts.py` `test_interface_missing_existing_equipment_with_no_interface_is_one_finding_naming_its_part`<br>`record/test_existing_parts.py` `test_interface_missing_existing_equipment_joined_only_to_other_equipment_is_missing_on_both` |
| `ExistingEquipment.test_existing_equipment_receives_a_part_but_is_never_installed` | `record/test_existing_parts.py` `test_existing_installed_equipment_receives_a_part_but_is_never_installed` |
| `ExistingEquipment.test_existing_equipment_named_by_its_occurrence` | `record/test_existing_parts.py` `test_interface_missing_existing_equipment_named_by_its_occurrence`<br>`record/test_existing_parts.py` `test_existing_installed_equipment_named_by_its_occurrence` |

### PR 334 at `95999a32`

30 cases.

| Oracle case | Held by |
| --- | --- |
| `GeometricAccessTests.test_a_tool_free_hold_is_not_applicable_and_a_declared_tool_on_a_hold_is_checked` | `record/evidence/test_assembly_evidence.py` `test_a_hold_with_no_tool_has_a_not_applicable_access_row`<br>`record/evidence/test_assembly_evidence.py` `test_a_hold_with_a_tool_has_an_open_access_row_with_no_record_decided_outcome`<br>handoff spec 31 `bhn-bqja`: F4c, the measurement of a declared tool |
| `GeometricAccessTests.test_a_blocked_cited_tool_after_an_uncited_one_is_the_tool_blamed` | handoff spec 31 `bhn-bqja`: F4c, the access check blames the tool (FR-026) |
| `SubBuildTests.test_magnets_bonded_on_the_bench_then_the_hanger_installed_is_clean` | `record/test_assembly_steps.py` `test_magnets_bonded_on_the_bench_then_the_hanger_installed_is_clean`<br>`record/test_assembly_steps.py` `test_magnets_bonded_then_cured_then_the_hanger_installed_is_clean`<br>`record/test_assembly_steps.py` `test_no_hold_short_when_the_hold_lasts_the_cure_time` |
| `SubBuildTests.test_the_bench_record_is_valid_against_the_schema` | `record/test_assembly_steps.py` `test_the_bench_record_is_valid_against_the_schema`<br>`record/test_assembly_steps.py` `test_the_hold_record_is_valid_against_the_schema` |
| `SubBuildTests.test_an_install_whose_base_was_removed_on_the_bench_has_an_unknown_path` | `record/test_assembly_steps.py` `test_a_place_install_of_a_unit_whose_base_was_disassembled_gives_base_absent`<br>handoff spec 31 `bhn-bqja`: F4b, the unit's access path |
| `SubBuildTests.test_existing_equipment_stays_in_the_main_build_and_off_the_bench` | `record/test_assembly_steps.py` `test_existing_equipment_stays_in_the_main_build_and_off_the_bench` |
| `SubBuildTests.test_a_removed_base_never_moves_an_occurrence_named_like_the_sub_build` | `record/test_assembly_steps.py` `test_an_occurrence_named_like_a_sub_build_is_not_its_install`<br>`record/test_assembly_steps.py` `test_a_place_install_of_a_unit_whose_base_was_disassembled_gives_base_absent`<br>handoff spec 31 `bhn-bqja`: F4b, the access plan's moving part |
| `SubBuildTests.test_the_cure_hold_sees_only_its_sub_build` | `record/test_assembly_steps.py` `test_the_cure_hold_sees_only_its_sub_build`<br>`record/test_assembly_steps.py` `test_a_cure_hold_in_the_main_build_does_not_see_a_magnet_bonded_on_the_bench`<br>handoff spec 31 `bhn-bqja`: F4b and F4c, a bench unit swept and accessed as one body (IR-088) |
| `SubBuildTests.test_installing_a_sub_build_before_its_own_steps_finish_is_an_order_error` | `record/test_assembly_steps.py` `test_installing_a_sub_build_before_its_own_steps_finish_is_an_order_error` |
| `SubBuildTests.test_a_part_used_in_two_sub_builds_is_an_error` | `record/test_assembly_steps.py` `test_a_part_used_in_two_sub_builds_is_an_error` |
| `SubBuildTests.test_install_names_a_sub_build_that_exists_and_every_sub_build_is_installed` | `record/test_assembly_steps.py` `test_install_names_a_sub_build_that_exists`<br>`record/test_assembly_steps.py` `test_a_sub_build_that_no_step_installs_is_not_installed`<br>`record/test_assembly_steps.py` `test_a_unit_installed_twice_fails_at_its_second_install` |
| `SubBuildTests.test_a_main_closure_before_the_unit_install_fails_the_install_of_each_enclosed_member` | `record/test_assembly_steps.py` `test_a_main_closure_before_the_unit_install_fails_the_install_of_each_enclosed_member` |
| `SubBuildTests.test_an_occurrence_named_like_a_sub_build_is_not_its_install` | `record/test_assembly_steps.py` `test_an_occurrence_named_like_a_sub_build_is_not_its_install` |
| `SubBuildTests.test_a_mistyped_bench_receiver_leaves_its_step_unknown` | `record/test_assembly_steps.py` `test_a_mistyped_bench_receiver_leaves_its_step_unknown` |
| `SubBuildTests.test_a_tool_free_hold_reaches_nothing_and_an_uncited_tool_on_it_is_advisory` | `record/evidence/test_assembly_evidence.py` `test_a_hold_with_no_tool_has_a_not_applicable_access_row`<br>`record/evidence/test_assembly_evidence.py` `test_a_hold_naming_a_tool_only_in_tool_access_has_an_open_access_row`<br>handoff spec 31 `bhn-bqja`: F4c, the `not_assessed` advisory row (FR-026) |
| `SubBuildTests.test_a_cure_figure_without_a_datasheet_source_fails` | `record/test_assembly_steps.py` `test_a_cure_figure_without_a_datasheet_source_is_unsourced` |
| `SubBuildTests.test_an_unsourced_cure_time_is_not_compared_with_the_hold` | `record/test_assembly_steps.py` `test_no_hold_short_for_an_unsourced_cure_time_which_is_not_compared_with_the_hold` |
| `SubBuildTests.test_a_hold_shorter_than_the_cure_time_fails` | `record/test_assembly_steps.py` `test_hold_short_when_the_hold_is_shorter_than_the_cure_time` |
| `SubBuildTests.test_the_record_reader_refuses_a_cure_or_duration_of_the_wrong_dimension` | `record/test_assembly_steps.py` `test_a_hold_duration_that_is_no_time_is_refused_not_left_unknown`<br>`record/test_assembly_steps.py` `test_a_cure_figure_that_is_no_quantity_of_its_dimension_is_refused` |
| `SubBuildTests.test_a_hold_without_a_cure_needs_a_positive_duration` | `record/test_assembly_steps.py` `test_a_hold_that_is_not_a_positive_time_stays_unknown` |
| `SubBuildTests.test_a_one_sided_interval_is_an_invalid_quantity_not_a_crash` | `record/test_assembly_steps.py` `test_a_hold_duration_that_is_no_time_is_refused_not_left_unknown`<br>`record/test_assembly_steps.py` `test_a_one_bound_interval_is_refused_by_the_schema` |
| `SubBuildTests.test_a_cure_time_that_is_not_a_positive_time_fails_the_hold` | `record/test_assembly_steps.py` `test_no_hold_short_when_the_cure_time_cannot_be_compared_the_hold_is_unknown` |
| `SubBuildTests.test_a_hold_that_is_not_a_positive_time_is_short` | `record/test_assembly_steps.py` `test_no_hold_short_when_a_cured_hold_has_a_non_positive_duration_it_is_unknown` |
| `SubBuildTests.test_an_uninstalled_subassembly_member_floats_in_its_sub_build` | `record/test_assembly_steps.py` `test_an_uninstalled_subassembly_member_floats_in_its_sub_build` |
| `SubBuildTests.test_bench_operations_are_normalized_strictly` | `record/test_assembly_steps.py` `test_bench_operations_are_normalized_strictly` |
| `BuildGuide.test_a_bench_hold_and_the_sub_build_install_are_steps_in_record_order` | `record/test_assembly_steps.py` `test_a_hold_summary_row_holds_duration_fixture_orientation_and_cure`<br>`record/test_assembly_steps.py` `test_the_summary_rows_of_other_kinds_have_no_hold_keys`<br>handoff spec 37 `bhn-svnu`: the guide prints the steps |
| `BuildGuide.test_a_datasheet_cure_time_prints_beside_an_unsourced_temperature` | `record/test_assembly_steps.py` `test_a_hold_summary_row_holds_duration_fixture_orientation_and_cure`<br>handoff spec 37 `bhn-svnu`: the guide prints the figures |
| `BuildGuide.test_datasheet_cure_figures_print_in_the_hold_step` | `record/test_assembly_steps.py` `test_a_hold_summary_row_holds_duration_fixture_orientation_and_cure`<br>`record/test_assembly_steps.py` `test_a_hold_summary_row_without_cure_has_no_cure_key`<br>handoff spec 37 `bhn-svnu`: the guide prints the figures |
| `BuildGuide.test_a_hold_quantity_that_does_not_parse_is_a_guide_input_error` | `record/test_assembly_steps.py` `test_a_hold_duration_that_is_no_time_is_refused_not_left_unknown`<br>`record/test_assembly_steps.py` `test_a_cure_figure_that_is_no_quantity_of_its_dimension_is_refused`<br>handoff spec 37 `bhn-svnu`: the guide's own input error |
| `ValidateProject.test_reports_info_when_concept_handoff_schema_is_missing` | not a behaviour case: the oracle diff adds one sibling script name to a fixture's copy list |

### PR 337 at `2e840b64`

67 cases.

| Oracle case | Held by |
| --- | --- |
| `RollUpTests.test_existing_equipment_has_no_row_and_its_children_keep_theirs` | `record/test_record_validate.py` `test_the_bom_quantity_leaves_out_a_context_and_a_tooling_occurrence`<br>`record/test_record_validate.py` `test_the_bom_quantity_counts_a_product_and_a_kit_occurrence`<br>handoff spec 36 `bhn-b4an`: the BOM roll-up reads the product input (FR-048) |
| `RollUpTests.test_existing_equipment_at_the_root_has_no_row` | `record/test_record_validate.py` `test_the_bom_quantity_leaves_out_a_context_and_a_tooling_occurrence`<br>`record/test_record_validate.py` `test_the_bom_quantity_counts_a_product_and_a_kit_occurrence`<br>handoff spec 36 `bhn-b4an`: the BOM roll-up reads the product input (FR-048) |
| `RollUpTests.test_existing_equipment_absent_from_the_step_is_not_missing` | `record/test_record_validate.py` `test_the_bom_quantity_leaves_out_a_context_and_a_tooling_occurrence`<br>`record/test_record_validate.py` `test_the_bom_quantity_counts_a_product_and_a_kit_occurrence`<br>handoff spec 36 `bhn-b4an`: the BOM roll-up reads the product input (FR-048) |
| `Reconcile.test_existing_equipment_needs_no_item_and_no_bom_row_and_stays_on_the_sheet_as_reference` | handoff spec 37 `bhn-svnu`: the assembly sheet draws context parts in phantom lines; role from the resolver |
| `Reconcile.test_an_operation_whose_verified_joint_ends_on_existing_equipment_is_kept_with_its_travel` | `record/test_assembly_steps.py` `test_existing_equipment_as_a_joining_or_close_part_is_existing_installed`<br>handoff spec 37 `bhn-svnu`: the sheet keeps the step |
| `Reconcile.test_existing_equipment_without_the_existing_set_is_still_unidentified` | handoff spec 37 `bhn-svnu`: the assembly sheet draws context parts in phantom lines; role from the resolver |
| `Reconcile.test_a_parts_list_item_for_existing_equipment_is_refused` | handoff spec 37 `bhn-svnu`: the assembly sheet draws context parts in phantom lines; role from the resolver |
| `EndToEnd.test_existing_equipment_is_drawn_as_reference_without_an_item_or_a_balloon` | handoff spec 37 `bhn-svnu`: the assembly sheet, phantom lines |
| `ExistingEquipmentBuildTests.test_product_step_holds_delivered_parts_and_assembly_step_keeps_the_existing_one` | handoff spec 29 `bhn-ktmb`: F1: product.step and scene.step, trees from `bhn-ygtv` and `bhn-trjk` (FR-034 to FR-042) |
| `ExistingEquipmentBuildTests.test_product_step_groups_its_occurrences_and_assembly_step_stays_flat` | handoff spec 29 `bhn-ktmb`: F1: product.step and scene.step, trees from `bhn-ygtv` and `bhn-trjk` (FR-034 to FR-042) |
| `ExistingEquipmentBuildTests.test_glb_groups_occurrences_by_sourcing_and_the_product_glb_has_no_existing_group` | handoff spec 29 `bhn-ktmb`: F1: product.step and scene.step, trees from `bhn-ygtv` and `bhn-trjk` (FR-034 to FR-042) |
| `ExistingEquipmentBuildTests.test_product_totals_count_delivered_parts_only` | `record/test_assembly_roles.py` `test_each_category_row_maps_to_its_one_category`<br>handoff spec 29 `bhn-ktmb`: totals in the build |
| `ExistingEquipmentBuildTests.test_manifest_and_latest_name_the_product_exports` | handoff spec 29 `bhn-ktmb`: F1: product.step and scene.step, trees from `bhn-ygtv` and `bhn-trjk` (FR-034 to FR-042) |
| `ExistingEquipmentBuildTests.test_check_measures_the_existing_part_and_passes_the_product_subset` | handoff spec 31 `bhn-bqja`: F4, clearance and sweeps at both ends of an existing range (FR-006, FR-010) |
| `ExistingEquipmentBuildTests.test_a_product_step_holding_the_existing_part_fails_the_product_subset` | handoff spec 36 `bhn-b4an`: FR-050 read-back and refusals, security S1 |
| `ExistingEquipmentBuildTests.test_sealed_product_exports_without_the_manifest_product_block_are_still_checked` | handoff spec 36 `bhn-b4an`: FR-050 read-back and refusals, security S1 |
| `ExistingEquipmentBuildTests.test_a_sealed_product_step_without_its_glb_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and refusals, security S1 |
| `ExistingEquipmentBuildTests.test_a_manifest_naming_a_valid_alternate_beside_an_invalid_canonical_product_step_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and refusals, security S1 |
| `ExistingEquipmentBuildTests.test_the_sweep_measures_the_existing_part_against_the_product` | handoff spec 31 `bhn-bqja`: F4, clearance and sweeps at both ends of an existing range (FR-006, FR-010) |
| `ProductSubsetTests.test_the_delivered_occurrences_come_from_the_part_records` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_exactly_the_delivered_occurrences_in_place_pass` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_an_occurrence_missing_from_the_manifest_and_both_exports_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_an_occurrence_that_keeps_its_tag_and_place_but_another_delivered_pn_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_moved_occurrence_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_definition_whose_volume_differs_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_duplicate_step_component_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_glb_node_without_a_mesh_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_duplicate_or_extra_glb_mesh_node_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_an_unreachable_glb_node_does_not_count` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_node_nested_under_an_occurrence_with_its_name_is_a_duplicate` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_meshless_occurrence_does_not_borrow_the_mesh_of_one_nested_below_it` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_boolean_scene_index_is_malformed` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_node_referenced_twice_in_the_scene_is_malformed` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_a_malformed_glb_is_a_blocking_failure_not_a_crash` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_an_unnumbered_leaf_in_the_product_step_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `ProductSubsetTests.test_existing_equipment_named_in_the_step_text_or_the_glb_fails` | handoff spec 36 `bhn-b4an`: FR-050 read-back and exact `PN@occurrence` reconciliation (S1)<br>handoff spec 31 `bhn-bqja`: the producer of `cad.product_exports` (FR-049) |
| `CheckRuleTests.test_the_product_exports_obligation_follows_the_product_subset_check_alone` | `record/evidence/test_evidence.py` `test_the_product_owes_its_product_exports_at_release`<br>handoff spec 31 `bhn-bqja`: the producer |
| `CheckRuleTests.test_product_totals_leave_existing_equipment_out_of_every_total` | `record/test_assembly_roles.py` `test_a_made_part_with_no_role_is_product_and_an_existing_part_is_context`<br>handoff spec 29 `bhn-ktmb`: totals |
| `GlbGroupTests.test_each_group_node_holds_its_members_in_sourcing_order_below_the_old_parent` | `record/test_assembly_roles.py` `test_tree_path_a_subassembly_with_no_bought_part_still_holds_made_then_purchased`<br>`record/test_assembly_roles.py` `test_tree_path_a_purchased_subgroup_with_no_part_has_no_node_and_the_rest_keep_fr_037s_order`<br>handoff spec 29 `bhn-ktmb`: the file half of the trees |
| `GlbGroupTests.test_an_empty_group_gets_no_node` | `record/test_assembly_roles.py` `test_tree_path_a_subassembly_with_no_bought_part_still_holds_made_then_purchased`<br>`record/test_assembly_roles.py` `test_tree_path_a_purchased_subgroup_with_no_part_has_no_node_and_the_rest_keep_fr_037s_order`<br>handoff spec 29 `bhn-ktmb`: the file half of the trees |
| `GlbGroupTests.test_grouping_a_glb_file_keeps_its_binary_chunk` | `record/test_assembly_roles.py` `test_tree_path_a_subassembly_with_no_bought_part_still_holds_made_then_purchased`<br>`record/test_assembly_roles.py` `test_tree_path_a_purchased_subgroup_with_no_part_has_no_node_and_the_rest_keep_fr_037s_order`<br>handoff spec 29 `bhn-ktmb`: the file half of the trees |
| `ManufacturingInputCacheTests.test_the_check_publishes_the_readback_packet_evidence_reads` | handoff spec 31 `bhn-bqja`: the producer's packet (FR-049) |
| `StepValidationTests.test_the_reader_reports_an_unnumbered_leaf_and_passes_unnumbered_groups` | handoff spec 36 `bhn-b4an`: read-back of the product file (FR-050) |
| `Variants.test_moving_a_delivered_occurrence_stales_the_product_exports` | `record/evidence/test_evidence.py` `test_moving_a_product_occurrence_stales_the_product_exports` |
| `PurchaseMountingStaleness.test_only_an_occurrence_placed_bought_part_and_the_made_parts_carry_the_occurrences_domain` | `record/impact/test_compare.py` `test_only_an_occurrence_placed_bought_part_and_the_made_parts_carry_the_occurrences_domain` |
| `RequiredChecks.test_a_catalogue_only_product_owes_its_product_exports` | `record/evidence/test_evidence.py` `test_the_product_owes_its_product_exports_at_release` |
| `ExistingEquipment.test_the_release_holds_the_product_and_lists_the_equipment_under_mates_with` | handoff spec 36 `bhn-b4an`: release packaging, `mates_with`, FR-050 |
| `ExistingEquipment.test_a_product_step_naming_existing_equipment_refuses` | handoff spec 36 `bhn-b4an`: release packaging, `mates_with`, FR-050 |
| `ExistingEquipment.test_a_version_with_existing_equipment_and_no_product_step_refuses` | handoff spec 36 `bhn-b4an`: release packaging, `mates_with`, FR-050 |
| `ExistingEquipment.test_a_catalogue_only_release_is_refused_on_a_bad_product_export` | handoff spec 36 `bhn-b4an`: release packaging, `mates_with`, FR-050 |
| `ExistingEquipment.test_a_sealed_product_step_needs_its_product_exports_passed` | handoff spec 36 `bhn-b4an`: release packaging, `mates_with`, FR-050 |
| `ExistingEquipment.test_a_product_without_existing_equipment_ships_its_assembly_step_and_no_mates` | handoff spec 36 `bhn-b4an`: release packaging, `mates_with`, FR-050 |
| `GroupTests.test_make_buy_names_the_export_group` | `record/test_assembly_roles.py` `test_sourcing_is_the_parts_make_buy_and_only_a_bought_part_has_a_class` |
| `GroupTests.test_a_record_without_a_known_make_buy_is_refused` | `record/test_assembly_roles.py` `test_an_occurrence_of_an_unread_part_is_not_judged_for_its_category_either` |
| `DeliveredTests.test_only_existing_equipment_is_outside_the_delivered_product` | `record/test_assembly_roles.py` `test_a_made_part_with_no_role_is_product_and_an_existing_part_is_context` |
| `DeliveredTests.test_a_record_without_make_buy_counts_as_delivered` | `record/test_assembly_roles.py` `test_a_pn_with_no_part_record_is_product_with_no_sourcing_and_no_category` |
| `DeliveredTests.test_groups_of_maps_each_pn_and_lists_the_order` | `record/test_assembly_roles.py` `test_sourcing_is_the_parts_make_buy_and_only_a_bought_part_has_a_class`<br>`record/test_assembly_roles.py` `test_each_category_row_maps_to_its_one_category` |
| `StepPnsTests.test_the_part_numbers_leading_step_product_names` | `record/test_assembly_roles.py` `test_an_explicit_occurrence_is_pn_at_its_id_and_an_implicit_one_its_pn`<br>handoff spec 36 `bhn-b4an`: the file read-back (FR-050) |
| `StepPnsTests.test_a_pn_leading_the_product_name_counts_when_the_id_differs` | `record/test_assembly_roles.py` `test_an_explicit_occurrence_is_pn_at_its_id_and_an_implicit_one_its_pn`<br>handoff spec 36 `bhn-b4an`: the file read-back (FR-050) |
| `PartRenderState.test_existing_equipment_without_a_render_value_is_ghosted_unless_overridden` | handoff spec 37 `bhn-svnu`: context parts in phantom lines; role from the resolver |
| `PartMapLoading.test_version_tree_paths_groups_and_colours` | `record/test_assembly_roles.py` `test_tree_path_a_made_part_is_under_its_subassembly_then_made`<br>handoff spec 39 `bhn-u6x1`: the viewer's tree |
| `SourcingTree.test_top_level_groups_and_their_members` | `record/test_assembly_roles.py` `test_tree_path_a_made_part_is_under_its_subassembly_then_made`<br>`record/test_assembly_roles.py` `test_tree_path_a_bought_part_with_no_class_is_under_purchased_other`<br>handoff spec 39 `bhn-u6x1`: the viewer's tree |
| `SourcingTree.test_a_subassembly_nests_in_the_sourcing_group_of_each_member` | `record/test_assembly_roles.py` `test_tree_path_a_subassembly_with_no_bought_part_still_holds_made_then_purchased`<br>handoff spec 39 `bhn-u6x1`: the viewer's tree |
| `SourcingTree.test_the_panel_model_lists_the_sourcing_groups` | `record/test_assembly_roles.py` `test_tree_path_a_subgroups_label_is_its_bracketed_fr_037_name`<br>handoff spec 39 `bhn-u6x1`: the panel |
| `SourcingEmptyGroup.test_an_empty_sourcing_group_is_omitted` | `record/test_assembly_roles.py` `test_tree_path_a_purchased_subgroup_with_no_part_has_no_node_and_the_rest_keep_fr_037s_order`<br>`record/test_assembly_roles.py` `test_tree_path_an_empty_kit_gives_no_kit_node` |
| `SourcingClash.test_a_subassembly_named_like_a_sourcing_group_is_refused` | `record/test_assembly_roles.py` `test_tree_path_two_subassemblies_with_one_title_and_one_titled_made_stay_distinct_nodes` |
| `HidePurchased.test_hide_purchased_hides_exactly_the_purchased_paths` | `record/test_assembly_roles.py` `test_each_category_row_maps_to_its_one_category`<br>handoff spec 39 `bhn-u6x1`: FR-051's filters |

## Reference-map entries for the pin move (006-Q1)

The lead's pin move to `5dcd2c92` needs two entries that this spec supplies. Both paths exist at `5dcd2c92` and at neither earlier pin. The pin move adds them to `docs/architecture/reference-map.yaml` in the same change, because an entry for a path absent from the old reference copy fails the map check (`docs/phases/prototype-port-331-341.md`, "Four map entries").

```yaml
  - path: skills/cad-record/scripts/sourcing.py
    home: packages/benchhand-core/src/benchhand_core/record/rules/roles.py
    phase: 2
    status: ported
    note: >-
      delivered is the resolved role (product or kit ships); group is the
      part's make_buy, resolved in ResolvedOccurrence (spec 006 B2).
    basis: inferred
  - path: skills/cad-record/scripts/quantities.py
    home: packages/benchhand-core/src/benchhand_core/record/units.py
    phase: 2
    status: ported
    note: >-
      Not ported as a module: spec 005's to_canonical and compare replace it.
      assembly.hold_short compares through them (spec 006 B4).
    basis: inferred
```

`status` follows the values the file already uses; the lead sets the final value at the move. The first entry's `home` replaces the survey's proposal of `rules/assembly.py`. `to_canonical` and `compare` are at `record/units.py:81` and `:105`, and `git grep -n 'def to_canonical' packages/benchhand-core/src` finds only that file.

## Owner trace of the handoff (`bhn-inqx`)

Spec 006 delivers Phase 2 only. `bhn-inqx` hands each export, check, BOM, release, document and viewer requirement to the Phase 4 spec that owns it, with a synthetic fixture and the expected result, and with no blocking edge. I read the notes as drafted in the local scratch folder (`.git/agent-scratch/006/notes-*.txt`). I couldn't read the epics themselves, because this run doesn't use `bd`.

| Owner | Epic | Requirements handed off |
| --- | --- | --- |
| Build kernel, spec 29 | `bhn-ktmb` (bead `bhn-cpd`) | FR-034 to FR-047, and SC-002 to SC-005. The file halves of FR-052 and SC-009. FR-013's node and FR-036's keys in the files. FR-055's refusal before provider dispatch, with no provider call and no file. |
| Checks, spec 31 | `bhn-bqja` | The check halves of FR-010 and FR-012: the stowed-kit skip, keeping its collision, sweep and access checks. FR-006's range ends. FR-026's advisory row and measurement. FR-030's pairs and FR-042's composed placement. FR-048's scene input and FR-049's producer. FR-053's resolution. FR-054's bounding box, with no path or approach offset. |
| BOM and release packaging, spec 36 | `bhn-b4an` | FR-039's kit section and FR-048's product input. FR-050, with its read-back reconciliation (S1). S1 covers identities that are absent, mismatched, missing, extra or duplicated, and context, tooling or scene-only content. The customer-furnished table. `mates_with`. |
| Product documentation, spec 37 | `bhn-svnu` (bead `bhn-974`) | FR-027's document freshness (C6); the build guide's `instructions`, `bench` and `hold` steps; phantom lines |
| Viewer, spec 39 | `bhn-u6x1` | FR-043's finding links; FR-051's categories and filters; FR-052's isolation |
| Specs 29, 36, 37 and 39 | each of the above | FR-056 (S3): markup, link, credential and host-path text kept inert |

Phase 2 owns the rest: FR-001 to FR-033 and FR-057 to FR-059 through the tasks in `specs/006-assembly-structure/analyze.md`, "Coverage". `bhn-7w98` records FR-031 and FR-032 (the three migrate rows and two YAML splices) in the record-migration epic's notes (`bhn-m2vc`) and builds nothing. This gate covers SC-001 (inventory), SC-006 (sealed compatibility and the copy) and SC-008 (the complexity limits, see below).

SC-008 (`just check` with the ruff limits unchanged) isn't shown here, by the lead's override. This run changed no code, so it can't have changed a limit.

## Fusion and Onshape hand checks

Not applicable in Phase 2 (critique C7). No file exists: the Build kernel (spec 29) writes `product.step` and `scene.step`. The checks start at the first phase review that produces the files, and the phase document of that review records the result by application and version.

## Open `soft-blocked` beads

One task of the graph file carries the `soft-blocked` label: `bhn-6eef` (`assembly.hold_short` through spec 005's `record/units.py`). Its producer, spec 005 B2's `bhn-zgcd`, is on `main` as `record/units.py`, and the `hold_short` tests pass (exit 0 above). I couldn't read the live label without `bd`; see F7. No other task of the step carries it.

## Lead's validation checklist

- [ ] Read the strict gate and agree it replaces the bead's one-liner (F1).
- [ ] Rerun on a fresh copy: commands 1 to 14 give the exit codes above. The copy needs `hw/` only.
- [ ] Check the original's tree hash against `41d401cd7be7…` on the owner's machine, before and after.
- [ ] Decide F3 (selection port for existing equipment) and F4 (a fact-check test for existing dimensions): a bead each, or accept.
- [ ] Decide F5: confirm spec 31's note holds the unit-aware access cases.
- [ ] Confirm F2's two extra hand edits go to `bhn-m2vc`.
- [ ] Clear `soft-blocked` on `bhn-6eef` if the live bead agrees (F7).
- [ ] Move the pin to `5dcd2c92` with the two map entries above, in one change.
- [ ] Accept or reject the inventory's `handoff` rows as the named equivalents of the Phase 4 cases (FR-057).
- [ ] Run `just check` on Linux CI; this run didn't.
- [ ] Rule on the gate: accept, or send back with findings. The next phase's work isn't merged before then.
