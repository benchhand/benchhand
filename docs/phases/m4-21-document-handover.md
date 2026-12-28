<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.21: the document in the build and the handover

Bead bhn-hdcaj.21. Design-v8.7 §§2, 10 and 22, owner decisions O26 and O27. M4.18 to M4.20 built the document, its joints and its groups. This slice makes `cad.document` a check of every build, plans the document only where a supported FreeCAD can make it, and carries it into the handover.

## What landed

- **`cad.document` is a core check** (`checks/expected.py`). It is one pair per build on `project`, whatever a list says, and it left `DEFERRED`. A build that gives it no result, such as a build of some parts, reads `unknown` with `check.not_run`.
- **The result** (`kernel/document_stage.document_result`, wired in `build_job`). It is in `checks.json` and in the checks the report is made from:
  - `pass` for a credited document;
  - `fail` with `fcstd.tree_mismatch` for a read-back tree that isn't the expected one, naming each object that differs. The build still fails with `build.document_mismatch` and no receipt, as in M4.18, and its `checks.json` holds the result;
  - `fail` with `fcstd.label_collision` (M4.20's warning, now the check's verdict);
  - `unknown` with the code of any other finding that left the build with no document: `fcstd.freecad_missing`, `build.document_refused`, `build.document_failed` or `build.output_changed`.
  - Every message says that FreeCAD both writes and reads the document, so the readback checks its structure, not its solids against the STEP files, and that the document holds no TechDraw page. `CheckResult.message` is what the report shows for a result.
- **The plan before dispatch.** `DocumentExport.unserved()` says why no supported FreeCAD serves `cad-app/document-export`, or None. `HostKernel` asks `ProviderHost.freecad_unserved`: the `freecad` provider must be runnable, declare the hook and run under FreeCAD, and the locator must select a `supported` or `deprecated` FreeCAD. It starts nothing. With a reason, the build plans no `cad/<project>.FCStd`, sends nothing, and warns with `fcstd.freecad_missing`. So the role isn't `output.missing`, and the build attaches (the M4.12 gap).
- **The handover.** `release/payload.py` already kept `cad/` (M4.6). The tests below show the entry and its digest, the waiver without FreeCAD and O27's case. ADR-0032 decision 41 is amended for the FCStd.
- **Codes**: `fcstd.freecad_missing` and `fcstd.tree_mismatch`.

## Tests

`packages/benchhand-core/tests/kernel/test_build_document.py`, with the stand-in `freecad` provider:

- a credited build's `cad.document` passes, with the scope sentence;
- a stub export that relabels `head` gives `fail` with `fcstd.tree_mismatch`, naming `head` and `head moved`;
- a host with no supported FreeCAD plans no role, sends nothing, and reads `unknown` with `fcstd.freecad_missing`;
- the Label collision reads `fail` with `fcstd.label_collision`, and a build of some parts `check.not_run`.

`packages/benchhand-core/tests/kernel/test_attach.py` (heavy tier): the FCStd removed after the receipt and before attach. Attach records the build under `build-failed/` with `build.evidence_missing`, and a retry attaches the document with its digest.

`packages/benchhand-core/tests/api/provider_environments/test_launches.py`, `freecad_unserved`:

- a supported and a deprecated FreeCAD serve it, with one lookup and nothing started;
- none found, an unlisted one and one with no status don't;
- a provider that doesn't declare the hook or doesn't run under FreeCAD doesn't, with no lookup;
- a host with no `freecad` provider says so.

`packages/benchhand-core/tests/api/test_build_tools.py`: through `model.build`, the credited build is attached, its attached build holds `cad/lamp-fdm.FCStd` with the published digest, and its `cad.document` passes.

`packages/benchhand-core/tests/release/test_release_compose.py` (heavy tier):

- the waived release's zip holds `cad/lamp-fdm.FCStd`, the attached build's bytes, and its manifest lists the entry with that digest and size;
- with no FreeCAD, `release.prepare` lists `cad.document` on `project` as waivable for `fcstd.freecad_missing`. An approval without that waiver is `release.blocked`. With it, the release composes, `manifest.json` lists the waiver, and the zip has no `cad/`;
- O27, `lamp-fdm-private`: LMP-0003 imported as `parts/LMP-0003/part.step`, which `[source] no_redistribute` names. The zip's `source/` leaves it out, the zip holds the build's document, and the scene sent LMP-0003 with the build's STEP of it.

`tests/test_acceptance_document.py` (`wheel`, real FreeCAD in `freecad-qualification.yml` on Linux x86-64 and aarch64 and macOS arm64, where a skip fails the leg) now also checks that the installed build's `cad.document` passes. `tests/_rc_m3.py` passes `cad.document` only for a build whose receipt lists an FCStd, else expects `unknown`.

## Verified on this host

With this branch's packages, a `ProviderHost` over the shipped built-in providers and a copy of `tests/fixtures/lamp-fdm` asked `freecad_unserved("freecad", "cad-app", "document-export")`:

- with this host's FreeCAD 1.1.4 on `PATH`, it answered None, so a build plans the document;
- with `FREECADCMD=/nonexistent/freecadcmd`, it answered the locator's reason, `FREECADCMD points to /nonexistent/freecadcmd, which does not exist. No other FreeCAD is tried.`, which is the message `fcstd.freecad_missing` carries.

The `wheel` and real-FreeCAD suites weren't run in this lane (the host rule).

## Known gaps

- **Capability [Q2 (a)] isn't built.** It needs the receipt's `capabilities` snapshot and the save rule that reads it, both M4.3's (§14's M4.3 row), and `docs/phases/m4-3-attach.md` says M4.3 didn't build them. So an unchanged save after FreeCAD is installed is still `save.no_change` with `semver.capability_not_assessed`.
- **"Removed before attach" reads `build.evidence_missing`, not `output.missing`.** The receipt lists the FCStd, so attach's own rule applies, as M4.3 reads its PDF case. A role that was never published is `output.missing` with a `build-failed/` ref: the undeclared-hook test in `test_build_tools.py`.
- **The real readback opens the build's published FCStd.** The release tests show that the zip's entry is those bytes. Releasing the real lamp through MCP in the `wheel` test would add its approval to that module's fixture, which wasn't run here.
- **O27's solid under real FreeCAD.** The stand-in reads back the expected tree, so the test shows the scene and the credit, not a solid FreeCAD read from LMP-0003's STEP.
- **The 2e-7 mm box tolerance (#1069)** isn't confirmed on real kernel STEP solids here. The `wheel` acceptance on the real lamp is that evidence when it runs.
- **The report renders one check result: `cad.document`.** Report contract 0.8.0 adds its optional `document`, the matched result with the scope sentence in its message, and `report/index.html` and `report/report.pdf` show it under "FreeCAD document". The other check results still aren't rendered (M4.12's gap).
- **A late loss withdraws the pass.** An FCStd the recheck after `checks.json` finds removed or replaced leaves `cad.document` `unknown` with `build.output_changed`, in `checks.json` and in the build's checks, and the role is rechecked even when no receipt is due. Bead `bhn-802iz` generalises late withdrawal across the process plugins.
- **A Label collision still plans the role** (M4.20's gap): the build reads `fail`, the role is `output.missing`, and the build goes to `build-failed/`.
