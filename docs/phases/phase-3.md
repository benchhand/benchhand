# Phase 3: build a saved version, release candidate 9

Status: awaiting the owner's sign-off of rc.9. The lead's M3 gate run on `gate-test`, from installed wheels, passes (see [The M3 gate](#the-m3-gate)). The macOS run is pending: this host is Linux, and the lead dispatches `macos.yml`.

Written 2026-12-26 against `main` at `b79d29cfc` (#1403) plus the branch of bead `bhn-ni4ib.27` (M3.R).

Verdict: M3 of design-v8.7 §14, "Build a saved version", is built for modelled parts when M3.R merges. Through an installed `benchhand mcp`, with `kernel-tools` on, an agent does each of these:

- saves a version and builds it with `model.build`, as a job it follows with `jobs.status` and `jobs.result`;
- gets the job directory: the receipt, `checks.json`, the part STEPs, the product and scene trees, the print files with `print/hints.json`, the viewer and the report;
- gets one result for each expected pair: the FDM plugin's checks, the print-file readback, the joint sweep of each side of each joint, and the static analysis of each load case;
- builds a later version from the part cache: a part whose key's inputs didn't change is reused with its stored bytes, and a part whose inputs changed misses and is built again.

`rc9`, M3.R's smoke test, proves it from the release tooling's wheels installed into a clean venv, on a copy of `lamp-fdm-fea`, on Linux arm64. On a copy of `gate-test`, the owner's record, the first build is refused, because none of its parts has a model (see [The M3 gate](#the-m3-gate)).

## What M3 built

Each item names its bead and pull request.

- **M3.1** (#1130): the job directory, with its owner, the materialised source, the staged inputs and their `[inputs]` bindings, and TOML-authoritative parameters. **M3.1b** (#1295, #1309, `bhn-3su0c`): the `model.*` tools read a saved version from its build's job directory, and coverage is checked on the verified receipt.
- **M3.2** (#932): the expected set, result matching and the planned core outputs.
- **M3.3a** (#933): the product and scene trees, with instance paths, roles and the BOM. **M3.3b** (#963): overlap components in the kernel's interference, and declared-fit localisation.
- **M3.4** (#955): the kernel's `wall_thickness` operation.
- **M3.5** (#944): the process plugin contract, its registry, the required outputs and the `fdm.*` expansion.
- **M3.6** (#979): the FDM plugin, with its checks, print files, hints rows and BOM columns.
- **M3.7** (#1137, #1166, #1171, #1184, #1225, #1270): the jobs journal on `.benchhand/jobs.sqlite`, and the build of a saved version through a job with its receipt and `checks.json`. It also brought the `jobs.*` tools and the product and scene trees in a build. The viewer, the report, and the FDM plugin's checks and print files are in the build too, with lamp-fdm built from installed wheels (M3.7e). Follow-ups:
  - an integer kernel parameter stays an integer (#1189, `bhn-ni4ib.43`, `bhn-ni4ib.45`);
  - LMP-0004's witness on its torus face (#1176, `bhn-ni4ib.44`);
  - a busy `model.build` start is refused (#1377, `bhn-0yt90`);
  - the build judges `benchhand.toml`, `requirements.toml` and `flow.toml` from the saved bytes (#1384, `bhn-3990o`), and the model, `lib/`, the assembly and the part list too (#1391, `bhn-zr467`);
  - a part over a budget of source files, bytes or a worker frame is refused (#1400, `bhn-unu8x`).
- **M3.7f** (#986): `features.json`, its contract and its producer.
- **M3.8** (#1190, #1213): the advisory flow engine, `flow.advance` and `flow.loop_back`, and the newest version's credited build in the flow conditions.
- **M3.9** (#1178, #1206): the part-cache key document, store, lookup and verification, and the reuse of verified entries in a build job with the receipt's part rows and their binding. A provider's runtime is keyed only when its launch is the pinned wheel's entry point (#1385, `bhn-3wzdq`).
- **M3.10** (#1233): part-cache store conflicts, and eviction past five entries per part.
- **M3.11** (#995): the kernel's `joint_sweep` operation.
- **M3.12** (#1048, #1244, #1262, #1266, #1277): the sweep results per side and the report's sweep section, the sweep of the built scene's joints with each side's travel, the real lamp's sweep in about 37 s, the lamp swept on the real kernels from installed wheels, and the setting a sweep past its deadline names.
- **M3.13** (#984, #1027): the analysis record, the solver report and the topology handoff, and `fea.*` expanded per load case.
- **M3.14** (#1079, #1108, `bhn-u9dh5`): the `solver-calculix` provider and its setup steps, with gmsh and ccx taken from the pinned FreeCAD install and `PATH` as the fallback.
- **M3.15** (#1193): `solver/mesh`, with feature ids resolved to faces.
- **M3.16** (#1214): `solver/solve`, the CalculiX deck and its read-back.
- **M3.17** (#1252, #1361, #1403): convergence, and `fea.strength` and `fea.stiffness`. See [The FEA ruling](#the-fea-ruling).
- **M3.18** (#1316): static analysis of the lamp's base plate from installed wheels, `lamp-fdm-fea`.
- **M3.19** (#969): the collision model and joint kinematics in the build123d lock.
- **M3.20** (#1084, #1279, #1312, `bhn-g8glc`): the oriented print export and `fdm.print_readback`, in the build from one build123d export of both print files, with a fillet measured on the B-rep past its reference budget.
- **M3.21** (#1097, #1234): the `topopt-scikit` provider and the core's topology run, with its field and record.
- **M3.22** (#1274): `analysis.topopt` and the remodel loop.
- **M3.23** (#1056): the sheet record and press brakes.
- **M3.24** (#1064, #1117): `sheet-flatmat`'s K model, check block and DXF readback, and the richer unfold input with `benchhand-flatmat` shipped from a release lock.
- **M3.25** (#1217): the sheet process plugin.
- **M3.R** (this branch, `bhn-ni4ib.27`):
  - `tests/_rc_m3.py`, M3's flow through the installed server, which `rc9` runs on `lamp-fdm-fea` and `gate-m3` on `gate-test`.
  - `tests/test_acceptance_rc9.py`, rc.9's acceptance (`rc9`), and `tests/test_gate_m3.py`, the M3 gate (`m3_gate`).
  - `tests/_rc_candidate.py`: the release candidate the release tooling builds, and its user, moved from `tests/test_release_providers.py` so the M3 flow shares them.
  - The release-gate entries: rc.9's `summary`, `acceptance`, `owner_scenario` and cut bead, the `acceptance-rc9` command and the `gate-m3` scenario, each with its trusted argv in `tools/release/release_gate/gate.py`. The later candidates' cut beads are corrected (see [The M3 gate's release candidate](#the-m3-gates-release-candidate)).
  - `.github/workflows/macos.yml` runs `rc9` in a job of its own.
  - Two seams fixed; see [Seams found](#seams-found).

## The FEA ruling

The owner chose option (a) for bead `bhn-1n1pz` (#1403): FEA reports regional strength only. The solver reads the stress only outside the exclusion zones round the held and loaded faces, and a stress raiser inside a zone can govern unseen. No nominal section check over the zones can be proven conservative in general, so:

- `fea.strength` is never `pass`. An eligible stress gives `unknown` with `fea.strength_regional` and no `measured`; the report holds the factor as `regional_safety_factor`.
- A regional exceedance is a `fail`, with the regional factor measured: a region that fails proves the part fails.
- An ineligible stress gives `fea.strength_ineligible`, as before.
- The infill suggestion no longer follows from FEA.

`rc9` asserts that `fea.strength` is never `pass`, and that an `unknown` one names `fea.solver_missing`, `fea.not_converged`, `fea.strength_regional` or `fea.strength_ineligible`. On a host with gmsh and ccx, both results must be evidence of their outcome (`tests/_fea_evidence.py`).

## Seams found

The smoke found three seams between M3's beads, each fixed here in the smallest change. The first two meant that the part cache never reused a part on an installed release.

- **The preflight keyed an installed kernel from its shipped lock.** Each kernel provider ships in the `benchhand-kernel` wheel, and its lock pins benchhand's own distributions at the placeholder sha256 (bhn-qhi2r). On an installed host, a launch fills those pins from the release's wheelhouse (`_installed_locked` in `providers/host.py`). The preflight, which gives a build each provider's environment key before it runs (`ProviderHost.preflight`), resolved the lock as it ships. `kernel.keys.runtime_of` gives no key for a placeholder pin, so every installed build reported `kernel.reuse_unkeyed` for both kernels and stored and reused nothing. Now the preflight resolves the lock the launch builds from: `EnvironmentWarmer.resolve` takes a `fill`, and the host passes `_filled_request`, which fills the pins from the wheelhouse. That reads and hashes the wheelhouse's files and builds nothing, as the preflight requires (FR-030). A checkout's workspace wheels are still built only by a warm-up or a launch, so a checkout's answer keeps the placeholder and keys nothing. The regressions are in `packages/benchhand-core/tests/api/test_build_lock_host.py`:
  - an installed kernel, launched as `python -m benchhand_kernel` from a wheelhouse wheel, reuses in a second build every part the first built;
  - the preflight key is the launched environment's, and the answer pins the wheelhouse's wheel, never the placeholder. This replaces the test that pinned the old answer, the placeholder lock's key, as one no build binds to.

  Both fail on `main`.
- **A build that reused some parts and built others failed on the real host.** The build published each reused part's files into its kernel stage's folder, then sent the stage for the parts that missed with that folder as the provider's `outDir`. The provider host refuses a result whose `outDir` holds a file it doesn't list (`providers/artifacts.py`), so every part built beside a reused one failed with `infra.provider.output_invalid`. The fake kernel of the core's tests doesn't check `outDir`, so no test saw it. Now the build verifies each hit and plans where its files go before the stage (`reuse.placement`), sends the stage, and publishes the hits after it (`reuse.publish`, `_publish_hit` in `kernel/build_job.py`). A hit whose request names no destination still misses and is built. The fake kernel of `packages/benchhand-core/tests/kernel/test_build_reuse.py` now checks `outDir` as the host does, and 26 of that file's 60 cases fail on `main` with it.
- **A project with no load case read its FEA checks as not run** (bead `bhn-ni4ib.27`). Design-v8.7 §2 expands `fea.*` per load case, so a project none of whose made parts declares a `[[load_case]]` has nothing to analyse. A flow list that names `fea.*` still added each check on the project, and a build with the solver configured then recorded both as `unknown` with `check.not_run`, the reason for a check that should have run. Now the check registry declares that pair inapplicable with `fea.no_load_case`, the way it declares a fixed joint's `joint_sweep` with `joint.fixed`, so it reads `not_applicable`, is never dispatched, and needs no waiver (`checks/expected.py`). A project with a load case is unchanged. The regression is in `packages/benchhand-core/tests/checks/test_expected.py` and fails on `main`. `_check_analysis` in `tests/_rc_m3.py` asserts that outcome for a project with no load case, which is what `gate-m3` found on `gate-test` once STEP parts built.

The smoke found more, each too big for this branch, filed and listed in [Known gaps](#known-gaps): STEP-only projects don't build (`bhn-jathi`), a reused part gets no process checks (`bhn-lykus`), a server bound by `project.open` never warms, so it reuses nothing (`bhn-qmn20`), `kernel-tools` ships off (`bhn-ir1q2`), four checks give no result in a build (`bhn-isgpj`), and LMP-0001 fails `fdm.min_feature` (`bhn-11xo2`).

## The M3 gate's release candidate

| | |
|---|---|
| Candidate | rc.9, `rc/v0.3.0-rc.9`, cut bead `bhn-2hx1` |
| Summary | this file, `docs/phases/phase-3.md` |
| Acceptance command | `uv run --locked pytest -m rc9 -p no:cacheprovider` (`acceptance-rc9`), which runs `tests/test_acceptance_rc9.py` |
| Owner scenario | `env BENCHHAND_GATE_TEST=<gate-test folder> uv run --locked pytest -m m3_gate -p no:cacheprovider` (`gate-m3`), which runs `tests/test_gate_m3.py`; see [The M3 gate](#the-m3-gate) |

`tools/release/release-gate.toml` holds all four, each with its trusted argv in `tools/release/release_gate/gate.py` (C-32). Only the full gate, `task release-gate -- rc/v0.3.0-rc.9`, runs the scenario. CI's `--commands-only` run doesn't, because CI never has the record.

rc.9's cut on `main` was `bhn-vbr7`, the closed cut bead of rc.7. It is now `bhn-2hx1`, "Cut 0.3.0-rc.9". The later candidates' cut beads were wrong too: rc.10 named `bhn-fq6s`, rc.8's closed cut, rc.11 named `bhn-2hx1`, and rc.12 named `bhn-bn3w.3`, the eval round. On the lead's ruling, rc.10 is M4, rc.11 M5, rc.12 M6 and rc.13 the first eval and fuzz round. M3.R filed "Cut 0.3.0-rc.10" (`bhn-bn3w.10`), "Cut 0.3.0-rc.11" (`bhn-bn3w.11`) and "Cut 0.3.0-rc.12" (`bhn-bn3w.12`) under `bhn-bn3w`, and rc.13's candidate names `bhn-bn3w.3`. `bhn-bn3w.3`'s title still says rc.10 and its label rc.13; the lead fixes them. `docs/release/candidates.md` matches, and `tests/test_release_gate.py` now refuses two candidates that share a cut bead.

`rc9` isn't a `wheel` test: it builds every provider environment and three lamp builds, which outlast the wheels job, so the default run and `task test-wheel` leave it out. The release gate runs it, and `macos.yml` runs it in a job of its own.

### What `rc9` runs

The release tooling's candidate (`tests/_rc_candidate.py`): with `BENCHHAND_RC_DIST` the release's own wheels, else a copy of the checkout stamped at `0.3.0rc1` and built as `release-candidate.yml` builds it, with each provider folder's own wheel and the `SHA256SUMS`. A `BENCHHAND_RC_DIST` folder with no `SHA256SUMS` of its own is copied with one written over its files, so a local run over downloaded wheels works; the release's own is used as it is. The host wheels go into a fresh venv outside the checkout. The user has fresh uv and benchhand caches, a home of their own, and the wheel folder as `BENCHHAND_WHEELHOUSE`. The installed copy's `flags.yaml` gets `kernel-tools` on, as the providers' wheel tests do, since the shipped one leaves `model.build` off (`bhn-ir1q2`). Each step is asserted on its payload, finding codes and files, never its prose.

1. A server started outside the copy: `tools/list` holds `model.build` and the `jobs.*` tools. `project.open` with `init` binds it, and the guided `machine.new` creates `h2d` from the examples its refusal lists.
2. A server started as `benchhand mcp --project <copy>`, as an agent host registers it, so its start warm-up gives the provider host the inputs its preflight resolves the part keys from. `flow.guide`; `version.save` saves 0.1.0; `model.build` of 0.1.0 runs as a job, followed with `jobs.status` to its end, and `jobs.result` gives its payload: the job, the version and its commit, `assembly: built` and every part `built`. Then `flow.guide` again.
3. The job directory `.benchhand/tmp/job-<id>/`. `receipt.json` passes `store/receipt` and `checks.json` `store/checks`. The receipt names the job, the project, the version's commit and the sha256 of `checks.json`. Its expected pairs are the results' pairs, in order, one result each. Each output row's file holds the sha256 and size it lists. The smoke requires, on its own account and whatever `outputs_present` says, each made part's `step/<PN>.step`, each FDM part's 3MF and STL, `print/hints.json`, `step/product.step`, the scene's STEP and GLB, `viewer/index.html`, `viewer/product.glb`, the four `report/` files and `env/lock.txt`, each listed with bytes. `outputs_present` passes as well. `cad.document` isn't `pass`.
4. The checks of each build:
   - each built FDM part's `fdm.print_readback`: `pass` with lib3mf. Linux arm64, which has no official lib3mf wheel, reads the files with the `py-lib3mf` that build123d installs there, the same binding over the same library (bhn-g0han; until then it was `unknown` with `readback.oracle_missing`). A reused part's `fdm.*` results have the status and reason of the build that stored it (`bhn-lykus`);
   - the joint sweep: j-003's two sides each `pass` with 45 deg of travel, and the fixed j-007, j-008 and j-009 `not_applicable`;
   - the static analysis of `LMP-0001/head`: `fea.strength` never `pass`. With no gmsh and ccx on the host, both `fea.*` results are `unknown` with `fea.solver_missing` and no `measured`. With them, both are evidence of their outcome.
5. The part cache. An edit of `spec.md` of the user's own, which no part key reads, then `version.save` of 0.1.1 and its build: every keyed part is `reused`, with 0.1.0's key and its entry, and each made part's STEP has 0.1.0's bytes. In this build and in 0.1.2's, every output 0.1.0 listed for a reused part comes back with 0.1.0's sha256 and size and the entry as its producer. Then `record.edit` of LMP-0004's `shade_wall`, 2.4 to 2.5 mm, `version.save` of 0.1.2 and its build: LMP-0004 is `built` under another key, and every other keyed part is `reused`. No build reports `kernel.reuse_unkeyed`. A part with a load case has no key on a host without the solver, whose tools' probe keys its solves, so without gmsh and ccx LMP-0001 is built in every build.
6. End of input ends each server with exit status 0.

A provider this host lacks gives its documented outcome, never a skip: gmsh and ccx, which come from a FreeCAD install or `PATH`. The offscreen renderer, M6.8a's PyVista trial of the von Mises picture, isn't called by a build, so a build has nothing of it to assert. FreeCAD's document is M4's (`cad.document`): every build reports `build.document_refused`, because a copy saved at its repository's root records no name for its document.

## The M3 gate

The M3 gate runs from the release tooling's wheels on `gate-test`, the same private record as the M1 and M2 gates: a TOML copy of 4 parts of the owner's test project. `gate-mount` isn't named yet (O5), so it stays "not run".

The lead runs the gate from the rc.9 wheels, naming the record's folder in `BENCHHAND_GATE_TEST`:

```
env BENCHHAND_GATE_TEST=<gate-test folder> BENCHHAND_RC_DIST=<rc.9 dist> uv run --locked pytest -m m3_gate -p no:cacheprovider
```

or, with every other item of the gate, `env BENCHHAND_GATE_TEST=<gate-test folder> task release-gate -- rc/v0.3.0-rc.9`. `tests/test_gate_m3.py` takes the folder through the M1 gate's checks, and runs `rc9`'s flow on a copy of it. The record itself is never written: the test compares every file's digest after. The input it changes for the cache miss is the first number in the first made FDM part's `[parameters]`, else a `note` in that part's `[hints.fdm]`, which the part key reads. Without `BENCHHAND_GATE_TEST` the test fails as "not run", so only a run on the real record gives the gate credit.

**It passes.** `gate-test`'s four parts are STEP imports with no `model`. `model.build` builds them since `bhn-jathi` (#1421): each STEP is checked against its saved digest, written back and measured by the kernel, and placed in the trees. The record declares no `[[load_case]]`, so each `fea.*` in the flow list is `not_applicable` on `project` with `fea.no_load_case`, as design-v8.7 §2 expands `fea.*` once per load case. The lead ran it on 2026-12-26 from the release tooling's wheels, and it exited 0.

### Owner scenario in Claude Code

From the rc.9 wheels, the owner adds `benchhand mcp` to Claude Code and works on a copy of a record in it. The shipped wheels leave `model.build` off (`bhn-ir1q2`), so step 2 turns it on in the venv's copy of `flags.json`, and until `bhn-jathi` lands, the record must hold a modelled part, such as a copy of `lamp-fdm`.

1. Install the candidate's host wheels into a fresh venv outside any checkout, as `docs/release/candidates.md` describes, and set `BENCHHAND_WHEELHOUSE` to the downloaded wheel folder.
2. In `<venv>/lib/python3.*/site-packages/benchhand/flags.json`, set `kernel-tools`' `defaultVariant` to `"on"`. (Since 0.3.0 the file is flagd JSON, and a wheel upgrade resets it to the shipped defaults.)
3. Copy the record: `cp -R <record folder> <copy>`.
4. Add the server: `claude mcp add benchhand -- <venv>/bin/benchhand mcp --project <copy>`.
5. In `<copy>`, start `claude` and ask: "Save this benchhand project as a version and build it. Tell me what the checks found. Then change one part, save and build again, and tell me which parts were reused."
6. Pass: the agent creates the machine through `machine.new` after asking for its fields, saves 0.1.0, builds it with `model.build` and follows the job to its end, and reports the results from `checks.json` or `jobs.result`. After the change it saves 0.1.1, builds it, and names the changed part as built and the others as reused.

### The lead's gate run

Left for the lead: the run of `m3_gate` on `gate-test` from the rc.9 wheels, once `bhn-jathi` lands.

## Claude Code transcript

Left for the lead.

## What was left out and why

- **The limits re-measure.** `bhn-3muc.1` re-measures every tunable limit against real records. It still needs a host with FreeCAD and network, which this lane didn't have, so its numbers aren't in this candidate.
- **FreeCAD on this host.** No FreeCAD, gmsh or ccx is installed here, so the static analysis ran only to `fea.solver_missing`. M3.18's real-tool cases run in `freecad-qualification.yml` (#1316).
- **macOS.** `macos.yml`'s new `rc9` job hasn't run. The lead dispatches it, and records its result here.
- **Attach, the report's requirement verdicts and `release.prepare`** stay in M4, as design-v8.7 §14 has it. A build already attaches (#1386, M4.3), so `jobs.result` names its ref, but `rc9` asserts nothing of it.

## Known gaps

From this gate's run:

- **A STEP-only project doesn't build** (`bhn-jathi`, P1). See [The M3 gate](#the-m3-gate).
- **A reused part gets no process checks** (`bhn-lykus`, P1). Once LMP-0004 is reused, its `fdm.fits_build_volume`, `fdm.material_supported`, `fdm.temperatures`, `fdm.min_feature`, `fdm.nozzle_layer` and `fdm.print_readback` read `unknown` with `check.not_run`. #1270 named it; #1338 brought the reused print files into the build, but not the checks. Nothing is falsely credited, but a build from the cache holds less evidence than the first.
- **A server bound by `project.open` reuses nothing** (`bhn-qmn20`, P1). Its provider host is made at the open, and nothing starts its warm-up, so its preflight has no inputs and every build reports `kernel.reuse_unkeyed`. A server started with `--project` warms at start (`serve._warm`). `rc9` builds through a server started with `--project`.
- **`kernel-tools` ships off** (`bhn-ir1q2`, P1). The installed server lists no `model.*` tool until the flag is turned on in the venv. Turning it on changes the `mcp` view that rc.5's and rc.6's flows compare against, and makes an open start a build of each saved version.
- **`readback`, `mass_target`, `features_present` and `no_interference` give no result in a build** (`bhn-isgpj`). The first two read `unknown` with `check.not_run`, the last two with `check.not_built`. `docs/phases/m3-9-part-reuse.md` named the first two.
- **LMP-0001 fails `fdm.min_feature`** at a sampled 0.0497811 mm wall in every build (`bhn-11xo2`), a sliver of the engraving or a fillet, or a sampling artefact.
- **A part with a load case is built again on a host without the solver.** Its key holds the solver's tools' key, from the probe of gmsh and ccx, so with neither it has no key and is never stored. That is by design (§9, the `solver` key), but it costs a rebuild of the part's geometry each time.
- **Every build reports `build.document_refused`**: a copy saved at its repository's root records no name for its FreeCAD document, so a build makes none. The document is M4's (M4.18).

From the beads' pull requests, the gaps that still stand:

- **Job directory and model tools** (#1130, #1295): `expectedSolids` is 1, as v8's `part.toml` declares no components. The model tools' wheel acceptance on a saved `lamp-fdm` isn't run, so `storage/` can't go yet (M5.7f). The receipt lists no per-part GLB. A finished job folder isn't swept: it is the only copy of its build until attach. A version with several builds reads the newest of the latest 64 job directories.
- **Expected set and process plugins** (#932, #944, #979): a result for no expected pair is returned apart as `unexpected`, with no finding. `fdm.enclosure` passes for a material that needs no enclosure where the design says `not_applicable`. A rotation that isn't a quarter turn gives only an upper bound for the extent, so a part over the build volume by it is `unknown` with `orientation.unexact`. Built-in material ranges are vendors' typical figures.
- **Interference and wall thickness** (#955, #963, #969): the adversarial `wall_thickness` shape is an open shell; sampling density is fixed. A rotated occurrence's component box is axis-aligned, so it can fail a component that fits, never pass one that doesn't. No containment test clears a pair whose meshes are apart.
- **Build job** (#1166, #1171, #1225, #1270, #1384, #1391, #1400): only the assembly model is exported, and the assemble stage runs on the parent's thread (spec 016 FR-058). The documents need a credited assembly. Only the FDM plugin runs: sheet parts keep `process.unsupported`. `recipe.runtime.processes`, the plugins' BOM columns and their report sections aren't written. The assembly files are bound by a read before and after the record, not one read. A model that reads a file outside its part folder and `lib/`, other than through `[build.inputs]`, still reads it by path. The kernel budget is read from the registry's defaults, so a user's `[kernel]` override isn't applied yet (`STUB(bhn-ut5o)`).
- **Part cache** (#1178, #1206, #1233, #1385): the material is keyed as its whole `materials.toml` entry, which can cause a needless rebuild, never a wrong hit. A `lib/` change misses every part. No `<C>/large/` and no `benchhand gc` command exist yet. A third-party kernel that launches through a console script or with arguments is unkeyed and builds every part again.
- **Flow** (#1190, #1213): the project's own `[rules.<name>]` lists aren't read into `rules.outputs`, and `flow.guide` doesn't give the start questions at the first stage. `flow.advance` keeps no stored result. Builds are read from the job directories and the journal, not from `<P>/builds/<version-oid>`, until M4.3's attach is read there.
- **Sweep** (#995, #1244, #1262, #1266, #1277): a touch at exactly the stop reads `measured` one sample short. The requirement verdicts are `requirements_met`'s, M4.5. OCCT's thread pool takes one thread per core, so concurrent sweeps compete.
- **Static analysis** (#1193, #1214, #1252, #1316, #1361, #1403): `features.json` isn't bound to its STEP's revision. The real-tool cases ran on Linux aarch64 only; `freecad-qualification.yml` runs the other legs. On w2 the lamp's case is `unknown` with `fea.not_converged`: the peak stress keeps rising as the mesh resolves small fillets, so REQ-102 has no measured factor. `fea-bracket-sharp` isn't built. The infill suggestion code is unreachable from FEA now. `probe` stays `unknown`.
- **Print readback** (#1279, #1312, #1383, #1446, bhn-l0vrv): whether a fillet fixture reads `pass` or `unknown` depends on the sampled points and the host's mesher; none reads `fail`. The readback samples, so its pass is worth something only where the export's own mesh, which a correct file holds, lies within the reach of the shell at every point, both ways. `print_bound` shows that with a second-order bound on each face's own triangulation, for planes, cylinders, cones, spheres without poles, tori, linear extrusions, B-spline surfaces and surfaces of revolution. A B-spline's bounds come from its control net, rational or not; a revolution's come from its profile, a line, a circle, an ellipse or a B-spline. A shell with any other face, such as an offset surface or a B-spline that isn't C1, or one the bound can't clear, is `unknown` with `readback.not_compared`, never a pass. So is every shell of a part whose bound could take more than 2,000,000 points from OCCT. At the fixture's 2.4 mm wall the rim torus's export mesh lies 0.170 mm from it, past the 0.155 mm reach, so LMP-0004 reads `unknown` with `readback.not_compared` there. At the 3.0 mm wall that the rc9 smoke's build C sets, every face of it is held, and its readback passes wherever lib3mf is installed. LMP-0001, whose engraving is linear extrusions, passes. A build of CadQuery parts starts the build123d environment for the print export, even with no joint to sweep. The support map relies on `BRepMesh` being deterministic.
- **Topology** (#1097, #1234, #1274): the remodel wasn't traced from a field made on the real tools. `analysis/topopt` isn't in `OwnToolJobKind`. A build made before `store/receipt` 0.3.1 lists no features document, so a run refuses it.
- **Sheet** (#1056, #1064, #1117, #1217): a source `date` is matched only by a pattern. `bed_length_mm` isn't judged. The BOM's press brake is its tools and force, without the machine's id. A build doesn't run the sheet plugin (see Build job).

## How it was verified

Results of 2026-12-26 on the M3.R branch, on Linux arm64 (no FreeCAD, gmsh, ccx or lib3mf on the host).

- `uv run --locked pytest -m rc9 -p no:cacheprovider`, the gate's argv, with the candidate stamped and built from the branch: 1 passed, exit 0, in 7 min 57 s. On this host lib3mf, gmsh and ccx are missing, so the readback and the static analysis gave their documented `unknown`s.
- `env BENCHHAND_GATE_TEST=<a copy of gate-test> uv run --locked pytest -m m3_gate -p no:cacheprovider`: 1 failed, at the first build, with `build.request_invalid` (`bhn-jathi`). The source folder's digests were the same after.
- The seams' regressions fail on `main` and pass here: `test_build_lock_host.py`'s two new cases (on `main` the reuse case fails with `kernel.reuse_unkeyed` for both kernels), and 26 of the 60 cases of `test_build_reuse.py` with its fake kernel checking `outDir` as the host does.
- Before the fixes, the same flow from the candidate's wheels gave `kernel.reuse_unkeyed` for both kernels in every build and reused nothing; with the preflight fixed and the placement not, the 0.1.1 build failed LMP-0001 with `infra.provider.output_invalid`, "outDir holds files the result doesn't list".
- `tests/test_release_providers.py`, whose candidate helpers moved to `tests/_rc_candidate.py`, with `--timeout=0 -m wheel` on its four non-FEA lamp and release cases (the supplied wheels, the stale kernel pin, the unpatched lamp build and the lamp's sweep): 4 passed, exit 0.
- `packages/benchhand/tests`, `packages/benchhand-core/tests/kernel`, `api` and `providers`, and the release, workflow, inventory and Taskfile tests: 4025 passed, 9 skipped, 1 xfailed, exit 0.
- `uv run --locked pyright`: 0 errors.
- `tests/test_gate_m2.py`, whose record digests moved to `tests/_rc_mcp.py`, on a copy of `gate-test`: 1 passed, exit 0.
- `task hooks`: exit 0.
- `task check`: every recipe passed but `test`, which had 11 failures of 25,142 while the host's load stood near 98 on 64 cores: seven in `test_debug_call_parity.py`, two in `test_server_lifecycle.py`, and two of `test_server_build.py`'s open-build cases. The same 11 run again on their own: 11 passed. `test-wheel`, `test-fuzz` and the provider recipes passed.
- The slopvac prose lint didn't run: its mise shim has no version set on this host.
