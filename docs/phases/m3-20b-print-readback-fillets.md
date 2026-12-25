<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.20b: print readback past a fillet's reference budget

Bead bhn-g8glc, from M3.20 (PR #1279, Known gaps). Design-v8.7 §6 (FDM), C-12. On the real lamp, LMP-0004's `fdm.print_readback` read `unknown` with `readback.not_compared`. Its STEP's reference mesh lies 0.0784 mm from the 1.2 mm rim fillet's torus, past the 0.0625 mm budget. A finer reference everywhere made LMP-0004 pass but turned similar fillets into false fails. This slice makes both read right.

## What landed

- **The B-rep stands in where the reference can't.** `print_shapes` meshes each shell's reference as before and measures each curved face (`readback.face_deviations`). Each face the reference lies past its budget from, up to `MAX_EXACT_FACES` (16) a shell, is measured on the face itself with OCCT's `BRepExtrema`. A point of the file that no other face's triangles hold within reach is measured to the face. A sample of the reference on it is moved onto the face first. More such faces, or a distance OCCT can't measure, read `unknown` with `readback.not_compared`, as before.
- **A correct file never fails on the mesher's own error.** The export's own mesh misses its deflection on such fillets too: a Ø90 mm cylinder's 0.8 mm top fillet lies 0.21 mm from its mesh, past the 0.155 mm reach. That is what the M3.20 trial's finer reference found. `print_readback.vouched` holds the export's own mesh of the STEP, unrounded, to the bare reach at the same points, before any file is read. A file is that mesh to the files' precision, so where the mesh fails, the shell can't tell a correct file from a wrong one, and reads `unknown` with `readback.not_compared`. It never fails and never passes.
- **Distances prune the triangles that can't be nearest.** Each triangle lies within a sphere about its centre, so `readback.nearest` skips the triangles whose sphere is farther from a point than the nearest centre. A readback of LMP-0004 took 3.9 s on main. It takes 6.7 s with the B-rep faces and the export's own mesh, where measuring every triangle took 52 s. LMP-0001's readback takes 2.4 s, down from 10.8 s. The GLB agreement (FR-024) shares the function and gets the same answer.

## Acceptance

| Acceptance | Test | On origin/main |
|---|---|---|
| The lamp's FDM parts read `pass` | `tests/test_release_providers.py::test_an_installed_candidate_builds_lamp_fdm_unpatched_on_cadquery_with_its_viewer_report_and_print_files` (installed wheels, real kernels); `providers/kernel/tests/kernel/test_print_readback.py::test_a_filleted_cylinder_reads_back_as_a_pass_or_unknown_and_never_a_false_fail` (its `pass` cases) | fails: main reads LMP-0004 `unknown` with `readback.not_compared`, which its own copy of the wheel test asserts; the filleted-cylinder `pass` cases fail (`unknown`) |
| No false fails on the fillet fixtures (Ø60 to Ø90 mm, 0.8 to 1.2 mm top fillet) | `test_print_readback.py::test_a_filleted_cylinder_reads_back_as_a_pass_or_unknown_and_never_a_false_fail` | its `unknown` cases pass on main too, which reads every fixture `unknown` |
| A wrong file still fails where the reference lies past its budget | `test_print_readback.py::test_a_fillet_left_off_fails_on_its_bodies_where_the_reference_lies_past_its_budget` | fails (`unknown`) |
| Fail-closed: `unknown` when the reference can't be resolved within budget | `test_print_readback.py::test_a_reference_past_its_budget_from_more_faces_than_the_readback_measures_is_unknown` | fails (`unknown` before the limit, and no `MAX_EXACT_FACES`) |

## Departures

- The reference keeps its chordal deflection (half the export's, 0.4 of the budget) and its angle. The bead suggested a chordal deflection of half the budget and an angle that bounds the fillet error. OCCT's mesher doesn't converge on these tori. At 0.031 mm and 0.1 rad every fixture held its budget. At 0.025 mm and 0.1 rad, LMP-0004's reference lay 0.083 mm off, and the Ø90 mm cylinder with its 0.8 mm fillet 0.116 mm. A finer reference everywhere made LMP-0004's readback 47 s. Measuring the faces past budget on the B-rep doesn't depend on the mesher converging.
- Where the export's own mesh fails the comparison, a wrong file reads `unknown` too, never `fail`.

## Known gaps

- Which fillet fixtures read `pass` and which read `unknown` depends on the points the comparison samples, so it changes with the export's mesh. Four of the nine read `pass` through the provider, and the Ø90 mm cylinder's 1.2 mm fillet passes in process but reads `unknown` from its STEP file. None reads `fail`. A finer export mesh would turn the `unknown` cases into passes, but it changes every print file, so it is not in this slice.
