<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.12: part sheets in the build and the handover

Bead bhn-hdcaj.12. Design-v8.7 §§2, 10 (Part sheets) and §14 (M4.12). ADR-0029, as the §17 row amends it. M4.11 (bhn-hdcaj.11) gave the kernel's `draw_sheet`, and M4.12a (bhn-hdcaj.29) gave the painter. This bead joins them to the build. The handover zip is not built yet, so its part of the row is open (Known gaps).

## What landed

- **The plan before dispatch** (`kernel/sheet_stage.py`, `plan_sheets`). The build reads the record once, and plans from it before any stage is sent. Each made part whose `part.toml` has a `[drawing]` table becomes a subject of `drawing.sheet`. Such a part plans `drawings/<PN>.pdf` unless the layer can't draw it:
  - A size dimension of its table (`diameter`, `radius`, `width`, `thickness`, `length` or `plane_separation`, the drawing provider's own set) falls on a feature that a `fit` interface of the version names on this part. And that fit states neither a nonblank ISO 286 designation nor limits for this part's end: empty `limits`, or limits of the other end alone, state none. The interface end's `occ` is resolved to its part through the version's assembly.
  - `benchhand.toml` has no `[drawing]` table, so the request has no defaults.

  Such a part plans no sheet, and its `drawing.sheet` reads `unknown` with `drawing.unsupported`. The message and report name the interface, the dimension and the feature, or the missing table. A release waives it (O11). The interfaces are the ones the build pinned, never a live file (M4.11's known gap).

  A pinned `interfaces.toml` that breaks its contract isn't taken as no interfaces. A named save keeps such a file and records its `record.schema` failure. Then a part that an entry of the file names, and whose table has a size dimension, plans no sheet either. Its `drawing.sheet` reads `unknown` with `record.schema`, and the report holds the file's findings. When an entry can't be read for its ends, or an end's occurrence resolves to no part, as none does when the assembly is invalid, every such part is affected.
- **`drawing.sheet` per part** (`checks/expected.py`). The deferred check is expanded per made part with a `[drawing]` table, on its part number. A project with none, such as `lamp-fdm`, keeps the one pair on `project` that its flow lists, which reads `check.not_built` as before.
- **The draw after the part's STEP** (`draw_sheets`). Once every stage ran, the build sends one `kernel/inspect` `draw_sheet` request to kernel-build123d for each planned part that is built or reused:
  - It names the STEP the build published at `step/<PN>.step`.
  - It sends a copy of the part's verified `features.json`, written to the new folder `sheets/<PN>/`. The provider's `outDir` is `sheets/<PN>/out`.
  - It sends the pinned `[drawing]` table and `benchhand.toml`'s defaults.
  - The title block carries the part's title, material name and finish. The revision is the version's semver, such as `0.1.0` (never its tag name, `<pfx><semver>`, whose prefix can overflow the Rev. cell), and the date is the version commit's committer date in UTC (`Job.version`, `Job.committed`).

  A sheet is never cached. A `[drawing]` change leaves the part's key as it is (M3.9), so the part is reused and the sheet is drawn from the new table.
- **The reply** (`sheet_of`, and `kernel/replies.py`). A refused sheet answers coverage `fail` with its findings in `values`. `answer_inspect` now carries those findings as a refusal. Before, it read them as `kernel.reply_invalid` with no finding that names why. A drawn sheet is taken as the reply's JSON, only with coverage `pass`. The returned sheet must be of the part, revision and date asked for, else `kernel.reply_invalid`.
- **The painter.** `benchhand_core.drawing.paint_sheet` (M4.12a) paints the sheet in its child process: PDF/A-3a with PDF/UA-1, with `sheet.json` attached. The glyph gate, the text-measure cross-check at 0.001 mm and the Typst-warning refusal are the painter's. The PDF is published at `drawings/<PN>.pdf`, create-only. A test can give another painter (`Sheets.paint`).
- **The result.**
  - `pass`: the build painted and published this sheet.
  - `fail`: the kernel or the painter refused the sheet, the call gave no sheet, the request broke its contract, or the role was taken. The reason is the first finding's code. Every finding is in the result's report and in the build's findings, so the `build-failed` log names it. The role stays empty, `outputs_present` reads `output.missing`, and attach records `build-failed/<V>/<ulid>`. `builds/<V>` stays absent.
  - `unknown` with `check.not_run`: the part didn't build, or the build was cancelled before its sheet.
  - `unknown` with `build.output_changed`: at the measurement, the role doesn't hold the published bytes, or the part's STEP or features document isn't the verified file and the part failed. `outputs_present` counts a changed role as missing too (`_verified`). The recheck after `checks.json` withdraws a pass the same way when it finds the PDF, the part's STEP, its features document or a file its cache entry gave removed or replaced. It rewrites `checks.json`, so the `build-failed` ref holds the withdrawn row. In the rewrite, `outputs_present` counts each planned role the recheck found changed as missing, so a PDF removed then reads `fail` with `output.missing` naming it. A build with no receipt due runs that recheck for its sheets too. The other part's sheet keeps its pass.
- **The build** (`kernel/build_job.py`). `BuildCall.sheets` holds the kernel and the painter. With none, the build plans no sheet. `model.build` gives the host's (`HostKernel.draw_sheet`). kernel-build123d counts as served, so `env/lock.txt` names it. The sheets' results are in `checks.json`. The build passes them to the report builder too, but the report doesn't render drawing results (Known gaps). The PDF's receipt row names the core as its producer.
- **Fixtures.**
  - `tests/fixtures/bracket-sheet/flow.toml`: the build lists `drawing.sheet` and the release lists `outputs_present`. Before, the fixture had no flow, so every check was `check.excluded` and no build of it could be attached.
  - `tests/fixtures/bracket-sheet-fit/`, an overlay on `bracket-sheet`: a bought pin, BRK-0003 (`ISO 2338 5 m6 x 12`, modelled in build123d), in BRK-0001's 6 mm hole. IF-001 joins `hole` to the pin's `shank` and states only `clearance_mm = 1.0`.
- **Codes.** The core emits `drawing.unsupported` now, so it leaves `UNEMITTED`, and its summary names the plan's cases.

No contract changed: `drawing.sheet` is a `CheckResult`, whose `report` is open, and `model/build`'s payload is as it was.

## Acceptance

Unless a row names another file, the tests are in `packages/benchhand-core/tests/kernel/test_build_sheets.py`. Each one fails on origin/main, where `kernel/sheet_stage.py` and `BuildCall.sheets` don't exist. The review round's new cases (PR #1406 review r1) also fail on 9b2adbc1c, the head it reviewed, and the delta review's new cases fail on 5c7f5f37e. Each ran three times in random order, and passed each time.

| Acceptance | Test |
|---|---|
| An attached `bracket-sheet` build holds both PDFs, PDF/A-3a and PDF/UA-1, each with `sheet.json` equal to its painted list | `test_an_attached_bracket_sheet_build_holds_both_sheets_as_pdf_a_with_their_painted_lists_attached` |
| The request names the published STEP, the copied features, the table and the version's semver and date | `test_each_sheet_is_asked_for_from_the_part_s_published_step_its_table_and_the_version_s_semver_and_date` |
| Two clean runs give identical sheet bytes | `test_two_clean_builds_give_the_same_sheet_bytes` |
| Nothing touches the network during the render | `test_the_painter_renders_a_sheet_with_no_network` (every socket refuses, in process) |
| A mismeasured text, a missing glyph, a Typst warning and the A4-only sheet each give `drawing.sheet: fail` with the code, `output.missing`, a `build-failed` ref whose log names the code, and no `builds/<V>` | `test_a_refused_sheet_fails_its_check_leaves_its_pdf_missing_and_the_build_is_recorded_as_failed` (4 cases) |
| A sheet of another revision is never painted or credited | `test_a_sheet_of_another_revision_is_never_painted_or_credited` |
| A sheet replaced after it was painted is never credited | `test_a_sheet_replaced_after_the_build_painted_it_is_never_credited` |
| A sheet whose part's STEP is rewritten while the other sheet is painted, or whose PDF is removed right after `checks.json`, reads `unknown` with `build.output_changed` in the build's checks and the failed ref's `checks.json`. No whole build is attached, and the other sheet keeps its pass. A PDF so removed reads `outputs_present: fail` with `output.missing` naming it in both, and so it does when BRK-0002's STEP was rewritten too, so no receipt is due | `test_a_sheet_whose_pdf_or_part_evidence_is_lost_is_never_credited_in_the_build_or_its_failed_ref` (3 cases) |
| `bracket-sheet-fit`: BRK-0001 plans no sheet, `drawing.sheet: unknown` with `drawing.unsupported` naming IF-001, no `drawings/BRK-0001.pdf`, and the build is attached. So it is with IF-001 on the face a `plane_separation` or a `length` sizes, with empty `limits`, a blank designation, or limits of the pin's end alone | `test_a_size_on_a_fit_that_states_only_its_clearance_plans_no_sheet_and_needs_a_waiver` (6 cases) |
| An `interfaces.toml` that breaks its contract keeps its save failure, and BRK-0001 gets no sheet role, draw request or pass: `unknown` with `record.schema`. So it does with an invalid assembly too | `test_an_invalid_pinned_interfaces_file_is_not_taken_as_no_interfaces` (2 cases) |
| `bracket-sheet-fit` with an invalid assembly: IF-001's occurrence resolves to no part, so BRK-0001 plans no sheet: `unknown` with `drawing.unsupported` | `test_a_fit_whose_occurrence_an_invalid_assembly_leaves_unresolved_still_holds_back_the_sheet` |
| A fit with a designation plans the sheet | `test_a_fit_with_a_designation_plans_the_sheet` |
| No `[drawing]` defaults plan no sheet | `test_a_project_with_no_drawing_defaults_plans_no_sheet_and_says_which_table_is_missing` |
| `lamp-fdm` plans no sheet, and its plan equals a build's without sheets | `test_the_lamp_has_no_drawing_table_and_plans_no_sheet` |
| A `[drawing]` change is a patch, BRK-0001 is reused, and the new sheet is drawn from the new table | `test_a_drawing_change_is_a_patch_and_the_next_build_draws_the_new_sheet_with_the_part_reused` |
| BRK-0001 imported as STEP: the build asks for its sheet from the STEP its kernel wrote back. When its kernel can't read the STEP, the build asks for no sheet, and it reads `unknown` with `check.not_run` | `test_an_imported_part_s_sheet_is_drawn_from_the_step_its_kernel_read_back_and_never_without_it` (2 cases, added in the re-cut onto #1421) |
| A refused reply carries the sheet's own findings; a drawn reply gives its list only with coverage `pass` | `test_a_refused_sheet_reply_carries_the_sheet_s_own_findings`, `test_a_drawn_sheet_reply_gives_its_painted_list_as_the_reply_s_json`, `test_a_drawn_sheet_whose_coverage_is_not_pass_gives_no_sheet` |
| `drawing.sheet` is expanded per part | `checks/test_expected.py::test_a_made_part_with_a_drawing_table_makes_drawing_sheet_applicable_on_it_and_no_fea_pair` (updated: its pair was on `project`) |

## Verified against copies of the real records

A scratch script, kept outside the tree, followed `tests/test_acceptance_document.py`. It copied the checkout's tracked files, stamped them and built the candidate's wheels at 0.3.0rc1. Then it installed the host in a fresh venv outside the checkout, with fresh caches. For each copy below, the installed `benchhand` served MCP on stdio with `kernel-tools` on, and the script ran `project.open` with `init`, `machine.new` for the H2D, `version.save` and `model.build`, then followed the job to its result. The host built the real kernel-build123d and kernel-cadquery environments from their locks. The host is Linux aarch64, with no FreeCAD.

1. **`bracket-sheet`, two builds of 0.1.0.** Both parts built, and the real `draw_sheet` and painter gave `drawing.sheet: pass` for BRK-0001 and BRK-0002, each on A3 at 2:1. Each PDF carries the PDF/A-3a and PDF/UA-1 markers and `sheet.json`. The attached list reads part BRK-0001 (or BRK-0002), revision `v0.1.0`, the commit's date, DRAFT and NOT APPROVED, with 155 items and 3 views. The second build gave the same bytes: BRK-0001 `787d3dbc…7bf2`, 30,115 bytes, and BRK-0002 `c6de03b7…1370`, 30,267 bytes. Each build was recorded as `build-failed`. The one missing output was `cad/bracket-sheet.FCStd` (`build.document_failed`: no FreeCAD on this host), so no attached build ran here. The attached builds are the in-process tests'.
2. **`bracket-sheet` with BRK-0001's sizes `["A4"]`.** BRK-0001: `drawing.sheet: fail` with `drawing.sheet_too_small` ("no sheet of A4 holds the views and annotations (174 x 174 mm)"). BRK-0002 passed. `outputs_present` missed `drawings/BRK-0001.pdf` and the FCStd. The job's findings and the `build-failed` ref name `drawing.sheet_too_small` on BRK-0001, and no `builds/` ref was written.
3. **`bracket-sheet-fit`.** BRK-0001: `unknown` with `drawing.unsupported`, report `{dimension: hole_diameter, feature: hole, interface: IF-001}`. The kernel was asked for BRK-0002's sheet only, and `outputs_present` planned 17 outputs, one fewer than `bracket-sheet`'s 18. The BRK-0002 PDF had the same bytes as in run 1.
4. **`lamp-fdm`.** All six parts built. No sheet was asked for, and no `drawings/` role was planned (16 outputs). `drawing.sheet` stays the one pair on `project`, `unknown` with `check.not_built`, as on main. The build failed on the FCStd alone, as runs 1 to 3 did.

## Decisions the design leaves open

- **Which dimensions are sizes.** `diameter`, `radius`, `width`, `thickness`, `length` and `plane_separation`, as the drawing provider counts them. A location, such as BRK-0001's `hole_location_x` on the hole, plans the sheet.
- **No `benchhand.toml [drawing]`.** The part plans no sheet, and `drawing.unsupported` names the table. The release then needs a waiver, so nothing ships as drawn without one.
- **A fit with a designation or limits** plans the sheet. The kernel draws the size as the table states it, with no fit text: the fit text is M4.15's, and the kernel refuses `size = "interface"` until then.
- **A part with no `features.json`**, as a model with no `drawing_features` hook gives none, is `fail` with `build.request_invalid`. The role stays missing.
- **A part imported as STEP** (bhn-jathi) plans its sheet like a modelled part. Its kernel reads the STEP back and writes it at `step/<PN>.step`, with a features document that holds no feature, as #1421's kernel gives it. The build asks for the sheet from those files. A table that names a feature is the kernel's refusal to make. An imported part whose STEP its kernel couldn't read isn't built, so the build asks for no sheet, and its `drawing.sheet` reads `unknown` with `check.not_run`.
- **The sheet's identity.** The core checks the returned sheet's part, revision and date against the request. It doesn't recheck the rest of the title block, which is the kernel's `title.*` and the painter's `sheet.field_mismatch`.

## Departures

- **The phase doc is named `m4-12-part-sheets-build.md`.** The brief named `docs/phases/m4-4-*.md`, which is M4.4's prefix.
- **`bracket-sheet` gained a `flow.toml`.** M4.11's fixture had none, so no build of it could be attached. The kernel suites read only its parts.
- **The real run's builds are `build-failed`, not attached**, because this host has no FreeCAD for `cad/<project>.FCStd`. The attach of a whole build with sheets is tested in process, with the in-process kernel of `test_build_lock.py` and the real painter.

## Known gaps

- **The handover zip isn't on main** (M4.6). `release.prepare` and `release.approve` landed with M4.5 (#1418). Its payload keeps each `drawings/` role of the receipt at its path (`release/payload.py`), and it needs no sheet PDF that the receipt doesn't list. These parts of the row are still open, and this bead didn't run them:
  - `release.prepare` listing BRK-0001's `drawing.unsupported` as needing a waiver;
  - the waived release without `drawings/BRK-0001.pdf`;
  - the released zip holding `drawings/` with the build's digests, each sheet opening offline.

  The build tree holds the PDFs at the zip's roles, and the attached build holds them as blobs, so the zip takes them from there.
- **macOS isn't run.** Byte equality across two clean runs was checked on Linux aarch64 only, in process and through the installed host.
- **The no-network check is in process.** `paint_sheet` renders in a child process, which the socket patch doesn't reach. The template imports no package and reads no file (M4.12a), and the suite runs with `--disable-socket`.
- **Reuse through the installed host isn't shown.** That host has no environment key that covers the kernels' code (`kernel.reuse_unkeyed`), so it rebuilt every part. Reuse with a `[drawing]` change is the in-process test's.
- **The report doesn't render the sheets' results.** `report/build.py` serializes no drawing results, so `report/report.json` holds none. They are in `checks.json`.
- **FreeCAD's role is planned on a host without it.** `model.build` gives a document port whatever the host, and `_plan_document` doesn't ask whether a supported FreeCAD serves the hook. So the real run planned `cad/<project>.FCStd`, failed to write it, and attach rightly refused the build. Design-v8.7 §§2 and 22 want no FCStd role and `cad.document: unknown` with `fcstd.freecad_missing` there. That planning predates this bead and is M4.21's.
- **veraPDF** isn't run here. The release gate's `task verapdf` (bhn-hdcaj.31) validates the golden sheets.
