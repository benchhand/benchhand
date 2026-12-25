<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Analyze: Provider runtime

The analyze pass for 2026-11-28. It applies the plan-level critique (C), the security review (S), the checklists (CHK), the task-level review (T), the ledger's 010 section and the handoffs other specs left for 010. Spec 011 is settled at `9fee8f37`, so its FRs are written against here, and no item waits on it.

The low findings are in one bead, `bhn-rfgw` ("010 low review findings"): C8 and T15.

## Findings

| Source | Severity | Disposition |
| --- | --- | --- |
| C1 | High | Fixed: plan.md block table (B6 and B8 wait only through their swaps on spec 004's pipes mode and item 28's locator; the digest dependency moves to B8). Tasks: `bhn-oqqf`, `bhn-alp5`, `bhn-mh02` split B6, the early locator task is `bhn-1jr5` and `bhn-utti` holds the digest link |
| C2 | High | Fixed: spec.md FR-019, FR-020, FR-023, FR-049; data-model.md connection states; research R6. Tasks `bhn-348m`, `bhn-0vaa`, `bhn-sr4h` |
| C3 | High | Fixed: spec.md FR-054, FR-065 and US8 scenario 3; research R5 and R16 (`infra.provider.*` for start and transport failures, spec 009's exit table). Tasks `bhn-mh02`, `bhn-mol-psm3.3`, `bhn-07u5` |
| C4 | High | Fixed: spec.md FR-066; plan.md conformance item 8; data-model.md `ProviderFileRead`. Task `bhn-itzf`, with `bhn-mol-psm3.3` and `bhn-gxh5` |
| C5 | Medium | Fixed: spec.md FR-036, FR-045; data-model.md `EnvironmentState`, `WarmStart` and key states; research R12. Tasks `bhn-wav`, `bhn-zpcr` |
| C6 | Medium | Fixed: spec.md FR-034. Tasks `bhn-utti` (built-in lock check), `bhn-mol-psm3.2` (locked and unlocked rebuilds) |
| C7 | Medium | Fixed: spec.md FR-043, A-7; research R13. Task `bhn-j2yg` |
| C8 | Low | Low bead `bhn-rfgw` |
| S1 | High | Fixed: spec.md FR-042, FR-045, new FR-074; research R13. Tests in `bhn-j2yg` (unauthorized location never started or built, link and `..` refused at launch), `bhn-zpcr`, `bhn-wav`, `bhn-gicu` |
| S2 | High | Fixed: spec.md FR-014, FR-015. Test in `bhn-mh02` (link, linked parent, FIFO, rewrite after reply) |
| S3 | High | Fixed: new FR-073; FR-004, FR-012, FR-023, FR-035 cite it. Seeded-secret tests in `bhn-q48e`, `bhn-mol-psm3.2`, `bhn-wav`, `bhn-07u5` |
| S4 | High | Fixed: spec.md FR-030, FR-039; research R9. Tests in `bhn-utti` (key, marker, pinned recheck), `bhn-mol-psm3.3` (admin on a shared or prebuilt environment), `bhn-5lyd` |
| S5 | Medium | Fixed: new FR-076, A-4, research R17. Test in `bhn-5by1` |
| S6 | Medium | Fixed: new FR-075, FR-036 to FR-038, research R9 (estimated bounds). Tests in `bhn-mol-psm3.2`, `bhn-wav`, `bhn-0qeu`, `bhn-oqqf` |
| S7 | Medium | Fixed: spec.md FR-029. Prose in `bhn-0vaa`. The consumer rule is under [For other specs](#for-other-specs) |
| CHK004 to CHK006, CHK010, CHK011, CHK013 to CHK015, CHK017, CHK020, CHK022, CHK023 | Fail | Fixed, re-marked pass with their FRs (checklists) |
| T1 | High | Fixed: `bhn-4d2` no longer blocks on `bhn-ufw`; related edge and `external_dependency` note |
| T2 | High | Fixed: the reference comparison moved from `bhn-33tz` to `bhn-80h7`; `bhn-oqqf` uses its own fixture, so `bhn-cgdm` no longer feeds it |
| T3 | High | Fixed: links moved from spec 009's epic to its leaf tasks (`bhn-ikuf`, `bhn-un52`, `bhn-5z9q`, `bhn-je3`, `bhn-dj6m`, `bhn-grp9`, `bhn-6u5n`, `bhn-mol-rk7c.1`, `bhn-vuf2`); `bhn-gxh5` waits on `bhn-gicu`; `bhn-gicu` and `bhn-k9ib` keep related links only. One task owns the CLI wiring: `bhn-07u5` |
| T4 | High | Fixed: `bhn-j2yg` uses `importlib.metadata` and tests a dotted entry point; `bhn-wav` waits on `bhn-j2yg`; the no-install, no-build and no-start cases are in `bhn-j2yg`, `bhn-zpcr` and `bhn-gicu` |
| T5 | High | Fixed: `bhn-utti`, `bhn-mol-psm3.3`, `bhn-5lyd`, which now waits on `bhn-0qeu` |
| T6 | Medium | Fixed: `bhn-mol-psm3.2` (held lock, hung build, cleanup, `stopped`), `bhn-wav` (all four states and reuse) |
| T7 | Medium | Fixed: `bhn-q48e` (persisted log, failure, cancel), `bhn-mol-psm3.2` (build output and progress), `bhn-wav` |
| T8 | Medium | Fixed: `bhn-mol-psm3.2` (rebuilds), `bhn-utti` (built-in lock check) |
| T9 | Medium | Fixed: FR-029 states the rule; `bhn-4d2` notes the consumers; seal and release hash bytes by spec 011 FR-051. The fact cache line is under For other specs |
| T10 | High | Fixed: `bhn-sr4h` `-k chain` test through `Chain.call` and `CallState.job_finaliser()` |
| T11 | Medium | Fixed: `bhn-falo` names `test_descriptors.py` (`bhn-y680`) and the annotations; `bhn-07u5` tests the budget, one audit and stamp, and the sync outbound path |
| T12 | Medium | Fixed: `bhn-80h7` (built-in inventory), `bhn-cgdm` (every invalid example), `bhn-gxh5` (every subcommand) |
| T13 | Medium | Fixed: named cases in `bhn-oqqf`, `bhn-alp5` (FR-006, FR-008, FR-018, FR-063), `bhn-mol-psm3.1` (FR-013, shutdown timers), `bhn-4sfp` (end of input), `bhn-mh02` (exact size, SC-008), `bhn-07u5` (protocol-error exit), `bhn-j2yg` (FR-046) |
| T14 | Medium | Fixed: `bhn-oqqf` no longer waits on `bhn-4sfp`, and `bhn-alp5` does; splits `bhn-alp5` / `bhn-mol-psm3.1`, `bhn-utti` / `bhn-mol-psm3.2`, `bhn-07u5` / `bhn-mol-psm3.3`; mounting checks left `bhn-j2yg` |
| T15 | Low | Low bead `bhn-rfgw` |
| Plan fixes S1 to S7 | | Fixed: FR-065, FR-063, FR-053, A-10, FR-067, A-11, Key entities |
| Ledger 009-M5 | | Fixed: FR-044 and A-10 name `Provider.Settings.ProviderSettings`; `bhn-rd74` relates to `bhn-ikuf` |
| Ledger 009-M6 | | Fixed: FR-036 (C5) |
| 005 handoff on `bhn-5by1` (plan M19) | | Fixed: FR-076 and the `bhn-5by1` tests |
| 004 handoff, provider id on `JobWork` | | Fixed: FR-047 and `bhn-sr4h` |
| 009 mount rule (`bhn-vuf2`) | | Fixed: FR-053, A-7 and the edge case. Spec 009 owns the core-command provider-name rule; this spec owns the mount and the entry-name rule, which is uniqueness within a manifest |
| 009 swaps `bhn-mol-rk7c.7` and `.8` | | Fixed: `bhn-j2yg` and `bhn-mh02` carry the tests those swaps run through, and name them in their notes |
| Lead ruling 1, gates | | Fixed: Phase 2 gate `bhn-mol-psm3.4`, Phase 3 gate `bhn-mol-psm3.5`; `bhn-hmx5` waits on every task |

Counts: 37 rows fixed, 2 to the low bead, none deferred or rejected. The fixed rows hold 28 high and medium review findings (C1 to C7, S1 to S7, T1 to T14), the 12 failed checklist items in one row, and 9 ledger, handoff and ruling items.

## Fix pass 2: the analyze check

The analyze check (`analyze-check.md`, GPT-6.2-sol) found four high and five medium gaps in the fixes above. It raised no low findings, so the low bead `bhn-rfgw` is unchanged.

| Check finding | Severity | Disposition |
| --- | --- | --- |
| C4 | High | Fixed (lead ruling): spec.md FR-066; plan.md conformance item 8; data-model.md `ProviderFileRead`. The lock a cold build reads is reported with the settings and manifests. The tool body opens each file through spec 011's step-interface opener, as spec 002 and spec 007 do. The host and the builder use that handle's bytes and never open the path again, and a changed manifest or lock is refused before negotiation. Tests: `bhn-itzf` (the lock in the report, no reopen, the builder gets a copy, lock mismatch before `initialize`) and `bhn-mol-psm3.3` (the body uses the chain's handles; a changed manifest is refused before negotiation) |
| S1/T4 | High | Fixed (lead ruling): spec.md FR-045, FR-074; research R13; data-model.md `UnauthorizedLocation` and a validation rule. Spec 009's loader hands over a read-only list of the locations it did not authorize, each with its reason. The host reads no manifest at those locations and grants them nothing, and the UNKNOWN finding names them. Tests: `bhn-j2yg` (stub list), `bhn-zpcr` (inspection), and `bhn-gicu` through the real loader (no install, download, build or start; no file opened; no cache folder). Spec 009's side is under For other specs |
| S4/T5 | High | Fixed (lead ruling): spec.md FR-030; research R9; data-model.md `EnvironmentKey`. The resolved set holds each distribution's name, version, wheel sha256 and source, from the lock or `uv pip compile --generate-hashes`. Test in `bhn-utti`: equal versions with a different wheel hash give two keys, and a ready folder isn't reused across them. quickstart §7 shows the case |
| T3 | High | Fixed: `bhn-gicu` and `bhn-07u5` descriptions name the live `related` leaf edges (`bhn-un52`, `bhn-ikuf`; `bhn-5z9q`, `bhn-je3`, `bhn-dj6m`, consumer `bhn-vuf2`). The instruction to add a `blocks` edge is removed. No edge changed |
| S5 / 005 | Medium | Fixed (lead ruling): spec.md FR-076 refuses any link, one whose target stays inside the package included; `bhn-5by1` tests the in-root link. The policy-read negatives (no start, `..`, leading `/`, any link, a non-regular file) are written into FR-072. Their tests are deferred to the spec that adds the field, which also schedules the first policy provider. No phase has one yet (spec 001's plan, M13), and Phase 2 doesn't read a contribution. A line for spec 002 is under For other specs |
| S6 | Medium | Fixed: spec.md FR-075 and its edge case; research R9; data-model.md validation rule. The pool's queue holds one entry per key, at most 16 distinct keys across all providers. Each provider's waiting requests have a queue bound, 64 to start. A request past either bound gets the new host diagnostic `provider-busy` (`infra.provider.busy`). A cancelled waiter leaves the queue with nothing sent, and doesn't cancel a build others wait on. Tests: `bhn-mol-psm3.1` (in-flight queue), `bhn-wav` (pool queue, saturated with 17 distinct keys), `bhn-0vaa` (protocol §10). Re-check (lead): the 16-key total cap added |
| S7/T9 | Medium | Fixed on 010's side: spec.md FR-029 names each consumer's Phase 4 acceptance and the host's side; `bhn-mol-psm3.3` tests that a provider without a digest is stamped without one. The consumer tests are lines for spec 011 and the fact cache under For other specs. No launch attestation is added |
| T11 | Medium | Fixed: `bhn-07u5` adds the over-budget refusal with a resident provider: no host lease and no dispatch |
| C3 / 009 mount | Medium | Fixed: quickstart §8 shows the duplicate nested entry rule and points the core-command name to spec 009; §10 and §7 use `infra.provider.spawn_failed` and `infra.provider.environment_failed`. `bhn-j2yg`'s stale description line is replaced; its acceptance already tests that duplicate entries are refused and the other entries stay |
| Checklist sample CHK006, CHK010, CHK014, CHK015 | Partial | Fixed with C4, S1/T4, S4/T5 and S6 above; re-marked pass with a fix pass 2 note |
| Deferrals | | FR-072: as S5 / 005 above. S7/T9: as above. Artifact placement stays the catalogue owner decision |
| Owner decisions | | Recorded under [Owner questions](#owner-questions) |

Counts: 9 check findings fixed, the 4 partial checklist items re-marked, no finding rejected. One deferral: FR-072's policy-read tests, to the spec that plans the first policy provider.

Lead technical decisions in this pass: the C4, S1/T4, S4/T5, T3 and S5 rulings above. Every new test names an existing task; no task or edge was added.

Graph check: `tasks.graph.json` was patched from the live beads (`bd list --parent bhn-mol-psm3 --json`). The description and acceptance of the 10 edited file nodes now equal the live text; `bhn-wav` is a pre-existing bead referenced by ID, so its text isn't in the file. The file's 38 nodes map to live children, and its 151 edges equal the 151 live non-parent edges. `bd dep cycles` finds none.

## Decisions taken here

- Start and transport failures carry `infra.provider.<name>`; the protocol §10 names stay (FR-065). This meets spec 009 FR-006 without a code list in the CLI.
- The entry-name rule is uniqueness within a manifest, because an entry lives under `benchhand <provider>` and can't shadow a core command (FR-053).
- An `admin` entry can't run on a shared or prebuilt environment (FR-039).
- *(Superseded 2026-12-20, bead `bhn-tiz66`: the refusal `infra.provider.manifest_changed` is removed; the host reports the sha256 discovery read, and an edit takes effect after a restart, FR-066.)* The host compares the bytes spec 011's step interface hashes with the bytes it validated, and refuses a changed manifest with `infra.provider.manifest_changed` (FR-066). This is how discovery at server start meets spec 011 FR-065.
- The bounds of FR-075 start as constants, research R9's estimates, measured at the Phase 4 gate, as the lead ruled for spec 002's limits.
- The Phase 2 gate's real-record smoke is the read-only `record migrate` dry run; the Phase 3 gate's is `benchhand doctor --json` with a `providers` table.

## Checklists

| | Before | After |
| --- | --- | --- |
| Pass | 12 | 24 |
| Fail | 12 | 0 |

`requirements.md` (16 quality items) stays all pass.

The analyze check marked 4 of those 24 partial: CHK006, CHK010, CHK014 and CHK015. After fix pass 2 they pass again, so the count is 24 pass, 0 partial, 0 fail.

## Coverage

| FRs | Tasks |
| --- | --- |
| FR-001, FR-042, FR-043, FR-046, FR-074 | `bhn-j2yg`, `bhn-gicu` |
| FR-002, FR-004, FR-024, FR-025 | `bhn-oqqf`, `bhn-iqe2` |
| FR-003, FR-005 to FR-009, FR-018, FR-063 | `bhn-alp5`, `bhn-1rpj` |
| FR-010 to FR-013, FR-022, FR-023 | `bhn-mol-psm3.1`, `bhn-4sfp` |
| FR-014 to FR-017, FR-065 | `bhn-mh02` |
| FR-019 to FR-021 | `bhn-348m`, `bhn-rd74`, `bhn-0vaa` |
| FR-026 to FR-028, FR-064 | `bhn-funs` |
| FR-029 | `bhn-4d2`, `bhn-1rpj`, `bhn-0vaa`, `bhn-mol-psm3.3` |
| FR-030, FR-039 | `bhn-utti` |
| FR-031, FR-034, FR-035, FR-038, FR-075 | `bhn-mol-psm3.2`, `bhn-utti` |
| FR-032, FR-033 | `bhn-5lyd`, `bhn-1jr5`, `bhn-k9ib` |
| FR-036, FR-037 | `bhn-wav` |
| FR-040, FR-041 | `bhn-vnfb`, `bhn-4sfp` |
| FR-044 | `bhn-rd74` |
| FR-045 | `bhn-zpcr`, `bhn-j2yg`, `bhn-gicu` |
| FR-047 to FR-050 | `bhn-sr4h` |
| FR-051 to FR-054 | `bhn-falo`, `bhn-mol-psm3.3`, `bhn-07u5`, `bhn-yogm` |
| FR-055, FR-056, FR-069 (runtime) | `bhn-4sfp` |
| FR-057, FR-059 | `bhn-33tz` |
| FR-058 | `bhn-cgdm`, `bhn-0vaa` |
| FR-060, FR-061 | `bhn-80h7` |
| FR-062 | `bhn-1rpj`, `bhn-yogm` |
| FR-066 | `bhn-funs`, `bhn-itzf`, `bhn-mol-psm3.3`, `bhn-gxh5` |
| FR-067, FR-068 | `bhn-1v08`, `bhn-mol-psm3.4` |
| FR-069 (host) | `bhn-niaz` |
| FR-070 | `bhn-gxh5` |
| FR-071 | `bhn-0qeu`, `bhn-yogm` |
| FR-072 | Deferred to the spec that plans the first policy provider, no phase yet, as the spec says; its negatives are written in FR-072 |
| FR-073 | `bhn-q48e`, `bhn-mol-psm3.2`, `bhn-07u5` |
| FR-075 | `bhn-mol-psm3.2`, `bhn-mol-psm3.1`, `bhn-wav`, `bhn-0vaa` |
| FR-076 | `bhn-5by1` |

## needs-011

None. Spec 011 is settled at `9fee8f37`, and this pass writes against its FR-049, FR-051, FR-062, FR-064, FR-065 and FR-066.

## For other specs

- **Spec 30, fact cache `bhn-ufw`** (S7, T9): key facts by `codeDigest`, and treat an absent digest as no cached fact. The bead has no spec yet, so it isn't edited here; `bhn-4d2` relates to it. Fix pass 2: its acceptance needs a test that an absent or a differing digest gives no cached fact (FR-029).
- **Spec 009, `bhn-mol-rk7c.7` and `.8`**: cite `bhn-j2yg`'s launch-side authority tests and `bhn-mh02`'s `-k failure` test, whose start failures now carry `infra.provider.*` codes.
- **Spec 009, `bhn-un52` and `bhn-ikuf`** (re-check, S1/T4): the lead recorded the `UnauthorizedLocation` producer obligation as a note on both beads; the line below is what those notes carry.
- **Spec 009, `bhn-un52` and `bhn-ikuf`** (fix pass 2, S1/T4): besides the authorized locations, the loader hands discovery a read-only list of the locations it did not authorize, each with its reason, as `UnauthorizedLocation` values. `test_project_only_manifest_location_not_handed_to_discovery` then also checks that the location is on that list with its reason. Discovery only reports the listed locations. `bhn-mol-rk7c.7` can assert that the location appears in the inspection and nothing starts. The doctor's providers table (`bhn-grp9`) shows each listed location with its reason (FR-045, FR-074).
- **Spec 011, the provenance step (`bhn-6kr3` and the provenance step task)** (fix pass 2, S7/T9): a test that a `ProviderUse` without a code digest is stamped with no digest, and never compared as equal to another. Spec 011's FR-051 tests for seal, freeze and release already hash the bytes. 011 needs no FR change.
- **Spec 002, FR-039** (fix pass 2, S5): when the host reads a policy provider's bundle from its package, FR-072's negatives apply. Their tests go with the first policy provider: the read leaves the provider stopped, and a path with `..`, a leading `/`, any link, or a non-regular file is refused.

## Owner questions

The analyze check found that several rules in this spec change what a user sees. Each is written into the spec as recommended below. The owner confirms or changes it before approval.

1. **Name ties** (FR-043, FR-053). Two listed manifests, or two registered packages, with one name: both are refused, and the finding names every source. Two `cli` entries with one name in a manifest: both are refused, and the provider's other entries stay. *Recommendation:* keep both rules. Picking one silently would run code the user didn't choose.
2. **Unauthorized providers in doctor** (FR-045, FR-074). A manifest location that only a project's `benchhand.toml` names shows in doctor as the location and its reason, not as a provider, because the host doesn't read its manifest. A check that needs it gives UNKNOWN with `infra.provider.unauthorized`, and the fix says to add the location to the user's `benchhand.toml`. *Recommendation:* accept. Reading a project-supplied manifest to show its name adds nothing that authorizing it wouldn't give.
3. **Refusals instead of fallbacks** (FR-039, FR-066, FR-065). An `admin` subcommand on a shared or prebuilt environment is refused (`provider.cli_admin_shared_env`) rather than run on a private copy. A manifest or settings file that changed since discovery is neither refused nor reloaded: the refusal `infra.provider.manifest_changed` is superseded (2026-12-20, bead `bhn-tiz66`), and an edit takes effect after a restart. A lock whose bytes don't match its sha256 fails the build (`infra.provider.environment_failed`, FR-076). Every load refusal is an `infra.provider.*` code and exits 2 under spec 009's table. *Recommendation:* accept all three; a restart picks up a changed file.
4. **Source builds and drift** (FR-034, FR-076). A dependency that has only a source distribution builds only when the user allows it. The spec doesn't yet say how. A third-party provider without a lock may resolve a different set on a rebuild, and the stamp shows the new key. *Recommendation:* off by default, allowed per provider by a `providers` setting in the user's `benchhand.toml` only, under FR-074's authority rule. Accept the drift for unlocked third-party providers; built-ins ship locks.
5. **What users see of provider output** (FR-073). Findings and the terminal get the filtered tail, credential-shaped values replaced and capped at 4 KiB, never raw output. *Recommendation:* accept. The full filtered text is in the host log.
6. **Starting limits** (FR-075, research R9). A build 15 minutes, the lock wait 15 minutes, a download 10 minutes and 2 GiB, a warm-up pool of 4, a build queue of 16 distinct keys across all providers, and a queue of 64 waiting requests per provider. Past either queue a request fails with `infra.provider.busy`, which is a new code. *Recommendation:* host constants as estimates, measured at the Phase 4 gate, as for spec 002's limits. Accept `provider-busy` as the protocol's eighth host diagnostic.

## Owner decisions

Recorded from the Plannotator Inbox reply `msg_01M8JM09P9ZTKBQ7B5S5PGW0FB`, 2026-11-28. The owner approved this spec for implementation.

- Q1 name-tie refusals: both kept.
- Q2 unauthorized provider locations: the owner asked why, and whether an explicit trust command would be easier. The lead explained the reason and proposed `benchhand provider trust <location>`; pending in `msg_01M8JM24A8XJTV534E64ERQK26`.
- Q3 refusals instead of fallbacks: accepted.
- Q4 source builds by opt-in and unlocked drift: accepted.
- Q5 filtered 4 KiB output tail: accepted.
- Q6 starting limits: Owner: accept for now; make the values tuneable and re-verify them later. Applied through the shared tunable-limits registry (spec 009) and the re-verification bead; the lead's read-back of the registry design is pending in `msg_01M8JM24A8XJTV534E64ERQK26`.
- Approval: approved for implementation.

### Owner decisions: applied (2026-11-29)

Recorded from the Plannotator Inbox reply `msg_01M8KDKC7846J17BX5HXGJJ69C`.

- Q2 unauthorized provider locations: the owner chose `benchhand provider trust <location>`. It shows the location, the manifest's name and its SHA-256, and adds the location to the user's `benchhand.toml` only after the user confirms in a terminal, or gives `--yes` in one; over MCP it is refused. Applied in FR-045, FR-074, the clarification of 2026-11-29, data-model (`ManifestIdentity`, `UnauthorizedLocation`, `manifests`, the validation rule), research R13 and quickstart 8. Spec 009 owns the command (its FR-078, bead `bhn-kfd6`). This spec's manifest identity read is bead `bhn-w043`. Its tests show that nothing past the manifest is read and nothing starts. Spec 009's command tests show that nothing runs before the confirmation and that an MCP call is refused.
- Lead, 2026-11-29: the user's file may name a location by an absolute path, which `provider trust` writes; a project's file keeps relative paths.
- Q6 starting limits: applied through [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). Each FR-075 bound and host timer is a `providers.*` registry entry, listed in research R9 with its default and ceiling. The hook deadlines and the protocol's framing limits and `maxInFlight` cap stay outside the registry, for the reasons R9 gives. The task beads that set them carry a note pointing to the registry.

### Review of the owner-decisions branch: applied (2026-11-29)

An independent review found the branch not ready; the lead ruled on each finding.

- **High, trust named a path, not the bytes reviewed.** A trusted location is now a `PinnedManifest`, the path and the SHA-256 the user saw. Launch and the inspection refuse a manifest whose bytes differ with `provider.trust_stale`, and the fix runs `provider trust` again. FR-045 names the limit that remains under the single-user trust model. The pin covers the manifest, and the environment key's wheel hashes cover the code a manifest pins by wheel. A local source tree edited after trust isn't covered. FR-046 says the pin is authorization, not a content hash. Applied in FR-045, FR-046, FR-074, data-model (`manifests`, `PinnedManifest`, `TrustStale`, a validation rule), research R13 and quickstart 8. Bead `bhn-w043` now builds the pin check with its tests, and spec 009's `bhn-kfd6` tests a changed manifest after confirmation, then a launch.
- **High, a project could raise safety caps.** A project's file may lower each of this spec's limits and may raise none (research R9; spec 009 FR-074). FR-075 now names each queue cap by its registry entry, and says the entry's ceiling is the hard cap on its value.
- **Lead ruling, hook deadlines.** The class defaults of FR-019 are registry entries, `providers.hook_timeout_s` (300 s, ceiling 4,800) and `providers.long_hook_timeout_s` (3,600 s, ceiling 57,600), and neither may be raised by a project. A method's own deadline in `timeouts` stays within its class ceiling, and a project's file may only lower it. This replaces Q6's note that the hook deadlines stay outside the registry. Applied in FR-019, research R6 and R9, and data-model `timeouts`; beads `bhn-348m` and `bhn-rd74` carry the note.
