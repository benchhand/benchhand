<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.10: assembly instructions in the handover

Bead bhn-hdcaj.10. Design-v8.7 §2 (Assembly operations, Required outputs), §10 (Handover zip and reports) and §14 (M4.10), owner decision O13 (b), ADR-0021. M4.8 put the operations in the record and M4.9 judged their order. This part sets them out for the person who assembles the product.

## What landed

- **The steps in the report** (`contracts/report/report.tsp` 0.5.0, `report/steps.py`). `report.json` gains the required `steps`: one `ReportStep` per operation, in the assembly sequence that the merged assembly holds (each `assembly/<sub>.toml` in name order, then `assembly.toml`). A step keeps the fields a reader assembles by, as the record states them: `kind`, `part`, `into`, `interface`, `direction`, `sub_build`, `instructions`, and the hold fields `duration`, `fixture`, `orientation` and `cure`. It also names the part occurrences of the scene it moves, by the instance paths the scene and the product GLB use. `installs` lists them for a joining, `close`, `place` or `bench` step, and `removes` for a `disassemble` step. Any other kind moves nothing. The assembly is expanded as the scene expands it (`project/checks/instances.Tree`). A part number names each instance of the part, and `@id` each instance of that occurrence. A subassembly id names every part below each instance of the unit, and `unit@placement` every part below that one placement. A reference that names nothing in the scene moves nothing, since `assembly_order` already judges it. `steps` is empty for a project with no operations.
- **The page and the PDF** (`report/page.html`, `report/report.typ`). Both get an "Assembly steps" section: one row or line per step with its kind, part, into, interface, direction and sub-build, then its instructions. A project with no operations reads "None: the project has no assembly operations."
- **The build guide, `report/assembly.html`** (`report/guide.py`). It is rendered from the report alone, only when the report has steps. It has one section per step, in sequence: kind, part and receiving part with their titles, interface, direction, sub-build, hold fields, instructions, and the occurrences the step puts in place and takes out. The page is static HTML with no script. Its content security policy allows no request, and every report string is escaped. So it opens from a `file://` path, spaces and all, with no network. Two renders of one report give the same bytes.
- **Planned before dispatch** (`checks/outputs.py`, `process/run.py`). `core_outputs` and `planned_outputs` take `guide`, and the build passes `has_operations(record.assembly)`. That is the same pinned assembly the report reads. A project with operations therefore plans `report/assembly.html` before any stage is sent, and `lamp-fdm`, which has none, plans no guide.
- **Published with the report** (`kernel/build_documents.py`). The report is rendered first, so the viewer page holds the same steps. The viewer's size is checked first with no steps, and steps only add bytes, so a GLB too large to inline is still refused before the report is built. `Documents` records the roles it set out to publish, and `whole` holds only when each one is published and no error stopped any. The guide is published create-only beside the other documents.
- **`kernel/build_job.py`, three hunks.** The plan call passes `guide`. `documents_credited` reads `Documents.whole`. The guide's role is a document role in `_verified`, so only the bytes this build published there count. A guide that is planned but absent, replaced or removed is `output.missing`, never credit.
- **The viewer's step control** (`ui/viewer/src/main.ts`, `viewer/page.html`, `viewer/__init__.py`). `render_viewer(glb, steps)` embeds the report's steps as JSON, with `<` escaped. A page with steps shows a slider from 0 to the last step, which starts at the last step. At step n the page shows the occurrences that no step moves, plus those that steps 1 to n have put in place and not taken out since. An occurrence whose first step takes it out is in place before any step. Each part's checkbox follows the step. A page with no steps shows no control. The bundle was rebuilt with `task viewer`.
- **The fixture** (`tests/fixtures/lamp-fdm-steps`). Its three part models still imported `cadmodel.safe`, which no kernel environment holds, so the real kernel failed LMP-0001, LMP-0003 and LMP-0004. They are now `lamp-fdm`'s models, which import `benchhand_sdk`, as its README says the rest of the fixture is.

## Acceptance

| Acceptance | Test | On origin/main |
|---|---|---|
| A `lamp-fdm-steps` build gives `assembly.html` with the heat-set steps in sequence, each with its kind, parts, interface, direction and instructions | `kernel/test_build_guide.py::test_a_lamp_fdm_steps_build_plans_publishes_and_attaches_its_guide`; `report/test_steps.py::test_the_guide_sets_out_each_step_in_sequence_with_its_kind_parts_interface_direction_and_instructions` | fails (`ImportError`: no `ASSEMBLY_PATH`) |
| It opens from a `file://` path with spaces, offline | `report/test_steps.py::test_the_guide_opens_offline_from_a_file_path_with_spaces_and_shows_each_step` (Chrome, every host name refused) | fails (`ImportError`) |
| The viewer at step n shows exactly the parts steps 1 to n installed, on top of the parts with no step | `viewer/test_viewer.py::test_the_viewer_at_step_n_shows_the_parts_steps_1_to_n_installed_on_top_of_those_with_no_step` (Chrome, driven through the slider) | fails (`ImportError`: no `ReportStep`) |
| A build whose `report/assembly.html` is removed before attach gives `output.missing` and a `build-failed` ref | `kernel/test_build_guide.py::test_a_guide_removed_before_the_measurement_is_output_missing_and_the_build_is_recorded_as_failed` | fails (`ImportError`) |
| `lamp-fdm`, with no operations, plans no `assembly.html` | `kernel/test_build_guide.py::test_lamp_fdm_with_no_operations_plans_no_guide_and_its_build_has_none`; `report/test_steps.py::test_lamp_fdm_has_no_steps_and_its_report_renders_no_guide` | fails at import; the behaviour it guards also holds on main |
| Two clean runs give identical PDF bytes | `report/test_steps.py::test_the_guide_renders_the_same_bytes_twice_in_fresh_interpreters` (the guide and the PDF with steps); `report/test_report.py::test_two_clean_runs_give_identical_pdf_bytes` (unchanged) | fails (`ImportError`) |
| The steps in `report.json`, `index.html` and `report.pdf` | `report/test_steps.py::test_the_report_lists_lamp_fdm_steps_operations_in_sequence_with_what_each_puts_in_place`, `::test_the_pdf_and_the_page_list_each_step_in_sequence` | fails (`ImportError`) |
| Each kind's moves and each reference form | `report/test_steps.py::test_a_step_names_every_instance_its_part_names_and_moves_only_for_its_kind` | fails (`ImportError`) |
| A step string can't break out of either page | `report/test_steps.py::test_a_guide_string_that_holds_markup_is_set_as_text`; `viewer/test_viewer.py::test_the_page_holds_the_steps_whole_even_when_an_instruction_closes_a_script` | fails (`ImportError`) |

Each new test ran three times in a row, and all 32 tests of the three touched modules passed each time, with Chrome present and none skipped.

## Verified against a copy of the real record

A scratch script, not in the tree, copied `tests/fixtures/lamp-fdm-steps` and `tests/fixtures/lamp-fdm` to `copies of the lamp/<name>` and saved each as 0.1.0. It built each through the real provider host (`build_edge` over `Host.current()`), with the real `kernel-cadquery` and `kernel-build123d` providers in environments the host built from their shipped locks. Their four workspace pins came from a wheelhouse built from this checkout, as in `providers/dynamics-mujoco/host_tests/test_lamp_motion.py`. The builds used `build_version` with the FDM plugin, then `attach`.

- **`lamp-fdm-steps`.** Every part `built`, `assembly: built`, `outputs_present` pass, and `report/assembly.html` planned and present. `report.json` held the four steps in sequence, `heat_set_base_bushing`, `place_head`, `heat_set_head_bushing` and `heat_set_socket_insert`, with `installs` of `base-bushing`, `head`, `head-bushing` and `head-insert`. Attach wrote `builds/<V>`.
- **The guide in Chrome.** Opened from that job directory's path, which holds spaces, with every host name refused. The only request was `file`, with no errors, and the title was "Build guide: Lamp arm 0.1.0". Each of the four sections showed its kind, part and title, receiving part, interface, direction, what it puts in place, and its instruction.
- **The real viewer in Chrome.** The kernel's product GLB had five occurrences: `base`, `base-bushing`, `head`, `head-bushing` and `head-insert`. Through the slider, step 0 showed `base`. Step 1 added `base-bushing`, step 2 `head`, step 3 `head-bushing` and step 4 `head-insert`. The existing upper link isn't in the product GLB. Only `file` was requested, with no errors.
- **`lamp-fdm`.** Every part `built`, `outputs_present` pass, no guide planned or written, `steps` empty, and no step control on its viewer. Attach wrote `builds/<V>`, whose tree has no `report/assembly.html`.

The first run, before the fixture fix, failed three of `lamp-fdm-steps`' parts with `kernel.model_failed` on the `cadmodel` import. It recorded `build-failed/<V>/<ulid>` with `report/assembly.html` among the `output.missing` roles, so a guide that was planned and never written failed the build.

## Decisions on what the design leaves open

- **"The scene at that step" in the guide.** The guide renders from `report.json` alone, which names the occurrences each step puts in place and takes out, not the whole scene. So the guide lists what each step changes, and the viewer shows the scene at each step. A scene list per step would grow with steps times parts, so it was left out.
- **What `index.html` and `report.pdf` show.** One line per step with its kind, part, into, interface, direction and sub-build, then its instructions. The hold fields are in `report.json` and the guide.
- **Which kinds move a part.** A joining step and `close` and `place`, ADR-0021's installing kinds (`record/rules/steps/model.INSTALLING`), and `bench` for its base put a part in place. `disassemble` takes its part out. A unit's occurrences in the main scene appear at its sub-build's steps too, in every placed instance of the unit. The viewer shows the final product's scene and has no bench of its own.
- **The phase doc's name.** The brief names `docs/phases/m4-4-*.md`, but M4.4 is the drift milestone. This doc follows the milestone, as `m4-3-attach.md` and `m4-11-part-sheets.md` do.

## Known gaps

- **No released zip.** No release packaging is on main (M4.6), so "the released zip holds `assembly.html` with the build's digest, and it opens offline" is untested. What a release will copy is the attached build's `report/assembly.html`, whose sha256 the receipt lists. The full recipient run is M5.6's [K-7].
- **PDF bytes on one host only.** The determinism tests ran on Linux. The other host is CI's.
- **`build_evidence` doesn't require the guide.** A kept receipt is checked for `DOCUMENT_ROLES` only, which doesn't include the guide. A build that planned the guide and didn't publish it fails `outputs_present` and gets no receipt, so no credited receipt lacks it. A hand-made receipt without it would still pass that one check.
- **A unit placed twice.** A bare unit or occurrence reference names each instance. `assembly_operations` refuses a bare unit whose build holds the unit more than once. A sub-build step repeated per instance names every instance, where M4.9's walk judges each instance's build alone.
- **`lamp-fdm-steps-raw`'s models still import `cadmodel`.** M4.9 only save-checks that fixture, so no build runs over it.
- pi-lens reports assignments in conditions on `viewer/viewer.js`. That file is the generated, minified three.js bundle, and `task viewer-check` requires it to be byte-equal to a fresh bundle.
