---
title: Rule lists
description: The CEL rule-list format, the shipped fidelity list, and what a project's own lists do in 0.3.0.
sidebar:
  order: 2
---

A rule list is a decision table written in CEL: an ordered list of choices, each with a condition and an output.
The flow's conditions can read a list's output, and a list never refuses anything on its own.
[Writing CEL conditions](/guides/writing-cel-rules/) covers the conditions themselves.

## The format

Each list is a TOML file of its own, `<name>.cel.toml`, in the [cel-policy](https://github.com/cel-expr/cel-policy) format.
benchhand accepts a restricted form of it:

- The file has a `name` and a `rule`, and the `rule` has one `match` block of choices.
- Each choice has an `output`, and every choice but the last has a `condition`. Both are CEL expressions.
- The last choice has no condition, so every list gives a value.
- The first choice whose condition holds gives its output.
- A choice may have an `explanation`, a CEL expression that gives a string. Every choice of a list has one, or none does.
- The form has no `variables`, no `aggregate`, no nested `rule` and no `imports`.

A list's name in `flow.toml` is its kind, which sets the type of every output: `fidelity`, `checks_by_iteration`, `dispatch` or `rigor`.
The kind also sets the scope, the variables a condition can read.
The [rules bundle contract](/reference/contracts/cel/bundle/) gives the kinds and the compiled form.

## The shipped list

benchhand ships one list, `fidelity`, which gives the form-check fidelity of the current stage:

```toml
name = "prototype.fidelity"

[[rule.match]]
condition = 'stage == "layout"'
output = '"F1"'

[[rule.match]]
condition = 'stage == "parts"'
output = '"F2"'

[[rule.match]]
condition = 'stage_order.entries[stage] >= stage_order.entries["detail"]'
output = '"F3"'

[[rule.match]]
output = '"F0"'
```

A condition of `flow.toml` reads its output as `rules.outputs.fidelity`, such as `rules.outputs.fidelity == "F2"`.
No condition of the shipped flow reads it yet.

## A project's own lists

A project can name lists of its own in `flow.toml`, each under `rules/`:

```toml
[rules.fidelity]
path = "rules/fidelity.cel.toml"
```

`benchhand rules compile` compiles each list under the project's `rules/` folder and writes its bundle beside it, such as `rules/fidelity.celbundle.json`.
The compiler checks each list against the types of its scope, so a wrong field name or a wrong type fails at compile time, with the line and column in the TOML.

In 0.3.0 a project's own lists are compiled but not read: the flow doesn't evaluate them.
When `flow.toml` names lists of its own, `rules` is unknown to every condition that reads it, and the shipped `fidelity` output never stands in for the project's list.
So a condition that reads `rules` stays unmet until a later release reads project lists.

The kinds `checks_by_iteration`, `dispatch` and `rigor` are the prototype's.
0.3.0 has none of them as a shipped list: the checks a milestone runs are `flow.toml`'s `[save]`, `[build]` and `[release]` lists, and each process plugin judges its own checks.

## Lists from policy providers

A policy provider can carry rule lists too, and `benchhand rules compile` compiles them in the provider's own folder.
0.3.0 doesn't evaluate them.
