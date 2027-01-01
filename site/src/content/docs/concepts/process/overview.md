---
title: The design process
description: The stages of a benchhand project, from the first questions to a release, and how the agent moves between them.
sidebar:
  order: 1
---

A benchhand project moves through a sequence of stages, from the first questions about the product to a released version.
The stages and the transitions between them are data, so the server can read them, check them and tell the agent what comes next.
The shipped flow has thirteen stages.
A project's [`flow.toml`](/reference/contracts/project/flow/) can declare its own `[[stages]]` and `[[transitions]]` in their place.

## The stages

The stage a project is at is `[flow] stage` in [`benchhand.toml`](/reference/contracts/config/benchhand/).
The stages come in this order, each in one of four phases:

| Stage | Phase | What happens |
|---|---|---|
| `ground` | brief | The agent asks you about the product and its use, and records what is known, what is assumed and what is still open. |
| `intent` | brief | The agent compares whole manufacturing routes against your use case and requirements, and asks you to choose one. |
| `specify` | brief | The agent writes the requirements in `requirements.toml` and the interfaces in `interfaces.toml`. |
| `concept` | design | The agent writes two to four rough variants from primitive shapes, and you compare them until one is chosen. It records the rounds in `explorations/`. |
| `layout` | design | The agent turns the chosen variant into a layout of subassemblies, interfaces and joints, in `assembly.toml` and the part folders under `parts/`. |
| `parts` | develop | The agent models each part in its `model.py`, saves a version and builds it. |
| `detail` | develop | The parts get their fits, drawings and assembly steps. |
| `bom` | develop | The agent checks the bill of materials against the built version. benchhand derives the bill from the parts and the assembly. |
| `analysis` | develop | The analysis cases run, such as each part's static load cases. |
| `critique` | develop | The mechanical and manufacturing reviewers review the analysed version. |
| `reconcile` | develop | The last stage of work before the freeze. |
| `design_freeze` | issue | You agree that one version is ready for release. |
| `release` | issue | You approve the release of that version, and it is issued. |

From `layout` on, the agent saves versions of the design, and each save and build runs its checks.
At the end, the project holds a released version: a zip in `exports/` and a release tag.
[Versions and the freeze](/concepts/record/versions-and-freeze/) explains both.

## How the server steers the agent

The agent doesn't need a list of which tool to call when.
It calls `flow.guide`, which returns:

- the current stage, its phase and its goal;
- the steps for that stage and for the agent's role;
- the tools that matter at that stage, with a short note on when to use each;
- each condition of the moves out of the stage, as it holds now;
- the next action.

Every tool's [result envelope](/reference/mcp-tools/#the-result-envelope) lists `next_actions`, the calls that make sense next, so the agent rarely needs the guide twice in a row.
A subagent, such as a part designer or a reviewer, calls `flow.guide` with its own role and gets that role's steps.
The [`flow.guide` result](/reference/contracts/flow/guide/) lists every field.

**A known gap in 0.3.0.** Some served stage guides and tool notes still describe the older flow. The `specify` guide asks for a gate-policy entry, the `release` guide asks for a frozen version and a revision letter, and the tool notes recommend `checks.run` and `release.package`.
Where a guide's text disagrees with what a tool returns, follow the tool's result, its findings and its `next_actions`.

## Moving between stages

`flow.advance` moves the project along a transition out of the current stage.
A transition can carry conditions, each a CEL expression with a message and a next action, such as "the newest version has no save checks, or one that isn't pass".
Every condition only warns: one that fails or is unknown comes back as the warning `flow.condition_unmet`, and the move goes ahead.
A stage that no transition from the current stage leads to is refused with `flow.no_transition`.
The move writes `[flow] stage` in `benchhand.toml` and takes effect at once. It changes no provider's launch, so you don't restart the server or a provider, or reconnect the tunnel: the next save or build call continues in the same session.

`flow.loop_back` moves the project back to an earlier stage, with a reason.
It records the move as a proposed decision that you approve.
[Gates](/concepts/process/gates/) lists the conditions of the shipped flow.

Saves, builds and releases run at any stage.
The stage steers the agent's work, and it doesn't lock any tool.
The one step that waits for you is the release approval, and [Approvals](/concepts/process/approvals/) explains what needs your word.

The process guides the agent; it doesn't police it.
The server doesn't sign decisions or stop direct edits to the project's files.
It catches honest mistakes, such as a skipped step, an approval nobody asked you for, or a check on a stale version.
A save reports a direct edit that breaks a file's contract as a finding.
