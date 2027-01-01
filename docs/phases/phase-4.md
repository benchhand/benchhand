# Phase 4: release to someone else, release candidate 10

Status: cut by the owner's exception, with the M4 gate failing. `gate-m4` fails on `gate-test` at `release.prepare`, and no waiver can clear the fails (see [The M4 gate](#the-m4-gate)). There are two reasons:

- GHA-0002's STEP has real walls under 0.4 mm, a knife-edge lip round the ring (`bhn-3hgx2`). That is the owner's CAD.
- The crush-rib press fits IF-011 and IF-012 can't be assessed (`bhn-7m48k`). Imported STEP parts carry no features, and the ribs' tapered and chamfered faces aren't a fit surface that 0.3.0's rule (D18, #1653) can read. So `no_interference` counts their overlaps, and the j-001 sweep fails, probably for the same reason, though that's not proven.

On 2026-12-31 the owner approved cutting rc.10 with `gate-m4` recorded as failing (Plannotator Inbox, thread "benchhand-next lead", message msg_01MB4V0PNDTMG442G13F97JPND). The exception waives no check. It allows the candidate to publish while the record's gaps stay open as beads. Release to a recipient is proven on `lamp-fdm` from the same wheels, by `acceptance-rc10`.

`gate-m4` isn't marked passing for rc.10. It passes at rc.11, with the owner's declarations in their record and three waivers ([The result with the owner's declarations and waivers](#the-result-with-the-owners-declarations-and-waivers)). The other items of the gate are in [The lead's gate run](#the-leads-gate-run).

Written 2026-12-30 against `main` at `3a6652f2d` (#1642), plus the branch of bead `bhn-hdcaj.24` (M4.R).

Verdict: M4 of design-v8.7 §14, "Release to someone else", is built. Through an installed `benchhand mcp`, an agent can do each of these:

- build a saved version and attach it to `builds/<version commit>`, or record a failed build under `build-failed/`, so that a retry can attach;
- prepare a release, getting its gate view, the view's digest, the pairs that fail and the pairs that need a waiver;
- approve it with a waiver for each waivable pair, naming the person, the channel and their words;
- compose the handover zip under `exports/` and sign its release tag where a signing key is set up. The gate's compose on this host had none: it warned `release.unsigned` and the tag is unsigned;
- verify the version, the release tag and the zip, with `version.verify` or the owner's `benchhand verify`.

The zip holds the report as HTML and PDF, the BOM, the offline viewer, the product's STEP and each shipped made part's STEP, the print files and print hints, the cut files and bend tables of sheet parts, a sheet for each made part with a `[drawing]` table, unless that part's `drawing.sheet` is `unknown` with `drawing.unsupported` and waived, which ships no sheet for it, the FreeCAD document where a supported FreeCAD built one, the assembly guide where the record has operations, and the version's source. `manifest.json` lists each entry's digest, each waiver with its reason, and `mates_with`. A recipient with no benchhand opens it with the standard library alone.

## What M4 built

Each item names its bead and pull request.

- **M4.1** (#991, `bhn-hdcaj.1`): `report.json`, the HTML report, the Typst PDF and `report/bom.csv`.
- **M4.2** (#952, `bhn-hdcaj.2`): the offline viewer in the build tree.
- **M4.3** (#1386, #1366, #1338, `bhn-hdcaj.3`): attach, `build-failed/` and retry, under the project lock; the reused print files in the attached build.
- **M4.4** (#1427, `bhn-hdcaj.4`): kernel drift, `drift_accepted`, in every build, and the geometry diff from `builds/`.
- **M4.5** (#1418, `bhn-hdcaj.5`): `release.prepare` and `release.approve`: the gate view, its digest, waivers, `requirements_met` and the stored approval.
- **M4.6** (#1455, `bhn-hdcaj.6`): `release.compose`, the deterministic zip and the signed release tag. **M4.6a** (#1052, `bhn-hdcaj.26`): the bounded system git runner.
- **M4.7** (#1487, `bhn-hdcaj.7`): `version.verify` and `benchhand verify`, with `--recompose`.
- **M4.8** (#1094, `bhn-hdcaj.8`): assembly operations in the record.
- **M4.9** (#1125, `bhn-hdcaj.9`): operation order and access.
- **M4.10** (#1424, `bhn-hdcaj.10`): the assembly steps in the report and the build guide `report/assembly.html`.
- **M4.11** (#1044, `bhn-hdcaj.11`): part sheets in the kernel provider. Review fixes: #1107 (`bhn-hdcaj.32`), and #1100 covered `bhn-hdcaj.33`.
- **M4.12** (#1444, `bhn-hdcaj.12`): part sheets in the build and the handover. **M4.12a** (#1054, `bhn-hdcaj.29`): the Typst sheet painter. The golden sheets through veraPDF: #1074 (`bhn-hdcaj.31`).
- **M4.13** (#1120, `bhn-hdcaj.13`): section views.
- **M4.14** (#1100, `bhn-hdcaj.14`): detail views.
- **M4.15** (#1471, `bhn-hdcaj.15`): the lamp's sheets, with auto scale, the open texture note and fit text. **M4.15b** (`bhn-hdcaj.36`): the drawing layer draws both lamp reference sheets, in #1483, #1498, #1522, #1527, #1531, #1532, #1543, #1568, #1582, #1595, #1604, #1608, #1614, #1623, #1630, #1635 and #1642. Of its sub-beads, `bhn-hdcaj.36.1` is #1604, `bhn-hdcaj.36.2` is #1614 and `bhn-hdcaj.36.3` is #1635. `KNOWN_UNSUPPORTED` in `tests/_rc_sheets.py` is empty.
- **M4.16** (#1510, `bhn-hdcaj.16`): sheet parts in the handover. **M4.16a** (#1486, `bhn-hdcaj.37`): the sheet plugin in `model.build`.
- **M4.17** (#972, `bhn-hdcaj.17`): the `cad-app/document-export` hook and contract. **M4.17b** (#978, `bhn-hdcaj.25`): FreeCAD 1.1.4 promoted to `supported`.
- **M4.18** (#1257, `bhn-hdcaj.18`): the document builder. **M4.18a** (#1057, `bhn-hdcaj.27`; #1090 covered `bhn-hdcaj.34`): the builder hook and the tree reader. The readback catches a move baked into a solid (#1090, `bhn-hdcaj.30`). Each solid's world box and pose in the kernel's build reply (#1202, `bhn-hdcaj.35`).
- **M4.19** (#1272, `bhn-hdcaj.19`): joints in the document.
- **M4.20** (#1273, `bhn-hdcaj.20`): groups and naming.
- **M4.21** (#1479, `bhn-hdcaj.21`): `cad.document` in every build, and the FreeCAD document in the handover.
- **M4.22** (#1296, `bhn-hdcaj.22`): `mount` on fixed joints. **M4.22a** (#1078, `bhn-hdcaj.28`): the kernel's mount distance.
- **M4.23** (#1495, `bhn-hdcaj.23`): `mates_with` in the release manifest.
- **M4.R** (#1651, `bhn-hdcaj.24`):
  - `tests/_rc_m4.py`, M4's release flow through the installed server, and `tests/test_gate_m4.py`, the M4 gate (`m4_gate`), on `gate-test`. `tests/test_rc_m4.py` holds what the gate refuses on records and zips made in the test, so the default run covers it.
  - `tests/_rc_release.py`: the installed `benchhand verify` and §10's recipient test. These moved out of `tests/test_acceptance_journey.py` so that the M4 flow and M5.6's journey share them. The recipient now also reports the manifest's waiver reasons and `mates_with`, reads the text of every page of each PDF with `tests/_rc_pdf.py`, a reader built on the standard library alone, and opens the viewer offline in a Chrome.
  - The release-gate entries: rc.10's `summary` and `owner_scenario`, and the `gate-m4` scenario, with its trusted argv in `tools/release/release_gate/gate.py`.
  - Three seams fixed; see [Seams found](#seams-found).

## Seams found

`gate-m4` on `gate-test` found five seams between M4's beads. Three were small, and this branch fixes each one with a regression test that fails on `main`. The other two are beads.

- **A listed `drawing.sheet` on a record with no `[drawing]` table needed a waiver.** M4.12 expands `drawing.sheet` once for each made part that has a `[drawing]` table. A flow list that names the check on a record without one added it on `project`, as `unknown` with `check.not_built`, so `release.prepare` asked for a waiver of a sheet that nothing would draw. Now the registry declares that pair inapplicable with the new code `drawing.no_sheet`, the way M3.R declared `fea.no_load_case` (`checks/expected.py`). The regression is in `packages/benchhand-core/tests/checks/test_expected.py`.
- **`release.prepare` never read the build's drift result.** M4.5 landed before M4.4 and gave `drift_accepted` a fixed `unknown` with `check.not_built`. M4.4 then made every build compute `drift_accepted`, such as `not_applicable` with `drift.first_build`. So every release asked for a drift waiver, even on a first build. Now the release reads the build's own result, as it reads `outputs_present`. A build made before M4.4, which holds no result, still reads `unknown` with `check.not_built` (`release/checks.py`). The regression is in `packages/benchhand-core/tests/release/test_release_checks.py`.
- **A feature named on a STEP part failed `features_present`.** A STEP import has no model, so no `drawing_features` hook runs for it, and its build writes an empty features document. The check read that document as one that lacks the feature, and gave a `fail`, which no waiver can clear. Now a part with no `model` counts as one whose features can't be looked up, so the check gives `unknown` with `features.unread`. A modelled part whose document lacks a feature still fails (C-09) (`kernel/core_checks.py`). The regression is in `packages/benchhand-core/tests/kernel/test_build_core_checks.py`.
- **A regionless press fit explains one overlap component, and a crush-rib fit has one per rib** (`bhn-5ecrd`, P1). `gate-test`'s IF-011 and IF-012 are crush-rib press fits. Each rib is an overlap component of its own, and neither fit states a region. `checks/interference.py` lets each regionless fit account for the largest component only, so `no_interference` fails both pairs (11 of 12 and 9 of 10 components are unintended). j-001's sweep fails with `sweep.collision` at 0 deg. The lead ruled on it as D18: a fit that states limits explains each component that lies wholly on its two named surfaces, within the largest interference its limits give. A separate lane is building that rule. Under the same ruling, the private record's IF-011 and IF-012 now carry v36's press-fit limits, with their source, and its `MAPPING.md` records the copy. That is faithful mapping, not a change to the record's design.
- **`fdm.min_feature` fails GHA-0002 at a sampled 3.3e-6 mm wall** (`bhn-3hgx2`, P1). It is real geometry, not a sampling fault: a knife-edge lip runs round the ring at y = 45.7 and 46.7 mm, and 447 of the 8,644 rays measure under the 0.4 mm limit. The owner is deciding whether to fix the ring, swap the part, or cut rc.10 with `gate-m4` failing. Until then the gate's copy keeps GHA-0002 as it is.

## The M4 gate's release candidate

| | |
|---|---|
| Candidate | rc.10, `rc/v0.3.0-rc.10`, cut bead `bhn-bn3w.10` |
| Summary | this file, `docs/phases/phase-4.md` |
| Acceptance command | `uv run --locked pytest -m rc10 -p no:cacheprovider` (`acceptance-rc10`), which runs `tests/test_acceptance_rc10.py`: both lamp reference sheets from installed wheels |
| Owner scenario | `env BENCHHAND_GATE_TEST=<gate-test folder> uv run --locked pytest -m m4_gate -p no:cacheprovider` (`gate-m4`), which runs `tests/test_gate_m4.py`; see [The M4 gate](#the-m4-gate) |

`tools/release/release-gate.toml` holds all four, each with its trusted argv in `tools/release/release_gate/gate.py` (C-32). Only the full gate, `task release-gate -- rc/v0.3.0-rc.10`, runs the scenario. CI's `--commands-only` run doesn't, because CI never has the record. rc.10 is the first candidate whose wheels go to PyPI (`docs/release/candidates.md`).

## The M4 gate

The M4 gate runs on `gate-test`, the same private record as the M1 to M3 gates, from the release tooling's wheels. It copies the record outside the checkout, without its `.git/` and benchhand's state, runs the flow on the copy, and checks every file's digest of the record after. Without `BENCHHAND_GATE_TEST` it fails as "not run".

### What `gate-m4` runs

`tests/_rc_m4.py` asserts on payloads, finding codes and files, never on prose:

1. A server started outside the copy opens it, with `init`, and creates each machine the project lacks through the guided `machine.new`.
2. A server started with `--project` saves 0.1.0 and builds it with `model.build` as a job. The job passes M3's checks of its directory, and its `attach` is `attached` at `builds/<version commit>`.
3. `release.compose` before any approval is `release.not_approved`, and `exports/` gains no file.
4. `release.prepare` must list no failed pair. Each waiver names one check and subject, and the status and reason codes it is for. A pair is waived only by the waiver that names it, only while it shows that status and those codes, and only when the copy of the record or the build's results bear out each code: a sampled minimum at or above its limit for `wall.sampled`, a requirement that the record holds, that binds no check and isn't stated `not-met` for `requirement.not_measured`, unread features of STEP imports only for `features.unread`, a material with no `[<id>.fdm]` table for `material.missing`, and `[hints.fdm]` with no nozzle or layer height for `hint.missing`. A pair that no waiver clears and a waiver that names no pair fail the run before any approval, and the failure lists both. An approval with no waivers must be `release.blocked` while a pair needs one. An approval with another digest must be `release.stale`.
5. `release.approve` with the waivers, then `release.compose`. The zip lands under `exports/`, and the tag is `refs/tags/release/v0.1.0`. Composing again is `release.released`, and `exports/` still holds that one zip.
6. `version.verify`, plain and with `recompose`, and the owner's `benchhand verify --json` pass every check. The recomposed zip is `equal`.
7. The recipient opens the zip with an isolated Python and no benchhand, under a path with spaces. The zip must hold exactly its manifest's entries, each with its sha256 and size, and every link on every page must be local and present. The report and each sheet must open as PDFs, with text on every page. The report must name the version and each made and bought part, and each sheet its part. The viewer must open offline in a Chrome with no error and no request beyond the file. It must show every made part, and switching the first part off must hide it and change the drawing, and switching it on must restore the drawing. The zip must hold the report, the BOM, the viewer, the product's STEP, each made part's STEP, each FDM part's 3MF and STL, each checked on its own, and the print hints. It must hold `drawings/<PN>.pdf` exactly for each made part with a `[drawing]` table, and `cad/` exactly when the build's `cad.document` passed. It must hold `assembly.html` exactly when the record has operations. `manifest.json` must list each approved waiver with its reason, `mates_with` must list each interface between an existing part and another, and `bom.csv` must have a row for each made and bought part.

`gate-test` has no `[drawing]` table and no operations, so its zip must hold no `drawings/` and no `assembly.html`. Without FreeCAD it must hold no `cad/`.

### Waivers

`tests/test_gate_m4.py` states each waiver, with its subjects. Each one waives something that the record or this host lacks, or a result that the owner accepts. None changes the record.

What the record lacks:

| Check | Subjects | Status and code | Reason |
|---|---|---|---|
| `features_present` | `project` | `unknown`, `features.unread` | The record's parts are STEP imports, and only a model's `drawing_features` emits features. |
| `fdm.enclosure`, `fdm.temperatures` | GHA-0001, GHA-0002 | `unknown`, `material.missing` | The record's material has no `[<id>.fdm]` table, because its source gives no nozzle, bed or enclosure values. |
| `fdm.material_supported` | GHA-0001, GHA-0002 | `warn`, no code | The owner accepts the exception the design permits: the printer made from `machine.new`'s examples lists no materials, so nothing confirms that it prints the material. No temperature is checked either, because the material has no `[<id>.fdm]` table. |
| `fdm.nozzle_layer` | GHA-0001, GHA-0002 | `unknown`, `hint.missing` | The parts' `[hints.fdm]` state no nozzle or layer height, only an orientation and supports, as the source names neither. |
| `fdm.min_feature` | GHA-0001 | `unknown`, `wall.sampled` | The sampled thinnest wall, 1 mm, is above the 0.8 mm limit. Sampling bounds nothing, so the part is accepted on the sample. |
| `fdm.min_feature` | GHA-0002 | `warn`, no code | The owner accepts a declared ribbed feature whose tips are above the rib limit but below the plain wall limit, judged on the machine's values. |
| `joint_sweep` | `j-001/high`, `j-001/low` | `unknown`, `sweep.clearance_unbounded` | The owner accepts the overlap at every sampled pose, which a press fit the record declares explains. The sweep can't bound the clearance between samples. |
| `requirements_met` | REQ-002, REQ-004, REQ-005, REQ-008, REQ-009 | `unknown`, `requirement.not_measured` | The record's requirements bind no check: their source verifies them by inspection and physical test. |

What this host lacks:

| Check | Subjects | When | Reason |
|---|---|---|---|
| `fdm.print_readback` | GHA-0001, GHA-0002 | Linux arm64 | Before bhn-g0han, lib3mf had no Linux arm64 wheel, so the kernel here couldn't read the print files back; it now reads them with `py-lib3mf`. Expected, not observed: no host has read this record's print files back on arm64, and CI never runs `gate-m4`. |
| `cad.document` | `project` | benchhand's FreeCAD lookup finds none | The test runs the lookup on the host before it isolates the flow's child, and passes the FreeCAD it finds to the child as `FREECADCMD`, a managed install too. Only when the lookup finds no FreeCAD is the missing document waived. |

With the three seam fixes, `drift_accepted` (a first build) and `drawing.sheet` (no `[drawing]` table) read `not_applicable` and need no waiver.

### The result on gate-test

**It fails, on both open beads.** The run on 2026-12-30 used wheels built from this branch on Linux arm64, with no FreeCAD. It exited 1 at step 4. `release.prepare` listed five failed pairs:

- `no_interference` `collar+bearing` and `bearing+ring`, and `joint_sweep` `j-001/low` and `j-001/high` (`bhn-5ecrd`);
- `fdm.min_feature` `GHA-0002` (`bhn-3hgx2`).

The same failure lists the two checks that run before it, so the run shows them. No waivable pair was left without a waiver that its evidence bears out, and no waiver named a pair that wasn't there. The record's digest check runs whether the flow passes or fails, and printed that the record's 17 files were unchanged. An earlier run of the same code found a false claim: GHA-0002's `[hints.fdm]` states `supports` as well as the orientation, so the `hint.missing` waiver's reason now says that the hints state no nozzle or layer height, which is what the evidence checks.

Steps 5 to 7 didn't run on `gate-test`. They are the M5.6 journey's steps too, which passed on `sheet-bracket` from this branch's wheels (see [How it was verified](#how-it-was-verified)). The recipient's PDF and viewer checks also passed on this run's own build of `gate-test`: its report opens as one page that names 0.1.0 and each made and bought part, and its viewer shows the four parts offline, with the first switched off and on again.

IF-011 and IF-012 carry the limits that D18's rule reads. After #1653 (the rule) and #1660 (the inspection inputs) landed, `gate-m4` on `main` fails only on GHA-0002's `fdm.min_feature`, the two `no_interference` pairs (10 of 10 and 12 of 12 components unexplained, with `press_fits.resolved: false`) and the j-001 sweep. The diagnosis is in `bhn-7m48k`.

### The result with the owner's declarations and waivers

**It passes.** The owner added feature and timeout declarations to their private record, and waived three results: the rib-limit warning on GHA-0002's `fdm.min_feature` and the two unbounded-clearance results of the `j-001` sweep. With those, `gate-m4` on a scratch copy of the record, from the release tooling's wheels, passes at rc.11. Every waivable pair matches a stated waiver, and no waiver is unused. The copy's files matched the source record's after the run, and the scratch copy was deleted.

This supersedes the failure above, which stands as the rc.10 result.

### The lead's gate run

`task release-gate -- rc/v0.3.0-rc.10` ran on this branch (commit `86f1ac12e`) from wheels, on 2026-12-30, with `BENCHHAND_GATE_TEST` set. It exited 1. By item:

- **Pass:** the trusted pins, the candidate's configuration, the stub beads, the tag ruleset, `gate-m1`, `gate-m2` and `gate-m3`, `acceptance-rc1` to `rc6`, `rc9` (1 passed, 8 min 38 s), `rc10` (1 passed, 10 min 30 s: both lamp sheets, with `KNOWN_UNSUPPORTED` empty) and the eval smoke (207 passed). Each command's 5 skips are SDK modules skipped at collection, outside the item's own tests.
- **Fail, `gate-m4`:** the five failed pairs above, on `bhn-5ecrd` and `bhn-3hgx2`.
- **Fail, the rc.10 beads:** besides this bead and its epic, `bhn-1nxul`, `bhn-9u8s3` and `bhn-qffyw` are open, each another lane's. `bhn-5ecrd` and `bhn-3hgx2` now carry `release:0.3.0` too, so the item counts them.
- **Fail, the sign-offs:** a linked worktree holds no `tools/release/release-evidence.toml`, which git ignores. Read against the lead's file, rc.1 to rc.8 pass, and rc.9 has no record: the owner hasn't signed rc.9 off yet.

After the review fixes (#1651 r1), the full gate ran again the same day, with a Chrome for the recipient's viewer. It exited 1 with the same rows: every item above passed, and `gate-m4`, the open rc.10 beads and the sign-offs failed for the same reasons. `gate-m4`'s failure lists the five pairs and nothing else.

`task release-gate-ci -- rc/v0.3.0-rc.10`, the same day: exit 0. Every item passed: the trusted pins, the candidate, `acceptance-rc1` to `rc6`, `rc9`, `rc10` and the eval smoke.

## 0.3.0 as it ships at rc.10

- **Install:** the host wheels with `pip` or `uv`; the providers build their own environments from their locks, with each pinned wheel from PyPI or `BENCHHAND_WHEELHOUSE`.
- **Record and versions:** a v8 TOML record, saved as versions with tags, diffed and restored, over `benchhand mcp` (M1, M2).
- **Build:** `model.build` builds a saved version as a job: CadQuery or build123d parts, STEP imports, the FDM and sheet plugins, the print-file readback, joint sweeps, static analysis where gmsh and ccx are installed, part sheets, and a FreeCAD document where a supported FreeCAD is installed. Parts come from the part cache when their key's inputs didn't change (M3, M4.3, M4.12, M4.21).
- **Release:** prepare, approve with waivers, compose a release tag, signed where a signing key is set up, and a deterministic zip, and verify it (M4.5 to M4.7).
- **Also in the tree, ahead of their gate:** M5's automatic drafts, GC ownership, delete with tombstones and `release.withdraw`, two worktrees and two projects, fault injection, `benchhand serve` and `benchhand install --harness` are merged (`bhn-dvcjf.1` to `.5`, `.9` and `.10`). M5's own gate, M5.R, hasn't run, so rc.10 credits none of them.
- **Not yet:** the installed-wheel journey on both hosts with `lamp-fdm-full` (M5.6, blocked), and the deletion of the old paths (M5.7).

## What was left out and why

- **`bhn-3hgx2` and `bhn-7m48k`**, which keep `gate-m4` failing. The first is the owner's CAD. The second is a product gap: STEP-import features and crush-rib fits, with a design note on the bead. `bhn-5ecrd` landed as #1653.
- **FreeCAD on this host.** No FreeCAD is installed here, so `cad.document` read `fcstd.freecad_missing`, and `tests/test_acceptance_document.py` skipped. Its real-tool cases run in `freecad-qualification.yml`.
- **macOS.** `gate-m4` and `rc10` ran on Linux arm64 only. The lead dispatches `macos.yml`.
- **A browser in CI's gate.** The recipient step opens `viewer.html` in a Chrome, so the full gate needs one, named by `PUPPETEER_EXECUTABLE_PATH` or on `PATH`, and `pnpm install` in `ui/`. Without them the gate fails. It never skips.

## Known gaps

From this gate's run:

- **`gate-m4` fails** on `bhn-3hgx2` and `bhn-7m48k`, and rc.10 is cut under the owner's exception; see the status at the top.
- **A STEP part names no features.** With the seam fixed, `features_present` on a STEP-only record is `unknown` and needs a waiver. A STEP part has no way to name a feature, so a fit or load case on one can't be localised or checked.
- **The report renders before drift runs**, so its checks can show `drift_accepted` at `check.not_built` while `checks.json` holds the result (M4.4's gap).

From the beads' pull requests, the gaps that still stand. Each bead's own summary in `docs/phases/m4-*.md` lists them in full:

- **Report and guide** (#991, #1424): PDF and guide bytes are compared on Linux only. The report doesn't render the drawing results; they are in `checks.json`. `build_evidence` doesn't require the guide.
- **Release** (#1418, #1455, #1487): a compose killed while it writes the zip leaves `exports/.release-<hex>.zip.tmp`, which nothing removes. Compose holds one entry's bytes at a time, up to 1 GiB. `exports/` isn't git-ignored. `--recompose` takes a value. `analysis/` images ride in the report as data URIs, not as zip entries.
- **Part sheets** (#1044, #1444, #1120, #1100, #1471): the placer takes the first placement that passes, not the best one. Sheets are compared byte for byte on Linux only. A section view carries no dimensions. A detail of a plane feature is unsupported.
- **FreeCAD document** (#1257, #1479): a project saved at its repository's root names its document from its `[project]` table, or has none. The readback tests need the managed FreeCAD in CI.
- **Assembly operations** (#1094, #1125): a step with `tool_access` stays `unknown` with `access.reach_unknown` until it is waived.

## How it was verified

Results of 2026-12-30 on the M4.R branch, on Linux arm64 (no FreeCAD, gmsh, ccx or lib3mf on the host).

- `env BENCHHAND_GATE_TEST=<gate-test> uv run --locked pytest -m m4_gate -p no:cacheprovider`, from this branch's wheels, run 3 times before the review fixes and twice after: each failed at `release.prepare` on the same five pairs. The last run's failure lists no waivable pair that no waiver clears and no unused waiver, and its output says the record's 17 files are unchanged. Without `BENCHHAND_GATE_TEST`: 1 failed, "not run".
- The recipient step's PDF and viewer checks, run once on the report and viewer of that run's build of `gate-test`, zipped with a manifest (a scratch script, not committed): both passed.
- `tests/test_rc_m4.py`, 16 tests with a Chrome: each refusal of the review's regressions fails the gate before approval or fails the recipient step.
- `tests/_rc_m4.py`'s whole flow, run once from this branch's wheels on a copy of `sheet-bracket` with a waiver for each waivable pair (a scratch test, not committed): 1 passed. So steps 5 to 7 hold where nothing fails. Compose without approval was `release.not_approved`. Approval without waivers was `release.blocked`, and with a changed digest `release.stale`. Compose warned `release.unsigned`, as this host has no signing key, and composing again was `release.released`. Both verifies and the recipient passed.
- `uv run --locked pytest -m wheel tests/test_acceptance_journey.py tests/test_acceptance_document.py`, from this branch's wheels: 6 passed, 9 skipped, 1 xfailed. The 6 passed are the `sheet-bracket` journey: open, build, prepare, approve, compose, `version.verify` with `recompose`, the owner's `benchhand verify`, the recipient and the backup. The 9 skipped are the document cases, which need FreeCAD. The xfail is `lamp-fdm-full`, whose fixture M5.6 owns.
- The seams' regressions fail with each fix reversed and pass with it.
- The four new or changed tests of the seams, and `tests/test_release_gate.py`, 3 runs in random order: each exit 0.
- `task test` (`uv run pytest -n auto`): 23,532 passed, 365 skipped, with 3 failures and 4 errors, each of a contract test that runs Node: `contracts/node_modules` and `ui/node_modules` weren't installed in this worktree. With both installed from their lockfiles, `tests/test_jobs_tools_contract.py`, `tests/test_file_hash_contract.py` and `tests/test_serve_contracts.py` pass. Two tests that pinned the old seams moved with them: `test_build_sheets.py`'s lamp case and `test_expected.py`'s list of deferred pairs. The behaviour inventory lists `tests/test_gate_m4.py`.
- `uv run --locked pyright`: 0 errors.
- `uvx slopvac lint docs/phases/phase-4.md`: exit 0, 0 errors.
