<!--
Sync Impact Report (2026-12-22, bead bhn-yxm1r.1)
- Version change: 1.2.0 to 2.0.0 (MAJOR: principles III, IV, V and VI are redefined, and parts of
  them are removed). The owner approved the amendments on 2026-12-22 (design v8.3, O1 (a), with
  the answers to O3, O11 and O18). ADR-0032 records the decisions behind them.
- Modified principles:
  - III. Every Integration Is a Provider -> III. Kernels and the CAD Application Are Providers:
    process checks over measured data and the version store (the project's git repo through
    libgit2) are core modules, and a GPL library with a linking exception MAY be imported.
  - IV. The Flow Is Data, the Rules Are CEL, and Gates Guide: the stage graph is `flow.toml`, every
    gate is advisory, a loop back records a `proposed` decision, a decision is accepted or rejected
    only with the user's approval, and the release approval is the only step that blocks. Removed:
    `flow.transition` as the only move, gate decisions, the freeze gate, gate modes, the stage check
    on tools and scoped reapproval (ADR-0019).
  - V. Results Are Honest: the freeze rule is replaced by the release rule, with waivers per
    (check, subject) (O11 (a)).
  - VI. The Record Is the Truth; Derived State Is Disposable: the project folder's TOML and
    Markdown, write-once version tags, builds keyed by their version's commit. Removed: `design/`,
    `.benchhand/sealed/`, `releases/<REV>/`, `state.sqlite`, main-line sealing and approval
    fingerprints (ADR-0023).
  - VIII. Rewrite to the Prototype's Behaviour: parity is per supported behaviour, from the M1.2
    inventory, and the golden run is the M5.6 journey on `lamp-fdm`.
- Modified sections: Technology and Quality Constraints, feature flags: `flags.json`, in flagd JSON.
- Added sections: none. Removed sections: none.
- Pending, not approved: principle I. Only if the owner answers O4 (b), principle I gains "The CLI
  MAY expose a mutating command only as a thin adapter over the MCP tool body, with the same checks
  and results." O4 is open, so principle I is unchanged. ADR-0001 carries the same pending note.
- Dependent text not amended here: specs 001 to 017 and docs/design-plan.md sections 5, 7 and the
  storage layout still describe `flow.yaml`, gate modes, sealing and `design/`. Each bead that
  replaces the code changes its spec text in the same PR (Development Workflow, Superseding
  decisions). Templates: no change; the plan template reads the principles at run time.
- Follow-up TODOs: `packages/benchhand/src/benchhand/flags.yaml` stays until the bead that moves
  the flags to `flags.json` lands (design v8.3, section 13). The `store`, `renderer`, `solver` and
  `collision` kinds in `contracts/provider/protocol.tsp` are removed or reserved in a later
  contract change (ADR-0006 amendment).
-->

# benchhand Constitution

## Core Principles

### I. MCP Is the Workflow, and the Server Guides It

- The MCP server MUST be the only interface that runs the design workflow (ADR-0001).
- The `benchhand` CLI MUST stay a launcher and admin tool. It MAY add read-only subcommands that
  inspect a project.
- The server process MUST be the runner: it hosts the preview pages and manages the provider jobs
  (ADR-0004).
- Guidance MUST come from the server through `flow.guide` and the server instructions. Skills
  stay minimal (ADR-0011).
- Plain tool calls MUST work in every host. A rich interaction is an enhancement with a fallback
  chain (ADR-0008, ADR-0018).

### II. Contracts Have One Source

- Every owned message and record shape MUST have exactly one source, in TypeSpec under
  `contracts/`, emitted to JSON Schema 2020-12 (ADR-0017).
- Python models, TypeScript types, MCP tool schemas and reference docs MUST be generated from
  that source. Nobody hand-writes a copy of a shape.
- Generated output MUST NOT be edited by hand. A fix goes into the source, and the files are
  regenerated.
- A contract change MUST follow `docs/contract/versioning.md`, with a version bump and a
  migration note when it changes a shape.

### III. Kernels and the CAD Application Are Providers

- Kernels, the CAD application, solvers and the renderer sit behind providers. Process checks
  over measured data, and the version store (the project's git repo through libgit2), are core
  modules (ADR-0006, ADR-0032; owner, 2026-12-22).
- Providers MUST run out of process over the provider protocol, JSON-RPC 2.0 over stdio, each in
  its own environment (ADR-0013).
- The core MUST NOT import a CAD kernel or FreeCAD.
- GPL and AGPL tools MUST run only as separate processes or containers, never imported
  (RULE-44). A GPL library with a linking exception MAY be imported (owner, 2026-12-22).

### IV. The Flow Is Data, the Rules Are CEL, and Gates Guide

- The stage graph MUST be data in `flow.toml`: its stages, and its transitions with CEL conditions
  checked before load (ADR-0014, ADR-0020). The checks per milestone (save, build, release) are
  data in the same file.
- Every gate is advisory. A condition that fails warns and returns the next action, and never
  blocks a move, a save, a build or a release.
- The agent or the user MAY move back to any earlier stage at any time, and the move MUST record
  its reason as a `proposed` decision.
- A decision MUST become `accepted` or `rejected` only with the user's approval, bound to that
  decision's bytes; the agent writes only `proposed`.
- A release always needs the user's explicit approval, bound to the version and build it
  releases, and that approval is the only step that blocks.
- Gates guide; they aren't a security control (ADR-0003). Written for O3 and O18 as answered on
  2026-12-22 (ADR-0032).

### V. Results Are Honest

- Unknown MUST never count as pass. Not applicable MUST be explicit and carry its reason. A
  result MUST NOT drop an item without a finding (RULE-05).
- Malformed input MUST give a named finding, never a crash. Exit 2 is reserved for usage and
  infrastructure errors (RULE-08).
- An aggregate of passes and not-assessed checks MUST report not_assessed, never pass (RULE-34).
- A result's first finding MUST be its first actionable one, with its subject and `path:line`
  (owner, 2026-11-28).
- A release MUST carry the zip's sha256, the build commit and the approval, and MUST be refused
  while an applicable check is unknown and not waived. A person waives an unknown per (check,
  subject) with a reason, and the release MUST list each waiver (O11 (a), owner, 2026-12-22).
- A gate that counts findings MUST also fail when a document it needs wasn't read or a check
  was skipped. What a gate didn't read never counts as clean (owner, 2026-12-20; spec 006 retro).

### VI. The Record Is the Truth; Derived State Is Disposable

- The authored record is the project folder's TOML and Markdown.
- A version is a write-once tag on a git commit; a build is a commit keyed by its version's
  commit.
- Caches, drafts and `jobs.sqlite` never hold the only copy of anything that matters (owner,
  2026-12-22; ADR-0032).

### VII. STEP AP242 Is the Primary Exchange Format

- Every model MUST export to STEP AP242, and AP242 is the primary format for exchange and review.
- `product.step` MUST hold only what ships: subassemblies, then `[Made]` and `[Purchased]` within
  each, then the kit (owner, 2026-11-28).
- Context, tooling, joints, poses, envelopes, findings and construction geometry MUST go into a
  scene file that is never released. Working geometry MUST be hidden by default.
- The same structure MUST apply to a single part and to an assembly.

### VIII. Rewrite to the Prototype's Behaviour

- The prototype `benchhand/benchhand-legacy` is a behavioural reference, not code to port (ADR-0012).
- `reference/` MUST stay read-only. Port the cases that guard distinct, supported behaviour into
  new tests. A case that duplicates another, or guards behaviour benchhand doesn't have, is covered
  by an existing test or has a recorded reason it doesn't apply (owner, 2026-12-20).
- Every prototype issue and bead MUST be tracked in `docs/migration/issue-register.yaml`. The
  register's design rules are binding product rules.
- `release.toml` `reference_commit` MUST record the last prototype commit reflected here.
  `just reference-changes` lists what landed after it (ADR-0015).
- Parity is per supported behaviour, from the M1.2 inventory. The golden run is the M5.6 journey
  on `lamp-fdm` (owner, 2026-12-22).

### IX. Tests Test Real Behaviour

- Tests MUST follow `docs/testing.md`. Each test guards behaviour benchhand has, and prefers one
  real path over several mocked units.
- A static invariant, such as a full listing of stages, tools, rules or fragments, MUST be verified
  by review or one static check. Distinct behaviours MUST be tested where they are observable, one
  case per distinct behaviour and not one per member of a listing (owner, 2026-12-20).
- Tests MUST NOT test generated code, third-party libraries, or a mock against itself.
- A test that needs FreeCAD, a kernel or Chromium MUST run with the end-to-end tests, unless it is
  a provider's own conformance test.
- Test data MUST be synthetic, or the public LMP lamp-arm fixture. Test-project geometry MUST
  NOT be copied into the tool's tests (RULE-22).

### X. Public by Default

- The repository is public. Tracked files, beads and specs MUST carry no test-project data and no
  home-directory paths. `just issues` enforces the private patterns.
- Every source file MUST carry SPDX headers, and `reuse lint` MUST pass. Owned code is MPL-2.0.
- Third-party code keeps its licence. A design from another project MUST be rewritten unless the
  owner approves porting that file (RULE-46).
- Secrets MUST never enter the repository, a command line or a log.

## Technology and Quality Constraints

- **Languages:** a Python host and core, kernel and FreeCAD providers in their own Python
  environments, and TypeScript for the browser UIs. Rust is not used (ADR-0012).
- **Workspaces:** a uv workspace for Python and a pnpm workspace for the UIs and contracts.
- **Complexity:** functions MUST stay within the ruff complexity limits. `just lint` enforces the
  limits at their configured values, and a change that exceeds them is refactored.
- **Types:** `just typecheck` (pyright and the UI type check) MUST pass with no errors.
- **Tools:** the repo's tools are pinned through mise. End users do not need mise.
- **FreeCAD:** each release lists its supported FreeCAD versions in `freecad-versions.toml`,
  and only those are supported (ADR-0005).
- **Feature flags:** new behaviour that is not ready ships behind an OpenFeature flag in
  `packages/benchhand/src/benchhand/flags.json`, in flagd JSON, off by default. Only the CLI or server edge
  evaluates a flag, once per run. Each flag names its owner and removal date.
- **The full check:** `just check` MUST pass before a commit is merged into `main`.

## Development Workflow

- **Specs:** features are specified with Spec Kit in `specs/NNN-slug/`. Each flow stage and each
  platform area has its own spec. The earlier `docs/specs/` is archived once `specs/` replaces it.
- **Tasks:** task state lives in the beads ledger (`bhn`), never in `tasks.md` (speckit-beads).
  Each commit and PR names its bead.
- **Phases:** each phase of `docs/design-plan.md` ends at a review gate. The phase doc
  `docs/phases/phase-N.md` is written, the built code is run against a copy of a real record, and
  the owner approves before the next phase's work merges.
- **Decisions:** a decision that is hard to reverse gets an ADR in `docs/adr/`. An owner decision
  is dated and cited where it applies.
- **Superseding decisions:** when an ADR or owner decision retires a defence or a setting, the
  spec, quickstart and task text change in the same PR as the code (owner, 2026-12-20; spec 006
  retro).
- **Changes:** work is trunk-based on short branches. A PR states its bead, and a `Flag:` line
  when it adds a flag.
- **Subagents:** each subagent launch names its model. The strongest model does boundary work, a
  cheaper model does work a contract or test bounds, and a different model family reviews.
- **Docs:** the user docs site documents benchhand as at its first release. Generated reference
  stays generated. Deliverable prose passes slopvac.

## Governance

- This constitution overrides any practice that conflicts with it. `AGENTS.md` holds the
  day-to-day guidance for agents. ADRs and the design plan hold the detailed decisions.
- An owner decision that conflicts with a principle amends this constitution, through
  `/speckit.constitution`, before work relies on it.
- Versions follow semantic versioning:
  - MAJOR: a principle is removed or redefined;
  - MINOR: a principle or section is added, or materially expanded;
  - PATCH: wording only.
- `/speckit.plan` MUST pass its Constitution Check, and `/speckit.analyze` MUST report no
  violation, before implementation starts. A justified exception is recorded in the plan's
  Complexity Tracking table.
- Reviews check each change against these principles. A violation is a blocking finding.

**Version**: 2.0.0 | **Ratified**: 2026-11-28 | **Last Amended**: 2026-12-22
