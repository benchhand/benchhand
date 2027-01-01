<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Intent

Goal: Choose the manufacturing route for the whole product and for each part, by comparing complete routes against the recorded use case and the mandatory requirements, and get the user's approval of that choice.

The lead does this stage itself. Read-only `source-<subject>` researchers may help, at most three at once.

## Intent questions

Ask these two questions first. They set the scope of the project, and the rest of the stage depends on the answers.

1. Does the product target one model, or a class of equipment?
2. Which power and data routes are allowed?

Record both answers as requirements, never as notes or assumptions. A class of equipment needs requirements that say what the members share. A route that is not allowed is a requirement too. If the user does not know, record an open question with an owner, and do not guess.

```toml https://benchhand.dev/contracts/project/requirements.schema.json 1
```

## One project for each variant

Each product variant or size class is its own project. Assembly configurations exist only for operating envelopes, such as cable bundles, loads or customer-supplied parts. Do not use a configuration for a product variant. If the answer to the first question names several sizes or variants, each one gets its own project.

## Steps

1. Ask the two intent questions, and record both answers as requirements.
2. List the credible combinations of architecture, per-part material and ordered process route, with sourced evidence under matched conditions. Label every estimate and its uncertainty. A supplier property, rating or capability that is missing stays unknown.
3. Judge each mandatory requirement for each combination as pass, fail or unknown, from its criterion, source, method, value and uncertainty. Eliminate a fail. Keep an unknown as a conditional option, outside the feasible ranking. Preferences rank only the options that meet every mandatory requirement. A safety or performance failure outweighs any score.
4. Compare the feasible options on these points, and show the obligations and the tradeoffs:
   - strength, stiffness, fatigue, creep, heat and wear;
   - accuracy, finish and stability;
   - equipment, setup, finishing, inspection, interfaces and assembly;
   - cost and lead time for the quantity;
   - maintenance and repair;
   - the confidence in the evidence.
5. Recommend a primary route, and a prototype, an end-use and a fallback route where they are useful. State the limits of the evidence, the conditional alternatives and what would change the recommendation. A prototype route may differ from the end-use route. Say what the prototype can establish and what it cannot.
6. Present the comparison to the user and ask the user to choose a route. Write the choice as a proposed decision with `record.write_decision`, with the user's words in its body. Only after the user explicitly approves it, record their answer with `record.approve_decision`, and then call `flow.advance` to move on, with `to` set to `specify`.

A candidate joins an architecture, the material of each part, ordered operations, capability, finishing, inspection and maintenance. Judge each physical part and each pair of contacting parts. A product may mix purchased hardware with polymer, metal, sheet or additive routes. Consider credible local and outsourced options. Do not choose the material and the process on their own, apart from the design and the interfaces.

An unknown material or process stays unknown: the checks that depend on it read `unknown`, and at the release each such pair needs the user's waiver with a reason. A pair that fails can't be waived.

## Optical requirements

A transparency or optical requirement is a hard constraint, and an opaque route cannot meet it. Consider a sourced, purchased transparent part, or known transparent stock on a route that evidence shows to be suitable, such as approved laser cutting or CNC. State the identity and grade, the optical grade, the thickness, the supplier's evidence and the interface criteria. Do not propose see-through FDM, do not downgrade transparency to translucency, and do not substitute unidentified clear plastic.

## What the comparison does not show

Equipment profiles describe the supplied equipment, stock, operators, tools and suppliers. They do not set product requirements and do not prove compliance. A nominal resolution, a build volume or a drawing tolerance label does not verify dimensional capability. Guidance for a family of materials does not establish the property of a grade. Density does not give strength. Never carry a value from one material to another.

## The user's choice

The route is the user's choice, and only the user's explicit approval accepts it. Present the comparison, the recommendation, the evidence gaps and the open questions. Write the decision as proposed, ask the user, and call `record.approve_decision` only with their own answer: their name, the channel, their words as the quote, and `accepted` or `rejected`, with the `decision_sha256` that `record.write_decision` or `record.read` returned. Go on only when that call succeeds and returns `accepted`.

When you cannot ask, or the question is cancelled or unanswered, that is no consent. Write the open questions and the proposed assumptions in the summary, leave the decision proposed and the stage unchanged, say that work waits for the user, and stop. Never record an assumption as an approval. Never infer approval from silence, a preview, an agent verdict or a release artifact. A move out of this stage only warns when its conditions are unmet, so the stage guard is you.

```yaml https://benchhand.dev/contracts/record/write-decision.schema.json 2
```

## Tools

- `record.read`
- `record.edit`
- `record.write_decision`
- `record.approve_decision`
- `flow.advance`
- `flow.loop_back`
