---
specs:
  - cel-pipeline
  - flow-engine
  - decisions-approvals
  - record-validation
  - selection-change-impact
  - freecad-runtime
  - build-kernel-interface
  - mcp-server
not_yet_specced: []
speckit:
  middleware-chain: 011-tool-contract-middleware
  guide-service: 008-result-envelope-guidance
  version-snapshots: 003-project-storage
  project-profile: 005-record-model-extensions
  existing-equipment: 006-assembly-structure
  assembly-steps-and-coupons: 006-assembly-structure
  product-scene-structure: 006-assembly-structure
  annotation-set: 005-record-model-extensions
  freecad-environment-pins: 005-record-model-extensions
  purchased-part-fidelity: 005-record-model-extensions
  supplier-calibration: 005-record-model-extensions
  product-identity: 005-record-model-extensions
  decision-manifest-hash: 005-record-model-extensions
  state-database: 003-project-storage
  managed-ignores: 003-project-storage
  units-model: 005-record-model-extensions
  design-parameters: 005-record-model-extensions
  object-store: 003-project-storage
  job-journal: 004-jobs
  run-leases: 003-project-storage
---

# Capability specs

A spec turns one or more capabilities of the [catalogue](../architecture/capabilities.md) into requirements and work blocks. Each block is the size of one pull request. The catalogue says what exists and which phase builds the rest. The [issue register](../migration/issue-register.md) says what the prototype got wrong. The spec says what to build, in which order, and how a reviewer knows it is done.

`task specs` checks every spec, and `task specs -- --write` regenerates [phase-2.md](phase-2.md), the Phase 2 index. `task check` runs `task specs`.

## Files

- `README.md`: this page. Its front matter is the index of specs:
  - `specs` lists every spec id in order. The order breaks ties in the suggested block order.
  - `not_yet_specced` lists the Phase 2 capabilities that no spec covers yet, neither a spec of this folder nor a SpecKit spec.
  - `speckit` maps each Phase 2 capability that a SpecKit spec covers, and no spec of this folder does, to that spec's folder under `specs/`. See [SpecKit coverage](#speckit-coverage).
- `<spec>.md`: one spec. Its file name is its id.
- `phase-2.md`: generated from the specs, the catalogue and the register. Don't edit it.

## SpecKit coverage

This folder is the index that came before the SpecKit specs under `specs/`. Its capability-spec schema asks for blocks with sizes and `REQ-n` ids, which a SpecKit spec (`spec.md` with `FR-nnn` requirements, and tasks as beads) doesn't state. So a SpecKit spec doesn't become a spec of this folder. It is indexed beside them:

- A Phase 2 capability that a SpecKit spec covers, and no spec of this folder does, is a `speckit` entry of the index front matter: the capability id, then the spec's folder name, such as `units-model: 005-record-model-extensions`. It isn't in `not_yet_specced`.
- A capability that a spec of this folder covers is listed only there, even when a SpecKit spec also covers it. The specs of this folder that were written first stay the capability's spec until the owner replaces them.
- Only Phase 2 capabilities are indexed. A SpecKit spec's capabilities of other phases aren't listed.
- A `capability:<id>` dependency of a block may name a capability that only a SpecKit spec covers: no spec of this folder defines a block for it.
- [phase-2.md](phase-2.md) shows such a capability with a link to the SpecKit spec in its Spec column.

## Front matter

A spec starts with YAML front matter between two `---` lines. `tools/specs/capability_specs/spec.schema.json` is its schema.

| Key | What it holds |
|---|---|
| `spec` | The spec's id, which is its file name without `.md`. |
| `title` | The spec's title. |
| `status` | `draft`, `approved`, `in-progress`, `done` or `superseded`. |
| `capabilities` | The catalogue ids the spec covers. One spec covers a capability, at most. |
| `questions` | The catalogue's open-question ids that the spec depends on or works around. |
| `rules` | The register's design rules (`RULE-nn`) that the requirements apply. |
| `issues.closes` | Each register entry that a block closes: `id`, `block` and `test`, the test that proves the fix. |
| `issues.defers` | Each register entry joined to the spec that another capability closes: `id`, `to` (a capability id) and `reason`. |
| `blocks` | The work blocks: `id`, `title`, `size`, `requirements` and `depends_on`. |

A block id is a short upper-case prefix, a hyphen and a number, such as `FE-3`. Block ids are unique across every spec. `depends_on` holds three kinds of entry:

- a block id, of this spec or another;
- `question:<id>`, an open question of the catalogue. The block waits for the owner's answer;
- `capability:<id>`, a capability that no spec covers yet. When a spec covers it, the dependency names that spec's block instead.

`size` is `S` (a day or less), `M` (a few days) or `L` (a week or more), the scale of `docs/phases/prototype-port-331-341.md#summary-table`.

## Body

The body has these sections, in this order.

1. **Baseline.** A line under the title: the commit of `main` the spec's pointers were checked against. The status is the front matter's, and the body doesn't repeat it.
2. **Capabilities.** Each capability id, linked to its catalogue entry, with the tools, CLI commands and contracts that the catalogue lists for it.
3. **Problem and users.** What goes wrong without the capability, and who meets it: the user, the agent, a provider author or a maintainer.
4. **Requirements.** A `## Requirements` section of bullets, each starting `- **REQ-n.**`, numbered from 1 within the spec. A requirement is testable. It cites its source: a `path#anchor` into the plan, an ADR or a contract page, a whole file `path` when no one heading or symbol is the subject, or an issue-register id (`IR-nnn` or `RULE-nn`). A requirement with no source is marked `**Proposal**`, and it needs the owner's approval of the spec before its block starts. A requirement that waits on an open question names the question.
5. **Interfaces.** The MCP tools, CLI commands, contracts and provider methods the spec touches, with each new or changed contract named and its version bump.
6. **Issue register.** A table of the entries the spec closes, with the block and the test for each, and a table of the entries it defers, with the capability that closes each. A behaviour that another capability or a later phase must finish is named there as a handoff, with its capability.
7. **Prototype behaviour replaced.** The prototype files and symbols, as `docs/architecture/prototype-inventory.md` lists them, and the oracle tests under `reference/` whose cases the blocks port.
8. **Non-goals.** What the spec leaves out, and where it goes instead.
9. **Open questions.** Each catalogue question the spec cites, whether it blocks, and which blocks wait for it.
10. **Blocks.** One `### <id>: <title>` section for each block of the front matter. It gives the size and the dependencies, then a `**Scope.**` paragraph and an `**Acceptance.**` paragraph that names the tests.

A block is reviewable alone and leaves `main` green. A block that changes a contract changes the TypeSpec source, the generated files and the tests together.

## Record paths

The owner decided on 2026-11-27 that the authored record folder `hw/` becomes `design/`, and that the machine data moves under `.benchhand/`. [ADR-0023](../adr/0023-storage-layout.md) records the layout: sealed versions go under `.benchhand/sealed/versions/<V>/`, for example. Bead `bhn-aef` renames the paths across the repository. Specs keep writing `hw/` until it lands, because the code still uses `hw/`.

## Register entries

A Phase 2 register entry is joined to a spec when one of its `prototype_paths` matches a prototype path that the catalogue lists for one of the spec's capabilities. It matches when it is the same file, or a file under a listed directory. The spec closes each joined entry, or defers it to the capability whose work closes it. A spec may also close an entry that isn't joined to it, when its blocks do the work. phase-2.md lists every Phase 2 entry that no spec closes.

## What `task specs` checks

- The index and each spec's front matter match their schemas, and each spec's id is its file name. A front-matter key given twice is refused, so a second key can't hide the first. Every Markdown file in `docs/specs/` is a listed spec, this page or the generated page.
- Every capability, open question, design rule and register id exists in the catalogue or the register, in the front matter and in the body.
- Every span in a spec's body that reads as a pointer is a repository-relative `` `path.md#anchor` `` or `` `path.py#Class.method` ``. A Markdown anchor names a heading of the file. In any other file the part after `#` is a symbol that appears in the file. A pointer with a line number, a path then a colon and a digit, is a problem, because a line number goes stale when the file gains a line.
- A capability is covered by one spec at most. Each Phase 2 capability is covered by a spec, a `speckit` entry or `not_yet_specced`, and that list names only capabilities that neither a spec nor a `speckit` entry covers.
- Each `speckit` entry names a Phase 2 capability of the catalogue that no spec of this folder covers, and a folder under `specs/` that has a `spec.md` and a page that names the capability.
- Block ids are unique. Each dependency resolves to a block, a listed question or an uncovered capability, and the blocks form no cycle.
- The spec has a `## Requirements` section. Every top-level bullet in it is a well-formed REQ bullet, and no REQ bullet sits outside it. Each requirement cites a source that exists (a register id, a pointer that resolves, or `**Proposal**`), appears once and belongs to a block. Each block names only requirements of its spec.
- Each block has exactly one section, with its scope and its acceptance.
- A register entry is closed once, by a block of the closing spec. Specs that defer one entry agree on its capability. A deferral to a covered capability is closed by that capability's spec, and an entry that one spec closes isn't deferred by another to an uncovered capability. Each joined entry is closed or deferred.
- `phase-2.md` matches what `task specs -- --write` generates.

## Status

- `draft`: written, and waiting for the owner's review.
- `approved`: the owner approved it, and its blocks may start.
- `in-progress`: at least one block has merged.
- `done`: every block has merged, and the spec's issue entries are closed.
- `superseded`: another spec replaced it. It stays for its history.

A spec's blocks start after the owner approves it, and the phase still ends at its review gate (`docs/design-plan.md`, Steps).
