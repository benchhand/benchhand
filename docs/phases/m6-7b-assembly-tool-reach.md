<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.7b: `assembly.tool_reach` replaces `access.reach_unknown`

Bead bhn-bn3w.9.21 (design-v8.8 §14, M6.7). It closes bhn-r8r into it; the lead closes or moves that bead. M6.7a gave the kernel's `tool_reach` (`m6-7a-tool-reach.md`). This part is the host's half: the request built from each step's state, and the result of each step.

## What landed

- **The check** (`checks/reach.py`). `assembly.tool_reach` gives one result for each step with `tool_access`, its subject the step's id, and measures no quantity.
  - `pass` when every tool access of the step is certified clear over its whole `reach`. The operated part and what moves with it are obstacles too, except within the engagement tolerance, the first 1/64 mm of travel from the engaged pose (`provider/protocol` 2.25.0, PR #1441 review r1, P0), where the envelope may hold them no deeper than that tolerance (review r2, P0). A screw head that meets its seat at the engaged pose isn't the tool's contact, so it passes on its approach (bhn-r8r). The kernel's `unblocked/0` case holds that touch, and `test_tool_reach.py` now states it.
  - `fail` with `reach.collision`, naming the obstacle and the distance along the approach. A failure stays one whatever else is open.
  - `unknown`, with one of three reasons:
    - `reach.clearance_unbounded`: the kernel couldn't bound a stretch, or its sample budget ran out.
    - `reach.envelope_missing`: the tool is known by name only, or has no approach, known reach or `envelope_part`, or its envelope is a sourced file.
    - `reach.unplaced`: a part or unit names no one occurrence, or the receiving part isn't in place at the step's state, though the scene holds it.
  - Two codes beyond the bead's three, as `sweep` and `mount` have theirs: `reach.not_run` for a build that couldn't ask or got no usable reply, and `reach.reply_inconsistent` for a reply that contradicts the request (a base placed elsewhere, a pass that doesn't end at the requested reach, a collision with an occurrence that is no obstacle, a reach answered twice or not at all).
- **The plan** (`project/checks/reach_plan.py`). It reads the steps through `order.sequenced`, the walk `assembly_order` judges from, so each step is in the state its order is judged in. A unit installed twice is walked twice, and the step's one result holds both. For a step that installs a unit the base is the unit's base, the part its bench step names, and the unit is every occurrence it holds. `order.py` is split to give that walk a name: `sequenced` and its `Stopped`.
- **The request** (`checks/reach.ask`, `kernel/reach_stage.py`, `kernel/build_job._reaches`). One `tool_reach` request goes to the assembling kernel's provider, in its own `reach/` folder, over the scene the assembly was built from, once for the whole build and made again in every build. The geometry is each built part's verified files. A reach the scene or the geometry can't place is `reach.unplaced`, and the rest are still asked. `inspection_of` takes `judges_unknown` for this one operation: the kernel's coverage is `unknown` while any reach is, and each subject says which, so the host keeps that output and reads each reach alone.
- **The expected set** (`checks/expected.py`). `assembly.tool_reach` expands to one pair for each step with `tool_access`, on the step's id; a step id given twice is `ambiguous`. A flow that doesn't list the check reads `check.excluded`, as it does for `mount`.
- **The save** (`project/checks/order.py`, `codes/save_checks.py`). `access.reach_unknown` and its obstacle count are gone: a save judges a step's order only. `rg -n reach_unknown packages/` finds nothing.
- **The kernel** (`providers/kernel/src/benchhand_kernel/reach.py`, `contracts/provider/protocol` 2.25.0). Every occurrence of `unit` is an obstacle past `ENGAGEMENT_MM`, 1/64 mm from the engaged pose. Within that band, or within the whole reach when it is shorter, an interval is certified clear of the unit only when the exact distance certifies it or the sample at the band's far end overlaps no member of the unit. A short reach's non-engaged start is always checked (review r2, P0). The request and result shapes are unchanged. A kernel provider lists `reach-engagement`, and the host sends `tool_reach` only to a provider that lists it. Any other provider fails the call with `kernel.provider_outdated`, nothing is sent, and each reach is `reach.not_run` (`providers/kernel_parameters.outdated_reach_refusal`, review r2, P0).
- **The report** (`contracts/report/report.tsp` 0.7.0). `ReportStep` gains the optional `tool_reach`, the step's matched result. `report/index.html` and `report.pdf` show its status and code beside the step, and `report/assembly.html` shows the status, the code and the line the check gave.
- **The release.** `release.prepare` already lists every `unknown` pair of the kept build for a waiver, so each `unknown` tool reach needs one, and a `fail` is never waivable. `test_release_checks.py` holds the case.

## Acceptance

| Acceptance | Test | On origin/main |
|---|---|---|
| `rg -n reach_unknown packages/` finds nothing | the command itself, run on the head | finds 5 lines |
| The old `test_a_step_with_tool_access_is_unknown_with_reach_unknown` is retired with its reason | `project/checks/test_assembly_order.py::test_a_step_with_tool_access_is_judged_for_its_order_alone` (its docstring is the reason) | fails: the step is `unknown` |
| One result per step with `tool_access`: `pass`, with a request built from the step's state | `kernel/test_build_reach.py::test_a_step_with_tool_access_gets_one_request_built_from_its_state_and_one_pass` | fails at import |
| `fail` with `reach.collision`, naming the obstacle and the distance | `kernel/test_build_reach.py::test_a_collision_fails_the_step_naming_the_obstacle_and_the_distance_along_the_approach`; `checks/test_reach.py::test_a_collision_fails_the_step_naming_the_obstacle_and_the_distance_along_the_approach` | fails at import |
| `unknown` with `reach.clearance_unbounded`, `reach.envelope_missing` and `reach.unplaced` | `checks/test_reach.py::test_a_reach_the_kernel_couldnt_certify_is_unknown_with_its_clearance_unbounded`; `project/checks/test_reach_plan.py::test_a_tool_the_kernel_cant_place_is_envelope_missing_and_never_asked`, `::test_a_unit_named_by_no_placement_of_it_is_unplaced` | fails at import |
| A tool known by name only stays `unknown` | `kernel/test_build_reach.py::test_a_tool_known_by_name_only_stays_unknown_and_the_kernel_is_never_asked` | fails at import |
| A fasten whose head meets its seat at the engaged pose passes on its approach (bhn-r8r) | `providers/kernel/tests/kernel/test_tool_reach.py::test_a_screw_head_that_meets_its_seat_at_the_engaged_pose_is_no_obstacle_of_its_own_tool` through the real kernel (32 passed on `build123d`); the host sends the screw as the only member of `unit`, with the seat in place (`test_reach_plan.py::test_the_bracket_is_in_place_around_the_screw_when_it_is_mounted_first`) | the kernel case passes on main as well: the socket clears the screw by 0.2 mm |
| Review r1, P0: a receiver named but not yet in place is `reach.unplaced`, and no reach is sent | `project/checks/test_reach_plan.py::test_a_receiver_not_yet_in_place_is_unplaced_and_never_asked` | fails on 98eeb1b4: a `Reach` with `receiving="cover"` and no cover in place |
| Review r1, P0: the operated part and its unit are obstacles past the engagement tolerance | `kernel/test_tool_reach.py::test_a_lip_of_the_operated_part_the_tool_crosses_halfway_out_fails_the_reach` (fails at the screw 25 mm out), `::test_on_the_bench_unit_the_request_names_the_base_and_the_moving_unit_apart` (1 mm in the moving cap fails), `::test_an_envelope_meets_its_unit_only_within_the_engagement_tolerance`; the host credits the collision: `checks/test_reach.py::test_a_collision_with_the_operated_part_past_the_engaged_pose_fails_the_step` | fail on 98eeb1b4: both kernel cases pass, and the host reads a collision with the screw as inconsistent |
| Review r2, P0: the tolerance limits penetration as well as travel, and a short reach's non-engaged start is checked | `kernel/test_tool_reach.py::test_a_reach_no_longer_than_the_tolerance_still_fails_an_envelope_1_mm_inside_its_unit` (`reach_mm` 0.01 and 1/64 fail naming `cap`), `::test_a_seated_head_passes_a_reach_shorter_than_the_tolerance` | fails on d60edd39: both short reaches pass, or certify the band clear |
| Review r2, P0: the host asks a tool reach only of a provider that lists `reach-engagement` | `kernel/test_tool_reach.py::test_the_real_host_asks_a_tool_reach_only_of_a_provider_that_lists_reach_engagement` (through the real host: the lipped screw fails at `screw-lipped` with the feature; without it the call is unknown and not dispatched); `api/provider_host/test_outcomes.py::test_kernel_inspect_tool_reach_is_sent_only_to_a_provider_that_lists_reach_engagement` | fails on d60edd39: the host lists no `reach-engagement` and sends the older provider the request |
| Review r1, P2: a pass certifies exactly the requested travel; a step called `project` is asked | `checks/test_reach.py::test_a_pass_over_a_trace_of_a_tiny_reach_is_never_credited`; `kernel/test_build_reach.py::test_a_step_whose_id_is_project_is_asked_like_any_other` | fail on 98eeb1b4 |
| The report and `assembly.html` show it | `kernel/test_build_reach.py::test_the_report_and_the_build_guide_show_each_steps_result_beside_it` | fails at import |
| `release.prepare` lists each `unknown` for waiver | `release/test_release_checks.py::test_each_unknown_tool_reach_needs_a_waiver_and_a_collision_never_gets_one` | passes on main: the release reads every unknown pair already |
| A reply that contradicts the request is never credited | `checks/test_reach.py::test_a_reply_that_contradicts_the_request_is_never_credited`; `kernel/test_build_reach.py::test_a_pass_that_ends_short_of_the_requested_reach_is_never_credited` | fails at import |

## The ports of `test_access.py` and `test_engagement.py`

M6.7 judges the reach of a tool. Several cases of the reference's `access.py` judge the travel of the part itself, which M6.7 doesn't take.

| Case | Where it is |
|---|---|
| `test_a_socket_the_bracket_blocks_fails_its_access` | Ported: `kernel/test_tool_reach.py::test_on_blocked_socket_the_bracket_is_found_10_mm_along_the_approach` (the geometry); `test_reach_plan.py::test_the_bracket_is_in_place_around_the_screw_when_it_is_mounted_first` (the state); `test_build_reach.py` (the failed step) |
| `test_the_valid_order_passes_with_its_coverage_stated_and_publishes_a_packet` | Ported: `test_with_the_bracket_removed_every_interval_is_clear` and `test_the_bracket_is_no_obstacle_when_the_screw_is_driven_before_it`. The packet and its coverage line are the prototype's script output; a build's `checks.json` and report replace them |
| `test_a_published_pass_is_not_reused_after_the_access_policy_changes` | Not ported: a result is made again in every build and never cached |
| `test_a_tool_known_by_name_only_keeps_access_unknown` | Ported: `test_a_tool_known_by_name_only_stays_unknown_and_the_kernel_is_never_asked` |
| `test_a_closed_cover_blocks_the_bearing_path_and_fails_the_order`, `test_a_declared_insertion_path_is_travelled_leg_by_leg`, `test_a_malformed_running_or_locating_fit_is_an_input_error...` | Not ported: they judge the part's own path and the fits of its interfaces, not a tool. The closed-cover order rule is `test_assembly_order.py`'s `assembly.closed_before_install` |
| `ClassifyTests` of `test_engagement.py`: a run ending inside the cap is exempt, interference past it or not starting at the end pose collides | Ported to the tool, whose cap is the engagement tolerance: `kernel/test_tool_reach.py::test_an_envelope_meets_its_unit_only_within_the_engagement_tolerance` (touching passes, within or at the tolerance is unknown, past it fails) and `::test_a_lip_of_the_operated_part_the_tool_crosses_halfway_out_fails_the_reach` (clear at engagement, then a collision further out) |
| The unmeasured-sample cases of `ClassifyTests` | Not ported: every sample of a reach takes the exact overlap, and a stretch no bound covers is `reach.clearance_unbounded`, never exempt |
| `EngagementAccessTests` (press pin, heat-set and locating fit lengths) | Not ported: they exempt a part's own travel over a declared `engagement_length_mm`. A tool access declares no engagement length; the tool's exemption is the fixed tolerance above |

## Known gaps

- **No real-record run through both kernels.** The host's request, and the kernel's answer to a request of that shape, are tested apart: the host against the in-process kernel of `test_build_job`, the kernel through its real provider. No `lamp-fdm-steps` build ran through the real provider host with a tool access, since no fixture declares an envelope part that is a built geometry.
- **A sourced `envelope` file is `reach.envelope_missing`.** Its path is relative to the prototype's `design/` folder, and no build stages or hashes it. The tool names a project part as `envelope_part` instead.
- **A tool that is a plain `tools` name has no result.** It is display text; only a `tool_access` entry is a tool the kernel is asked about.
- **A touching envelope isn't certified** (M6.7a): an envelope that touches an obstacle at the engaged pose has distance 0 there, and the reach is `unknown`. The unit is the exception within the engagement tolerance; an envelope that still holds its unit no deeper than 1/64 mm is `unknown` too, and one that slides along its unit at distance 0, a socket on a hex's flats, is `unknown` over that stretch.
- **No feature gates the 2.25.0 obstacles.** A kernel provider before 2.25.0 answers the same request with the unit exempt over the whole travel. The release ships the host and the kernel provider together.
- **ADR-0032 line 56** still says a save gives `unknown` with the old code. The decision it records is superseded by this part.
- **Fixtures of 1 s.** Each build test of `test_build_reach.py` takes 0.2 s, and its four module fixtures save a project once each, about 1 s each, as `test_build_sweep.py`'s lamp does.
