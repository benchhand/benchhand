# ADR-0026: Threat model: honest mistakes, crashes, bugs and ordinary concurrent edits

Status: accepted 2026-12-06, owner-decided. Source: the owner's direction and clarification of 2026-12-06 on the security cut (epic `bhn-5wqf`), and the lead's cut plan with its binding rulings. It applies D3 of [the plan](../design-plan.md) to storage, providers, settings and diagnostics. It supersedes parts of [ADR-0020](0020-cel-rule-pipeline.md), [ADR-0023](0023-storage-layout.md) and [ADR-0024](0024-settings-tunable-limits.md), as decision 7 lists. Amended 2026-12-16, owner-decided: a gate re-hashes the sealed inputs it credits when it reads them (see the amendment). Amended 2026-12-22 by [ADR-0032](0032-git-store-and-project-format.md): decision 2's write, read and lock bullets and cut 5 (see the amendment of that date).

## Context

D3 says the gates aren't a security control, and the server doesn't defend against a malicious agent. The plan's provider section cites D3 when it drops slopvac's content-hash trust ceremony.

The specs drifted from D3 during Phases 2 and 3. They added defences against a hostile local user or a tampered file:

- held-folder walks, and inode and identity re-checks;
- owner, mode, ACL and link checks;
- a parser for git's own config, and protected ancestry;
- provider content pins;
- redaction scans;
- settings-driven work budgets, with a rule for which limits a project may raise.

These cost code (`storage/paths.py` alone is 1,165 lines) and user friction: required folder modes, and refusals on git layouts the parser didn't know. They also cost review time. Each one guards against someone who already holds the user's account, and that person can change anything benchhand reads anyway.

On 2026-12-06 the owner ruled that benchhand doesn't need to prove that files were never modified, because it is a CAD tool. Common security practice stays. Defences that add complexity or friction, such as required permissions or checks that git wasn't modified, go. So does any assumption that benchhand must prove the supply chain immutable. The test for each defence: would a normal, well-run open-source developer tool do this?

PR #207, unmerged, holds the number ADR-0025, for protected ancestry. It closes under this decision without merging.

## Decision

1. **The model.** benchhand defends against honest mistakes, crashes, bugs and ordinary concurrent edits. Examples: an agent that skips a step, a process killed mid-write, a full disk, a malformed or oversized file, an editor that saves while the server writes, and two server processes on one project. It doesn't defend against other local users, files tampered with on purpose, a hostile provider, a modified git or a compromised supply chain.
2. **What stays.** Common practice that keeps the CAD workflow resilient:
   - atomic writes (a temp file, fsync, rename, then a folder fsync) and the record transaction's journal, so a crash leaves a save whole or absent. Amended 2026-12-22 by ADR-0032: write plans and the one-path write replace the journal;
   - coherent reads: a reader of several record files checks the transaction generation before and after, and reads again once. Amended 2026-12-22 by ADR-0032: readers read immutable git trees;
   - one project lock, an exclusive `flock` on `.benchhand/lock` with a bounded wait, held by every mutating step and never by a CAD run or an ordinary reader. Amended 2026-12-22 by ADR-0032: the lock is in git's common dir. Superseded by security cut S26 (bead bhn-5wqf.26): there is no exception now, because the settler is deleted. History: the one exception was legacy recovery: while legacy flow state existed, the first flow read ran the locked settler first (cut 4), and if recovery couldn't run it refused rather than serve unsettled state;
   - containment of user-named paths: a path resolves inside its allowed root, or it is refused;
   - reads of regular files only, up to fixed caps, so a FIFO or a huge file can't hang a read or exhaust memory;
   - subprocesses run as argv, with no shell and with a timeout;
   - child-process cleanup: a provider's process group gets TERM, a grace period, then KILL, and is reaped;
   - credentials kept out of diagnostics: code never puts a value it handles as a credential into a log, finding or message, and a provider gets only the variables it is given (cut 9). Provider output and bounded input excerpts are shown as they are, not scanned or rewritten, and gitleaks covers the repository;
   - schema validation of every contract-shaped input (ADR-0017);
   - gitleaks, osv-scanner and CodeQL in CI, beside actionlint, zizmor, pinact, the release gate, provenance and REUSE.
3. **What goes, by class.**
   - **Tamper and identity proofs:** held-folder walks, inode and file-identity re-checks, folder chains synced from the root, and `SafeRoot`, `ProjectAnchor` and `StateAnchor`. Amended 2026-12-16: a gate re-hashes each sealed input it credits against its manifest when it reads it.
   - **Permission checks:** owner, mode, ACL and link checks, private file modes and umask rules.
   - **Git integrity:** the parser for git's config, protected ancestry and git version floors. benchhand runs `git` from `PATH` and takes its answer.
   - **Supply-chain trust:** `benchhand provider trust`, manifest content pins, the `config/trust` contract, the provider content-hash check and the environment allowlist refusals.
   - **Lock fences:** folder fences, the separate flow lock, the two-lock order, leases and object pins. The one project lock and a 24-hour GC grace replace them.
   - **Process-death proofs:** confirmed-exit proofs, the wait for pipe EOF at shutdown and the two-group lock.
   - **Secret scanning and masking:** the generic credential filter, finding redaction, private storage logs, value replacement in tails and logs, the credential-name quoting exception and the URL userinfo warning. benchhand does no secret detection, hiding or replacement; gitleaks in CI covers the repository.
   - **Settings-driven budgets:** user-tunable work caps, the audit byte budget and lock wait, and the rule for which limits a project may raise. Fixed constants replace the caps (decision 6, cut 8).
   - **Tamper test cases:** the CEL substituted-payload case, and mutant inventories for any defence above.
   - **Review routine:** hand-written mutation inventories, pasted red/green proofs and fail-open review rounds for hardening PRs. Normal behaviour tests (`docs/testing.md`) and cross-family review stay.
   - **CI:** the `trivy` workflow. The repo has no Dockerfile or IaC for it to scan.
4. **The steering rule.** `AGENTS.md` carries it word for word, and new hardening work is judged against it:

   > Protect against crashes, bad inputs and ordinary concurrent edits. Use simple containment, bounded I/O and waits, child cleanup, and keep credentials out of diagnostics. Don't require special permissions or prove that local files, Git or the supply chain were never modified.

5. **The upgrade rule.** Processes of the previous release don't honour `.benchhand/lock`. Stop every benchhand process of the previous release before the first run of a build that contains the project lock (slice S5). The release notes say so. Superseded by security cut S26 (bead bhn-5wqf.26): the legacy flow-state settler is deleted, so a build no longer takes the old `.benchhand/flow/.lock`.
   History: The legacy flow-state settler also takes the old `.benchhand/flow/.lock` without waiting, and refuses with `storage.busy` while an old process holds it.
6. **Binding cuts.** These settle the points left open in the cut plan's review.
   1. Provider authority stays. Runnable providers come only from installed plugins and the user's `providers.manifests`. A project's file narrows the set with `providers.select` and authorizes nothing. All other settings follow plain precedence.
   2. `benchhand provider trust` and the pins go. A pinned entry is read as its path, and `settings.provider_pin_ignored` is reported once per process. The notice writes no marker file, so `doctor` leaves `HOME` unchanged (009 SC-003). Slice S20 removed the command, the `provider.trust` tool and the `config/trust` contract.
   3. Coherent reads use the generation check, not a shared lock. Ordinary readers stay lock-free and work on read-only clones.
      Superseded by security cut S26 (bead bhn-5wqf.26): no flow read takes a lock now that the settler is deleted.
      History: Ordinary readers stay lock-free and work on read-only clones; the legacy settler of cut 4 is the one locked step a flow read can trigger.
   4. Superseded by security cut S26 (bead bhn-5wqf.26): the settler is deleted. A flow read or write no longer looks at `.benchhand/flow/commits/`, and `flow.legacy_state_unresolved` and the two `flow.legacy_settled.*` notices are gone. A record with legacy `.benchhand/flow/commits/` state, or one whose settle was interrupted, must complete a successful flow write or read under `rc/v0.3.0-rc.3` before you upgrade past rc.3. Only rc.3 settles it: S13 (#263, `a7c0061b`) is in rc.3 and not in rc.2. A build after rc.3 doesn't read `.benchhand/flow/commits/` or settle anything, and it refuses an interrupted settle's journal entry as `record.transaction_unrecoverable`. The decision-id allocator no longer lists that folder either, so a leftover entry has no effect.
      History: Legacy flow state under `.benchhand/flow/commits/` is settled automatically, under the lock, on the first flow read or write. A state the settler can't decide refuses with `flow.legacy_state_unresolved` and a manual fix. The settler is deleted one release later.
   5. The lock path is `.benchhand/lock` (decision 5). Amended 2026-12-22 by ADR-0032: the path is `<git-common-dir>/benchhand/<project-id>.lock`.
   6. GC skips an unreferenced object younger than 24 hours. That replaces pins and leases.
   7. A corrupt state database is moved aside, never deleted. A schema change never drops `jobs`.
   8. Fixed caps take today's defaults, with one exception: a single 4 MiB text-read cap serves record, flow and CEL source reads, in place of 1 MiB for flow files and 256 KiB for CEL sources. YAML is capped at depth 64 and 1,000 alias expansions, and a worker result at 8 MiB. `jobs.writer_wait_ms` and `jobs.writer_hold_ms` stay settings, because they bound waits.
   9. A provider's environment is a fixed set of non-secret names, the names in `providers.env_passthrough` and the `BENCHHAND_*` variables. The values aren't replaced or masked in stderr tails, findings or job logs, and there is no generic scanner.
   10. A finding quotes scalar values only, cut to the quote bound, and never a whole object or array. There is no credential-name exception.
   11. The audit records an unknown tool as `unknown_tool: true`, with no name and no hash.
   12. `config/trust` is deleted before the `v0.3.0` tag. If the tag comes first, the schema ships deprecated, with no consumers.
   13. A contract that breaks gets one version bump per release cycle, made by the first slice that breaks it. While benchhand is pre-release no contract moves to 1.0: a break on a 0.x contract bumps the minor version, and the breaking-change check accepts that (semver §4). This overrides ADR-0017's major-bump rule for 0.x contracts; slice S4 updates the check.
   14. PR #196 (folder fences) closes after the storage specs and the project lock land. The seal implementation bead carries the admission race test.
   15. A record journal in format `/1` has no after-state. Its one-time recovery after the upgrade restores as today, without the conflict check.

   The specs carry the requirement wording: 003, 004 and 005 in slice S2, and 001, 002, 007 to 011 and 014 to 016 in slice S3, under epic `bhn-5wqf`.
7. **What it supersedes.**
   - [ADR-0023](0023-storage-layout.md) decision 5: the "only copy" rule as it applied to `jobs`, the `leases` row and the memo note. Also decision 7's `.partial-<PID>` line, and the consequences that rest on them. ADR-0023 carries the new wording and an amendment note.
   - [ADR-0024](0024-settings-tunable-limits.md) decision 5: a project's file now follows plain precedence. The parts of decisions 2 and 8 and of the consequences that rest on it, and on `benchhand provider trust`, are superseded too. ADR-0024's amendment lists the retired keys and the new constants.
   - [ADR-0020](0020-cel-rule-pipeline.md): the tampered-bundle cases become stale-bundle cases, and the substituted-payload case is dropped.
   - Research sections 003 R16 (path safety), R17 (budgets, a full disk and cancellation) and R18 (tunable limits), 001 R17 (the write boundary) and 010 R17 (the provider's environment variables). Each gets a one-line "Superseded by ADR-0026" note at its heading in slices S2 and S3, and its text stays as history.
   - [ADR-0017](0017-contracts.md) is unchanged.

## Consequences

- The removal runs as slices S2 to S26 under epic `bhn-5wqf`, each green under `just check`. `storage/paths.py`, `storage/mainline.py`, `storage/fences.py`, `storage/bundles.py`, `flow/commits.py` and `flow/swap.py` are deleted along the way.
- The evidence reader refuses a check bundle whose files bit-rot or are edited by hand. It re-hashes them against the manifest (amendment, 2026-12-16). It re-hashes a version folder the same way, so it also refuses a changed record snapshot. The freeze-to-release digest still catches every change to cited evidence.
- A local user, or a provider the user installed, can change what benchhand reads or runs. That was always true for anyone with the user's account. The docs now say so.
- Git worktrees, submodules and new repository layouts work, because git reads them itself. A Git project without a working `git` refuses to seal, with a fix.
- A retired setting gives a `settings.retired_key` warning and is ignored, so an existing `benchhand.toml` keeps loading.
- Open PRs that only harden are closed or shrunk, as the cut plan lists.

## Amendment, 2026-12-16

Owner-decided, 2026-12-16, after the gate re-hash audit (bead `bhn-wg954`). Tamper evidence exists to catch an agent that cuts corners, which decision 1 covers. An example: an agent edits a failing check result to pass instead of fixing the design. A gate that credits a sealed file without hashing it can't tell that edit from a real result. So a gate re-hashes each sealed input it credits when it reads it:

- **A check bundle:** the evidence reader hashes the `result.json` bytes it parses against the manifest's `files`. It also hashes every other file the manifest lists. It skips a listed binary (`binaries`) that the clone lacks, since no gate reads one. The reader refuses the bundle as `packet.invalid` when the manifest doesn't list `result.json`, or a listed file is absent or differs. The bundle then credits nothing, and the reader forms no acceptance digest (bead `bhn-8zr4a`).
- **A stale bundle:** a bundle folder under `hw/checks/<V>/` that holds a `manifest.json` is stale when its sealed content can't be confirmed. That covers a manifest that doesn't read or binds another build, a `result.json` that is missing, unreadable, over the text cap or not JSON, and a listed file that is missing, unreadable or changed. The reader records each stale bundle with its kind: `full`, `fast` or `partial`. No consumer reads it as absent. A stale full check is a pending VOID on a staged gate of its version. Any stale bundle voids an approval on its version and keeps a provisional gate there from `full_passed`. A ledger entry that cites a stale bundle credits nothing. A folder with no `manifest.json` is a staged result, as the host's write path leaves one, and stays refused, not stale. A deleted manifest or bundle folder reads the same, a gap until the version manifest's `carried` list (audit gap G2, bead `bhn-nshgn`) names each bundle a seal carried.
- **A sealed version's folder:** before it reads the record snapshot, the reader hashes every file the version manifest lists, with the same skip for a binary the clone lacks. An LFS pointer to the listed sha256 counts as a binary the clone lacks. The reader parses the snapshot from the bytes it hashed, so a file saved after the check is never read, and the acceptance inventory takes the hashes it checked. These also fail the check:
  - a manifest key that names an entry in another case, checked before the binary skip;
  - a file in `record/` that the manifest doesn't list and that isn't OS or tool junk (the guideline loader skips the same junk);
  - a symbolic link anywhere in the version folder, the folder itself included, refused before it is followed, since a seal writes regular files only.

  The same check covers a version published under `.benchhand/sealed/versions/`. One call that reads a version more than once checks its folder once. The reader refuses a version that doesn't match as `version.file_changed`, never as not built. Each consumer fails closed:
  - The gates read every check bundle of the version as stale.
  - The approval binding reads the evidence as changed.
  - The freeze anchor reports the changed file.
  - The impact comparison has no side for the version.
  - An approval whose version's snapshot doesn't read or check is refused (audit gap G3, bead `bhn-2djw3`).

The re-hash covers the files a gate reads. It isn't a tamper proof, and it brings back none of decision 3's other proofs. It doesn't prove that a check ran either: an agent that rewrites a result and its manifest together still passes (audit gap G2).

The earlier text, kept as history:

- **Decision 3, tamper and identity proofs:** "held-folder walks, inode and file-identity re-checks, digest re-checks on read, folder chains synced from the root, and `SafeRoot`, `ProjectAnchor` and `StateAnchor`."
- **Consequences:** "A sealed file that bit-rots or is edited by hand is credited until `version.verify` runs or a release recomputes the acceptance digest. The freeze-to-release digest still catches every change to cited evidence."

## Amendment, 2026-12-22

Owner-decided, 2026-12-22 (design v8.3, O1 (a)); [ADR-0032](0032-git-store-and-project-format.md) records the design. It changes decision 2's bullets on writes, reads and the lock, and cut 5:

- **Writes.** Git objects and refs replace the record transaction's journal. Objects are synced before a ref names them, and each ref change is synced before the reply. Every file an editor or git may touch is written by a write plan or the one-path write, which classifies the path by its current bytes, never overwrites an editor's save, and keeps every displaced file under `.benchhand/recovered/` (for the machine library, `~/.config/benchhand/recovered/`). `write_atomic` stays only for benchhand's own files under `.benchhand/`.
- **Reads.** A reader resolves refs to OIDs once and reads immutable trees, so it takes no lock and needs no generation check.
- **The lock (cut 5).** The one project lock moves to `<git-common-dir>/benchhand/<project-id>.lock`, so two worktrees of one project share it. The wait stays bounded, at 10 s. It binds benchhand processes only. Git and editors don't take it, so every write to a path they may touch goes through a write plan or the one-path write, and every ref change is create-only or a matching update.

The one project lock, the 24-hour GC grace (cut 6) and the steering rule (decision 4) stand. The earlier text, kept as history:

- **Cut 5:** "The lock path is `.benchhand/lock` (decision 5)."
- **Decision 2:** the bullets on atomic writes with the record transaction's journal, coherent reads by the transaction generation, and one project lock on `.benchhand/lock`, as written above.
