<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.18: the document builder

Bead bhn-hdcaj.18. Design-v8.7 §22 and §14 (M4.18), owner decision O26, C-45. M4.17 and M4.18a landed the hook, both FreeCAD jobs and the expected tree, and bhn-hdcaj.35 landed the kernel's measures of each solid. This slice wires them into the build. It's re-cut onto main after M3.9 (#1206, part-cache reuse) and M3.7d (#1225, the viewer and the report), and it carries the fixes of #1211's first review.

## What landed

- **`benchhand_core.freecad.document_input`**: `document_input` derives `CadAppDocumentExportInput` from the record the build read once, before any part ran (M3.7d's `LoadedProject`: the staged assembly files, each `part.toml` and `materials.toml`), and from the build's verified STEP of each part. Both come from that one read, so an edit of the staged source after it changes neither the scene nor the tree it's checked against.
  - `project` is the last segment of the project path that the version's manifest recorded at save (`VersionManifest.project`), verbatim (C-45). `project_name` gives None for a project at its repository's root (`.`), and for a name that holds a backslash or a control character.
  - Each part number an occurrence places gives one part, with its `title` and `supply` and with the `name` and density of its material in `materials.toml`. The part's own `density_g_cm3` takes precedence.
  - Each subassembly, occurrence and joint is taken as the assembly has it. An occurrence with no `at` or `rot` sits at the origin, turned by none.
  - A part whose material isn't in `materials.toml`, a placed part with no verified STEP, or a scene the contract refuses gives `build.document_refused` and no input.
- **`benchhand_core.kernel.document_stage`**: `expected_tree` reads each part's verified build record (`record/part-build`, through `staging.parsed_part_record`). A record counts only when it names this build's STEP: one output at the canonical entry `parts/<pn>.step`, with that STEP's verified sha256, as a staged build's record must. The objects are counted before any is made, and a tree past the 100,000 objects that a read-back holds is refused. `exported` credits a reply only when all of these hold:
  - the request was sent and its coverage is `pass`;
  - its `output` is a valid `CadAppDocumentExportOutput`;
  - it lists exactly one verified artifact of role `document`, with bytes, at `cad/<project>.FCStd`;
  - that artifact's sha256 is the output's `sha256`: the bytes the export job saved, which the readback job checked before it read them;
  - its tree is the expected one.
- **`document_tree`**: `tree_differences` compares a box with `bound_boxes_agree` and a `Placement` with `placements_agree`. A placement passes when its origin is at most 1e-9 mm away and the rotation between the two is at most 1e-9 rad; each must be a proper rotation. Any other number is compared within 1e-9, and everything else exactly.
- **`build_version`** takes an optional `DocumentExport` after `keys`, and `model.build` passes its `HostKernel`, which sends `cad-app/document-export` to the `freecad` provider. A build of every part, of a version with an assembly, plans `cad/<project>.FCStd` before it sends any stage.
  - Once the assembly is built, the build sends the scene with a new `document/` folder as `outDir`, and publishes the document at its role only when the reply is credited. The receipt then lists it with the producer `freecad`.
  - Like the viewer and the report (M3.7d), the FCStd is measured against the sha256 and size the build published. A file that isn't those bytes counts as `output.missing` and stops the build with `build.output_changed`. A build that ends with no receipt leaves the file as it is, never unlinked.
  - Before dispatch, a scene the record can't give is `build.document_refused`, and a request the host couldn't send, as with no `freecad` provider, is `build.document_failed`. Both are warnings: the role is `output.missing`, and the receipt is due.
  - After dispatch, a reply that isn't credited is an error, `build.document_failed` or `build.document_mismatch`, and the build fails with no receipt (design §22, Refusal). Its parts and its assembly keep their results, and a same-key `model.build` never replays it as succeeded.
- **The `freecad` provider**: the export job reports the sha256 of the bytes it saved. The readback job reads the staged file once, with no link followed and within 1 GiB, and refuses bytes of another sha256, as a file changed between the two jobs. Otherwise it opens a private copy of those bytes and reports their sha256. To publish, the hook copies the staged file into a snapshot it creates exclusively, hashing as it copies, and links only a snapshot of the export job's bytes at the destination, which never replaces. The hook lists the document only when the published file has that sha256. Otherwise it is `unknown`, and it never unlinks the destination, which may be another program's save by then (M3.7d's rule).
- **The host's size gate** (`kernel_reply`): a `cad-app/document-export` reply that advertises more than 1 GiB in all, or an artifact with no size, is `freecad.document_too_large` before a byte is copied.
- **Contract**: `provider/protocol` 2.13.0 gives `CadAppDocumentExportOutput` the optional `sha256`.
- **`Job.project_path`**: the manifest's project path, kept from `open_job`. `HostPartsKernel.request` takes the method it sends.
- **Codes**: `build.document_refused`, `build.document_failed`, `build.document_mismatch` and `freecad.document_too_large`.

## Tests

- `packages/benchhand-core/tests/freecad/test_freecad_document_input.py`: the lamp's scene, the project name rules and the refusals.
- `packages/benchhand-core/tests/freecad/test_freecad_document_tree.py`: `tree_differences` within and past each tolerance. A placement turned 1.4e-9 rad about [1, 1, 1], or moved 1.2e-9 mm along the diagonal, is a mismatch, though no matrix entry moves 1e-9. The 0.9e-9 controls pass. A tree of 120,000 solids is refused before any box is read.
- `packages/benchhand-core/tests/kernel/test_build_document.py`: the build with a stand-in kernel and a stand-in `freecad` provider that echoes the scene it gets. It covers:
  - an edit of the staged placement, title or material after the record was read;
  - a stale STEP or no STEP in a record;
  - a document that isn't the bytes its tree was read from;
  - a turn of 1.4e-9 rad and its control;
  - a mismatch, and a reply within the tolerances;
  - an unsent request, and three replies to a sent one;
  - a project at the root, and a built-in material;
  - a build of some parts, a record with no measures, and an FCStd replaced before the measurement;
  - the host's 1 GiB gate;
  - C-45: a clone whose project folder is renamed still plans `cad/lamp-fdm.FCStd` and sends the Label `lamp-fdm`.
- `packages/benchhand-core/tests/api/test_build_tools.py`: through `model.build`, the job service and a provider host on a named project. A credited document is in the receipt, and `jobs.result` credits it. A reply whose `head` link is 1 mm off fails the job with `build.document_mismatch` and no FCStd or receipt, and a same-key replay never answers it as succeeded. A leased provider that doesn't declare `cad-app/document-export` gets no request, so the build keeps its receipt, with the warning `build.document_failed` and the role `output.missing`.
- `providers/freecad/tests/test_document_export_freecad.py` (`-m wheel`, FreeCAD 1.1.4): the real readback job reads the FCStd, the staged file is then replaced with a valid FCStd of another Label just before the publish, and the hook is `unknown` with no artifact. The one-part case checks that `sha256` is the artifact's and the published file's.
- `tests/test_acceptance_document.py` (`-m wheel`): the acceptance from installed wheels, below. `freecad-qualification.yml` runs it. Its evidence record lists each case in `REQUIRED_CASES`, and the module is in `SUITE_PATHS`, so a skip or a deselected case fails the leg, and an edit of the test changes the suite digest. This is a scheduled qualification run, not a gate on an RC's publication: `release-candidate.yml`'s release job waits for the smoke job, which installs no FreeCAD.

## Verified against a copy of the real record

`tests/test_acceptance_document.py` stamps and builds a candidate and installs its host wheels outside the checkout. It places a copy of `tests/fixtures/lamp-fdm` at `repo/lamp-fdm`, and gives `head-insert` the pose `at = [12.5, -3.25, 7]`, turned 30° about [1, 1, 1]. The installed `benchhand`, serving MCP on stdio with `kernel-tools` on, opens the project, gives it its printer, saves 0.1.0 and builds it with `model.build`. The real `kernel-cadquery` built all six parts and the assembly, and the real `freecad` provider, in FreeCAD 1.1.4, wrote the document. The job succeeded with no `build.document_*` finding. The receipt lists `cad/lamp-fdm.FCStd` with the producer `freecad` and the published file's sha256, and the same key replays the succeeded build.

A fresh `freecadcmd`, which imports nothing of benchhand's, read the document's Label `lamp-fdm` and `Meta` (`0.1.0`, the version commit, `DRAFT`). It found one root `Assembly`, the Assemblies `arm_sub …` and `base_sub …` in it, and one App::Link per occurrence in its subassembly's Assembly, each at its whole pose within 1e-9 mm and 1e-9 rad, `head-insert`'s turn included. Each `<PN> solid` matched its STEP's volume, with its material's name and density. A second export of the same scene, from the job's own record, read back as the expected tree.

## Known gaps

- **A project saved at its repository's root has no document.** Its manifest records `.`, which names nothing, so the build plans no role and says so with `build.document_refused`.
- **A process plugin's built-in material** isn't in `materials.toml`, so its name and density aren't known. A part that names one stops the document with `build.document_refused`, before dispatch.
- **The roles of the occurrences** are sent: an occurrence's own, else the nearest a subassembly it sits in states, else the default by supply. The tree doesn't use them yet: the sourcing groups (M4.19) and the joints and construction frames (M4.20) are still to come.
- **No FreeCAD** plans the role all the same, and the role is `output.missing` with `build.document_failed`, a warning. The `cad.document` check, `fcstd.freecad_missing` and the waiver are M4.21's.
- **The document has no deadline of its own.** The hook runs on the build's thread under the provider host's deadline for `cad-app/*` (`providers.long_hook_timeout_s`), and a cancel the job accepts cancels the request, as for the kernel stages.
