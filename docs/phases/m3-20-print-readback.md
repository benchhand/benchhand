<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.20: print-file readback in the build

Bead bhn-ni4ib.21. Design-v8.7 §6 (FDM), §14 M3.20, C-12, C-22, C-57. The readback itself landed in M3.20a (bhn-ni4ib.34, PR #1084): `kernel/export` writes a part's 3MF and STL in its hinted orientation and reads both back with lib3mf and trimesh, in kernel-build123d's lock, and `fdm.print_readback` judges that readback. M3.7e (bhn-ni4ib.46, PR #1270) ran the FDM plugin inside `model.build`, but each print format was its own `kernel/export` request, so no export carried a readback. This slice adds the check to the build.

## What landed

- **An expected check.** `FdmPlugin.expected` holds `fdm.print_readback`. The plugin asks for the part's print pair as a measurement (`readback.print_request`, key `print`): `export` of both formats, in the hinted orientation, from the manufactured state. `check` judges the measurement with `readback.measured_readback`.
- **One export of both files, on kernel-build123d.** The build answers that measurement with one `kernel/export` request of the 3MF and the STL, in a new `process/<pn>/<n>/` folder (`process_stage._Stage._paired`). The request goes to `PRINT_KERNEL`, build123d, whatever kernel built the part, because only that lock holds lib3mf and trimesh. The joint sweep already works this way. The export reads the part's verified STEP, which is the manufacturing STEP for a part with a distinct manufactured state (M3.7e). So a strap printed flat and installed bent gets print files of the flat state, and they are read back against that state.
- **What counts.** The reply must agree with itself. It names build123d as its kernel. Its coverage is a `pass`, or a `fail` that a mesh check explains (open or wound inward). It lists exactly the two files asked for, each at its destination with its artifact's sha256 and size, and one mesh check for each, none of them closed with a crack. A reply that contradicts itself keeps neither file. Each file then needs a closed, outward-wound, non-empty mesh (`exporting.not_kept`), so a consistent `fail` keeps the healthy file. The plugin gets the reply's `readback` plus the sha256 of each kept file. It gets the whole readback only when both files are kept. Otherwise it gets only a `fail` that names the fields found wrong, so `fdm.print_readback` fails naming them. Any other readback gives `unknown` with `readback.missing`.
- **Print files from the same bytes.** Each `export` output request for the part gets the kept bytes of its format from that pair. No second export runs. A request for another orientation than the pair's gets no bytes.
- **Evidence in the record.** The result in `checks.json` reports `files`, the sha256 of the 3MF and STL read back, and `fields` on a failure.
- **A pass counts only for the bytes the build holds.** `readback.held` turns a pass into `unknown` with `readback.missing` when the part's two print roles don't both hold the bytes this build published. It runs twice: after the run, against the roles it published (a refused publish), and in the final checks, against the roles the final measurement still finds (a file replaced since).
- **The wheel test.** `tests/test_release_providers.py::test_an_installed_candidate_builds_lamp_fdm_unpatched_on_cadquery_with_its_viewer_report_and_print_files` asserts that each of lamp-fdm's made parts has its print files from kernel-build123d and an `fdm.print_readback` result with both files in its evidence. LMP-0001's passes. LMP-0004's is `unknown` with `readback.not_compared` (Known gaps). On Linux arm64 both are `unknown` with `readback.oracle_missing`.

## Acceptance

| Acceptance | Test | On origin/main |
|---|---|---|
| On lamp-fdm, each FDM part's `fdm.print_readback` passes, inside `model.build`: **met for LMP-0001 only**, LMP-0004 is `unknown` (Known gaps) | `tests/test_release_providers.py::test_an_installed_candidate_builds_lamp_fdm_unpatched_on_cadquery_with_its_viewer_report_and_print_files` (real kernels, installed wheels); `packages/benchhand-core/tests/kernel/test_build_process.py::test_each_made_fdm_part_s_print_readback_passes_from_one_export_of_both_files_with_its_evidence` | fails (no `fdm.print_readback` result; the print files come from kernel-cadquery) |
| `fdm.print_readback` is among the FDM plugin's expected checks, from one export of both files in the hinted orientation | `packages/benchhand-core/tests/process/test_fdm_readback.py::test_the_plugin_asks_for_the_print_pair_in_the_hinted_orientation_and_judges_what_it_read`, `tests/process/test_fdm.py::test_lamp_fdm_gets_one_result_per_expected_pair`, `test_build_process.py::test_each_print_file_is_the_kernel_s_export_in_the_part_s_orientation_and_the_receipt_lists_it` | fail (no such expected check; one export per format) |
| The 3MF in inches, a second build item, a transform that isn't the hinted orientation, an STL with a face removed, a face flipped, moved 0.01 mm, with other triangles, and with every face reversed (negative signed volume) each fail, naming the field | `providers/kernel/tests/kernel/test_print_readback.py::test_a_print_file_changed_in_one_way_fails_the_readback_by_the_field_it_breaks` (M3.20a, on main) | already on main |
| A readback that failed fails the build's check, naming the field | `test_build_process.py::test_a_print_readback_the_kernel_found_wrong_or_couldn_t_read_is_never_a_pass[a face flipped]` | fails (no result) |
| Without lib3mf the check is `unknown` with `readback.oracle_missing` | `test_build_process.py::test_a_print_readback_the_kernel_found_wrong_or_couldn_t_read_is_never_a_pass[no lib3mf]`; `providers/kernel/tests/kernel/test_print_readback.py::test_on_linux_arm64_the_export_writes_both_files_and_the_readback_is_unknown` (M3.20a) | fails (no result) |
| Manufactured state (C-22): a part printed flat is exported and read back from its manufacturing STEP | `test_build_process.py::test_a_part_with_a_distinct_manufactured_state_is_checked_and_printed_from_its_manufacturing_step` | fails (five requests, no readback) |
| A reply that contradicts itself (a `fail` no mesh check explains, a closed STL with a crack, another kernel than build123d), or a file not kept, credits no readback | `test_build_process.py::test_an_export_reply_that_contradicts_its_artifact_credits_no_print_file`, `test_build_process.py::test_a_measurement_whose_reply_isn_t_a_pass_and_an_open_mesh_credit_nothing` | fail |
| A pass counts only while both print roles hold the bytes the build published | `test_build_process.py::test_a_print_file_counts_only_as_the_bytes_this_build_published`, `test_fdm_readback.py::test_a_pass_counts_only_while_both_print_roles_hold_the_published_bytes` | fail |
| CI on macOS arm64 and Linux x86-64 asserts that lib3mf imports | `providers/kernel/tests/kernel/test_environment.py` and `.github/workflows/print-oracles.yml` (M3.20a) | already on main |

## Departures

- The print pair is a measurement and not an output, so that the plugin's `check`, which runs before its `outputs`, can judge the readback. The outputs then take their bytes from that one export.
- The print export moves from the part's kernel to kernel-build123d. A build of cadquery parts now starts the build123d environment even when it has no joint to sweep.
- A reply that lists the two files inconsistently keeps neither. With one request per format, M3.7e kept the format whose reply agreed.

## Known gaps

- **LMP-0004's readback is `unknown` with `readback.not_compared` on the real kernel, so the first acceptance item is only partly met.** Its STEP has a 1.2 mm fillet round a 44.85 mm torus. At half the export's 0.05 mm, OCC's mesher lays the readback's reference mesh 0.0784 mm from that face, past its 0.0625 mm budget, so the kernel can't judge the pair. A trial that meshed the reference again at half the deflection, up to twice, made LMP-0004 pass. But on similar shapes (a Ø60 to Ø90 mm cylinder with a 0.8 to 1.2 mm top fillet) it turned `unknown` into a false `fail`: the export's own mesh lies 0.160 mm from the fillet, past the 0.155 mm reach. The trial is not in this branch. A fix belongs to the kernel's mesher or the readback's tolerance model (M3.20a), not to the build.
- `release.prepare` listing the arm64 `unknown` is M4.5's (C-57).
- A reused part still isn't run through its plugin (M3.7e), so its `fdm.print_readback` reads `check.not_run`.
