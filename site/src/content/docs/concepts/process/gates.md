---
title: Gates
description: The conditions on the moves between stages, which only warn, and the release approval, the one gate that waits for you.
sidebar:
  order: 2
---

benchhand 0.3.0 has one gate that holds work until you answer: the release approval.
Every other check on the way through the flow is a condition on a move between stages, and it warns without blocking.

## Conditions on a move

A transition in the flow can carry conditions.
Each one has a CEL expression, a message and a next action, and `flow.guide` evaluates each condition of every move out of the current stage.
`flow.advance` moves the project whatever they say.
A condition that fails or is unknown comes back as the warning `flow.condition_unmet`, with its message and its next action, so the reply names what is still missing.

The shipped flow has these conditions:

| Move | Each condition asks |
|---|---|
| `specify` to `concept` | At least one requirement and one interface are written. |
| `layout` to `parts`, `parts` to `detail`, `detail` to `bom` | The newest version has save checks, and each one passes. The newest version has a build, and each of its build checks passes. |
| `analysis` to `critique` | As above, and the newest build has a passing joint sweep, and its static analysis checks pass. |
| `design_freeze` to `release` | The newest build's `outputs_present` check passes. |

A static strength result that is unknown only because FEA gives regional strength, `fea.strength_regional`, meets a build condition.
Every other unknown leaves it unmet.
The other moves have no conditions.

A project's [`flow.toml`](/reference/contracts/project/flow/) can declare its own stages and transitions with their conditions.

## Decisions that need your word

A decision the agent writes, such as the choice of a material or a move back to an earlier stage, starts as `proposed`.
Only your approval makes it `accepted` or `rejected`.
Writing a decision doesn't stop the agent's work: a proposed decision is a question for you, recorded in the project.
[Approvals](/concepts/process/approvals/) explains how each approval is recorded.

## The release gate

`release.prepare` shows you the release gate view of one version: each release check with its results, what needs a waiver and what fails.
`release.approve` records your approval of that exact view, with a reason for each waiver.
Nothing is released without it: `release.compose` refuses a version that isn't released yet and has no stored approval, with `release.not_approved`. A version whose release tag exists is `release.released` instead.
A pair that fails can't be waived.

The agent asks you at the release gate in the conversation, and records your words as you gave them.
Silence, a passing check or a successful build is never an approval.
[Versions and the freeze](/concepts/record/versions-and-freeze/#the-release) describes the three release calls.

## What gates are for

The flow is a guide to the process.
It makes the guided path the easy one, and it catches honest mistakes: a skipped step, an approval nobody asked you for, or a check on a stale version.
It doesn't defend against an agent that sets out to get around it.
