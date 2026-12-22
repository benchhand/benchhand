# ADR-0032: The project is TOML and Markdown in a folder, and its git repo is the version store

Status: accepted 2026-12-22, owner-decided. Source: the v8 data-model design, version 8.3 of 2026-12-22 (epic `bhn-yxm1r`), sections 1 to 12, which the owner approved on 2026-12-22 with the answers to O1 (a), O2 (a), O3, O5 (a), O6 (a), O11 (a), O13 (b) and O18 (b). It supersedes [ADR-0019](0019-scoped-reapproval.md) and [ADR-0023](0023-storage-layout.md). It amends [ADR-0006](0006-providers-everywhere.md), [ADR-0014](0014-flow-rules-cel.md), [ADR-0020](0020-cel-rule-pipeline.md), [ADR-0021](0021-assembly-operation-kinds.md), [ADR-0026](0026-threat-model.md), and D3, D6 and D14 of [the plan](../design-plan.md). Constitution 2.0.0 carries the principles that change. [ADR-0017](0017-contracts.md) is unchanged. The decisions still open (O4, O7 to O10, O12 and O14 to O17) aren't decided here, and each section below that depends on one names it.

## Context

At `917f18f70`, a project keeps its authored record in `design/` and its own store beside it (ADR-0023): sealed versions under `.benchhand/sealed/`, an object store, `releases/<REV>/`, a record transaction journal and `state.sqlite`. The record formats are YAML. The flow is `flow.yaml`, gates have modes in `hw/policy.yaml`, and a design change reopens the approvals it touches (ADR-0019). The core's `storage/` package alone is 10,621 lines.

Most projects already live in a git repo. Git already gives immutable commits, refs that are updated by compare and swap, and push and fetch. The v8 design makes that repo the store and the record a folder of plain TOML and Markdown. Every byte layout, ref and recovery rule below was reviewed from v4 to v8.3 and measured against pygit2 1.21.1, libgit2 1.9.8 and git 2.50.1 in scratch repos. The measurements of v8 and v8.1 ran on Linux only, so their macOS behaviour stays unmeasured until CI runs on macOS (M1.7, M2.1).

Prefixes used below: `<P>` = `refs/benchhand/<project-id>`, `<W>` = `<P>/wt/<wtid>` with `<wtid>` the worktree id (decision 20), and `<pfx>` = `[git] tag_prefix`, default `v`.

## Decision

### The project folder

1. **Layout.** A project is a folder, which may be a subfolder of the user's repo:

   ```
   <project>/
     benchhand.toml                 [project] id, units, identity; [machines], [source], [build], [git], [store], [retention], [flow] stage
     flow.toml                      checks per milestone ([save], [build], [release]); [[stages]] and [[transitions]], optional
     spec.md                        the brief
     requirements.toml              [REQ-nnn] tables
     decisions/DR-nnn-<slug>.md     TOML front matter between +++ lines, then Markdown
     assembly.toml, assembly/<sub>.toml
     materials.toml  interfaces.toml  machines.toml
     parts/<PN>/part.toml           part fields, [parameters], [inputs], [hints.<process>]
     parts/<PN>/model.py            or parts/<PN>/<file>.step for an imported part
     lib/  assets/  rules/<name>.cel.toml
     .benchhand/version/            committed, generated at each named save
     .benchhand/{cache,tmp,large}/  .benchhand/jobs.sqlite   local, git-ignored
     .benchhand/recovered/          every file a write plan displaced; removed only by the user
     exports/                       release zips, git-ignored
   ```

   The project lock is `<git-common-dir>/benchhand/<project-id>.lock`, the worktree id is `<gitdir>/benchhand/worktree-id`, and the user's machine library is `~/.config/benchhand/machines.toml`.
2. **Formats.** TOML for files people read or edit, JSON for machine files. The project formats and the runtime use no YAML: `flags.yaml` becomes flagd JSON, and the shipped flow and its rule lists move to TOML. `reference/`, GitHub Actions and tool configs keep their YAML. `tomllib` reads under the 4 MiB text cap (ADR-0026 cut 8), and `tomlkit` writes. TOML has no null, so an optional field is omitted.
3. **Source.** Source is the authored paths above, `lib/**`, `assets/**` and the `[source] extra` globs. A file that a model opens is source too: `[build.inputs]` names it as a path inside the project, and a part's `[inputs]` table binds the model parameter that receives the staged copy. An input outside the project is refused at save with `save.input_outside`. `[source] no_redistribute` globs mark source that is committed but left out of the zip.
4. **Identity and location.** `project.open(init=true)` writes `[project] id = "<ulid>"`. The id names the private refs and the lock, so renaming the folder keeps the history. Each worktree records the project's path in `<W>/location`. Opening a copied folder in the same worktree writes nothing and returns `project.moved`. `relocate=true` moves the record, and is refused while a restore or save is pending (`project.pending_work`). `new_id=true` gives a copy its own id, and the copy must also choose a new `tag_prefix`.
5. **The store is the repo.** Open calls `pygit2.discover_repository`. With no repo, it initialises one with an unborn `main` and `[git] branch = "always"`. Open refuses, before any write, a bare repo, a repo libgit2 can't open (reftable refs give `git.unsupported_repo`), and a sparse checkout that hides a source path (`git.sparse_checkout`). The first named save appends `.benchhand/*`, `!.benchhand/version/` and `exports/` to `<project>/.gitignore` and never rewrites a rule.
6. **Ignore rules and hosts.** A repo ignore rule never drops a named source file: capture keeps it, and the reply warns `save.source_ignored`. Glob matches leave out what an ignore rule hides. Authoring runs on macOS and Linux, and a named save refuses names that collide by case or aren't portable to Windows (`save.path_not_portable`).

### The data model

7. **One source for every shape.** TypeSpec defines every shape: the project files under `contracts/project/`, the process plugin shapes under `contracts/process/`, and every JSON document benchhand writes under `contracts/store/`. The Pydantic models are generated (ADR-0017). A named save derives one canonical JSON document per entity, keyed by id, with nesting of at most two levels.
8. **Entities.** Requirements (`REQ-nnn`), decisions (`DR-nnn`), parts (`PN`, with `supply` = `make`, `buy` or `existing`), hints per process, parameters, input bindings, subassemblies, occurrences (with `role` = `product`, `kit`, `context` or `tooling`), joints, kit lines, materials, machines, interfaces (`IF-nnn`), assembly operations, flow stages and flow transitions.
9. **Representable or not.** A TOML parse error, a duplicate id across files or an assembly cycle can't be held as one document per key, so the named save is refused with `save.invalid` and a draft keeps the bytes. A schema or reference failure is representable: the save goes ahead, records the failure, and the failure blocks release.
10. **Parameters are TOML-authoritative.** The kernel receives exactly the `[parameters]` table plus the bound inputs, never the model's `PARAMS` defaults. A parameter the model reads but TOML lacks fails the part with `parameters.missing`.
11. **Sourcing and role are separate.** `supply` says where a part comes from and `role` what an occurrence is to the product. `existing` defaults to `context`. The *product tree* (`product` and `kit` occurrences) gives `step/product.step`, the product GLB and the BOM. The *scene tree* holds every occurrence, and interference runs on it. An instance path joins occurrence ids with `/`.
12. **Derived, never authored.** BOM rows, revisions, features, mass and a decision's `superseded` status are derived. `bom.csv`, `verification.csv`, an authored `rev` and an authored BOM for placed parts are removed.
13. **Assembly operations (O13 (b)).** ADR-0021's 13 kinds are `[[operation]]` tables in `assembly.toml` and `assembly/<sub>.toml`. The array order is the assembly sequence. The kinds and their field rules live in `contracts/project/`. Two save checks cover them: `assembly_operations` for the fields of each kind, and `assembly_order` for order, closure and access. A tool named in `tool_access` has an unknown reach, so it gives `unknown` with `access.reach_unknown`.

### Checks and results

14. **Check lists are data.** `flow.toml` holds the `[save]`, `[build]` and `[release]` check lists and their `[args]`. Save and build checks only record. The release checks are what `release.approve` reviews.
15. **Results are honest (constitution V).** A result has `status` = `pass`, `fail`, `warn`, `unknown` or `not_applicable`; `not_applicable` carries a reason, and `basis` names where a limit came from. Before dispatch, a build derives its expected (check, subject) pairs. A missing result is `unknown` with `check.not_run`, a duplicate is `fail`, and an aggregate of passes and unknowns is `not_assessed`.
16. **Every handover file is planned before dispatch.** A planned role with no bytes is `fail` with `output.missing`, and a build that lacks a planned output is a failed build: it is recorded under `<P>/build-failed/` and never attached.
17. **Release reading (O11 (a)).** A release check passes only when every result it covers is `pass` or `not_applicable`, or is a `warn` or `unknown` that a person waives per (check, subject) with a reason. The release lists every waiver.
18. **Credit by criterion.** A requirement is *measured* only when a check that establishes its `quantity` reports a value inside the requirement's own `limit`. An empty `verified_by`, an unknown result or a missing limit is *unknown*. A waiver makes it *waived*, never *measured*. `status = "met"` is the author's assertion, and the report shows it as asserted.

### The version store

19. **Refs.** Every ref is create-only or a matching update:

    | Ref | Points to |
    |---|---|
    | `refs/heads/<branch>` | the user's branch, moved by a matching update at a save (decision 31) |
    | `refs/tags/<pfx><semver>` | annotated tag object → version commit |
    | `refs/tags/release/<pfx><semver>` | annotated tag object → build commit |
    | `<P>/builds/<version-oid>`, `<P>/build-failed/<version-oid>/<ulid>` | build commit, parent = the version commit |
    | `<P>/drafts/<wt>/<ulid>` | draft commit, source only |
    | `<P>/results/<wt>/<op_id>` | the stored reply of a save, restore, decision write or flow move |
    | `<P>/release-pending/<semver>` | the stored approval and the exact `manifest.json` bytes |
    | `<P>/deleted/<tag-object-oid>`, `<P>/retired/<tag-object-oid>` | tombstones and retired tag objects |
    | `<W>/location`, `<W>/head`, `<W>/intent`, `<W>/pending-save` | per-worktree state |

20. **Per-worktree state lives in the common dir.** `<W>` is a `<P>` ref, so every worktree's `git gc`, `git worktree prune` and `git maintenance` treats it as a root. `refs/worktree/…` is not used, because a `git gc` in another worktree prunes what only those refs name. `<wtid>` is a random id that the first open writes to the worktree's own git dir, create-only. `git worktree move` keeps it, and `git worktree remove` or `prune` deletes it. Benchhand reads and writes only its own `<W>`. A sweep clears the state of gone worktrees on open, delete and `benchhand gc`, and names what it cleared (`worktree.gone_cleared`).
21. **Commits and documents.** A version commit's tree is the parent's tree with the captured source paths replaced or removed, plus `.benchhand/version/` (`manifest.json`, `checks.json`, machine snapshots and entity JSON). The first version commit has no parent. The manifest is `benchhand.version/2`, with `project_id`, `inputs` and the line edges `previous` and `merged`. The tag object's message is JSON `{op_id, author, bump, project_id}`. The build tree is `benchhand.build/1`.
22. **Build identity.** A build is keyed by its version's commit OID. Attach, diff, verify and release require `build.parent == receipt.recipe.version_commit == peel(refs/tags/<pfx><semver>)`; a mismatch is `build.wrong_version`. The release tag targets the build commit, so a zip is bound to one build. An output of 50 MB or more goes to `.benchhand/large/<sha256>`, synced before the build commit that points to it.
23. **Durability.** Barrier B1 syncs every object of a step before a ref names it. Barrier B2 syncs each ref change, and `packed-refs` on a delete, before the reply. On macOS benchhand adds `F_FULLFSYNC`. `published` in a reply says whether the user-visible commit point is in place: a sync failure after it gives `store.sync_failed` with `published: true`. The tests check the order and kill real subprocesses. No claim is made about power loss.
24. **Reads take no lock.** A reader resolves refs to OIDs once and reads immutable trees. There is no index cache.

### Names and tags

25. **Versions are semver.** The entity diff against `previous` suggests the bump, and the caller may choose any unused, valid version above `previous`. The first version is `0.1.0`. A save with no change in source or in the resolved machine snapshot is refused with `save.no_change`; a snapshot-only change is a patch. Version tags and release tags are create-only, and `tag_prefix` contains no `/`. A tag under the prefix whose target has no manifest, or another `project_id`, stops the save with `git.tag_prefix_conflict`. A name held by a tag, a tombstone, a retired tag object or a fetched remote tag is refused with `save.version_taken`.

### Writes

26. **One project lock.** Every mutating step holds one exclusive `flock` on `<git-common-dir>/benchhand/<project-id>.lock`, bounded at 10 s, then `storage.busy`. No CAD run and no reader holds it. It binds benchhand processes only, so every write to a path an editor or git may touch goes through a write plan or the one-path write. Every mutator settles a pending save before it writes, and refuses while `<W>/intent` exists.
27. **Benchhand never deletes a displaced file.** A write plan lists, per path, the expected and target blobs and modes. It classifies each path by its current bytes: at the goal it is done, at the start or absent it is applied, and anything else is `write.conflict`. Each displacement goes into a fresh slot under `.benchhand/recovered/`, with a slot record written first and a check record after the hash. A put-back keeps the slot's name. Completion keeps every slot. `benchhand recovered list` reads the records after the plan is gone, and `benchhand recovered clear` is the only removal. It is a CLI admin command with no MCP tool. `--resume` and `--abort` replay the same classification, so a replay after a kill reports no conflict an editor didn't cause.
28. **One-path writes.** `record.edit`, the machine library writes, `project.open(new_id=true)`, `flow.advance` and `record.approve_decision` take the sha256 of the bytes the caller read and the new bytes. An editor save in between is `write.conflict`, never overwritten. `write_atomic`'s unconditional replace is used only for benchhand's own files under `.benchhand/`, outside `version/`.
29. **`<W>/head` names the last target applied, not the bytes on disk now.** The next capture reads the disk, so a draft or save records an editor's later bytes. Restore never writes git `HEAD`, the branch or the index. `--resume` refuses with `write.checkout_changed` after a branch switch; `--abort` always runs.

### The named save

30. **Sequence.** `version.save(message, version?, op_id)`:
    1. A tag of this project that carries `op_id` answers the call with the stored reply. An expired result gives `save.result_expired`.
    2. Benchhand takes git's `HEAD.lock` by `link()` of a file holding the token `benchhand <project-id> <op_id>`, and holds it until the reply. While it exists, git refuses to move `HEAD` in this worktree. H0 is the OID that `HEAD`'s branch, or a detached `HEAD`, resolves to at that moment. An existing `HEAD.lock` or `index.lock` gives `save.git_busy`.
    3. Capture and parse. Then the checkout is checked: the token still held, no `index.lock`, the index stat unchanged; otherwise `save.checkout_changed`.
    4. The version commit C, with parent H0, and the tag object are written, then B1. A pending-save record goes to `<W>/pending-save`, then B2.
    5. The version tag is created, create-only, then B2. **This is the commit point.** Every refusal that promises no version comes before it, releases benchhand's git locks and replies `published: false`.
    6. The branch, the worktree files and the index are updated or skipped (decision 31). The outcome is persisted in the record as its `disposition` before the lock it was decided under is released.
    7. The reply is stored in `<P>/results/<wt>/<op_id>` for 30 days, `<W>/head` moves to C, the record is deleted, `HEAD.lock` is unlinked, and the build is queued.

    A kill at any step is settled by the next open or mutator, judged by the OID the tag ref holds and by the branch's current OID compared with the recorded one. No duration is claimed for the `HEAD.lock` hold until M2.8 measures it from installed wheels on macOS and Linux. A detached `HEAD` saves tag only, and `HEAD`, the index and the worktree are untouched.
31. **Branch and index.** Benchhand writes the index only under an `index.lock` it has held without a gap since it read the index, while it holds `HEAD.lock`. Each managed path's index entry must equal H0's entry. Otherwise the branch update is skipped with `index_differs`, and nothing the user staged is lost. The branch moves by `Reference.set_target(C)`, which refuses when anything moved it; a refusal is a skip with `branch_moved`. A managed path with a `filter`, `text` or `eol` attribute, or `core.autocrlf` on, skips with `git.filtered_path`. The new index goes to a separate file that is renamed into place, so the lock's token stays readable until the unlink. Without system git this is the whole path. System git is used only for `git gc`, signing and, in M6, push and fetch, through one bounded runner that removes the repository-redirecting variables and reports `git.unavailable` or `git.failed`.

### Decisions and the flow

32. **Decisions (O18 (b)).** `record.write_decision` creates, updates and retitles `decisions/DR-nnn-<slug>.md` and writes only `proposed`. It numbers one past the highest `DR-nnn` on disk, keeps the number on rewrite, and on a retitle renames the file and rewrites relative links to it, through a write plan. `record.approve_decision(op_id, id, decision_sha256, status, by, channel, quote)` sets `accepted` or `rejected`, under `release.approve`'s rules, bound to the digest of the decision's content without `status` and `approval`. A missing or stale approval reads as `proposed` with a `references: warn`. An update of an approved decision writes it back as `proposed`. No release check reads a decision's status.
33. **The flow graph (O3).** Stages and transitions are data in `flow.toml`: `[[stages]]` in order, and `[[transitions]]` with `[[transitions.when]]` conditions `{cel, message, next}`. Conditions are CEL, checked at load and evaluated by spec 002's engine (ADR-0014, ADR-0020). A `flow.toml` without `[[stages]]` takes the shipped flow, `packages/benchhand-core/src/benchhand_core/flow/data/flow.toml`, ported from the current `flow.yaml`, minus each condition that reads a fact v8 lacks.
34. **Every gate is advisory.** A failing or `unknown` condition gives `flow.condition_unmet` with its message and next action, and never refuses anything. `flow.advance(to, op_id)` follows a transition out of the current stage whatever its conditions say. `flow.loop_back(stage, reason, op_id)` moves to any earlier stage at any time and records the reason as a `proposed` decision, in one write plan with the stage change. The stage is `[flow] stage` in `benchhand.toml`, so each version records it. Saves, builds and releases run at any stage. There are no gate modes, no freezes, no seals, no gate decisions and no scoped reapproval.
35. **Rule lists.** A rule list is `<name>.cel.toml` with its `<name>.celbundle.json`, in the restricted cel-policy profile, compiled by `tools/celcheck` and judged by the host before load. The shipped flow keeps `fidelity`. `rigor`, `dispatch` and `checks-by-iteration` retire.

### Build, release and retention

36. **Build.** A build resolves the version to its commit once, materialises its source and `[build.inputs]` into a job directory, and uses the version's machine snapshot, never the live library. Each part builds on its own kernel. Attach, under the lock, writes the build commit and `<P>/builds/<V>`. A build that exists is kept when valid, and anything else is `build.wrong_version`.
37. **Process checks are core plugins.** A `ProcessPlugin` protocol with an in-package registry. v1 has one plugin, `fdm`. The plugin never receives an OCCT shape: the core passes it measurements from the kernel provider, so the core imports no CAD kernel. A part whose process has no plugin gets `unknown` with `process.unsupported`. A sampled wall thickness never passes, so every FDM release waives `fdm.min_feature` until an exact method exists.
38. **Machines.** The user's library at `~/.config/benchhand/machines.toml`, with project overrides in `machines.toml` field by field, resolves to one machine per process per project until O14 says otherwise. Each save records the resolved machine as a snapshot with per-field provenance, and a build reads only that snapshot. A check that needs an omitted field records `unknown` or a stated `generic` basis. Library writes take `machines.lock` and go through the one-path write. Benchhand never takes the library lock while it holds the project lock.
39. **Diff and drift.** The entity diff resolves both sides to OIDs once and takes no lock. M2 ships the entity level for versions and `@working`. Kernel drift compares only parts whose source and input hashes equal the base build's, on the same kernel, and a first build is `not_applicable`.
40. **Release.** `release.prepare` pins the version and its build and plans every zip entry except `manifest.json`. `release.approve(view_sha256, by, channel, quote, waivers[])` refuses a blank name or quote, the channel `auto` and a stale digest. It stores the approval and the exact `manifest.json` bytes under `<P>/release-pending/<semver>` before the zip is composed. `release.compose` writes a deterministic zip to `exports/`, and the release tag, signed through `git tag -s` when a signing key exists, is the commit point. A release claims the issued zip's sha256 and each entry's digest. Nothing says APPROVED because a check passed: the approval lives in the release tag and the manifest.
41. **The handover zip** holds the report (HTML and PDF), the build guide `assembly.html` when the project has operations, the offline viewer, STEP for the product tree, print files and `hints.json`, the redistributable source, `manifest.json` and `env/lock.txt`. Drawings join only under O7.
42. **Delete and GC.** Delete (M5) writes a tombstone that keeps the version's line edges, then deletes the tag and build refs by matching delete. It refuses a released version and one that pending work names. Each kind of local state has an owner and a reclaim rule. Drafts are kept up to 200 and 14 days, results 30 days and failed builds 14 days. An unreferenced large file is reclaimed after 24 hours. `.benchhand/recovered/` is never reclaimed by benchhand. Benchhand runs `git gc` only through system git under the lock. It doesn't claim to exclude the user's own `git gc`, and doesn't need to, because every benchhand ref is a root in every worktree.
43. **Later (O2 (a)).** Push, fetch, protect rulesets, variants, merge, machine seeds, LFS, move lists and the diff UI are M6. Their rules are recorded in the design. A release push needs origin's build ref to equal the local one. An offline name collision is resolved by O16, which is open.

## Consequences

- The old record layout, the sealed store, the record journal, `state.sqlite`, the evidence and seal machinery, gate modes and `record/migrate/` are dropped after M5, slice by slice, once their replacements pass (design v8.3, M5.7a to h). `cel/` and the kept part of `flow/` stay.
- New dependencies: `pygit2`, whose libgit2 is GPL-2.0 with a linking exception, so constitution III now allows that import; `typst`; and a Go TOML parser for `tools/celcheck`, chosen in M2.14 under the repo's licence rules.
- A repo with reftable refs can't be opened until libgit2 supports them.
- During a save, `git commit`, `git switch` and `git gc` in the same worktree fail with `cannot lock ref 'HEAD'` and can be rerun. A `git switch` that fails at its last step has already rewritten the files and the index.
- Every restore and one-path write keeps the bytes it replaced under `.benchhand/recovered/` until the user clears them. `benchhand doctor` reports the size.
- A remote-only backup doesn't hold `exports/`, `.benchhand/large/` or `.benchhand/recovered/`. Whether it must recover the exact released zip is O8.
- Assumptions the milestones test: that libgit2's `path_is_ignored` matches git for nested `.gitignore`, `info/exclude` and `core.excludesFile` (M2.3), that libgit2's index write takes an ignored path without a force flag (M2.9), and that `git tag -s` writes the object before the ref.
- The code and the specs still describe the old layout. Each bead that replaces a module changes its spec text in the same PR (constitution, Development Workflow).
