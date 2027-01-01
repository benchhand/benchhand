# Phase 6: see it, draw it fully, print it right, analyse further, release candidate 12

Status: **waiting for the owner (step 4), with `gate-m6` failing.** On `gate-test` the M6 gate fails at step 2 and step 3 on both Linux hosts, for reasons the open beads below name. No check is waived to hide them, and nothing here is recorded as passing that didn't pass. See [The result on gate-test](#the-result-on-gate-test).

- **Step 1, serve and the companion: passes** on Linux arm64 and Linux x86-64.
- **Step 2, the build: fails.** The tool reach passes and the FEA picture is in the build. The sheet isn't drawn: 17 refusals of the drawing layer, one of them multi-sheet (bhn-ap1t7). Its motion evidence is `lamp-fdm-motion`'s, which the gate accepts (owner decision on O-M6R-1, 2026-12-31).
- **Step 3, the waived release: fails** at `release.prepare`. Four pairs fail, which no waiver can clear: IF-011's press fit, the j-001 sweep, and GHA-0002's ribs under the wall limit, all waiting on bhn-gaqnh and bhn-3hgx2. The unwaived sheet blocks the approval too.
- **macOS arm64: not run.** No macOS host is available here, and owner decision D22 keeps macOS out of the RC gates. The commands are in [macOS run, owed](#macos-run-owed).

The bed layouts, `okh.toml` and `benchhand verify` pass on a waived release of the public `lamp-fdm` from the same wheels, and `motion.hold` gives a measured drift on `lamp-fdm-motion`. The plates, `okh.toml` and verify are evidence for the features on public records, and earn the gate on the owner's record no credit. The motion result is the gate's step 2 motion evidence, by the owner's decision on O-M6R-1. See [The same wheels on the public fixtures](#the-same-wheels-on-the-public-fixtures).

Written 2026-12-31 against `main` at `0c4d0bb92` (#1694), plus the branch of bead `bhn-bn3w.9.26` (M6.R). The scope of 0.3.0 freezes at this gate (design-v8.8-m6): nothing is added after rc.12, and rc.13 takes fixes only.

## What M6 built

Each item names its bead and pull request. Each bead's own summary is `docs/phases/m6-*.md`.

- **M6.1a** (#1491, `bhn-bn3w.9.1`): `serve`'s read API over the v8 record. **M6.1a0** (#1245, `bhn-bn3w.9.31`): its contracts in `contracts/serve/`.
- **M6.1b, M6.1c, M6.1d and M6.10c** (#1514, with the review follow-ups of #1533; `bhn-bn3w.9.2`, `.3`, `.4` and `.29`): the per-version compare, the event source, `serve.start`, `serve.status`, `serve.stop` and `benchhand mcp --serve`, and the `explorations` routes.
- **M6.2a** (#1548, `bhn-bn3w.9.5`): the companion as `serve`'s front page, in the wheel. **M6.2a0** (#1231, `bhn-bn3w.9.32`): the companion in typed TypeScript.
- **M6.2b** (#1580, `bhn-bn3w.9.6`): the workbench: model, timeline, compare and the Changes, Checks, Parts and Files tabs.
- **M6.2c** (#1602, `bhn-bn3w.9.7`): the phase pages and the flow view.
- **M6.2d** (#1617, `bhn-bn3w.9.8`): the phone layout and accessibility.
- **M6.3a** (#1456, `bhn-bn3w.9.9`): viewer roles and the single-part view. **M6.3b** (#1477, `bhn-bn3w.9.10`): joint playback.
- **M6.4a to M6.4d** (#1492, #1509, #1520 and #1687; `bhn-bn3w.9.11` to `.14`): concave fillets and `2x R3`, the axis datum of a turned part, the depth between inclined planes, and each characteristic in its best view.
- **M6.5a to M6.5c** (#1330, #1373 and #1341; `bhn-bn3w.9.15` to `.17`): thin skins by layer count, `fdm.protect_supports`, and the infill suggestion.
- **M6.6a** (#1500, `bhn-bn3w.9.18`): print-bed layouts, `print/plates/`. **M6.6b** (#1499, `bhn-bn3w.9.19`): `okh.toml`.
- **M6.7a** (#1267, `bhn-bn3w.9.20`): the kernel's `tool_reach`. **M6.7b** (#1462, `bhn-bn3w.9.21`): `assembly.tool_reach`, which replaces `access.reach_unknown`.
- **M6.8a** (#1232, `bhn-bn3w.9.22`): the PyVista trial. **M6.8b** (#1415, `bhn-bn3w.9.23`): FEA field images in the build, the report and the zip.
- **M6.9a** (#1261, `bhn-bn3w.9.24`): motion cases and `motion.hold`. **M6.9b** (#1310, `bhn-bn3w.9.25`): the `dynamics-mujoco` provider and the lamp's case.
- **M6.10a** (#1229, `bhn-bn3w.9.27`), **M6.10b** (#1260, `bhn-bn3w.9.28`) and **M6.10d** (#1628, `bhn-bn3w.9.30`): the exploration record, `record.write_exploration` and the Design page's rounds.
- **M6.R** (#1716, `bhn-bn3w.9.26`):
  - `tests/_rc_m6.py`, the M6 gate's flow through the installed server, and `tests/test_gate_m6.py`, the M6 gate (`m6_gate`), on the extended `gate-test` copy;
  - `tests/test_rc_m6.py`, the gate's checks held on synthetic replies, so the false-credit paths review r1 found stay closed without the private record;
  - rc.12's row: summary, acceptance command (`acceptance-rc12`), owner scenario (`gate-m6`), each with its trusted argv in `tools/release/release_gate/gate.py`;
  - two seams fixed in the M4 flow it shares; see [Seams found](#seams-found);
  - the records; see [The records](#the-records).

`bhn-bn3w.9.33` (remove the M6.8a trial's macOS render step) is still open. It isn't an M6 feature and doesn't block the gate.

## The records

- `docs/migration/v8-beads.toml` gains each closed child of `bhn-bn3w.9` by its ledger id, with its pull requests in the title, and M6.R itself. M6.6b stays under its milestone id, and M6.6a's entry gains its PR. The design's own M6 numbers (M6.1 to M6.13) already name v8.7's later themes in that file, so the new beads use ledger ids to avoid the clash.
- The behaviour inventory scopes the test modules of `tests/` and three core folders. M6's in-scope modules now name their beads:
  - `test_serve_compare.py` named `M6.1`, which is v8.7's "Fetch rules" milestone, and now names `bhn-bn3w.9.2`;
  - `test_exploration_write.py` and `test_exploration_write_kills.py` name `bhn-bn3w.9.28`;
  - `test_serve_contracts.py` names `bhn-bn3w.9.31`;
  - `test_acceptance_serve_mcp.py` and `test_rc_mcp.py` name `bhn-bn3w.9.4`;
  - the new `tests/test_gate_m6.py` and `tests/test_rc_m6.py` name `bhn-bn3w.9.26`.
- The reference ports of M6, `test_access.py` and `test_engagement.py` (M6.7b), and the cases of the sheet, FDM, FEA and motion beads live in kernel and core modules outside the inventory's scope. Each bead's summary maps its reference cases, for example the port table of `m6-7b-assembly-tool-reach.md`. `tests/test_behaviour_inventory.py` passes.

## The M6 gate's release candidate

| | |
|---|---|
| Candidate | rc.12, `rc/v0.3.0-rc.12`, cut bead `bhn-bn3w.12` |
| Summary | this file, `docs/phases/phase-6.md` |
| Acceptance command | `uv run --locked pytest -m rc12 -p no:cacheprovider` (`acceptance-rc12`), which runs `tests/test_acceptance_serve_mcp.py`: `serve` started from `benchhand mcp` on a copy of `lamp-fdm` from installed wheels, the companion at `/` and the read API, `serve.stop`, and `benchhand mcp --serve` |
| Owner scenario | `env BENCHHAND_GATE_TEST=<extended gate-test copy> uv run --locked pytest -m m6_gate -p no:cacheprovider` (`gate-m6`), which runs `tests/test_gate_m6.py`; see [The M6 gate](#the-m6-gate) |

`tools/release/release-gate.toml` holds the four. `acceptance-rc12` installs every wheel, so it is a candidate command (`CANDIDATE_COMMANDS`): only a gate whose tag covers rc.12 runs it. A pull request's `--commands-only` run leaves it out. rc.12's tag also covers rc.11, M5's candidate, whose summary and acceptance aren't set yet (M5.R, `bhn-dvcjf.8`, is open), so the gate fails every rc.12 tag until M5.R sets them. `tests/test_release_gate.py` holds the pins, and drives rc.12's committed entries with a stub runner on a configuration whose earlier candidates are set: `acceptance-rc12` runs on rc.12's tag and the stable one only, `gate-m6` runs in full mode only, its failure fails the gate, and an rc.11 left unset fails rc.12's tag.

The acceptance command covers M6.1d and the companion's packaging only. The rest of M6's acceptance is held from a checkout by each bead's own tests, and from installed wheels only by the gate and the runs below. No wheel test yet starts `dynamics-mujoco` or asserts the plates of an installed candidate (M6.9b's and M6.6a's gaps).

## The M6 gate

The gate runs on a copy of `gate-test`, the owner's record, from the release tooling's wheels, as the M4 gate does. It copies the record outside the checkout, without its `.git/` and benchhand's state, and checks every file's digest of the record after. Without `BENCHHAND_GATE_TEST` it fails as "not run". A record without M6.R's additions fails, naming each kind it lacks.

### What M6.R added to the copy

The private record stays as it was. The additions are in a copy, mapped in that copy's `MAPPING.md`, and the lead holds a patch for the private record (`private/m6r-evidence/gate-test-m6r.patch`), to apply once the owner approves. The record is private, so its contents aren't in this repository. In outline:

- **A `[drawing]` table** for the ring GHA-0002: the source's `drawing` block of the v36 snapshot, verbatim but for `manufacturing`, as `lamp-fdm-sheets` maps it. `benchhand.toml` gains the project's `[drawing]` defaults from the source's `product.yaml`: `drawing.sheet` needs them, and without them it reads `drawing.unsupported`. GHA-0001's block wasn't taken: it puts views on sheets 2 to 4 (bhn-ap1t7).
- **A `tool_access` step.** The source's ring steps: the bench step and its sub-build, the bearing placed into the ring, and the ring unit placed onto the collar, whose tool is the printed push tube GHA-0120. The tube is added as a made part, with its v36 STEP, which is the tool file the source names, so it is the step's `envelope_part`. The v8 form needs three things the source states differently:
  - the sub-build is a subassembly, `ring-s`;
  - the placing step cites no interface, because the source's IF-012 doesn't end on the ring;
  - the reach is new: 7 mm, the bearing's width.

  `flow.toml` gains `assembly.tool_reach`, `assembly_order` and `assembly_operations`.
- **A load case.** REQ-002's axial pull of 90 N at the hinge pin, on GHA-0002: held at the bearing seat, loaded at the crush-rib tips of its lug bores. The source states no FEA load case, so the case is new, derived from the requirement's criteria. The material gains a Young's modulus from the data sheet the record already cites. **Its Poisson's ratio of 0.35 is an assumption**, with no source, as `lamp-fdm-fea` assumes it. No strength is stated: that is the owner's figure for the part as printed.
- **`[features]` tables** (project/part 0.8.0, #1694), so a STEP import names the faces a fit or a load case is on. Four are #1694's hand-written tables, from its evidence: `bearing_journal`, `bore`, `outer_diameter` and `bearing_seat`. One is new: `lug_rib_tip`, the six rib tips of the lug bores, written with a scratch face list and held to its faces by the kernel.
- **Not added: a motion case.** The design's three additions don't include one, and the ring's only moving joint, j-001, turns freely by design (REQ-009), so it has no pose to hold. The owner decided on 2026-12-31 that `lamp-fdm-motion`'s result stands in for it (see [the motion evidence](#the-motion-evidence)).

### What `gate-m6` runs

`tests/_rc_m6.py` asserts on payloads, finding codes and files, and lists every step's problems together:

1. **See it.** The flow saves and builds 0.1.0, edits `spec.md`, and saves and builds 0.1.1. `serve.start` gives a loopback URL. `/` is the companion. `/api/project`, `/api/versions`, `/api/diff/0.1.0-0.1.1`, `/api/checks/0.1.1` and `/api/flow` answer 200 with bodies that validate against `contracts/serve/`. Each body that names a version is this run's: the versions list holds exactly the two saves, each with its version commit, the build its job attached and that build's counts; the compare's `a` and `b` are those saves and builds; and the checks are 0.1.1's attached build's, row by row. The compare is complete with a known answer for every made part, and the flow has its stages. `serve.stop` stops it.
2. **A build gives** `drawing.sheet` `pass` and `drawings/<PN>.pdf` for each made part with a `[drawing]` table. It gives an answer of the kernel, `pass` or `fail`, for `assembly.tool_reach` on each step with a `tool_access`. It gives `analysis/<PN>/<case>.png` for each load case. Each sheet and picture is read from the job directory, a PDF or PNG with its receipt row's size and sha256, whether or not step 3 gets that far. A record with none of a kind gets no credit for it. The record's own motion isn't checked; the motion evidence is the build of a copy of the public `lamp-fdm-motion`, from the same wheels, whose `motion.hold` on `head-reach/j-003` gives a finite numeric `drift` in `deg` and reads `unknown` with `motion.mass_estimated`. The step records that `unknown`, never a `pass`. A missing or non-numeric result, another unit, or any other status or reason fails it.
3. **A waived release** of 0.1.1, the latest version, which the owner's `benchhand verify` verifies. It runs M4's whole flow and recipient (`check_m4`), and the zip holds each of the build's beds as one 3MF and one STEP, and `okh.toml`. A release that `release.prepare` refuses calls no `release.approve`, so it applies no waiver: the waivers that matched their pairs stay proposals, and the failure names them.

### Waivers

`tests/test_gate_m6.py` states each waiver the gate proposes to the owner. A waiver is applied only when `release.approve` accepts it, and no run on `gate-test` reached `release.approve`. The proposals are the M4 gate's, with the same FDM waivers for the push tube GHA-0120. It adds:

| Check | Subjects | Status and code | Reason |
|---|---|---|---|
| `assembly_order` | `s-bearing`, `s-ring` | `unknown`, `order.undecided` | The retainers that hold each placed part, and their steps, aren't in the record. |
| `drawing.limit_source` | `GHA-0002/IF-011` | `unknown`, `check.excluded` | The record's `flow.toml`, kept from the M1 gate, doesn't list it. |
| `fea.stiffness`, `fea.strength` | `GHA-0002/axial_pull` | `unknown`, `fea.not_converged` | The case solves at five mesh levels, but its largest displacement still moves by 3 % or more between the last two. Its picture is in the build, and no check reads it. |
| `fdm.print_readback` | Linux arm64: all three made parts; elsewhere GHA-0001 and GHA-0002 | `unknown`, `readback.oracle_missing` on arm64, `readback.not_compared` elsewhere | The arm64 figures are the 2026-12-31 runs', before bhn-g0han made the readback read the files there with `py-lib3mf`; it should now give `readback.not_compared` on arm64 as on x86-64 (expected, not observed: no arm64 run of this private record has read the files back since). On x86-64 the export's own mesh of the source's two STEPs lies too far from them to tell a right file from a wrong one (`docs/design/print-readback-reach.md`). The push tube's files read back and pass. |

Nothing step 2 credits has a proposed waiver. An `unknown` sheet or tool reach stays unwaived, so it blocks step 3's approval as well as failing step 2.

### The result on gate-test

The runs of 2026-12-31 used wheels built from this branch on each host: Linux arm64 (fleet) and Linux x86-64 (w1), each with FreeCAD 1.1.4 installed by `tools/ci/install_freecad.py`, whose `gmsh` and `ccx` the static analysis uses. On both hosts the run exited 1 with the same problems. On both, the copy's 19 files were unchanged after the run.

Review r1 of #1716 found that the first runs' checker could credit steps 1 and 2 falsely (see [Review r1's false-credit paths](#review-r1s-false-credit-paths)). Both hosts reran the gate with the fixed checker on the same private copies, with wheels built from the fixed tree: Linux arm64 in 10 min 40 s and Linux x86-64 in 7 min 46 s. Each exited 1 again, with the same problems, and each printed that the copy's 19 files were unchanged. The results below are the reruns'.

**Step 1 passes.** Every route answered 200 with a valid body. The versions list held exactly the run's two saves, each with its version commit, the build its job attached and that build's counts. The compare was of those two saves and builds, complete, with every part unchanged. The checks were 0.1.1's attached build's, row by row, and the flow listed its 13 stages. The pictures at 1440 and 375 wide show the workbench with the compare, the Checks tab and the flow view, with no sideways scroll, no request outside 127.0.0.1 and no page error. They show the owner's geometry, so they are private: `private/m6r-evidence/shots-*`. The same views of the public `lamp-fdm` are [below](#the-same-wheels-on-the-public-fixtures).

**Step 2 fails:**

- **Tool reach: passes.** `assembly.tool_reach` `s-ring` is `pass`: the push tube backs out clear over 7 mm past four occurrences. Before the bench step's sub-build was in the copy, the bearing stood in place as an obstacle that touched the tube at its engaged pose, and the reach read `unknown` with `reach.clearance_unbounded`. With the ring unit, the bearing moves with the tube's own unit, and touching it within the engagement tolerance is allowed (M6.7b).
- **FEA picture: in the build.** `analysis/GHA-0002/axial_pull.png` is a PNG in the job directory with its receipt row's size and sha256. `fea.stiffness` and `fea.strength` are `unknown` with `fea.not_converged`: across five levels the displacement goes from 0.534 to 0.608 mm and the outside-zone stress from 16.9 to 28.6 MPa. Before #1694 the same case was `fea.feature_unknown`, because a STEP import named no faces.
- **Sheet: not drawn.** `drawing.sheet` `GHA-0002` is `unknown` with `drawing.unsupported`, and no `drawings/GHA-0002.pdf` is written. The layer gives 17 refusals of the source's block:
  - `profile_tolerance_mm` on 6 features: the sheet draws no feature profile tolerance yet;
  - `profile = "controlled_model"` on 8: no `profile_surface` frame controls them, and the sheet draws a model-defined profile only under one (2 of these also have a dimension that names them);
  - `presentation = "general_note"` on 2: the sheet draws `auto` only (M6.4a's gap);
  - `multi_sheet = true`: the sheet draws one sheet (bhn-ap1t7; drawn since rc.12 under a host that negotiates `multi-sheet`).
- **Motion: accepted from `lamp-fdm-motion`.** The record holds no motion case, and the gate asks none of it (owner decision on O-M6R-1, below). Step 2's motion evidence is the `lamp-fdm-motion` build of the same run: `motion.hold` `head-reach/j-003`, drift 7.503e-14 deg, `unknown` with `motion.mass_estimated`. It is recorded as `unknown`, not as a pass.

**Step 3 fails** at `release.prepare`, before any approval: no `release.approve` was called, so no waiver was applied. Four pairs fail, which no waiver can clear:

- `no_interference` `bearing+ring`: 10 of 10 components unexplained, IF-011 not assessed (bhn-gaqnh);
- `joint_sweep` `j-001/low` and `j-001/high`: `sweep.collision` at 0 deg, from the same overlap (bhn-gaqnh);
- `fdm.min_feature` `GHA-0002`: a sampled wall of 0.32351 mm under the 0.4 mm limit, the crush ribs (bhn-3hgx2, which waits on bhn-gaqnh's rib rule).

The unwaived `drawing.sheet` is listed too: no proposed waiver names it. Every other waivable pair matched a proposed waiver its evidence bears out, and every proposed waiver matched a pair. That is 28 on Linux arm64 and 27 on Linux x86-64, where the push tube's `fdm.print_readback` passes.

The proposed waivers cover these pairs:

- the 5 `requirements_met` pairs;
- `fdm.enclosure`, `fdm.material_supported`, `fdm.nozzle_layer` and `fdm.temperatures` on each of the three made parts;
- `fdm.print_readback` on the parts the host's waiver names;
- `fdm.min_feature` `wall.sampled` on GHA-0001 and the push tube;
- `assembly_order` on `s-bearing` and `s-ring`;
- `drawing.limit_source`;
- `fea.stiffness` and `fea.strength` on the load case;
- `features_present`.

None was applied. The owner hasn't approved them, and the decision is pending until a run reaches `release.approve`. IF-012 passes (`no_interference` `collar+bearing`), as #1694 found. Steps 4 to 7 of the M4 flow, the owner's `benchhand verify` and the recipient didn't run on `gate-test`.

**Owner decision on O-M6R-1 (2026-12-31).** The owner accepted `lamp-fdm-motion`'s result from the same wheels as step 2's motion evidence, and dropped motion from `gate-m6`'s checks on the owner's record. Option (b), a motion case on `gate-test`, isn't taken. After the change `gate-m6` ran again on the private copy on fleet (Linux arm64): step 1 passes, and step 2's only failure is the sheet, `drawing.sheet` `GHA-0002` `unknown` with `drawing.unsupported` (the tool reach, the FEA picture and the motion evidence pass). Step 3 fails at `release.prepare` on the same four pairs as above. The gate as a whole still fails.

### macOS run, owed

macOS arm64 wasn't run: there is no macOS host here. Owner decision D22 (2026-12-31) moved macOS out of the RC gates, so it doesn't block rc.12. It is recorded as not run, never as passed. The commands, on a Mac with uv, pnpm, node and the private record:

```sh
git fetch origin && git switch --detach <rc.12 release PR head>
uv sync --all-packages --locked
pnpm --dir contracts install --frozen-lockfile
pnpm --dir ui install
pnpm --dir ui --filter @benchhand/companion exec playwright install chromium
uv run --locked python tools/ci/install_freecad.py 1.1.4
env BENCHHAND_GATE_TEST=<extended gate-test copy> \
  PUPPETEER_EXECUTABLE_PATH=<the Chromium playwright installed> \
  uv run --locked pytest -m m6_gate -p no:cacheprovider -rA
uv run --locked pytest -m rc12 -p no:cacheprovider
```

Then take the six pictures at 1440 and 375 wide from `benchhand serve` in the gate's project folder, as on Linux.

## The same wheels on the public fixtures

Each ran from the same wheels as the fleet's gate run, on Linux arm64, outside the checkout, through `benchhand mcp`. The waivers on `lamp-fdm` are M6.R's, named in the approval as an evidence run's, not the owner's.

- **`lamp-fdm`, steps 1 and 3.** 0.1.0 and 0.1.1 saved and built. `serve.start`, every route above at 200, a complete compare with every part unchanged, and `serve.stop`. `release.prepare` of 0.1.1: no failed pair, 20 waivable pairs, approved with a waiver for each, and composed. The zip holds `print/plates/h2d-1.3mf`, `print/plates/h2d-1.step` and `okh.toml`. `okh.toml` says that it is a partial export and lists the OKH fields the record lacks. **`benchhand verify --json` exited 0, `ok`**: `manifest`, `machines`, `build`, `reuse`, `release_tag`, `zip` and `entries` pass. The tag is unsigned, as this host has no signing key.
- <a id="the-motion-evidence"></a>**`lamp-fdm-motion`, step 2's motion.** `motion.hold` `head-reach/j-003` has a measured drift of 7.5e-14 deg against REQ-008's limit of 1 deg. It reads `unknown` with `motion.mass_estimated`: LMP-0004's mass is only its solid volume times its density, so the drift is information and earns no pass (M6.9b). That is what O29 (c) gives on a record without a declared mass. `gate-m6` now builds this fixture from the same wheels in its own run and checks this result, by the owner's decision on O-M6R-1 (2026-12-31).

The companion on that `lamp-fdm` copy, from `benchhand serve` of the installed wheel, Chromium, light theme:

| | 1440 wide | 375 wide |
|---|---|---|
| Compare of 0.1.1 with 0.1.0, overlay | ![1440 compare](phase-6/1440-workbench-compare.png) | ![375 compare](phase-6/375-workbench-compare.png) |
| Checks tab | ![1440 checks](phase-6/1440-workbench-checks.png) | ![375 checks](phase-6/375-workbench-checks.png) |
| Flow view | ![1440 flow](phase-6/1440-flow.png) | ![375 flow](phase-6/375-flow.png) |

None scrolls sideways. No page requested anything outside 127.0.0.1 or raised an error.

## Seams found

Running `gate-m6` found two seams in the M4 flow it shares. Both are fixed here, with a regression in `tests/test_rc_m4.py`.

- **The M4 flow read a cut gate view as whole.** Since #1629 (bhn-06otg), a gate view over the MCP result bound comes in parts: the first holds a prefix of each list, and `result.retrieve` gives the rest. `_rc_m4._released` read the first part only. On the extended `gate-test`, its `failed` list came empty, so the run's failure said that no pair failed while four did. `release.approve` refuses an approval of a view the session wasn't served whole, so no false credit followed, but the failure misled. `whole_prepare` now joins every part, refuses a lossy part or one of another digest, and the approval follows in the session that was served every part. `gate-m4` takes the same fix.
- **A wall drawn at its limit was refused its waiver by round-off.** The push tube's 0.8 mm nose reads 0.7999999999999999 mm, which the build judges not thin (`wall.sampled`). The waiver's evidence rule compared it raw against 0.8 and refused it. It now takes a minimum within 1e-9 mm of its limit as at it. One a micron under is still refused.

The gate also passes the host's FreeCAD folder to its isolated child on `PATH`, last, so the static analysis finds the `gmsh` and `ccx` of the managed install that the child's own home would hide. This is only the test's isolation. A user's own home holds the managed install, so their analysis finds it.

### Review r1's false-credit paths

Review r1 of #1716 found three ways the gate's own checker could credit a step it shouldn't. Each is fixed, with a regression in `tests/test_rc_m6.py` on synthetic replies that fails on the reviewed head `044c84de` and passes now.

- **Step 1 credited bodies of other builds.** It took any non-null build for each version, never read the compare's `a` and `b`, and only schema-checked the Checks tab's body. It now binds each body to the run's two saves and the builds their jobs attached (see [What `gate-m6` runs](#what-gate-m6-runs)). The regressions swap the versions' builds, compare another pair, compare another build, and serve the earlier build's checks, each body valid.
- **Step 2 credited receipt rows and stand-in results.** A sheet or picture counted when the receipt listed it, and M4's file check never ran while step 3 stopped at `release.prepare`. The motion check took one result for a whole case, and a boolean as a drift. Step 2 now reads each file from the job directory against its receipt row, and wants a finite drift in its joint's unit for every joint the record holds. The regressions remove the PDF or the PNG and change a sheet's bytes while step 3 fails, and give one result for two held joints, a boolean drift, a drift in another unit and a NaN.
- **This summary claimed waivers it didn't get.** The flow stops before `release.approve`, yet the summary said the other pairs were waived. The flow now keeps the matching waivers as `proposed`, applies them only once `release.approve` accepts them, and its failure names them as not applied. The regression drives the release flow with a failed pair and a matching waiver for another pair: no `release.approve` is called and no waiver is applied.

## Known gaps

From this gate:

- **`gate-m6` fails** on `gate-test`: the sheet, and IF-011, j-001 and GHA-0002's ribs. bhn-gaqnh (rc.12) fixes IF-011 and j-001, and bhn-3hgx2 waits on its rib rule.
- **The sheet layer's refusals of the source's ring block, as the gate run of 2026-12-31 found them** ([above](#the-result-on-gate-test)), grouped by cause: `profile_tolerance_mm` (6 features), a `controlled_model` profile without a `profile_surface` frame (8), `general_note` presentation (2), and `multi_sheet` (1, bhn-ap1t7, after 0.3.0). That result is historical. Since then, PR #1776 (bhn-3w8cg, bhn-m5pef and bhn-xpml3) draws the first two causes and names what to add for the third. Nobody has rerun `gate-m6` on gate-test since, so whether the ring block now draws is unknown. `multi_sheet` now draws under a host that negotiates `multi-sheet` (bhn-ap1t7).
- **A profile frame stands on each surface it controls** (PR #1776 review r1). Each edge-connected surface of a `controlled_model` feature gets a frame, and the sheet refuses a surface that no orthographic view sees: no frame or leader is drawn from a section yet. The lamp head's verbatim block is refused for `shade_profile`'s cones, which none of its views sees. `tests/_rc_sheets.py` lists the refusal, so `acceptance-rc10` fails on it. `lamp-fdm-full` adds an `end` view that sees the cones (its MAPPING.md), so the journey and the gates still release the head's sheet.
- **Each general-note edge carries a flag**: each line of the general note of rounds and edge breaks names its sizes, and a flag with its number stands by each surface it sizes. No line says that every other edge takes the same size.
- **The load case doesn't converge** at five levels, and its Poisson's ratio is assumed.
- **The reach of the push tube** is a new figure, 7 mm, and the placing step cites no interface, where the source cites IF-012.
- **macOS arm64 not run** (D22).
- **The acceptance command is narrow**: from installed wheels it covers serve from MCP and the companion's packaging. The plates, `okh.toml`, FEA images and motion are held from installed wheels only by this gate and the runs above. bhn-guf3t (plates, `okh.toml` and FEA pictures) and bhn-0u5nh (the motion provider) are the wheel tests, filed by this review round with their disposition left to the lead.
- **rc.11 isn't set** (M5.R open), so no rc.12 tag can pass the gate yet.
- **The authoring of `[features]`** is by hand, with a scratch face list; bhn-dyj9j is the real query.

From the beads' pull requests, the gaps that still stand, in short. Each bead's summary lists them in full:

- **serve and the companion** (#1491, #1514, #1548, #1580, #1602, #1617):
  - a waived result reads `unknown`, never as credit, and `requirements_met` judges `must` requirements only;
  - `/api/versions` reopens every version;
  - a phone has no peek height or drag;
  - only Chromium on Linux was tried, and no real device.
- **Viewer** (#1456, #1477): the companion doesn't show the joint sliders yet; a joint on a subassembly path gets none.
- **Sheets** (#1492, #1509, #1520, #1687):
  - a solid shaft's outside diameter isn't drawn (`general_note` presentation is, since PR #1776);
  - one datum axis only, and no runout about a common axis;
  - slanted values stand upright;
  - auxiliary views come after 0.3.0.
- **FDM** (#1341): the infill suggestion's Gibson-Ashby exponent isn't validated for FDM.
- **Print handover** (#1500): no wheel test asserts the plates of an installed candidate (bhn-guf3t); lib3mf's 32-bit floats leave items past about 4 m unjudged.
- **Tool reach** (#1462): a touching envelope isn't certified; a sourced envelope file is `reach.envelope_missing`; ADR-0032 line 56 still names the old code.
- **FEA images** (#1232, #1415): the PDF doesn't embed the picture until a macOS determinism run is on record.
- **Motion** (#1310): PyPI's `benchhand-dynamics-mujoco` project isn't reserved yet, so a release's upload of it fails there, and reserving it is the owner's; no wheel test starts the provider (bhn-0u5nh).

## How it was verified

Runs of 2026-12-31, on `main` at `0c4d0bb92` with this branch:

- `env BENCHHAND_GATE_TEST=<extended copy> BENCHHAND_RC_DIST=<this branch's wheels> uv run --locked pytest -m m6_gate -p no:cacheprovider -rA`, on Linux arm64 (10 min 46 s) and Linux x86-64 (7 min 27 s): each exited 1 with the problems above, and each printed that the record's 19 files were unchanged. The transcripts are `private/m6r-evidence/gate-m6-*.log`. Earlier runs on `2131dc245`, before #1694, gave `fea.feature_unknown` for the load case. Before the sub-build, they gave `reach.clearance_unbounded` for the reach and an `assembly_order` fail.
- The reruns with review r1's fixed checker, on the same private copies: `env BENCHHAND_GATE_TEST=<extended copy> uv run --locked pytest tests/test_gate_m6.py -m m6_gate -p no:cacheprovider -rA`, with wheels built from the fixed tree, on Linux arm64 (10 min 40 s) and Linux x86-64 (7 min 46 s). Each exited 1 with the problems above and printed that the record's 19 files were unchanged. The transcripts are `private/m6r-evidence/gate-m6-fix1-*.log`.
- `tests/test_rc_m6.py`: 16 cases. 14 fail on `044c84de`'s `_rc_m4.py` and `_rc_m6.py`: 11 because the old checker finds no problem, 1 because it applies the matched waiver, and 2 because it keeps no proposed waivers apart from applied ones. The two baselines pass on both.
- The companion's pictures, by a scratch Playwright script against `benchhand serve` of the installed wheel in each run's project folder: those of `lamp-fdm` are in `docs/phases/phase-6/`, and those of `gate-test` are private.
- The `lamp-fdm` run above, by a scratch driver of `tests/_rc_m6.py`'s steps, judged by the first checker. It wasn't rerun with the fixed one. `lamp-fdm-motion` is built by the gate itself now, and its result was read from the gate's own run.
- `tests/test_rc_m4.py`: the three new regressions fail without the fixes (the joined view's test at import, the round-off test on the raw comparison) and pass with them.
- `tests/test_release_gate.py` and `tests/test_behaviour_inventory.py`: pass.
- `uv run --locked pyright` over the changed test modules: 0 errors.
- `task check`: every step passed but two.
  - `test`: 21,789 passed, 12 failed and 1 error, all in `test_debug_call_parity.py`, `test_server_lifecycle.py` and `test_cli_debug_call.py`, while the wheel, UI and provider suites ran beside them. The three modules pass when run alone.
  - `provider-topopt-scikit` fails the same way on a clean checkout of `main` at `0c4d0bb92`: its host tests' checkout edge refuses the prototype's layout. This branch changes no provider code.
