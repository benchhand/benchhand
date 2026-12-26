<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.8b: FEA field images in the build, the report and the handover

Bead bhn-bn3w.9.23. Design-v8.8 §M6.8 (the design file isn't in the repo; the bead's text is the source). The owner's decision: FEA images are on by default. An image is a picture for a person: no check reads it and it earns no credit.

## What landed

- **One PNG for each (part, load case)**, `analysis/<PN>/<case>.png`, of the finest mesh level the study ran. It says its mesh level, `converged` or `not converged`, the displacement's scale factor and the model's label [C-31]. It says nothing of strength: the FEA lane is making strength regional only (bhn-1n1pz), so the picture names no safety factor.
- **Asked for** each load case of each made part when a solver is present, meaning the solver's probe gave a tools key (`_Rows.images`). With no solver, or a probe that finds no gmsh or ccx, none is asked for and nothing else changes. A picture is a planned output only once it is verified, drawn and published here or taken from a part's cache entry: solving is not drawing, so a host that can't draw offscreen leaves the picture unplanned, with a `fea.image_failed` warning that says why, and a solved build still attaches. A verified picture then stays in the plan through the measurement and the attach, so losing it is `output.missing`.
- **Contracts.** `provider/protocol` 2.23.0 (main's 2.22.0, from #1391, stays): the hook `solver/render` (`SolverRenderInput`, `SolverRenderOutput`), and the optional `results` of `SolverSolveInput`, where the solve writes ccx's results file as an artifact of the role `results`. `report/report` 0.5.0: the optional `image` of a `ReportAnalysisCase`, a `ReportFieldImage` with the picture's path, its sha256 and the lines it says.
- **Provider** (`providers/solver-calculix`). `solver/render` reads the results file against the solve's own deck (`prepare`, then `results.fields`), draws it with the M6.8a code, adds the caption and writes the same four lines as a `benchhand-caption` PNG text chunk. A render that can't draw is `unknown` with `fea.render_failed`. The manifest declares the hook.
- **Core.** After a case's study ends, `fea_stage._draw` sends the last level's solve, the core's own copy of its results file and the level and convergence to `solver/render`. The host checks the render's input against `SolverRenderInput` and refuses an `image` that isn't a plain path beneath `outDir` or is a file the render reads (`providers/render_input.py`). It takes the picture only when the reply names the solve it was asked of (`solvedSha256`), lists one `image` of a bounded size, the bytes are a whole PNG (a signature, `IHDR` first, at least one `IDAT` that inflates to the rows the header names, one caption chunk, every CRC and `IEND` last, each side at most 4096 pixels) of the width and height the reply says, and the PNG's text chunk, the reply's lines and the level, convergence, scale line (derived from the reply's `scaleFactor`) and label asked for all agree (`field_image.py`). The picture is published at its role, create-only, and counts as the bytes this build published there.
- **Part cache.** A part's key holds the picture's role for each of its load cases when the build plans pictures, so its entry holds them with its solves. A build that changes only `spec.md` reuses the picture from the entry, publishes it at its role with the entry as producer and starts no solver. A part whose picture wasn't drawn is stored under no key, so a host that can't draw solves it again on every build.
- **Report.** `report.json` lists each picture. `report/index.html` shows it as a `data:` URI (its CSP allows `img-src data:` and nothing else). `report/report.pdf` names the path and the lines and holds no picture.
- **The PDF stays byte-stable** because it holds no picture. M6.8a found the bytes identical across runs on one Linux host only, and has no macOS figure, so the PDF doesn't embed the picture. The HTML does, and it isn't compared byte for byte.

## Acceptance

| Acceptance | Test |
| --- | --- |
| A `fea-beam` build holds the picture, its text reads the level and "converged" | `packages/benchhand-core/tests/kernel/test_build_images.py::test_a_fea_beam_build_holds_the_picture_of_its_load_case_and_its_text_reads_the_level_and_converged` (the plan, the receipt row and the PNG's text chunk) |
| A load case that never converges reads "not converged" | `::test_a_load_case_that_never_converges_has_a_picture_that_reads_not_converged_at_its_finest_level` |
| With no solver, no picture is planned and nothing else changes | `::test_a_build_with_no_solver_plans_no_picture_and_changes_nothing_else` |
| A `spec.md`-only change reuses the picture from the part cache | `::test_a_second_version_that_changes_only_spec_md_reuses_the_picture_from_the_part_cache` |
| A picture the host can't draw is unplanned with a warning, and the solved build attaches | `::test_a_picture_the_host_cant_draw_is_unplanned_with_a_warning_and_the_solved_build_attaches` |
| A verified picture that is lost is `output.missing` and the build isn't attached | `::test_a_verified_picture_lost_before_the_build_is_measured_is_output_missing_and_no_attach` (lost before the measurement); `::test_a_verified_picture_removed_before_attach_is_kept_as_a_failed_build_that_names_the_role` (removed after it: the credit check's `build.evidence_missing`, which names the role, keeps it under `build-failed/`) |
| A caption with no image is no picture | `::test_a_file_of_a_caption_and_no_image_is_never_published_credited_or_shown`, `test_field_image.py` |
| The PDF is the same bytes across renders of one report model | `::test_the_pdf_names_the_picture_without_holding_it_and_is_the_same_bytes_in_two_renders_of_one_report` (two independent builds were not compared) |
| No check reads the file | `::test_no_check_reads_the_picture_so_a_build_with_none_has_the_same_checks_and_outputs_present` |
| The provider keeps and draws the results, and the lines are in the PNG | `providers/solver-calculix/tests/test_render_hook.py`, `tests/test_render.py` |

## Verification

A copy of `tests/fixtures/fea-beam` was saved and built by `build_version` with the stand-in solver of `test_build_fea.py`. **No ccx or gmsh is installed on this host**, so no real solve ran: the levels' numbers are the stand-in's. What ran for real is the core, the part cache, the receipt and the report. The provider's render ran for real, through the conformance kit on the provider's stand-in ccx, drawn offscreen with VTK's EGL window on Linux. Results:

| Case | Receipt row | The picture says | spec.md-only second build |
| --- | --- | --- | --- |
| fea-beam, converging in 3 levels | `analysis/BEAM-0001/tip.png`, subject `BEAM-0001`, 218 bytes (the stand-in's) | mesh level 3, converged, displacement scale x5.04, the label | reused, 0 solver calls, producer `part-cache/<key>`, the same bytes |
| fea-beam, stress growing at every level | the same role, 222 bytes | mesh level 5, not converged, the same label | |

`report.json` holds the same path, sha256 and lines, and the PDF holds no image object.

## Known gaps

- **No real ccx run.** The stand-in solver gives the core's numbers and a fixed picture; the real picture of the fea-beam solve is drawn from the provider's stand-in results only. Run `tests/kernel/test_build_fea_ccx.py` with FreeCAD's tools to see it.
- **`fea-bracket-sharp` doesn't exist** as a fixture (see M3.17). The "not converged" picture is covered on the beam with a stress that grows at every level.
- **The zip.** The release composer (M4.6, M6.6) isn't on main. The picture is a planned release output with a receipt row, so a composer that ships the receipt's outputs ships it as `analysis/<PN>/<case>.png`. No zip listing could be tested here.
- **A render that can't draw doesn't fail the build.** A host with no offscreen graphics, or a solve that kept no result, leaves the picture unplanned beside the `fea.image_failed` warning, and the part is not stored in the cache. The solve's own checks are unaffected. A results file that can't be read a second time for the picture is omitted, and the solve's numbers stand.
- **The report's `solve`** is still unset in a build's report, as before this change: only the picture is added.
- **The PDF doesn't embed the picture** until a macOS run of M6.8a's determinism case is on record.
- **`store/part-key`'s prose** still says an entry's non-kernel roles come from the process plugin; the picture roles are the build's. The contract's shape is unchanged.
