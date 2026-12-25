<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.12b: the joint sweep on a real CadQuery project

Bead bhn-ni4ib.47. Design-v8.7 §6 (Motion sweeps) and §14 (M3.12, M3.R). M3.12 (`docs/phases/m3-12-sweep-dispatch.md`) sends the joint sweep from the build but ran it only through stand-ins, because the lamp's parts are CadQuery models and the build123d environment the sweep runs in has no CadQuery.

## Decision: where the sweep runs

The sweep runs in the build123d provider, over the parts' STEP files. Nothing changed in the code, since M3.12 already dispatches it that way (`kernel/sweep_stage.py`, `SWEEP_KERNEL`):

- python-fcl and pin are in the build123d environment only, so a sweep in the CadQuery provider would need both added to its lock, and the CadQuery provider still refuses `joint_sweep` with `kernel.query_invalid` (M3.11).
- STEP is kernel-neutral. Both kernels write and read it through OCCT, as the `assemble` stage already relies on, so the build123d provider sweeps the parts and the scene that kernel-cadquery wrote.

## What landed

- `tests/test_release_providers.py::test_an_installed_candidate_sweeps_every_joint_of_lamp_fdm_on_the_real_kernels_one_result_per_side` (a `wheel` test): from the installed candidate's wheels, `benchhand mcp` initialises a copy of lamp-fdm, gives it its printer, saves it and builds it with `model.build`. kernel-cadquery builds the six parts and the scene; kernel-build123d sweeps it. The test reads `checks.json`: `j-003/low` and `j-003/high` are `pass` with 45 deg of travel and nothing left out, `j-007`, `j-008` and `j-009` are `not_applicable` with `joint.fixed`. The parts' build records name `cadquery`, the job has no `kernel/build123d` folder, and of the two environments the host built, the one with python-fcl has build123d and no CadQuery.
- The flag `kernel-tools` is off in the shipped `flags.yaml`, so the test turns it on in its own installed copy.

## Findings

- **The sweep fits the default hook deadline.** With M3.12c (#1262) the real lamp sweeps in about 37 s (46 poses per side) on fleet, inside the 300 s of `providers.hook_timeout_s` that `kernel/inspect` gets, so the test gives no deadline override. Before M3.12c it took about 23 min and read `unknown` with `sweep.not_run`: fail-closed, never a wrong pass.

## Known gaps

- The test takes 25 min or more on the loaded host it was run on, so it is a `wheel` test for the nightly and the release candidate only. No repeated-run flakiness check was run: one run costs that much on a shared host.
- `docs/phases/m3-12-sweep-dispatch.md` still lists "No real lamp sweep" under its known gaps. That was true when it landed, and this test is what closes it.
