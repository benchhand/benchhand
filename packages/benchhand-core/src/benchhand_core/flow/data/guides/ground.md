<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Ground

Goal: Find out what the product must do, who uses it and where, before any material, process or part is chosen, and record what is known, what is assumed and what is still open.

The lead does this stage itself. Read-only `source-<subject>` researchers may help, at most three at once.

## Steps

1. The warm-up of the build tools starts by itself when `project.open` opens the project. Go on with ground work, and before the first build call `env.doctor` to check that the kernel's environment is ready.
2. List the project folder with your own tools, or call `record.list` when you have none, then read each relevant record text file with `record.read`, `benchhand.toml` first.
3. Inspect the user's needs and any existing hardware.
4. Ask the use-case questions below, a few at a time, before you select a material or a process.
5. Write the product's use case from the answers into the brief, `spec.md`, with your own editor: `record.edit` doesn't change it. Keep the requirements, the preferences, the assumptions and the open questions in separate lists there.
6. Once the use case is written, call `flow.advance` to move to the intent. The specify stage records the requirements in `requirements.toml` and asks the project-start questions, among them where the generated results are stored.

Do not assume an available printer, material or process. A missing fact stays unknown. Never default a process, material, property, capability, tolerance, evidence result or service requirement: unknown is not a pass.

## One project for each variant

Each product variant or size class is its own project. Assembly configurations exist only for operating envelopes, such as cable bundles, loads or customer-supplied parts. Do not use a configuration for a product variant. If the user describes several sizes or variants, each one gets its own project.

## Use-case questions

The record covers the product being designed and its interfaces. Ask about the things around it, such as a wall or a shelf, only as far as an interface needs: never ask the user to design or detail a part they don't want designed.

Ask these as a short list, a few at a time, before you select a material or a process:

- What must the product do? Who uses it, and where?
- What does it meet, and what does each interface need?
- Which loads apply, and where do they enter?
- Which temperatures, moisture, chemicals and UV does it see?
- What accuracy and finish does the function need?
- What happens if it fails? Which rules apply, and who approves?
- How many, at what budget and by when? Which equipment is available?
- What may the release claim, and within which limits?

Do not infer the service or the loads from illustrative geometry, available equipment, a material label or a capability profile. Keep the sources of facts apart from the capability that is available to build them.

## Requirements, preferences, assumptions and open questions

Keep these four apart:

- A requirement is mandatory. Never downgrade one into a preference or an assumption so that it passes.
- A preference ranks options that already meet every mandatory requirement.
- An assumption is bounded, has an owner and names the check that would confirm or refute it.
- An open question has an owner. Mark whether it affects the choice of material or process, and whether it affects safety.

Resolve a question that is critical for safety or for the material before a final recommendation. Otherwise give conditional alternatives, with clear limits.

A mandatory requirement is a table of `requirements.toml` with `priority = "must"`; a preference is a `should` or a `may`. Assumptions and open questions have no file of their own: write them in `spec.md`, each with its owner and, for an assumption, the check or the answer that would confirm it.

```toml https://benchhand.dev/contracts/project/requirements.schema.json
[REQ-001]
text = "The lamp head pivots at least 45 degrees in each direction relative to the upper link."
rationale = "Users direct the light toward the work surface."
priority = "must"
criteria = "Measure the head travel on both sides of nominal. Each direction is at least 45 degrees."
```

## Service class

Use the user's description to write down in `spec.md` how mature the intended use is and what failure would cost. Ask when the description does not settle a row. No field of the project holds a class, so the rows below are questions to ask, not values to record.

| User's description | What to clarify |
| --- | --- |
| Appearance model or concept only | Confirm that no fit, functional or service claim is intended. |
| Fit or assembly prototype | Ask which interfaces and assembly evidence are needed. |
| Supervised demonstration with limited loads or use | Record the permitted loads, the use limits and the supervision. |
| Prototype that represents the intended service | Confirm representative loads, environment, duty and life. |
| Production or end-use product | Record the release purpose, the required standards and the scope of evidence. |
| Safety-critical, regulated or high-consequence use | Identify the governing authority, the standards, the risk criteria and the accountable approver. |

If the user says only "prototype", ask whether it is for fit and assembly, for a supervised functional demonstration, or for representative intended service. Keep the answer open until it is resolved.

## Rules

- Treat every request for transparency or see-through parts as a hard requirement. Do not claim see-through FDM.
- Distinguish geometry, process planning, simulation and physical evidence. A preview, a heuristic, an envelope fit or a solver result does not prove physical performance.
- Keep the project's documents, such as a print guide, a test report or pictures, under `docs/`: a version keeps `docs/`, and leaves out a document elsewhere unless a `[source] extra` glob names it.
- Treat a change to the service, the material or its condition, the route, the orientation, the geometry, the interfaces, the criteria or a source as a possible change to the evidence. Go back with `flow.loop_back` to the earliest stage it affects, and save and build a new version.

## Tools

- `env.doctor`
- `record.list`
- `record.read`
- `record.edit`
- `record.write_decision`
- `flow.advance`
