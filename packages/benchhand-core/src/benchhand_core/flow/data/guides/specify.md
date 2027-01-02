<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Specify

Goal: Turn the approved intent into measurable requirements and into the interfaces between parts, with their fits and clearances, and settle the project-start questions with the user.

The lead does this stage itself.

## Steps

1. Ask the project-start questions below as separate questions, each with the default it states, or saying it has none. Never bundle them into one question that keeps every default. Record each answer where this guide says, and never fill in an answer for the user.
2. Record each requirement in `requirements.toml`, one table for each `REQ-nnn` id: its `text`, its `priority` of `must`, `should` or `may`, its `rationale` and its `criteria`. A new project has no `requirements.toml` and `record.edit` changes only a file that exists, so create the file with your own editor first, then change it with `record.edit`. A requirement that a check can measure also names its `quantity`, its `limit` and the check and subject that verify it in `verified_by`. A requirement credits only through its `requirements_met` result, never through its own `status`. Keep the capability of the shop apart from the requirements.
3. Record the interfaces in `interfaces.toml`, one table for each `IF-nnn` id: its `kind`, its two ends and, for a fit, its `fit` and `clearance_mm`. Create the file with your own editor when the project has none, then change it with `record.edit`. Leave a limit that no source gives out, and say that it is unknown.
4. Record each part's route in its `parts/<PN>/part.toml` as the layout and parts stages need it: create a new part's file with your own editor, and change one that exists with `record.edit`. Write the brief's open questions in `spec.md` with your own editor.
5. List the open questions that remain.
6. Move on with `flow.advance` with `to` set to `concept` only when requirements and interfaces are recorded. The conditions of the move only warn, so tell the user what `flow.guide` says is missing.

One project holds one product. Each product variant or size class is its own project, and its requirements are recorded there.

## Start questions

Ask all eight questions. Each says what happens when the user gives no answer, its default, or that it has none and needs an answer. The motion sweep is not asked: it runs whenever a joint moves.

1. Must any part carry a load where breaking or bending would matter? Should I simulate it? Default: no load is simulated until the user names one.
2. Which fits must not jam or rattle with real, imperfect parts: only the critical ones, all of them, or none? No default: only the fits recorded on interfaces are checked, so ask.
3. How much review before release: full, a quick re-check of retainers, mounts and walls, or none? Default: full, since the critique stage asks for both reviews.
4. Which printer, nozzle and filament? What is the bed size? No default: without a machine its checks read `unknown`.
5. Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall and smallest-feature limits? No default: a limit is never assumed.
6. Will you pick the print orientation, or should I propose options? Which faces must stay clean? Default: I propose orientations, and no face is kept clean.
7. Would you like hinges or joints printed already assembled where that fits? No default: ask.
8. Should generated results (STEP, GLB, renders) be committed to git? Default: no, the first save ignores them in `.gitignore`.

No tool stores the answers as a profile, so each answer goes where the work needs it:

- A load that matters (question 1) becomes a requirement with a `limit`, and a `[[load_case]]` in the part's `part.toml` that the `fea.*` checks solve.
- A fit (question 2) becomes an interface with its `fit`.
- The review (question 3) has no setting in the project: the critique stage asks for both reviews. Record the user's wish for less as a decision with `record.write_decision`, and ask again at the critique stage.
- The printer, nozzle and filament (question 4) go to the machine library with `machine.new`, and `[machines]` in `benchhand.toml` names the machine. Without a machine, the checks that depend on it read `unknown` and the save reports `machine.missing`. A benchhand that reloads its settings for each call takes an edit to `benchhand.toml` at the next call, unless the edit changes how a provider is launched (its manifest, `[providers]` locations, selection or `env_passthrough`) or a limit: those are refused until the benchhand server restarts. An older benchhand takes no edit until it restarts. When a call after your edit doesn't show it, or refuses it, ask the user to restart the benchhand server. Change one table at a time and never rewrite the whole file, which holds `[flow]` and `[machines]`.
- The support, orientation and feature limits (questions 5 to 7) are requirements, or `[hints.fdm]` values in the part's `part.toml`, as the user states them. Never default a limit.
- The storage of generated results (question 8) has no setting either. The kept builds are git refs, and the first save adds `.benchhand/*` (except `.benchhand/version/`) and `exports/` to the project's `.gitignore`. Record a different wish of the user as a decision, and never change the ignore file for it yourself.

Only the user's explicit approval accepts a decision, through `record.approve_decision`. Every question stays open until the user has answered it. The project has no gate mode: the user agrees at the intent, the concept, the design freeze and the release, and the agent asks at the other stages as their guides say.

## Requirements

Translate the accepted choices into measurable, sourced requirements. Each requirement gets criteria that a check or a test can judge. A requirement with no `quantity`, `limit` and `verified_by` is not measured by any check: say so to the user, since the release asks for a waiver of its `requirements_met` pair.

Bind a requirement with `verified_by` only to a check that covers what the requirement is about and its criterion. These checks measure a quantity, on the subject shown, each within the scope given, and the `requirements` topic says more:

{{checks}}

```toml https://benchhand.dev/contracts/project/requirements.schema.json 2
```

## Interfaces

For each critical interface, record its kind, its two ends and its fit. An end names an occurrence or a part number and a feature that the part's model names. Use a worst-case reading of the limits when a collision, a bind or a lost function matters. A fit is declared, never assessed by a save check, so a fit with no limits from a cited source stays unknown.

```toml https://benchhand.dev/contracts/project/interfaces.schema.json
```

## Evidence

Evidence has five separate facets:

- `cad_valid`;
- `geometrically_manufacturable`;
- `process_planned`;
- `simulation_supported`;
- `physically_validated`.

Bind each claim to a requirement, a subject and a condition. None of these establishes physical function, print success, strength, accuracy, service life or compliance: a CAD preview, a solid model, an envelope fit, a heuristic, nominal motion, a check status, an FEA result, the name of a material family, or a coupon test that has not run. A physical claim needs the as-built configuration, a suitable protocol and a calibrated instrument.

The checks a build expects come from each part's declared process, material, component and function. A catalogue purchase needs a sourced identity, dimensions, ratings, compatibility, mounting and availability, and it needs no check of made-part geometry. An unsupported route gives `unknown`, never a fallback process or a pass.

## Tools

- `record.read`
- `record.edit`
- `record.write_decision`
- `record.approve_decision`
- `machine.list`
- `machine.new`
- `flow.advance`
- `flow.loop_back`
