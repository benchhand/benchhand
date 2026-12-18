<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# API and contract checklist: MCP server

**Purpose**: Review the tool surface, the call path, result delivery and the cross-spec interfaces before analyze.

**Created**: 2026-12-18

**Feature**: [Specification](../spec.md), [plan](../plan.md) and [data model](../data-model.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## The tools this spec declares

- [x] CHK001 - Is each declared tool's access, stage-gate class, execution mode, phase and flag stated? [Completeness:
  FR-027, FR-048] **Pass (FR-027, FR-048; data model, Contracts):** `project.open` and `contracts.describe` are
  both `read`, class `none`, `sync`, phase 3, no flag, with their annotations in the data model.
- [x] CHK002 - Does each declared tool have defined input and payload fields? [Completeness: data model, Contracts]
  **Pass (data model, `ProjectOpenInput`, `DescribeInput`):** Each field has its rule and FR. Both contracts have
  one TypeSpec source (FR-027, FR-048; plan C1, C2).
- [x] CHK003 - Does the spec define the outcome of `project.open` called with the folder that is already bound?
  [Edge case: FR-027, FR-028; data model, ProjectBinding] **Gap:** The data model says bound to bound accepts the
  same folder. FR-027 covers no argument and an unbound bind, and FR-028 covers only the two refusals. The status
  and the `source` the payload reports for a same-folder call are not stated.
  **Fixed by analyze:** FR-027 (a call naming the bound folder returns `ok`, `source` unchanged).
- [x] CHK004 - Is the GROUND spec's create tool named, so that FR-028's next action can be computed? [Clarity:
  FR-028, FR-053; Clarifications Q1] **Gap:** FR-028 switches the next action to "the GROUND spec's create tool
  once it is in the `mcp` view". No tool name is given, so the server has no way to test that condition.
  **Fixed by analyze:** FR-028 (the next action is `flow.guide`, and the GROUND spec's own change names its tool).
- [x] CHK005 - Is `contracts.describe`'s refusal defined, with its next action? [Completeness: FR-048] **Pass (FR-048;
  data model, `DescribePayload`):** An unpublished `$id`, or a `field` that isn't an enumerated property, is
  `refused` with `flow.guide` as the next action.

## Listing and the call path

- [x] CHK006 - Is the tool listing's source defined, with its name, schemas and annotations? [Completeness: FR-011,
  FR-012] **Pass (FR-011, FR-012, SC-002):** The listing is `ToolRegistry.view(mcp)`, with schemas byte-equal to
  the bundled ones and annotations from the descriptor.
- [x] CHK007 - Is the split between listing and dispatch for `admin` and unknown tools defined? [Consistency: FR-013,
  FR-017; US2 scenario 2] **Pass (FR-013, FR-017):** The chain is built over the whole registry, so dispatch gives
  the audited `chain.dispatch.unknown_tool` or `chain.dispatch.admin_refused` envelope, never a protocol error.
- [x] CHK008 - Are the call context's fields, and who may set them, stated? [Completeness: FR-018] **Pass (FR-018):**
  The four field groups are listed, and no client value may set the surface or a root.
- [x] CHK009 - Is the path of a missing, non-object or repeated `arguments` member defined? [Edge case: FR-015; R2]
  **Pass (FR-015; research R2):** A missing member is an empty object, a non-object reaches the chain behind the
  placeholder, and a repeated member dispatches the last occurrence's name and slice.
- [x] CHK010 - Is the in-process `debug` entry defined over the same chain? [Completeness: FR-019] **Pass (FR-019):**
  One in-process entry, surface `debug`, no MCP client.

## Result delivery

- [x] CHK011 - Is a tool result's shape defined for each envelope status? [Completeness: FR-021 to FR-024; R5] **Pass
  (FR-021 to FR-024; research R5):** Structured content plus one compact-JSON text block from one serialisation,
  and `isError` exactly for `error`.
- [x] CHK012 - Does the spec say how a resource read or a prompt get delivers its baseline tool's envelope, including
  `refused` and `error`? [Completeness: FR-030, FR-031, FR-032] **Gap:** FR-031 runs the baseline tool through the
  chain. No requirement maps that envelope onto a `resources/read` or `prompts/get` result, or says whether a
  refusal, such as a stage the stub doesn't serve, is content or a protocol error.
  **Fixed by analyze:** FR-060 (the envelope as JSON text whatever its status; not-found errors for unlisted URIs and prompts).
- [x] CHK013 - Is the set of listed resources defined, and does the list change when a baseline tool or the project
  changes? [Completeness: FR-030, FR-032; data model, Baseline table] **Gap:** The spec doesn't say which
  `guide://stage/<stage>` URIs are listed (every stage, or the current one), or whether the server sends a
  resource list change notification when a project binds or its stage moves.
  **Fixed by analyze:** FR-032 (one URI per stage of the shipped flow once spec 008's argument lands, the current stage only before; a list-changed notification after a binding).
- [x] CHK014 - Is the guide resource's stub outcome for another stage defined? [Clarity: FR-032; plan, ruling D1]
  **Pass (plan, ruling D1):** Under `STUB(bhn-rfso)` only the current stage is listed, and a read of another stage is
  `refused`, naming the current stage.
- [x] CHK015 - Are the schema and accepted-values resource URIs defined? [Clarity: FR-049; R9] **Pass (research R9;
  data model, Baseline table):** `schema://<dir>/<name>` and the template `values://<dir>/<name>{pointer}`.
- [ ] CHK016 - Are the record resources' URIs and their mapping onto `record.read` defined, or deferred by name?
  [Gap: FR-033; data model, Baseline table] **Gap:** The baseline row says only "the record resources". Neither the
  URIs nor the argument mapping is stated, and no line defers them to the typed record operations spec.
  **Deferred within Phase 3 to bhn-5xset:** `record.read` has no contract yet (epic `bhn-32ac`). That task writes each URI and its mapping into the data model first, and the Phase 3 gate bhn-y4ezz waits on it.

## The jobs tools

- [x] CHK017 - Are the four job tools' bindings and the `jobs.start` flag defined by phase? [Completeness: FR-035,
  plan, ruling D2] **Pass (FR-035, plan B5, B5c, B5b):** `jobs.status`, `jobs.result` and `jobs.cancel` in B5;
  `jobs.start`'s body only behind `jobs-start` in B5c; listing and replays in Phase 4.
- [x] CHK018 - Is the `jobs.result` audit beside the kept result's digest defined? [Clarity: FR-037] **Pass (FR-037;
  US4 scenario 3):** The outer call has its own audit entry and stamp, and the inner result keeps its finaliser's
  sha256.

## Cross-spec interfaces and consistency

- [x] CHK019 - Is each cross-spec interface named with its owner and resolution? [Completeness: plan, Cross-spec
  interfaces] **Pass (plan M1 to M9; spec, Dependencies):** Each mismatch names the other spec, its effect and the
  ruling or block that resolves it.
- [x] CHK020 - Do the plan, research and data model describe the binding seam that the task graph builds?
  [Consistency: plan B1, Project structure; research R3; data model, ToolPorts; tasks T001, T003] **Gap:** The plan
  and research name `bound_registry()` in `middleware/bound.py` and a `tools/bindings.py` table. The tasks bind
  through `benchhand_core.tools.wiring` and `build_chain`'s `RunInputs`, which `main` has, and the spec's Current
  state is pinned to `824286ce`.
  **Fixed by analyze:** FR-019; plan, analyze amendment A1; research R3; the spec's Current state at `4eab4a7ca`.
- [x] CHK021 - Does SC-010 trace to a requirement and to the specs it depends on? [Traceability: SC-010; spec,
  Dependencies] **Gap:** No FR backs the chat-only slice. The Dependencies list doesn't name spec 012, which owns
  `flow.transition`'s `channel`, or the source of the chat-only client profile.
  **Fixed by analyze:** FR-061; Dependencies (spec 012, `bhn-px53`).
- [x] CHK022 - Is the dotted-names assumption tied to a check before the Phase 3 review? [Dependencies: Assumptions;
  ADR-0016] **Gap:** The spec says the dev probe must check that dotted tool names reach the model in each host
  before the Phase 3 review. No task or acceptance line does that check.
  **Fixed by analyze:** FR-064; bhn-y4ezz's acceptance links the probe result.

## Notes

The task beads are under the implement step (`bd query 'spec_id="014-mcp-server"'`). Analyze (2026-12-18) re-marked
every item; `../analyze.md` has the findings table.
