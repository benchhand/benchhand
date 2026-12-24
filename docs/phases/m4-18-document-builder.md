<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.18: the document builder

Bead bhn-hdcaj.18. Design-v8.7 §22 and §14 (M4.18), owner decision O26, C-45. The hook, both FreeCAD jobs and the expected tree landed in M4.17 and M4.18a. The kernel's measures of each solid landed in bhn-hdcaj.35. This slice wires them into the build.

## What landed

- **`benchhand_core.freecad.document_input`**: `document_input` derives `CadAppDocumentExportInput` from a version's staged source and the build's verified STEP of each part.
  - `project` is the last segment of the project path that the version's manifest recorded at save (`VersionManifest.project`), verbatim (C-45). `project_name` gives None for a project at its repository's root (`.`), and for a name that holds a backslash or a control character.
  - There is one part for each part number an occurrence places, with its `title` and `supply`, and its material's `name` and density from `materials.toml`. The part's own `density_g_cm3` takes precedence.
  - Each subassembly, occurrence and joint is taken as the assembly has it. An occurrence with no `at` or `rot` sits at the origin, turned by none.
  - A part whose material isn't in `materials.toml`, a placed part with no verified STEP, or a scene the contract refuses gives `build.document_refused` and no input.
- **`benchhand_core.kernel.document_stage`**: `expected_tree` reads each part's verified build record (`record/part-build`, through `staging.parsed_part_record`) and gives `expected_document_tree` of its measured solids, poses and boxes. `exported` credits a reply only when all of these hold:
  - the call was sent and its coverage is `pass`;
  - its `output` is a valid `CadAppDocumentExportOutput`;
  - it lists exactly one verified artifact of role `document`, with bytes, at `cad/<project>.FCStd`;
  - its tree is the expected one.
- **`document_tree.tree_differences`**: what differs between two trees. A box is compared by `bound_boxes_agree`, any other number within 1e-9, and all else exactly. An omitted or extra property differs too.
- **`build_version`** takes an optional `DocumentExport`, and `model.build` passes its `HostKernel`, which now sends `cad-app/document-export` to the `freecad` provider. It acts only on a build of every part, of a version with an assembly.
  - The build plans the role `cad/<project>.FCStd`.
  - Once the assembly is built, the build sends the scene with a new `document/` folder as `outDir`, and publishes the document at its role only when the reply is credited. The receipt then lists it with the producer `freecad`.
  - Any other reply is `build.document_failed`, a warning, or `build.document_mismatch`, an error that names the objects that differ. The role is then `output.missing`, and the receipt doesn't wait for it.
- **`Job.project_path`**: the manifest's project path, kept from `open_job`.
- **`build_stage`**: `StageOutcome.records` keeps each built part's verified record, and `HostPartsKernel.request` takes the method it sends.
- **Codes**: `build.document_refused`, `build.document_failed` and `build.document_mismatch`.

## Tests

- `packages/benchhand-core/tests/freecad/test_freecad_document_input.py`: the lamp's scene, the project name rules and the refusals.
- `packages/benchhand-core/tests/freecad/test_freecad_document_tree.py`: `tree_differences` within and past each tolerance.
- `packages/benchhand-core/tests/kernel/test_build_document.py`: the build with a stand-in kernel and a stand-in `freecad` provider. It covers the published document, a mismatch, a reply within the tolerances, four kinds of failed reply, a project at the root, a build of some parts, and a record with no measures. C-45 has its own case: a clone whose project folder is renamed still plans `cad/lamp-fdm.FCStd` and sends the Label `lamp-fdm`.
- `tests/test_acceptance_document.py` (`-m wheel`): the acceptance from installed wheels, below.

## Verified against a copy of the real record

`tests/test_acceptance_document.py` ran twice on w1, each run 8 passed in about 60 s. It stamps and builds a candidate and installs its host wheels outside the checkout. It then places a copy of `tests/fixtures/lamp-fdm` at `repo/lamp-fdm`, and the installed host saves 0.1.0 and builds it. The real `kernel-cadquery` built all six parts and the assembly, and the real `freecad` provider, in FreeCAD 1.1.4, wrote the document. The build credited it (no `build.document_*` finding), and the receipt lists `cad/lamp-fdm.FCStd` with the producer `freecad`.

A fresh `freecadcmd`, which imports nothing of benchhand's, read the document's Label `lamp-fdm` and `Meta` (`0.1.0`, the version commit, `DRAFT`). It found one root `Assembly`, the Assemblies `arm_sub …` and `base_sub …` in it, and one App::Link per occurrence in its subassembly's Assembly. Each `<PN> solid` matched its STEP's volume, for example LMP-0001 at 246602.323 mm³, with its material: PETG 1.27, Aluminum 6061-T6 2.7, Brass C36000 8.5 and Brass 8.5. A second export of the same scene read back as the expected tree.

## Known gaps

- **A project saved at its repository's root has no document.** Its manifest records `.`, which names nothing, so the build plans no role and says so with `build.document_refused`.
- **A process plugin's built-in material** isn't in `materials.toml`, so its name and density aren't known. A part that names one stops the document with `build.document_refused`.
- **The roles of the occurrences** are sent: an occurrence's own, else the nearest a subassembly it sits in states, else the default by supply. The tree doesn't use them yet, so the sourcing groups (M4.19) and the joints and construction frames (M4.20) are still to come.
- **The lamp turns no occurrence**, so the acceptance checks `rot` only as the identity. The unit tests of `expected_document_tree` and the FreeCAD suite of M4.17 cover turned links.
- **The document has no deadline of its own.** The hook runs on the build's thread under the provider host's deadline for `cad-app/*` (`providers.long_hook_timeout_s`), and a cancel the job accepts cancels the request, as for the kernel stages.
