# Phase 2c: record core, release candidate 4

Status: Awaiting the owner's sign-off of rc.4. Written 2026-12-21 against `main` at `103d52e71` (#844), which stays the baseline for the lists below; [Since then on main](#since-then-on-main) covers what landed after it. The review gates of specs 003, 006 and 007 are run and merged. Both gates of spec 005 are accepted: Phase 2 on 2026-12-20 and Phase 3, for the profile tools (`bhn-bohp`), on 2026-12-21.

Verdict: the record core of specs 003, 005, 006 and 007 is on `main`, carried over from rc.2: the object store, staged builds, the seal service with its recovery, `version.verify`, the assembly steps of spec 006, the profile tools of spec 005 and the record validation and evidence rules of spec 007. `rc4` proves the part of it that the installed wheels expose. The `version.seal` and `version.parts` tool bodies landed on `main` after the baseline (#840), but the chain refuses `version.seal` until the flow stage check ships (`bhn-ibwg`, rc.5), so the acceptance still seals through the storage service's Python calls.

## What was built

All of it is merged on `main` at `103d52e71`, after `rc/v0.3.0-rc.3` (`2c3899195`, whose content is `main` at `b3c1d5ad` plus the rc.3 release commits). Each item names the commit's bead and pull request.

**Spec 003, project storage**

- Contracts: the `version.parts` and `version.seal` descriptors (`bhn-vyxa`, #192; `bhn-cgqc`, #197), the recovery steps in `version.seal`'s result (`bhn-8r96`, #321), and the prototype's null version binding in `bundle-manifest` (`bhn-ypzt`, #334).
- The prototype `hw/` record read in place behind the record-migration flag (`bhn-3gd1`, #322).
- Managed ignore and attribute files from the storage choice (`bhn-lzm6`, #189), and the setup entry point that records the main line and restores them (`bhn-xqpt`, #375).
- Streamed record-tree hashing with the fixed junk rule set (`bhn-btc7`, #389).
- The content-addressed object store, with no pins (`bhn-5852`, #404).
- The staged-build writer: staging folders by job id with `build.json` as the marker (`bhn-l9w`, #411), the fd sync fix (`bhn-w7q9j`, #416), the refusal of a record changed by the writer's end (`bhn-dap`, #417), and the staged-build order and the results take (`bhn-mol-9jv.2`, #420; the commit's `Bead-Id` trailer reads `bhn-9jv2`).
- Bundles, assembled in staging and published by a no-replace rename (`bhn-q6ve`, #418), and their verification: changed, missing, unlisted, symlink and bytes-absent findings (`bhn-iiwk`, #419).
- Labels: the next label, label claims and the collision check (`bhn-h9md`, #421).
- Garbage collection from the manifests, `storage.collect` (`bhn-xgdg`, #422).
- The seal service, `storage/seal.py` (`bhn-4wby`, #425), and the `version.parts` service (`bhn-g52d`, #426).
- The staged-result writer, bound to its build's digest (`bhn-spyq`, #427), and the seal's carry-forward, steps 6 and 11 (`bhn-9fx2`, #432).
- Baselines and the presence check compare only sealed versions (`bhn-csex`, #433).
- The `version.verify` contract, catalogue entry and body (`bhn-dl6r7`, #513), and its re-hash of sealed bundles on demand (`bhn-ztkee`, #505).
- The version manifest lists the check bundles it carries (`bhn-grlr9`, #515).
- The seal asks the job journal which staging jobs ended, and `file_hash.path` names sealed files (`bhn-edsas`, #608).
- Seal step 13, staging cleanup and collection after a seal (`bhn-5tze`, #594).
- The seal intent and the recovery of an interrupted seal at every boundary (`bhn-mol-9jv.3`, #598). Recovery writes from its plan and recovers a kill after the `.removing` rename (`bhn-mol-9jv.15`, #651). A seal with no new build keeps recovery's cleanup warning with its refusal (`bhn-8w8sq`, #676).
- Evidence accepts sealed bundles under `.benchhand/sealed/`, and the rest of `.benchhand/` is scratch (`bhn-9rr9`, #595).
- `.benchhand/exports/<version>/` is listed for `model.export` output (`bhn-7ux5d`, #627).
- Pinned-walk folders open search-only (`bhn-eotzv`, #689).
- The gate fixes: the record's rule files in the FR-071 check, a by-code summary in the over-bound fallback, and a faster seal (`bhn-hbkqa`, #678). This also closed `bhn-s8kp4` and `bhn-ze7o9`.
- Tests: two seals at once publish each label once (`bhn-phpm`, #590), and the whole storage path on a lamp-arm copy with ten seals, a clone and the database deleted (`bhn-x94n`, #616).
- Security cut S18: `storage/paths.py` and `storage/limits.py` deleted, `storage.max_path_bytes` retired (`bhn-5wqf.18`, #372).
- Docs: `logs/` accepts any name (`bhn-r2s0`, #335), the spec 003 lows (`bhn-zv5a`, #337), and the storage contract page for maintainers (`bhn-exmc`, #652).
- The spec 003 review-gate run, `storage_run`, on a copy of a real record (`bhn-nsrm`, #674).

**Spec 005, record model extensions**

- A calibration selected by precedence, with its basis (`bhn-e8he`, #319).
- The fidelity basis for part envelopes and named artifacts (`bhn-uoc5`, #190).
- A reversed interval refused at the shared reader (`bhn-mol-t0l.2`, #203).
- Joint findings carry a code and a subject apart from the fixed text (`bhn-mol-t0l.3`, #392).
- `identity.read` reports each identity field as known or unknown (`bhn-div5`, #599).
- `record/part` 2.0.0 with parameters and FDM print settings, and the project-start questions (`bhn-e3i7`, #610). Then the parameter checks, the profile recorder and the print-setting rules (`bhn-t069`, #684), and the profile check and its conflicts (`bhn-lmoa`, #706).
- The annotation rules in `validate()` (`bhn-i1n5`, #696), with annotation references through spec 006's resolver (`bhn-0hfs`, #709).
- Work limits for the profile check and the annotation rules, and stack-up cases with FEA off (`bhn-48zhx`, #722).
- The profile decision written through AP-1's writer inside the record transaction (`bhn-z9pz`, #704).
- `project/profile` 0.1.0 with the three profile tools' descriptors and payloads (`bhn-4vsj`, #761), and the tools bound through spec 011's chain: `project.questions`, `project.record_profile` and `project.check_profile` (`bhn-6bia`, #774).
- Migrate fixes: the dry run holds a large uncited file empty (`bhn-vgpo2`, #701), and a bench-layout refusal no longer hides the unretained place steps (`bhn-vikxm`, #715).
- The spec 005 lows (`bhn-mol-t0l.1`, #577), and a whole-change compatibility check against the pre-change base (`bhn-qmve`, #698).
- Docs: FR-079 and SC-006 marked deferred (`bhn-xzeiw`, #740), and FR-029 and FR-030 with them (`bhn-k6gkc`, #750).
- The spec 005 Phase 2 review gate (`bhn-okxu`, #738).

**Spec 006, assembly structure**

- The joint tree validated (`bhn-z5nd`, #188), and the sealed snapshots read unchanged after the contract bumps (`bhn-y8ap`, #187).
- Steps: unit installation and existing equipment (`bhn-jv5p`, #198), tool envelopes and placements (`bhn-osfn`, #199), and the place and `retained_by` rules (`bhn-02o2`, #380).
- Holds: `cure_unsourced` and a non-positive hold time that stays unknown (`bhn-b120`, #201), `hold_short` against the cure time (`bhn-6eef`, #376), and the hold rows of the assembly summary (`bhn-mol-592.3`, #377).
- Declared interference for `heat_set` pairs (`bhn-gh8m`, #202).
- A unit-installing joining step with no facts is unknown, never passed (`bhn-bzge.1`, #382).
- Evidence: existing-part obligation rows and fingerprints (`bhn-iabc`, #191), an unexpected-obligation entry that credits nothing (`bhn-mol-592.2`, #195), freshness read from the cited file (`bhn-mol-592.1`, #338), and step evidence rows for place, bench and hold with retaining-joint coverage (`bhn-l6sx`, #391; `bhn-bg8s`, #390).
- `assembly.direction_frame` dropped, since IR-220's access check covers it (`bhn-65sel`, #518).
- Migrate: bench units converted to FR-021 sub-builds with one subassembly per unit (`bhn-m2vc.1`, #661, the test-project record conversion). Also the refusal of `limits_mm`, bench and a scalar `retained_by` with a hand edit per item (`bhn-k9lv`, #659), unretained places reported beside a hand-edit refusal (`bhn-who9i`, #687), every owner checked before a sub-build leaves a `final_assembly` subassembly (`bhn-juv8b`, #694), and a unit install with no base refused (`bhn-9avse`, #702).
- The review follow-ups: the T020 validate gate fails on any unallowed error (`bhn-tc9w8`, #568), the spec 006 lows (`bhn-x9id`, #567), the verify gaps (`bhn-mol-592.6`, #675), the assembly summary fields (`bhn-mol-592.12`, #679), gate-credit fingerprints, path containment and bounded step states (`bhn-mol-592.10`, #686), and the order and access joint inputs (`bhn-mol-592.13`, #693; `bhn-fmpgk`, #710; `bhn-3rq2n`, #712).
- The anchor checks the assembly size bound first (`bhn-kvme6`, #691). The #334 cure hold sees only its sub-build (`bhn-fj1ch`, #649).
- A cited interface missing from `interfaces.yaml` fails the step (`bhn-0r4i4`, #768), reported beside an unresolved place receiver (`bhn-f2gqs`, #790).
- Spec and docs: FR-016 and FR-029 (`bhn-9u3j8`, #721), the QA findings (`bhn-tbldj`, #754), and the quickstart's migrate rows (`bhn-xjm8a`, #762). Also the verify-tasks report (`bhn-mol-8ao`, #648), the retrospective (`bhn-mol-srq1`, #793) and the spec aligned with `main` (`bhn-mol-of10`, #827).
- The spec 006 review-gate run on a copy of a real record (`bhn-956u`, #564), and the SC-006 rerun of all three hand conversions (`bhn-mol-592.7`, #673).

**Spec 007, record validation and evidence**

- `torque_path` accepts weld, braze and solder (`bhn-mol-opew.1`, #333), the torque-path rules (`bhn-1q4`, #588), and the joining operation those paths need (`bhn-2ip`, #597).
- A mismatched bundle manifest hash credits nothing (`bhn-o3te`, #336). A staged check result is scratch (`bhn-o3te`, #396). Carried and staged check results go through the host's seal and staged-result writer (`bhn-o3te`, #726).
- `validate` reports spec 003's `version.label_collision` (`bhn-5syv`, #424). Clearance margins read from a sealed version's record snapshot (`bhn-2cf`, #430).
- The evidence inputs read through a `FileSource` seam (`bhn-mol-opew.5`, #358), and concept, envelope and joint subjects for approved items (`bhn-mol-opew.4`, #387).
- `validation/tools` 0.1.0 with the `record.validate`, `evidence.assess` and `evidence.digest` descriptors (`bhn-dvza`, #453), and their bodies through the chain (`bhn-f9nh`, #741).
- The annotations contract, the `x-dimension` validator keyword and unit codes, and the service-class downgrade warning (`bhn-2khm`, #607).
- The audit fixes: the built-version reader re-hashes the sealed snapshot (`bhn-2djw3`, #563), a citation of another version's check bundle credits nothing (`bhn-2c3q6`, #574; `bhn-mol-9jv.14`, #619), and gates credit a check bundle only when the sealed version's carried list names it (`bhn-nshgn`, #622).
- The spec 007 lows (`bhn-otl0.1`, #576), the quickstart's real-record script (`bhn-vjqw8`, #743), and the FR-040 and FR-041 exceptions for spec 006 (`bhn-mol-opew.6`, #792).
- The spec 007 Phase 2 review gate (`bhn-bnir`, #742), and its Phase 3 gate through the chain (`bhn-924f`, #767, labelled rc.7).

### Since then on main

Written against `origin/main` at `73d0ee865`. Neither landing below is part of the baseline, and neither means rc.4 tests the behavior it adds: `rc4` runs the profile tools and `version.verify`, and seals through the storage service.

- `5bbb8f1a5` (#840, `bhn-mol-9jv.4` and `bhn-90es`): the `version.seal` and `version.parts` tool bodies. `version.seal` still can't run through the shipped chain, which has no stage check (`bhn-ibwg`, rc.5), so the acceptance doesn't use it.
- `670327b12` (#841, `bhn-fkai8`): `project.record_profile` lists the new decision in `design/decisions/index.md` in the same transaction (spec 005 FR-006). This was the prerequisite the owner held spec 005's Phase 3 gate on, and it is satisfied.
- The owner accepted spec 005's Phase 3 gate (`bhn-bohp`, record PR #824) on 2026-12-21, after the rerun that followed #841. That acceptance closes the gate. It isn't a sign-off of rc.4.

## Review gates

| Spec | Gate | Bead | Pull request | Status |
|---|---|---|---|---|
| 003 | Phase 2: `storage_run` on a copy of a real record | `bhn-nsrm` | #674 | Accepted |
| 005 | Phase 2: the record model on a copy of a real record | `bhn-okxu` | #738 | Accepted by the owner on 2026-12-20 |
| 005 | Phase 3: the profile tools on a copy of a real record | `bhn-bohp` | #824 | Accepted by the owner on 2026-12-21, after #841 landed |
| 006 | Phase 2: the assembly structure on a copy of a real record | `bhn-956u` | #564, rerun #673 | Run and merged; its follow-ups landed in #568 and #570 |
| 007 | Phase 2: validate and the assessment on a copy of a real record | `bhn-bnir` | #742 | Accepted by the owner on 2026-12-20 |

The gate documents are [project storage](phase-2-project-storage.md), [record model extensions](phase-2-record-model-extensions.md), [assembly structure](phase-2-assembly-structure.md) and [record validation](phase-2-record-validation.md). `bhn-bohp` is labelled rc.7. Its acceptance on 2026-12-21 comes after the baseline, and doesn't sign off rc.4.

## What was left out and why

- **A seal through the `version.seal` tool.** #840 built the bodies of `version.seal` and `version.parts` after the baseline (`bhn-mol-9jv.4`, `bhn-90es`), but the policy step refuses a seal tool with `chain.policy.stage_unknown` while the flow stage check is the refusing default (`bhn-ibwg`, rc.5). Checked with `benchhand debug call version.seal` on this branch. The acceptance therefore seals through the storage service's Python calls, and adds no stand-in stage check.
- **A kernel build.** No shipped tool writes a staged build, so the acceptance and the 003 gate stage a build with the staged-build writer directly.
- **The flow stage check.** The policy step keeps the refusing `StageCheckUnavailable` default (`bhn-ibwg`, rc.5), as in rc.3.

## Known gaps

- `bhn-79vg8`: the 007 Phase 3 gate's deferred item G1 reruns the three tools on a sealed copy of a real record once a sealed copy can be made through the tools (rc.7).
- `bhn-t5xe`: the collection doesn't yet get the sealed files of borrowed library parts from part sourcing (Phase 4).
- The 003 gate ran on one real record on one machine, under the default `ignored` storage choice only. `lfs` and `git` weren't run.
- On a large record, a failed `version.verify` result can go over its size bound. #678 puts a by-code summary of the findings in the fallback, and the full result stays retrievable through `result.retrieve`.
- The test project's record converts only after the owner's hand edits (ADR-0021). After them, its dry run's one remaining error was the bench step's sub-build, which `bhn-m2vc.1` converts.

## How it was verified

The `rc4` acceptance (`tests/test_acceptance_rc4.py`, run by `pytest -m rc4`) installs every workspace wheel into a fresh venv. It converts the reference lamp-arm `hw/` record to `design/` with the installed wheels' `migrate` and runs each test on its own copy, never on the original. Every tool call runs the installed `benchhand debug call TOOL --json`, the shipped registry and the chain, and the test judges the envelope it prints. Each test that calls a tool ends with a script in the venv that checks every envelope it kept against `envelope` and its stamp against `tool/provenance`, and each audit line of the project copies it names against `tool/audit`. The sealing test audits the project whose fixture called `project.questions` and `project.record_profile`, and the verify test audits both `project` and the `changed` copy where the failing verify ran. The script asserts that the installed `benchhand_core` isn't the checkout's.

1. **The record reads and validates.** `record.read` returns `design/product.yaml` as written, with the file in its stamp. `record.validate` gives `ok`, verdict `pass` and no finding. A broken product document gives verdict `fail` with `record.unreadable`, so the empty list isn't the validator doing nothing.
2. **The assembly structure and steps validate.** The record reader types the assembly with 3 occurrences, 2 subassemblies, 12 joints and 9 operations, and `record.validate` passes it. A joint whose child isn't a part of the record gives exactly `assembly.joint_reference` at `/joints/0/child`. A retaining-ring step moved onto a part not yet installed gives exactly `assembly.into_absent` at `/operations/4`.
3. **The profile tools run through the chain.** `project.questions` lists questions 1 to 8, with the storage question applying and defaulting to `ignored`. `project.check_profile` fails with `profile.not_asked` on `storage/sealed_binaries`. `project.record_profile` records the default of every field that `project.questions` says applies, as decision `DR-011`, and writes the decision file. `project.check_profile` then passes with no finding, and `record.validate` still passes. The audit lists the five calls in order.
4. **A build is staged and sealed through the seal service.** On a copy whose profile was recorded through the tools, storage setup runs. The staged-build writer writes one output and links one binary from the object store, and one check result is staged on the build's digest. `seal()` publishes `v1` at `.benchhand/sealed/versions/v1` with that build digest. It carries the check, removes the staging folder and gives no finding. The sealed record snapshot holds exactly the files of `design/`, byte for byte.
5. **`version.verify` passes on the sealed version.** It gives `ok`, verdict `pass` and no finding, with both bundles `pass`. On a copy whose sealed `record/product.yaml` changed after the seal, it gives verdict `fail` with exactly `version.file_changed` on that file, and the version bundle `fail`.

The test reads the storage service through `ProjectLayout`, `setup`, `FilesystemObjectStore`, `BuildWriter`, `write_staged_result`, `seal` and `snapshot` under `benchhand_core.storage`, and the assembly through `load_record`. The package doesn't re-export most of these names.

Results (2026-12-21, on the branch that holds this file, with `BENCHHAND_RC_DIST` unset, so the test built the wheels from the checkout):

- `uv run --locked pytest -m rc4 -p no:cacheprovider tests/test_acceptance_rc4.py`, three runs in a row: 5 passed each time, on the merge of `main` at `73d0ee865`.
- `just release-gate-ci`, the gate with no tag: exit 0. All four acceptance items pass, and rc.4's summary and acceptance are set. It lists rc.5 to rc.9 as still lacking both.
- `just release-gate rc/v0.3.0-rc.4`, with the owner's sign-off file `tools/release/release-evidence.toml` in place (it is gitignored, never committed): exit 0. Every item passes: the pinned commands are trusted, every rc.4 bead but the cut bead is closed, the sign-offs of rc.1 to rc.3 are found, the tag ruleset passes and the four acceptance items pass. Before that file was in place, the same command exited 1 on the three sign-off items.

Not verified here: the rc.4 wheels from the release workflow. No rc.4 tag exists yet.

### Owner verification

The owner's review gates for rc.4 are the runs on a copy of `benchhand-test-project` in the [Review gates](#review-gates) table, apart from spec 005's Phase 3 gate (`bhn-bohp`, #824). That gate belongs to rc.7 and is listed here only as history. The cut bead `bhn-bn3w.2` also asks the owner to sign off the record half of the test-project check. Each gate document lists its commands, exit codes and results. They used the checkout's workspace packages through `uv run`, not the rc.4 wheels. The sign-off of rc.4 then follows [Sign off a candidate](../release/candidates.md#sign-off-a-candidate), with `rc/v0.3.0-rc.4` and `0.3.0rc4` in place of rc.1's names, and it records each command and its output here.
