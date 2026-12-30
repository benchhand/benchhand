---
config: user-journeys/1
reporter: none             # findings go to the beads ledger by hand (docs/journeys.md)
reporter_labels: []
fix_loop: report-only
fix_loop_max_iterations: 3
runs_keep: 20
---

# User journeys

End-to-end journeys through benchhand's MCP server: what a user does and what they must see, from a fresh copy of
a project to its end state. `FORMAT.md` is the spec for every file here. `INDEX.md` is generated: from this
directory, run `python3 journeys.py index .` and never edit it by hand. This file holds the settings in its front
matter and the guidance below.

Each journey folder holds `journey.md`, the intent in the pi-user-journeys format, and `steps.yaml` beside it. Both
use the same step ids. `steps.yaml` holds each step's MCP calls, their arguments and the oracles that judge them
(`steps.schema.json`). `task journeys-lint` (part of `task check`) checks that the two agree. `task journeys -- <id>` runs one (docs/journeys.md).

## Interface profiles

### mcp
- kind: api
- exclusive: false

The scripted runner, `task journeys -- <id>`. It copies the journey's project from `tests/fixtures/<project>` into
a new git repository under `.benchhand/journeys/<id>/<run>/` and starts the checkout's `benchhand mcp` behind the
release eval's relay (`tools/eval/release_eval/agent_relay.py`). It then makes each call of `steps.yaml` in order.
The relay logs every call with the tree digests before and after it, and the oracles read that log and the
project copy. Nothing is written outside the run folder except the shared benchhand and uv caches. Git ignores
`.benchhand/`, so nothing from a run can reach a commit.

Kernel builds need FreeCAD or a kernel environment. The runner builds a wheelhouse of the checkout's own
distributions, so the kernel providers' environments build from them. A host without FreeCAD builds no FreeCAD
document, and the scripted user waives that check at the release gate.

### mcp-agent
- kind: api
- exclusive: false

An agent drives the journey from its Do lines through the same relay: `task journeys -- <id> --mode agent --host
<claude|codex|pi>`. It uses the agent suite's runner and judges the relay's log with the steps' oracles (docs/journeys.md).

## Surface map

| path glob | surfaces |
|---|---|
| `packages/benchhand-core/src/benchhand_core/flow/**` | flow |
| `packages/benchhand-core/src/benchhand_core/project/**` | project |
| `packages/benchhand-core/src/benchhand_core/machines/**` | machines |
| `packages/benchhand-core/src/benchhand_core/storage/**` | versions |
| `packages/benchhand-core/src/benchhand_core/kernel/**` | build |
| `packages/benchhand-core/src/benchhand_core/release/**` | release |
| `packages/benchhand-core/src/benchhand_core/record/**` | record |

## Intent-evidence sources

- `specs/NNN-*/spec.md`: the functional requirements a journey's `trace:` names.
- `docs/design-plan.md` and `docs/adr/`: the design and its decisions.
- `CHANGELOG.md` and the merged pull requests, each ending with its `Bead-Id:`.

## Notes

- The journeys come from `tools/eval/journeys.yaml` and spec 017's FR-018. No CI job runs them (owner,
  2026-12-21).
- A journey's run results stay in its run folder's `manifest.json`, not in `runs/`.
