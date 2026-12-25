<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.9a: motion cases and `motion.hold`

Bead bhn-bn3w.9.24. Design-v8.8 M6.9 (Motion dynamics), O29 (c). It adds the record of a motion case, the `dynamics/hold` hook and the `motion.hold` check. A stub provider stands in for the MuJoCo provider of M6.9b.

## What landed

- **The record** (`project/assembly` 0.4.0). `[[motion_case]]` holds an `id`, the `held` joints, `gravity_m_s2`, a `duration`, the `payload` masses (a `mass` at `at` on an occurrence) and, per joint, its `start` pose and its `friction_nm` and `damping`. Each figure is a `{ value, source }` table: both keys are required, and a blank `source` is refused. A case id has at most 64 characters, the cap of the wire's `case`. A case lives in one assembly file: two files that both define `motion_case` are a `save.invalid` collision, as for any name that isn't a keyed table. The `duration` and each `mass` are `common/quantity` quantities (spec 005, FR-049, FR-058), of dimension `time` and `mass`, and never an interval. The duration is above 0 and at most 3600 s, in `s`, `min` or `h`. A mass is above 0.
- **The hook** (`provider/protocol` 2.15.0). The hook kind `dynamics` and the method `dynamics/hold`, in `contracts/provider/protocol/dynamics/`. `DynamicsHoldInput` carries every joint of the scene, gravity, `duration_s` and the payloads. Each joint is a `DynamicsJoint`: a `KernelSweepJoint` with its `start`, `held`, `friction_nm` and `damping`. The schema refuses a held joint without `friction_nm`. `DynamicsHoldOutput` gives one `DynamicsDrift` for each held joint, in `deg` or `mm`.
- **The check** (`checks/motion.py`). `motion.hold` establishes `drift` in the check registry, with the dimensions `plane_angle` and `length`. A held joint's limit takes that joint's dimension, so a limit in mm on a revolute joint is `requirement.unit_mismatch`. The expected set has one pair per held joint, on `<case>/<joint>`.
- **The judging.** `hold_input` builds the request, with the duration in seconds and each mass in grams, the wire's `duration_s` and `mass_g`, and `hold_of` reads the reply against its schema. `hold_results` judges each drift against the limit of every `drift` requirement bound to it:
  - `pass` within each limit;
  - `fail` outside any;
  - `unknown` with `limit.missing` when none gives a usable limit.

  `measured` always holds the drift. The comparison converts both sides exactly, so a unit factor can't round a nonzero bound to zero.
- **New codes:**
  - `motion.friction_missing`: a held joint has no `friction_nm`, and the case isn't sent;
  - `motion.case_invalid`: an unknown or fixed held joint, a start outside the range, a payload on an instance path the built scene has no part at, or a duration or mass that is no single value of its dimension. The start judged is the one the request sends: the case's `start`, else the joint's `nominal`;
  - `motion.not_run`: no call, or no usable output;
  - `motion.reply_inconsistent`: another case, a joint left out or added, or the wrong unit.
- **The fixture** `tests/fixtures/hinge-hold`: hinge-sweep-clear with the case `hold-open`, which holds `j-001` at 90 deg for 1 s with a 50 g load, and REQ-001 at most 1 deg.
- **The stub** `packages/benchhand-core/tests/fixtures/fake_dynamics_provider.py` drifts each held joint 0.5 per second of the case.
- **Collision inputs.** The import contract "No collision check reads a motion result" keeps `checks.interference`, `checks.sweep`, `kernel.inspecting` and `kernel.sweep_stage` from reaching `checks.motion`.

## Acceptance

| Acceptance | Test | On origin/main 069dd6ed |
|---|---|---|
| The fixture loads and validates | `project/checks/test_save_checks.py::test_hinge_hold_passes_all_three_checks_with_its_drift_requirement_bound_to_motion_hold` | fails (`record.schema`) |
| The drift check is clean | `task contracts-check` | passes on this branch: generated files up to date, every changed contract bumped |
| A friction figure without `source` fails `schema` | `test_a_friction_figure_without_its_source_is_schema_fail_at_the_figure` | fails (the pointer is the whole file) |
| The stub's 0.5 deg against `max = 1, unit = "deg"` is measured, met; 2 deg is `fail` | `checks/test_motion.py::test_the_stub_s_drift_of_half_a_degree_within_a_limit_of_one_degree_passes_measured`, `::test_the_stub_s_drift_of_two_degrees_past_a_limit_of_one_degree_fails_measured` | fail (the module doesn't import) |
| No friction is `unknown` with `motion.friction_missing` | `::test_a_held_joint_with_no_friction_is_unknown_with_friction_missing_and_is_never_sent` | fails (no import) |
| `drift` bound to `no_interference` is `requirement.check_mismatch` | `test_save_checks.py::test_a_drift_bound_to_no_interference_is_a_check_mismatch` | fails |
| No `motion.*` result in a collision check's inputs | the import contract, `task import-lint` | broken when `checks/sweep.py` imports `checks.motion` (checked by hand, then reverted) |

Review round 1 added these, each failing on 15a9f656 with the old code's verdict:

| Finding | Test | On 15a9f656 |
|---|---|---|
| A payload on a missing occurrence | `checks/test_motion.py::test_hold_with_an_unknown_payload_occurrence_cannot_pass` | `pass`, 0.5 deg |
| An out-of-range `nominal` with no `start` | `::test_hold_rejects_an_out_of_range_nominal_when_start_is_omitted` | `pass`, 0.5 deg |
| A blank friction `source` | `test_save_checks.py::test_a_friction_figure_without_its_source_is_schema_fail_at_the_figure[blank]` | schema `pass` |
| A `5e-324 um` minimum against 0 mm | `::test_zero_prismatic_drift_fails_a_positive_micrometre_minimum` | `pass` |
| A 65-character case id | `::test_a_motion_case_id_is_at_most_the_64_characters_the_dynamics_request_carries[65-fail]` | schema `pass` |
| A held joint without friction on the wire | `::test_a_held_joint_with_no_friction_is_unknown_with_friction_missing_and_is_never_sent` | the request validates |

The CI fix for the quantity rule (SC-013) replaced `duration_s` and `mass_g` in the record with the quantities `duration` and `mass`. These tests guard it; on d0d804d9 the record has no `duration` or `mass`, so each fails:

| Behaviour | Test |
|---|---|
| The duration's bounds in `s`, `min` and `h`, the mass above 0, no interval, no unit of another dimension | `test_save_checks.py::test_a_motion_case_s_duration_and_payload_mass_are_single_bounded_quantities_of_their_dimension` |
| The request carries 2 min as 120 s and 0.05 kg as 50 g | `checks/test_motion.py::test_the_request_carries_the_case_s_duration_in_seconds_and_each_payload_s_mass_in_grams` |
| A duration or mass of another dimension, or an interval, is `motion.case_invalid` | `::test_a_case_the_record_can_t_run_is_unknown_with_case_invalid` |

The fail-on-old runs copied the new tests, the fixture and the stub into a scratch worktree of origin/main.

## Departures from the design text

- **Measured, met.** `requirements_met` is still deferred to M4.5, as M3.12 found for travel. So *measured, met* here is `motion.hold`'s own `pass` with `measured`, judged against the limit of the bound requirement, as M6.9a's design text says.
- **Subjects.** A drift is judged per held joint, `<case>/<joint>`, since a revolute and a prismatic joint's drifts can't share one unit.
- **Field names.** The record's duration and mass are quantities, `duration` and `mass`, as the quantity rule asks of a new field (spec 005, FR-058; SC-013). The wire keeps `duration_s` and `mass_g`: the rule covers the record contracts, and `hold_input` converts. Gravity stays `gravity_m_s2` and friction `friction_nm`, which keeps the bead's name. Neither ends in a unit of `common/quantity`'s list, which has no acceleration and spells a torque `N_m`, so the SC-013 guard doesn't name them. For a prismatic joint `friction_nm` is a force in N.

## Known gaps

- **Dispatch is M6.9b's.** No build sends `dynamics/hold` yet, so a motion case's pairs read `check.not_built` in a build. The hook is not in the long-deadline class.
- **Joint names.** `motion.case_invalid` judges the joints a case names when the check runs. The `references` save check doesn't name them yet.
- **Payload occurrence.** `hold_results` resolves a payload's `occurrence` against the instances of the built scene it is given. M6.9b's dispatch must pass the build's own scene.
