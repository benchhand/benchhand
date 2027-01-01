<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Phase 5: prove it is safe, then cut over, release candidate 11

Status: **waiting for the owner.** M5's own checks pass together from installed wheels, and the cut-over leaves a real v8 record working. The M5 gate, `gate-m5`, is owed: it fails as "not run" until the owner runs the journey (see [The owed owner scenario](#the-owed-owner-scenario)). Nothing here is recorded as passing that didn't pass.

Written 2027-01-01 against `main` at `46b5cadfa` (#1750), plus the branch of bead `bhn-dvcjf.8` (M5.R). The two gate runs and the first acceptance runs were on `3c761700b` (#1747). After the re-cut onto `46b5cadfa`, which adds #1748, #1749 and #1750, the acceptance, the cut-over probes, `task contracts-check` and the gate's tests ran again; see [How it was verified](#how-it-was-verified).

Verdict: M5 of design-v8.7 §14, "Prove it is safe, then cut over", is built, but for slice (a) of M5.7, which stays deferred (`bhn-giggm`). From installed wheels, an agent starts from an empty folder and a brief. It ends in two releases that a recipient with no benchhand opens: `sheet-bracket`, and `lamp-fdm-full`, the lamp with its assembly steps, both reference sheets and its FreeCAD document. A backup made by §1's rule and restored into a clean folder passes `benchhand verify`. The old layout, its storage, the old gate flow and YAML are gone from the shipped packages.

## What M5 built

Each item names its bead and pull request. Each bead's own summary, where it has one, is `docs/phases/m5-*.md`.

- **M5.1** (#1029, `bhn-dvcjf.1`): drafts with retention, and the autosaver. The server doesn't start the autosaver yet (`bhn-sixao`).
- **M5.2** (#1465, `bhn-dvcjf.2`): GC ownership. The core's `collect` sweeps `<C>/large/` and keeps the live-job pins of every worktree. No command calls it yet (`bhn-4u4ii`).
- **M5.3** (#1504, `bhn-dvcjf.3`): `version.delete` with tombstones that open settles ref by ref, and `release.withdraw`.
- **M5.4** (#1088, `bhn-dvcjf.4`): two worktrees and two projects in one repository.
- **M5.5** (#1513, `bhn-dvcjf.5`): fault injection for release, delete and GC, with a typed `published`.
- **M5.6** (#1519, #1523 and #1747, `bhn-dvcjf.6`): the installed-wheel journey on `sheet-bracket` and `lamp-fdm-full`, the backup tests, the backup and large-file guide, and the owed `gate-m5`. #1747 is the re-cut of #1742.
- **M5.7** (`bhn-dvcjf.7`): the deletions, one slice per old path.
  - (b) the old tools and (c) `recheck/`: #1558.
  - (d) `record/migrate/`: #1583.
  - (e) the old gate flow, `record/evidence/`, `record/impact/` and `record/selection/`: #1620, with its P2 fixes in #1632.
  - (f) the record store and old storage: f1 #1636, f2 #1657 (`bhn-dvcjf.7.1`), f3 #1672 (`bhn-dvcjf.7.2`).
  - (g) YAML and PyYAML out of the shipped packages, with `flags.json` and the guide on `flow.toml`: #1740.
  - (h) the 12 dead contracts, under decision D23: #1744. #1750 (`bhn-p1tp1`) settled the slice's inventory entry: it removed `record/seal-intent` and `record/evidence-assessment` too, and kept 9 modules, each with its reason.
  - (a) the provenance stamp: deferred, as `bhn-giggm`. Six kept consumers still use it.
- **M5.9** (#1186, `bhn-dvcjf.9`): `benchhand install --harness <host>`.
- **M5.10** (#1407, `bhn-dvcjf.10`): `benchhand serve`, the loopback preview host.
- **The stubs no slice removes** (#1201, `bhn-dvcjf.11`).
- **The MCP session** (#1203, `bhn-5c5i7` and `bhn-q4i2r`): the session bound from client roots, and shutdown within one exit deadline.
- **The binding snapshot** (#1676, `bhn-8c6eo`): a project bound after start publishes the limits that its cross-check had ignored. Its `RequestBudget` swap moved past 0.3.0 under D21.
- **M5.R** (this branch, `bhn-dvcjf.8`):
  - `acceptance-rc11`, rc.11's acceptance command, with its trusted argv in `tools/release/release_gate/gate.py`;
  - rc.11's `summary` and `acceptance` in `tools/release/release-gate.toml`;
  - a time limit on the journey's cases, so that a run that keeps pytest-timeout's limit can finish the lamp's builds;
  - this file.

## The M5 gate's release candidate

| | |
|---|---|
| Candidate | rc.11, `rc/v0.3.0-rc.11`, cut bead `bhn-bn3w.11` |
| Summary | this file, `docs/phases/phase-5.md` |
| Acceptance command | `uv run --locked pytest -m rc11 -p no:cacheprovider --refuse-skips` (`acceptance-rc11`) |
| Owner scenario | `env BENCHHAND_M5_OWNER_RUN=<backup of the owner's journey repository> uv run --locked pytest -m m5_gate -p no:cacheprovider` (`gate-m5`), which runs `tests/test_gate_m5.py` |

`acceptance-rc11` runs two modules:

- `tests/test_acceptance_journey.py`, M5.6's journey from the release tooling's wheels, installed outside the checkout. It ends in the `sheet-bracket` and `lamp-fdm-full` releases, opens each as §10's recipient, and restores a backup of each by §1's rule into a clean folder, where the installed `benchhand verify` passes.
- `packages/benchhand-core/tests/release/test_backup.py`, the backup cases: a released large output and a recovered file, a backup that left out the large files, and a restore killed at a named step.

`--refuse-skips` fails the run when a selected case skips. So a host without the FreeCAD that the lamp's document needs, or without a Chrome for the viewer, fails the item, and never passes it with a case left out.

`acceptance-rc11` installs every wheel, as `acceptance-rc12` does, so it is a candidate command (`CANDIDATE_COMMANDS`). Only a gate whose tag covers rc.11 runs it: rc.11's, rc.12's and the stable one. A pull request's run without a tag leaves it out. Each case of the journey may take up to an hour, the lamp's builds included. pytest-timeout's default of two minutes would end the first one.

## What the gate ran

### M5's acceptance checks together

The branch's wheels ran M5's checks together, the way M4.R did. The wheels were built and installed outside the checkout on Linux arm64, with the managed FreeCAD 1.1.4 and a Chrome for Testing:

- **The journey and the backup** (`acceptance-rc11`), run twice: 15 passed each time, with no skip and no failure. That is 11 cases of the journey, the lamp's FreeCAD document among them, and 4 of `test_backup.py`. Run 1 took 10 min 33 s.
- **No YAML in the shipped runtime:** no wheel of the candidate names PyYAML in `Requires-Dist`, none has a module that imports `yaml`, and `yaml` isn't importable in the installed venv. The `no-import-yaml-shipped` ast-grep rule passes (`task lint-ast`, 13 rules passed). The contracts wheel still ships 11 CEL environment files, `benchhand_contracts/cel/<scope>.env.yaml`, in cel-go's configuration format. No engine in benchhand reads them (ADR-0020), and the core wheel's test requires them for tools that read that format.
- **The old paths gone:** none of the 90 modules that the `[[deleted]]` entries of M5.7's slices (b) to (h) named, and that #1744 and #1750 removed, is importable in the installed venv. The installed tool registry holds none of the old tools (`version.seal`, `evidence.*`, `recheck.*` or `flow.migrate`). `task import-lint` passes.
- **contracts-check:** `task contracts-check` passes: format, compile, lint, drift, the breaking check, the bump gate against `origin/main` and the self-contained schemas.

These found no seam between M5's beads that this branch had to fix. A read of each M5 bead's entry points against the shipped packages found two more. So there were four gaps, each outside this bead but the last:

- `bhn-p1tp1`: the M5.7h `[[deleted]]` entry named 13 contract modules that still shipped. #1750 settled it before this branch landed.
- `bhn-4u4ii`: M5.2's `collect` has no shipped caller. The installed CLI has no `gc` command and the registry no gc tool, so a user of the wheels can't run a sweep. M5.2's own summary lists it as not built.
- `bhn-sixao`: M5.1's `Autosaver` has no shipped caller either. The server binds a project without starting one, so no 30 s draft runs. A write takes a draft, and prunes the old ones, before it changes a file.
- The journey's cases ran only under `task test-wheel`, which passes `--timeout=0`. Under the gate's argv the first case timed out at pytest-timeout's 120 s. This branch bounds each case at 3,600 s.

### The release gate

`task release-gate -- rc/v0.3.0-rc.11` ran on this branch on 2027-01-01, from the branch's wheels (`BENCHHAND_RC_DIST`), with `BENCHHAND_GATE_TEST` naming a scratch copy of `gate-test`, the managed FreeCAD 1.1.4 and a Chrome for Testing. It took 46 minutes and exited 1. By item:

- **Pass:** the trusted pins, the candidate's configuration (rc.1 to rc.11, each with its summary and acceptance), the stub beads (reported only before stable), the tag ruleset, the owner sign-offs of rc.1 to rc.9, `gate-m1`, `gate-m2` and `gate-m3`, and the inventory check.
- **Pass, the commands:**
  - `acceptance-rc1`, `rc3`, `rc5` and `rc6`;
  - `rc9`, 1 passed in 7 min, and `rc10`, 1 passed in 6 min;
  - `rc11`, 15 passed in 10 min 54 s;
  - the eval smoke, 215 passed.

  Each command's 5 skips are SDK modules skipped at collection. They hold none of the item's own tests, so `--refuse-skips` leaves them out.
- **Retired:** `acceptance-rc2` and `rc4`, as before.
- **Fail, `gate-m5`:** "not run", because the owner's run is owed. This is the expected result until the owner runs it.
- **Fail, `gate-m4`:** at `release.prepare`, on the failed pairs of `bhn-3hgx2` and `bhn-7m48k`, as at rc.10. rc.10 was cut under the owner's exception with this scenario failing (`docs/phases/phase-4.md`). M5 changed neither cause.
- **Fail, the rc.11 beads:** 26 open. Among them are this bead and its epic, `bhn-dvcjf`; the rest are other lanes' beads and molecule steps. The item counts beads that carry both `rc.11` and `release:0.3.0`, so `bhn-giggm`, `bhn-4u4ii` and `bhn-sixao`, which carry only `rc.11`, aren't in it.
- **Fail, the rc.10 sign-off:** the lead's `tools/release/release-evidence.toml` holds no record for rc.10 yet.

`task release-gate-ci -- rc/v0.3.0-rc.11`, the same day from the same wheels: exit 0, in 29 minutes. Every item passed: the trusted pins, the candidate, `acceptance-rc1` to `rc6`, `rc9`, `rc10`, `rc11` (15 passed), the eval smoke and the inventory check. CI's `--commands-only` run has no owner scenario and no bead or sign-off item.

## The real-record check

The lead ran the cut-over against a copy of the owner's private `gate-test` record, a v8 TOML record with no git history of its own. The copy was made in a scratch folder and deleted after the run. The check ran through the installed `benchhand mcp` from this branch's wheels.

- The record opened: `project.open` with `init` made it a project, and the guided `machine.new` created the machine it uses, each with no finding.
- v8 has no separate validate tool: the save checks run at `version.save`. The save of 0.1.0 passed with no finding.
- `model.build` ran as a job and succeeded, with no finding on the job's result, and the build attached at `builds/<version commit>`.
- `version.verify` and the installed `benchhand verify --json` both passed, on the manifest, the machines, the build and the reuse checks.
- Every file of the source record was unchanged after the run.

The record can't exercise a release: `release.prepare` on it fails on open beads that predate M5, `bhn-3hgx2` (the owner's CAD) and `bhn-7m48k` (crush-rib press fits on STEP imports), as `gate-m4` records. So the verify's release tag and zip checks had nothing to check here. They pass on the journey's two releases.

This is a lead-run check. It earns `gate-m5` no credit: only the owner can run that.

## The owed owner scenario

`gate-m5` is the owner's own run of M5.6's journey [C-29, K-7]:

1. From installed wheels, through an agent host, the owner starts from an empty folder and a brief, and ends in the `lamp-fdm-full` and `sheet-bracket` releases.
2. With no benchhand process running, the owner copies that repository by §1's backup rule to a second machine.
3. The lead runs the gate there, naming the copy:

```sh
env BENCHHAND_M5_OWNER_RUN=<backup of the journey repository> uv run --locked pytest -m m5_gate -p no:cacheprovider
```

The full gate runs the same as part of `task release-gate -- rc/v0.3.0-rc.11`. On the copy, copied again so that the owner's folder is never written, each project's installed `benchhand verify --json` must pass every check with its zip present. Then §10's recipient test opens the zip that verify names, and no other. The test prints each verified zip's name and sha256, for the lead to record with the owner's approval. Until then it fails as "not run", and never skips.

## Known gaps

- **`gate-m5` is owed**, as above. Nothing ties the folder `BENCHHAND_M5_OWNER_RUN` names to the owner's run or to a second machine (`docs/phases/m5-6-journey.md`, Known gaps).
- **macOS is report-only** under owner decision D22: it blocks neither a candidate nor the merge queue. Its FreeCAD qualification leg failed at the lamp's prepare with `release.not_built` (`bhn-4x22w`). The fix, PR #1748, bounds the sheet renderer by resident size on macOS and landed during this branch; no macOS leg has run on it here. Under lead decision D25 a dispatched macOS qualification leg that fails doesn't block landing, when the pull request's checks and the Linux legs are green. #1747 was the first to land that way.
- **Contracts removed before 0.3.0 final** under lead decision D23: while every reachable release tag is a prerelease, a released contract may be removed with an archived history page. Slice (h) removed 12 that way. Once a stable tag exists, the old refusal applies.
- **M5.7 slice (a) is deferred** (`bhn-giggm`): the provenance stamp, `middleware/cache.py` and `providers/uses.py` still ship, because six kept consumers use them.
- **No `gc` command** (`bhn-4u4ii`): the sweep is core-only in 0.3.0, so `<C>/large/` and kept job folders only grow.
- **No autosaver in the server** (`bhn-sixao`): a write takes a draft before it changes a file, and nothing takes one on a timer.
- **The FCStd in CI.** The heavy tier's `wheels` job has no FreeCAD, so there the lamp's document is waived and its case skips. `acceptance-rc11` refuses that skip, so the gate needs a FreeCAD host; `freecad-qualification.yml` covers it on a dispatch.

## 0.3.0 as it ships at rc.11

- **Install:** the host wheels with `pip` or `uv`. The providers build their own environments from their locks, with each pinned wheel from PyPI or `BENCHHAND_WHEELHOUSE`. `benchhand install --harness <host>` registers benchhand with an agent host.
- **Record and versions:** a v8 TOML record, saved as versions with tags, diffed and restored over `benchhand mcp`. A write first drafts the source, and drafts are pruned to the retention limit. A version can be deleted, leaving a tombstone, and a pending release withdrawn. Two projects with their own tag prefixes can share one repository, and two worktrees one project.
- **Build:** `model.build` builds a saved version as a job, with the part cache, the process plugins, the readback, the joint sweeps, static analysis, part sheets and a FreeCAD document where a supported FreeCAD is installed.
- **Release:** prepare, approve with waivers, compose a release tag and a deterministic zip, and verify it. A recipient opens the zip with the standard library alone.
- **Housekeeping:** `benchhand serve` previews a project's kept builds on the loopback. The gc sweep, which keeps what a live job, another worktree or a pending release needs, is in the core with no command (`bhn-4u4ii`).
- **Backup:** copy the repository, its git dir included, while benchhand is closed; the restored copy passes `benchhand verify`. The guide is `site/src/content/docs/guides/backup-and-large-files.md`.
- **Gone:** the old `design/` and `hw/` layouts, which benchhand refuses with `project.old_layout`, the record store and old storage, the old gate flow, `recheck/`, `record/migrate/`, the old tools and YAML in the shipped packages.

## How it was verified

Results of 2027-01-01 on the M5.R branch, on Linux arm64.

- `uv run --locked pytest -m rc11 -p no:cacheprovider --refuse-skips -rA`, from this branch's wheels with FreeCAD and a Chrome, twice: 15 passed each time (10 min 33 s, then 11 min 13 s), and once more inside the full gate.
- After the re-cut onto `46b5cadfa`, from freshly built wheels: the same acceptance, 15 passed in 11 min 20 s, and the cut-over probes over 90 deleted modules, with the same results. `task contracts-check`: exit 0.
- The same selection narrowed to the lamp's FreeCAD document case, with no FreeCAD on the host: the case skipped, and `--refuse-skips` failed the run with exit 1. So `acceptance-rc11` can't pass on a host that leaves the FCStd out.
- Before the time limit, the first gate-argv run of the journey errored on 5 cases at pytest-timeout's 120 s.
- The cut-over probes ran in the candidate's installed venv: each wheel's `METADATA` and modules, `importlib.util.find_spec` for each of the 90 deleted modules, and the installed tool registry. `task contracts-check`, `task lint-ast` and `task import-lint`: each exit 0.
- The real-record check: a scratch script, not committed, driving the installed `benchhand mcp` and `benchhand verify --json`.
- `tests/test_release_gate.py` and `tests/test_rc_m5.py`: 143 passed, 3 runs. The two new gate tests and the two changed ones fail on `origin/main`. `tests/test_gate_m5.py` with `-m m5_gate` and no owner's run: 1 failed, "not run".
- `uv run --locked pyright`: 0 errors. `mise x -- task hooks`: exit 0.
- `uvx slopvac lint docs/phases/phase-5.md`: exit 0, 0 errors.
