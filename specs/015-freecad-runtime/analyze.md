<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analyze: FreeCAD runtime

The analyze pass of 2026-12-18, against `origin/main` at `6ff769d77`. It applies the plan critique (C), the resilience review (S), the task review (T), the three checklists this step wrote (CHK), the cross-spec ledger's spec 28 items, and the two notes the tasks step left. The owner dropped the routine approvals for specs 014 to 016, so the run is `human_approvals=no`. The questions an approver would have been asked are notes on `bhn-ynwu.speckit.analyze`.

Every high and medium finding is fixed in this pass, and none is deferred. ADR-0026 sets the scope: no finding needs deliberate evasion, so none is down-rated. The two lows, C10 and T9, go to the existing lows bead `bhn-ro6f` as items 3 and 4.

The tasks are T001 `bhn-37boa`, T002 `bhn-4046d`, T003 `bhn-pcv2o`, T004 `bhn-uop3u`, T005 `bhn-t82rk`, T006 `bhn-r1387`, T007 `bhn-1w7c9`, T008 `bhn-94zn3`, T009 `bhn-vfo4v`, T010 `bhn-6wkge`, T011 `bhn-idmly`, T012 `bhn-gywws`, T013 `bhn-cp6on`, T014 `bhn-z1e2z`, T015 `bhn-jr6le`, T016 `bhn-xiymw`, T017 `bhn-5jsi2`, T018 `bhn-9xyj1`, T019 `bhn-marll`, T020 `bhn-i3l0f`, T021 `bhn-ocwrq` and the new T022 `bhn-ynwu.speckit.implement.1`.

## Findings

| Source | Severity | Disposition |
| --- | --- | --- |
| C1 | high | Fixed: new FR-056; FR-026 amended; plan, Project Structure. The shipped provider declares the kind `cli` with `probe` only, and runner tests use a test-only `cad-app` hook in a test manifest. Tests: T013 (conformance with the test manifest), T018 (the shipped manifest negotiates from installed wheels) |
| C2 | high | Fixed: new FR-054; FR-001 to FR-003 amended; data-model `status`. Tests: T001 (`candidate` validates), T002 (`test_candidate_is_not_offered`), T004 (a candidate is unlisted), T007 (the suite-only install path), T019; new T022 promotes 1.1.4 under the gate |
| C3 | high | Fixed: new FR-055; FR-049 and SC-007 amended; research R10. Tests: T020 (`test_ci_digest_is_path_and_content_sorted`, `test_merge_group_qualifies_listed_changes`, `test_release_call_runs_full_matrix`, `test_gate_refuses_missing_platform_leg`) |
| C4 | medium | Fixed: new FR-057; A-5 and FR-037 amended; plan X1. Tests: T004 (`Selected` carries place and version), T005, T018 (`test_probe_exit_statuses` over five selections) |
| C5 | high | Fixed: new FR-058; FR-033 amended; plan D2 and the protocol row. Producer `bhn-mol-psm3.12`. Tests: T016 (no extra `initialize` field), T017 (only an addon commit changed, then only the version) |
| C6 | medium | Fixed: new FR-059; FR-024 amended; data-model environment key. Tests: T010 (a pin renamed with equal bytes gives a new key; steps run through `builder.py`), T009 (spec 010's streaming fetch) |
| C7 | medium | Fixed: new FR-060; plan, Structure decision. Tests: T012 (inert discovery from an installed wheel, `test_manifest_pins_the_workspace_version`) |
| C8 | medium | Fixed: new FR-061; FR-046 and D1 amended; data-model lock. Tests: T008 (mixed lock with a universal wheel, `cp312`-only refused, two platforms) |
| C9 | medium | Fixed: new FR-062; FR-027, FR-031 amended; `JobSpec` loses `deadline`. Tests: T011, T013 (`test_cancel_after_admission_wait`, `test_cancel_leaves_sibling_running`) |
| C10 | low | Low bead `bhn-ro6f`, item 3 |
| S1 | medium | Fixed: new FR-063; data-model `checksums_url`. Tests: T001, T002 and T019 (`test_list_matches_published_checksums`) |
| S2 | high | Fixed: new FR-064; FR-016 amended. Tests: T006 (`test_dmg_copy_stops_at_caps`, `test_dmg_link_out_of_bundle_refused`, `test_dmg_detach_on_every_path`, `test_appimage_extract_stops_at_caps`, `test_appimage_extract_deadline`) |
| S3 | high | Fixed: new FR-065; data-model download step; `freecad.install_conflict`. Tests: T007 (`test_same_version_install_is_a_noop`, `test_unrecorded_version_folder_refused`, `test_two_installers_one_version`, `test_kill_before_and_after_publish`) |
| S4 | high | Fixed: new FR-066; FR-047 amended; research R8. Tests: T014 (`test_pipe_write_end_not_inherited`, `test_guard_stop_request`, `test_guard_start_failure`, the helper case, `test_stopping_one_job_leaves_a_sibling_running`) |
| S5 | high | Fixed: new FR-067; FR-035 superseded. Tests: T004 (`test_version_read_environment`), T013 (`test_job_environment`, `test_noisy_job_stdout_keeps_protocol_valid`), T018 (the marker from FreeCAD's pipe), T009 (typed finding, sink limit; the redaction test is gone) |
| S6 | high | Fixed: new FR-068; FR-027 and the edge case amended; data-model job. Tests: T011, T013 (`test_result_with_listed_artifact_passes_host_verification`, `test_fifo_result_refused`, `test_oversized_result_refused`) |
| S7 | medium | Fixed: new FR-069; FR-023 amended; research R6. Tests: T010 and T019 (two concurrent jobs with one key) |
| S8 | medium | Fixed: new FR-070; FR-021 and FR-040 amended; research R12. Tests: T003 (`ADDON_FETCH_MAX_BYTES` is a constant), T009 (stall, oversize and cancel leave no marker) |
| T1 | high | Fixed: the edge T014 → T013 is reversed, so T013 waits on T014, and T014 waits on T012. T012 closes on wheel, lock, import and inert discovery; conformance moves to T013 and the shipped manifest's negotiation to T018 |
| T2 | high | Fixed: T005, T015, T017 and T018 carry readiness lines naming the merged producer they need; T010 closes on tests through spec 010's builder, and `bhn-5lyd` carries the host's call; T012 verifies `bhn-vmsq` with the exact locked wheel under Python 3.11 |
| T3 | high | Fixed with C5: the producer is `bhn-mol-psm3.12`. The cross-spec `blocks` edge from T017 becomes `related` (brief rule 2) with a readiness line, and the `needs-lead` note is answered |
| T4 | high | Fixed: T021's admission checks that `bhn-k9ib`, `bhn-mfw8`, `bhn-unr7` and T017 are merged in the candidate, and runs their swapped tests there. Each of the three external swaps has a note naming its producer task and test |
| T5 | high | Fixed: T021 and plan F8 name the candidate `rc/v0.3.0-rc.9`, the wheel install, `pytest -m rc9`, the copy of `benchhand-test-project`, the real probe and a test-only runner job, and the merged phase summary |
| T6 | high | Fixed with S2 and S3: T006 and T007 |
| T7 | medium | Fixed: T004 (`test_deprecated_selection_warns`, `test_timed_out_version_read_counts_as_unreadable`), T018 (exit 1 and 2, releases in the unchanged check, fail closed), T009 (sink limit and typed error replace redaction) |
| T8 | high | Fixed with C2 and C3: T020's new tests, T022's promotion, and the owner's required-check setting recorded on T021. Two supported versions on one platform stay `bhn-ro6f` item 1 |
| T9 | low | Low bead `bhn-ro6f`, item 4 |
| api CHK002 to CHK010 | fail | Fixed: see the checklist; each cites its FR |
| lifecycle CHK002 to CHK009 | fail | Fixed: see the checklist |
| security CHK001 to CHK009 | fail | Fixed: see the checklist |
| Ledger 010-M8 | | Covered: FR-010 and FR-057; T005 |
| Ledger 009-M11 | | Covered: FR-007, FR-013 and FR-015; T004 and T007 |
| Ledger 009-M13 | | Rejected for this spec: it is spec 009's tool binding and `env.doctor` registration, filed under spec 28 by mistake. This spec owns no tool (FR-019) |
| Main: CAD-libraries D-44 and D-45, amended 2026-12-16 (`bhn-9tzlm`) | | Fixed: User Story 4, FR-045, A-8, plan Summary and F4/F5, and `research.md` no longer have unfold or SheetMetal in FreeCAD |
| T012's `needs-analyze` note | | Fixed: FR-060 (the manifest is built-in package data; the workspace names `providers/freecad`) |
| T017's `needs-lead` note | | Fixed with C5 and T3 |

Counts:

- 25 high and medium findings fixed: 4 high and 5 medium from the critique, 5 high and 3 medium from the resilience review, and 7 high and 1 medium from the task review;
- 2 lows to `bhn-ro6f`;
- 26 failed checklist items fixed;
- 2 ledger items covered and 1 rejected;
- the D-44 alignment and the two task notes fixed.

Nothing is deferred.

## Decisions taken here

- **1.1.4 ships as `candidate`** (FR-054), and T022 promotes it in a change whose own gate passes. The alternative, a CI-only input file, leaves the first release's version unqualified by the gate it ships under. All of it lands within rc.9, so no release offers an unqualified FreeCAD.
- **The first shipped provider is `cli` only** (FR-056). No CAD hook body is in this spec, and negotiation requires the reply's kinds to equal the manifest's. The runner is proven with a test-only hook in a test manifest.
- **The selection facts travel with the interpreter** (FR-057): place, version and status on `FreeCADPython`'s selection, handed to the provider process. Running the lookup again inside the provider could pick another FreeCAD.
- **The probe's exit statuses** follow lead decisions 009-Q1 and 009-Q2: 0 for a clean `supported` or `deprecated`, 1 for a failed assessment, 2 for a refusal or an infrastructure failure.
- **No provider-side deadline** (FR-062). The host's deadline starts before admission, so a fresh provider timer would run past it.
- **The manifest is `benchhand-core` package data** (FR-060). Spec 010's built-in discovery reads only there, and one source avoids a copy that can drift. The manifest pins `benchhand-freecad` at benchhand's version, as spec 016 D1 pins its kernels.
- **AppImage extraction runs under a monitor** (FR-064), which ends the process group when a cap or the deadline passes. benchhand can't bound `--appimage-extract` from inside, and the AppImage format stays, because the owner set the platforms. The overshoot is bounded by the poll interval.
- **A version folder without a record is refused, not deleted** (FR-065). It may hold the user's files, and S3 forbids deleting a working version to make the rename work.
- **The addon byte cap is a constant, the addon timeout stays an entry** (FR-070). The amended ADR-0024 keeps configurable waits.
- **`bhn-ro6f` stays the lows bead**, so this pass adds its two lows there rather than filing a second one.

## Checklists

| Checklist | Pass before | Fail before | Pass after | Fail after |
| --- | --- | --- | --- | --- |
| `api-contract.md` (12) | 3 | 9 | 12 | 0 |
| `runtime-lifecycle.md` (9) | 1 | 8 | 9 | 0 |
| `security.md` (12) | 3 | 9 | 12 | 0 |
| `requirements.md` (16) | 16 | 0 | 16 | 0 |
| Total (49) | 23 | 26 | 49 | 0 |

This step wrote the first three checklists. Their "before" marks are against the spec at `7a5302464`. `requirements.md` is re-marked with a citation for each item. Spec 011's conformance checklist: this spec owns no tool, so items 1, 2 and 4 to 12 don't apply. Item 3 passes: the probe is a `read` provider subcommand (FR-036, FR-038).

## Coverage

| FR | Tasks |
| --- | --- |
| FR-001, FR-004 | T001, T002 |
| FR-002 | T002, T022 |
| FR-003 | T002, T004 |
| FR-005 to FR-008, FR-042 | T004 |
| FR-006, FR-009 | T004, T015; `bhn-ro6f` item 2 |
| FR-010 | T005 |
| FR-011 | T004; spec 009's `bhn-mfw8` |
| FR-012 | removed |
| FR-013, FR-015, FR-018, FR-019 | T007 |
| FR-014, FR-044 | T002, T004, T007 |
| FR-016, FR-017 | T006, T007 |
| FR-020 | T009 |
| FR-021 | T006, T009 |
| FR-022 | T008, T010 |
| FR-023 to FR-025, FR-041 | T010 |
| FR-026, FR-032 | T012 |
| FR-027 to FR-031 | T013 |
| FR-033 | T016, T017 |
| FR-034 | T004, T012 |
| FR-035 (superseded by FR-067) | T009, T013 |
| FR-036 | T012, T018 |
| FR-037 | T001, T018 |
| FR-038 | T018 |
| FR-039 | T019, T020 |
| FR-040 | T003 |
| FR-043 | T012, T013 |
| FR-045 | T019 |
| FR-046 | T008 |
| FR-047, FR-051 | T014 |
| FR-048 | T011 |
| FR-049 | T020; `bhn-ro6f` item 1 |
| FR-050, FR-053 | T017 |
| FR-052 | T005, T015, T018 |
| FR-054 | T001, T002, T004, T007, T019, T022 |
| FR-055 | T020, T021 |
| FR-056 | T012, T013, T018 |
| FR-057 | T004, T005, T018 |
| FR-058 | T016, T017 |
| FR-059 | T009, T010 |
| FR-060 | T012 |
| FR-061 | T008 |
| FR-062 | T011, T013 |
| FR-063 | T001, T002, T019 |
| FR-064 | T006 |
| FR-065 | T007 |
| FR-066 | T014 |
| FR-067 | T004, T009, T013, T018 |
| FR-068 | T011, T013 |
| FR-069 | T010, T019 |
| FR-070 | T003, T009 |

SC-001 and SC-002 map to T004, SC-003 to T013 and T014, SC-004 to T006 and T007, SC-005 to T010, SC-006 to T021, and SC-007 to T020 and T022.

## needs-011

- FR-050, FR-053 and FR-058 are written against spec 011's FR-049 as it stands: the stamp names each provider's runtime report when its process sent one. They also follow 011's FR-050: equal reports give equal stamps, and a different version or addon commit gives a different one. Spec 011's side of the route is in `bhn-mol-psm3.12`.
- The runtime report adds each addon's url and commit to the provider entry of every stamp from the FreeCAD provider. Spec 011's wire-size bound must allow for that list.
- Spec 011's finaliser signature and audit job id don't reach this spec.

## For other specs

- **Spec 010, the `FreeCADPython` seam** (FR-057): the selection carries `place` and `version` beside the `status` that `bhn-dfpt` adds, and the host hands all three to the provider process with `FREECADCMD`. The mount of `benchhand freecad probe` passes `--allow-unsupported` to the host's locator. No bead holds either yet. The lead files them, or extends `bhn-dfpt` and `bhn-07u5`. T005 and T018 name them in their readiness lines.
- **Spec 010, `bhn-5lyd`** (FR-059): the `freecad` branch runs this spec's FreeCAD steps inside the builder. Spec 010 keeps the lock bytes, the deadline, cancel, staging, publication and the marker. T010 closes on tests through `builder.py`, and the host's call is `bhn-5lyd`'s to prove. T021 runs both together.
- **Spec 010 and 011, `bhn-mol-psm3.12`** (FR-058): its description lists "FreeCAD version, build, Python and selection status". The shape is `Common.Runtime.RuntimeReport`: name, version and addons. The selection status stays on the seam (FR-052), not in the report.
- **Spec 009**: `bhn-unr7`'s note now lists the FR-064 and FR-065 producer tests beside the eleven.
- **Spec 016**: this spec applies D1 with the manifest as `benchhand-core` package data (FR-060). The kernel providers can follow the same pattern.
- **Spec 34, `bhn-usmm`**: it is still blocked by this spec's epic `bhn-ynwu`, but unfold runs flatmat outside FreeCAD (D-44, amended). The lead can drop that edge.

## Owner questions

None. Every decision above is technical or ownership, and none changes what a user sees beyond the release that ships it.

## The graph file

`tasks.graph.json` is regenerated from the live beads after these edits: 22 nodes (T001 to T022) with their titles, descriptions, labels, acceptance criteria and metadata. Each edge from a node is an edge on its bead, minus the parent link: `to_key` for a target inside the graph, `to_id` for any other. The check compares the file with `bd list --parent bhn-ynwu.speckit.implement --json`, node by node and edge by edge, and `bd dep cycles` finds no cycle.
