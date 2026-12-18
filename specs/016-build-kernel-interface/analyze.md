<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analyze: Build kernel interface

This is the analyze pass of 2026-12-18, on bead `bhn-ktmb.speckit.analyze`. It applies three sets of findings to the spec and the task graph:

- the plan critique (C1 to C8, `critique.md`);
- the resilience review (S1 to S8, `security-review.md`);
- the task review (T1 to T8, `task-review.md`).

It also settles the two `needs-analyze` notes from the tasks step and writes the three missing checklists. The spec ships in rc.9.

Routine approvals for this spec were dropped on 2026-12-18 (`human_approvals=no`), so each decision below is this pass's own or the lead's. Every decision is recorded on the analyze bead. ADR-0026 sets the security scope: honest mistakes, crashes, bugs and ordinary concurrent edits. No S finding needs deliberate evasion to happen, so none is down-rated. S4 itself rules out inode checks, and FR-066 says the worker reset is not a sandbox.

## Findings

| Source | Severity | Disposition |
| --- | --- | --- |
| C1 | High | Fixed: new FR-064 (a failed build ends `failed`, with an `error` envelope, per-part states, the first actionable finding and a declared idempotency key); research R16 Failure; data-model `model.build` row. Tests in `bhn-te6uy` (coordinator output), `bhn-nob7x` (contract) and new `bhn-2ari9`, the envelope through spec 011's finaliser. Needs spec 011 (needs-011 item 1). |
| C2 | High | Fixed: FR-019, SC-002, US1 scenario 3 and the quickstart compare STEP and GLB bytes, part records and the `build.json` maps, not the `build.json` digest. Tests in `bhn-v0fxe`, `bhn-4vnd1` and `bhn-qyl6p` (cold with 1 and 4 workers, then warm). |
| C3 | High | Fixed: FR-020 and research R4 list the request fields in the key and the checks that still run on a hit. Tests in `bhn-12iil`. |
| C4 | Medium | Fixed: FR-024 (`disagree` fails with `kernel.glb_disagrees`; `unknown` stages with `kernel.agreement_unknown` and is never credited); data-model `readback`. Tests in `bhn-4vnd1` (hook) and `bhn-xsyq3` (through `model.build`). |
| C5 | High | Fixed: new FR-065, where the host resolves the version and sends `PartGeometry`, and a diff sends each part's two geometries. FR-065 also names the export folder. FR-035 adds the STEP query selectors, and FR-037 and the data-model params follow. Tests in `bhn-bam64`, `bhn-nob7x`, `bhn-3bcme`, `bhn-tvyop`, `bhn-2h1vj` and `bhn-pljfv`. Owner question 1 covers the export folder. |
| C6 | Medium | Fixed: FR-041 lists the legal row combinations, with an `unknown` state, and makes `complete` false for error rows. SC-008 and the quickstart keep the unchanged rows, and the quickstart splits the 8 s reduced-budget case from the 4 s no-dispatch case. Tests in `bhn-8llvk`, `bhn-pljfv` and `bhn-0rovu`. |
| C7 | Medium | Fixed: new FR-072 (a kernel-free host preflight of the header, `kernel.header_incompatible`, the lock selects, and pins from the accessor's resolved inputs); research R4; plan X16. The parser moves to `benchhand_core/kernel/header.py` (`bhn-75lt9`), with `bhn-diqnh` and `bhn-0rovu`. |
| C8 | Medium | Fixed: new FR-073 (a mixed-kernel AP242 fixture with its expected tree); plan X10; research R17. Written in `bhn-cpd`, which has a `related` edge to spec 015 `bhn-ynwu`, whose compatibility suite owns the FreeCAD read-back (015 FR-045). |
| S1 | High | Fixed: new FR-066 (a scratch folder per part, a worker reset, drained and bounded output, not a sandbox); FR-011; research R8. Tests in `bhn-kiv76` and `bhn-i7m`. |
| S2 | High | Fixed: new FR-067 (a fixed server-wide worker bound and the fallback's caps); FR-018, FR-040; research R8, R13. Tests in `bhn-te6uy` (overlapping builds) and `bhn-8llvk` (oversized fallback). |
| S3 | High | Fixed: new FR-068 (a process group per worker with a parent-death pipe, the 015 R8 pattern, and a bounded end on every exit path). Spec 010's `bhn-arv0`, closed, covers descendants in their own group. Tests in `bhn-kiv76`. |
| S4 | High | Fixed: new FR-069 (host-made destinations, collision and role checks, and size caps before copying). Tests in `bhn-qyl6p`. |
| S5 | Medium | Fixed: new FR-070 (one bounded read, hashed, materialised in scratch, with named outcomes); FR-058; research R17; data-model `PartGeometry`. Tests in `bhn-cpd`, `bhn-q5op3` and `bhn-tvyop`. |
| S6 | Medium | Fixed: FR-027 (font sources, `kernel.font_unusable`) and FR-048 (thread inputs and units, two refusals). Tests in `bhn-3od4w`, `bhn-q5op3` and `bhn-7rfwe`. |
| S7 | High | Fixed: FR-060 (an internal registry, and artifacts named by role and digest) and FR-061 (spec 004 own-tool kinds replace the admission context, with child start checks); research R16, R18; plan X17, X19. Tests in `bhn-d5n0h` and `bhn-q6w5z`. |
| S8 | High | Fixed: new FR-071 (one publication point under the project lock, the cancel winner, a crash on either side, a disk error); edge cases. Tests in `bhn-te6uy` and `bhn-qyl6p`. |
| T1 | High | Fixed: new swap `bhn-lfnvm`, a real-host uv launch of both manifests, with a `related` edge to spec 010 `bhn-5lyd`. Closing and the gate block on it. |
| T2 | High | Fixed: `bhn-0a0x4` runs against `STUB(bhn-t069)`, and new swap `bhn-1h3jy` waits, by a `related` edge, on spec 005 `bhn-t069`. `bhn-9mvu1` seals through MCP, checks the `sdk.describe` and `sdk://describe` pairing, and has `related` edges to spec 014 `bhn-c9o75`, `bhn-lqtbm` and `bhn-3ca0.speckit.implement.7`. |
| T3 | High | Fixed: `bhn-y0xs5` installs the candidate's wheels and runs them against a `mktemp -d` copy of `benchhand-test-project`. Every tool must give `ok`, and a sha256 listing of `design/` must match before and after. The owner's approval goes on `bhn-2hx1`. |
| T4 | Medium | Fixed: until the seam lands, no diff request is sent (research R13). `bhn-0rovu` has two real-host cases. No spec 010 producer task exists yet (see Cross-spec items). |
| T5 | Medium | Fixed, with a move: new owner action `bhn-rla27`, the first publish of benchhand-sdk. `bhn-w137b` waits on it. PyPI publishing starts in Phase 7, so the lead moved `bhn-w137b` and `bhn-ktmb.speckit.implement.1` under spec 42's epic `bhn-x4uy` at phase 7 and out of rc.9, and removed `implement.1`'s block on the rc.9 cut `bhn-2hx1`. |
| T6 | Medium | Fixed: behaviour cases added to `bhn-75lt9` (a new build123d part beside a CadQuery part), `bhn-7rfwe` (calibration, wrong result), `bhn-v0fxe` and `bhn-4vnd1` (cold-run equality), and `bhn-q6w5z` (dispatch on each surface, child start mismatches). |
| T7 | Medium | Fixed: `bhn-31i8z` adds `just kernel-conformance <kernel>` over the kit's per-manifest runner with committed inputs, plus a smoke case. New `bhn-tea0d` runs the full typed cases after K5 to K7 and before the flag goes. |
| T8 | Low | To the lows bead `bhn-hzhyw`. |
| `bhn-d5n0h` needs-analyze | n/a | Accepted: a separate internal registry, with no change to spec 011's descriptor contract (FR-060). |
| `bhn-gykz4` needs-analyze | n/a | Accepted: register the limits directly with no stub, and make the `benchhand.toml` row (009 FR-062). Spec 009's `bhn-ektj` is closed. |
| A1 (this pass) | Low | To `bhn-hzhyw`: for a child kind, spec 004's `jobs.kind_requires_own_tool` gives a next action that names a private tool. |

Counts: 23 fixed (13 high, 10 medium), 2 low to the lows bead, 2 needs-analyze notes accepted, 0 deferred, 0 rejected.

## Decisions taken here

- **Own-tool kinds, not an admission context (S7).** Spec 004 already refuses an `OwnToolJobKind` from `jobs.start`, as it does for `version/seal`. K1 adds three members to that union, an additive minor of `contracts/jobs/job.tsp`. The child kinds become `kernel/build_parts` and `kernel/build_assemble`, so each kind names its descriptor. The job service needs no new parameter.
- **The header parser on the host (C7).** The host has to read the header before it picks a provider, and the core may not import `benchhand_kernel`. So the parser lives in `benchhand_core/kernel/header.py`, and the provider only checks the kernel it is sent.
- **Fixed caps (S1, S2, S4, S5).** 64 KiB of output per part, with lines cut at 4 KiB. The CPU count, at most 16, workers per server. A fallback grid of at most 2^24 cells. 1 GiB per file and 4 GiB per request. ADR-0026 makes them constants, and the values are estimates.
- **No diff while the seam is stubbed (T4).** `model.diff` returns its hash rows plus `unknown` rows until `bhn-0rovu` lands, and the rc.9 gate waits on that swap.
- **Release scope (lead, 2026-12-18).** `bhn-w137b` and `bhn-ktmb.speckit.implement.1` moved to `bhn-x4uy`, labelled phase-7, with rc.9 and `release:0.3.0` removed. `bhn-w137b` keeps a `related` edge to `bhn-4oypt` and to epic `bhn-ktmb`. New owner action `bhn-rla27` is labelled `human`.

## Owner questions

1. **Where do `model.export`'s STL and 3MF files go?** No storage place exists for them today: spec 003 FR-003 lists none, and staging and `sealed/` are wrong for a later export. Recommendation: `.benchhand/exports/<version>/`. That folder is machine data that no evidence credits, and the files can be rebuilt byte for byte from the version. Spec 003 would add it to FR-003. FR-065 and `bhn-3bcme` are written against this answer.

## needs-011

1. **A failed job's typed output (FR-064; critique C1).** On `main`, spec 011 FR-062 gives a `failed` or `cancelled` job `chain.job.not_succeeded` and leaves its output unused (`middleware/finaliser.py`, `_envelope_of`). FR-064 needs the finaliser to build an `error` envelope from that output when it is the tool's own typed failure result, without changing the job's terminal status or skipping the outbound steps. `bhn-2ari9` tests it and has a `related` edge to 011's implement step `bhn-mol-fvtx`. No spec 011 task exists yet, so the lead reconciles it.

## Cross-spec items for the lead

- **003**: `exports/` in FR-003, if the owner takes question 1's recommendation.
- **004**: three `OwnToolJobKind` members, which K1 (`bhn-d5n0h`) adds. A1 is in the lows bead.
- **010**: no producer task exists for the preflight accessor or the dispatch seam requested on `bhn-cy83`. `bhn-0rovu` keeps its `related` edge to the epic.
- **015**: the mixed-kernel fixture of FR-073 is for 015's compatibility suite. `bhn-cpd` has a `related` edge to `bhn-ynwu`.

## Checklists

The checklist step's files were missing, so this pass wrote `api-contract.md`, `security.md` and `build-kernel.md` and marked each item against the spec at `e33cd8857`, then re-marked them. `requirements.md` is unchanged.

| | Before | After |
| --- | --- | --- |
| Pass | 23 (16 requirements, 7 new) | 35 |
| Fail | 12 | 0 |

## Coverage

| FRs | Tasks |
| --- | --- |
| FR-001 to FR-005 | `bhn-bam64`, `bhn-v0fxe`, `bhn-31i8z` |
| FR-006, FR-007, FR-052, FR-063 | `bhn-1584q`, `bhn-31i8z`, `bhn-tea0d`, `bhn-lfnvm` |
| FR-008, FR-010, FR-072 | `bhn-75lt9`, `bhn-diqnh`, `bhn-0rovu` |
| FR-009 | `bhn-s63`, `bhn-1584q` |
| FR-011, FR-018, FR-066 to FR-068 | `bhn-kiv76`, `bhn-i7m`, `bhn-te6uy` |
| FR-012, FR-013 | `bhn-bjed`, `bhn-i7m` |
| FR-014, FR-055, FR-069, FR-071 | `bhn-qyl6p`, `bhn-te6uy` |
| FR-015, FR-016, FR-053 | `bhn-nob7x`, `bhn-xsyq3` |
| FR-017 | `bhn-diqnh` |
| FR-019 | `bhn-v0fxe`, `bhn-4vnd1`, `bhn-qyl6p` |
| FR-020, FR-059 | `bhn-12iil`, `bhn-0rovu` |
| FR-021, FR-058, FR-073 | `bhn-cpd`, `bhn-m7lig` |
| FR-022, FR-029 | `bhn-v0fxe` |
| FR-023 to FR-025 | `bhn-4vnd1`, `bhn-xsyq3` |
| FR-026, FR-027, FR-070 | `bhn-q5op3`, `bhn-3od4w`, `bhn-cpd`, `bhn-tvyop` |
| FR-028 | `bhn-0a0x4`, `bhn-1h3jy` |
| FR-030 to FR-033 | `bhn-ghdsf`, `bhn-3bcme` |
| FR-034 to FR-038 | `bhn-tvyop`, `bhn-2h1vj` |
| FR-039 to FR-042 | `bhn-bam64`, `bhn-8llvk`, `bhn-pljfv`, `bhn-0rovu` |
| FR-043 to FR-047 | `bhn-8zmmj`, `bhn-0ml`, `bhn-96l`, `bhn-a7y`, `bhn-3od4w` |
| FR-048 | `bhn-7rfwe` |
| FR-049 | `bhn-exb91` |
| FR-050, FR-054 | `bhn-4oypt` (rc.9); `bhn-w137b` and `bhn-rla27` (spec 42, phase 7) |
| FR-051 | `bhn-gykz4` |
| FR-057, FR-060 to FR-062 | `bhn-te6uy`, `bhn-q6w5z`, `bhn-d5n0h` |
| FR-064 | `bhn-nob7x`, `bhn-te6uy`, `bhn-2ari9` |
| FR-065 | `bhn-bam64`, `bhn-nob7x`, `bhn-3bcme`, `bhn-tvyop`, `bhn-2h1vj`, `bhn-pljfv` |
| Docs and integration | `bhn-ynb26`, `bhn-5q40`, `bhn-9mvu1`; the gate `bhn-y0xs5` |

FR-056 was removed by ADR-0026. SC-001 to SC-010 are checked by the closing test `bhn-9mvu1` and the gate. SC-009's index install is `bhn-w137b`'s, in Phase 7.

## The graph file

`tasks.graph.json` is regenerated from the live beads under `bhn-ktmb.speckit.implement`. It has 39 keyed nodes: T001 to T035 without T033, which is `bhn-w137b` and has moved, plus T036 to T040 for `bhn-2ari9`, `bhn-lfnvm`, `bhn-1h3jy`, `bhn-tea0d` and `bhn-hzhyw`. The eight enrolled beads stay `from_id` edges. The check maps each key to its bead and compares two sets of (from, to, type) triples, parent-child left out: every graph edge, and every live dependency of the 47 children. Both sets hold 160 edges and are equal. `bd dep cycles` finds none.

## Word growth

`spec.md` and `plan.md` went from 14,448 to 16,544 words, 14.5%. Most of it is the ten new FRs.

## Lows

`bhn-hzhyw` holds T8 and A1, with `related` edges to `bhn-nob7x`, `bhn-9mvu1`, `bhn-ynb26`, `bhn-te6uy` and `bhn-q6w5z`.
