---
title: Writing CEL conditions
description: Write the conditions of a project's own flow in CEL, and compile a rule list with benchhand rules compile.
sidebar:
  order: 2
---

Every condition in benchhand's flow is a CEL expression.
A condition sits on a transition between two stages, and says what should hold before the project moves on.
An unmet condition warns with its message and the next action, and `flow.advance` follows the transition anyway.
[The design process](/concepts/process/overview/) explains the stages and transitions.

## Where conditions live

A project without `[[stages]]` in `flow.toml` takes the shipped flow, with its stages, transitions and conditions.
To change a condition, the project's `flow.toml` holds the whole flow: every `[[stages]]` table, in order, and every `[[transitions]]` table.
The [flow contract](/reference/contracts/project/flow/) lists the fields, and the shipped flow is `packages/benchhand-core/src/benchhand_core/flow/data/flow.toml` in the repository.

A transition holds any number of conditions, each with its `cel`, the `message` to show when it doesn't hold, and the `next` action:

```toml
[[transitions]]
from = "ground"
to = "intent"

[[transitions.when]]
cel = "record.parts.size() > 0"
message = "no part is written yet"
next = "create parts/<PN>/part.toml with your editor"
```

On a new project with no part, `flow.guide` returns this condition with `"result": "fail"` and the warning `flow.condition_unmet`, and `flow.advance` to `intent` still returns `ok`.
A `next` action names something that can meet the condition. Here that is the agent's own editor: `record.edit` changes only a file that exists, so on a new part it returns `record.missing`, and the condition stays unmet.

## What a condition can read

A condition is checked against the `flow.condition` scope:

| Variable | What it holds |
|---|---|
| `stage` | the current stage, its `id` and its `index` in the flow's order |
| `record` | what the project folder holds now: `requirements`, `interfaces` and `parts`, each a list of ids |
| `version` | the newest version on the line: its `name` and its `save_checks`. Absent before the first save |
| `build` | that version's build: its `checks`. Absent until a build of it exists |
| `requirements` | `items`, each requirement's `id`, `priority` and `outcome`: `met`, `not_met` or `unknown`, as the release reads it |
| `decisions` | `items`, each decision's `id` and the `status` it reads as |
| `rules` | `outputs`, the output of each rule list by name, as text |

Each check result in `save_checks` and `checks` has `check`, `subject`, `status` and an optional `reason`.
The [flow activation contract](/reference/contracts/flow/activation/) gives every field and its type.

The shipped flow's own conditions show the common patterns:

```toml
cel = "version.save_checks.size() > 0 && version.save_checks.all(c, c.status == \"pass\")"
```

```toml
cel = "build.checks.exists(c, c.check == \"joint_sweep\" && c.status == \"pass\")"
```

## Guard what may be absent

`version` and `build` are absent before the first save and the first build, and a result's `reason` is optional.
Test each with `has()` before you read it, as the shipped flow does: `has(c.reason) && c.reason == "fea.strength_regional"`.
A condition that reads an absent value is `unknown`, which is unmet: it warns, and never counts as holding.

The checker treats an enum value as any other string, so `c.status == "not-applicable"` checks and is always false: the value is `not_applicable`.
Copy each value from the contract's reference page.

## When a condition doesn't check

benchhand checks every condition against the scope when it loads the flow.
A condition that reads a field the scope doesn't have, or uses a wrong type, fails the load with `flow.load.expression_invalid`, the line and column in `flow.toml`, and a caret under the fault:

```text
this condition doesn't check against the flow.condition scope
       record.partz.size() > 0
             ^
```

`flow.guide` then returns the finding as a warning, and `flow.advance` refuses until the condition is fixed.

## Rule lists

A condition can read the output of a rule list as `rules.outputs.<name>`.
[Rule lists](/concepts/policy/rule-lists/) describes the format and the shipped `fidelity` list.

A project's own lists go under `rules/`, each named in `flow.toml`:

```toml
[rules.fidelity]
path = "rules/fidelity.cel.toml"
```

Compile them before the flow uses them:

```sh
benchhand rules compile --project .
```

The command runs benchhand's pinned CEL checker over each list under `rules/` and writes each bundle beside its list, such as `rules/fidelity.celbundle.json`.
It refuses a list that doesn't keep to the restricted form, such as one whose last choice has a condition, with the line in the TOML.
A missing compile tool exits 2 and writes nothing.

In 0.3.0 the flow doesn't read a project's own lists yet.
While `flow.toml` names one, `rules` is unknown to every condition, so a condition that reads `rules.outputs` stays unmet.
