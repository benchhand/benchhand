<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Ground

Goal: Find out what the product must do, who uses it and where, before any material, process or part is chosen, and record what is known, what is assumed and what is still open.

The lead does this stage itself. Read-only `source-<subject>` researchers may help, at most three at once.

## Steps

1. Check that the environment is ready before any build. Start the warm-up of the build tools in the background and go on with ground work. Before the first layout build, make sure the warm-up has finished.
2. Inspect the user's needs and any existing hardware.
3. Ask the use-case questions below, as focused questions, before you select a material or a process.
4. Record the product's use case from the answers. Keep requirements, preferences, assumptions and open questions in separate lists.
5. Ask whether the generated results (STEP, GLB, renders and check bundles) are stored in git. If the project profile already holds the answer, do not ask again.
6. Leave the stage once the use case is recorded.

Do not assume an available printer, material or process. A missing fact stays unknown. Never default a process, material, property, capability, tolerance, evidence result or service requirement: unknown is not a pass.

## One project for each variant

Each product variant or size class is its own project. Assembly configurations exist only for operating envelopes, such as cable bundles, loads or customer-supplied parts. Do not use a configuration for a product variant. If the user describes several sizes or variants, each one gets its own project.

## Use-case questions

Ask these before you select a material or a process:

- What must the product do? Who uses it, and where?
- Which loads apply, and where do they enter the product? Include magnitude, direction, impact, vibration, cyclic and sustained loading.
- What motion, speed, duty cycle, friction, wear and service life apply?
- Which temperature range and heat sources apply? Which moisture, conditioning, chemical, UV and corrosion exposures matter?
- What accuracy, repeatability, finish and dimensional stability does the function need?
- What are the failure consequences and the forbidden outcomes? Which standards or safety rules apply? Who supervises and approves?
- What quantity, budget and lead time apply? How will the product be maintained and repaired?
- Which equipment, stock, tools, operators and measurement capability are available? Is outsourcing acceptable?
- What may the release claim? Which operating limits, exclusions and evidence does it need?

Do not infer the service or the loads from illustrative geometry, available equipment, a material label or a capability profile. Keep the sources of facts apart from the capability that is available to build them.

## Requirements, preferences, assumptions and open questions

Keep these four apart:

- A requirement is mandatory. Never downgrade one into a preference or an assumption so that it passes.
- A preference ranks options that already meet every mandatory requirement.
- An assumption is bounded, has an owner and names the check that would confirm or refute it.
- An open question has an owner. Mark whether it affects the choice of material or process, and whether it affects safety.

Resolve a question that is critical for safety or for the material before a final recommendation. Otherwise give conditional alternatives, with clear limits.

```yaml https://benchhand.github.io/benchhand/contracts/record/requirements.schema.json
requirements:
  - id: REQ-001
    text: The lamp head pivots at least 45 degrees in each direction relative to the upper link.
    rationale: Users direct the light toward the work surface.
    source: Project brief
    priority: must
    verification:
      method: T
      criteria: Measure the head travel on both sides of nominal. Each direction is at least 45 degrees.
preferences: []
assumptions:
  - id: ASM-001
    text: The lamp is used indoors on a desk, at room temperature.
    origin: The user's description of the lamp
    reason: No outdoor or workshop use was mentioned.
    owner: lead
    validation: Ask the user to confirm the place of use.
    status: open
open_questions:
  - id: Q-001
    question: Which loads act on the lamp head, and does a user ever lean on the arm?
    subjects:
      - product: true
    owner: lead
    material_to_choice: true
    safety_relevant: true
    status: open
```

## Service class

Use the user's description to record the service class in the use case. Ask when the description does not settle a row. The service class describes how mature the intended use is and what failure would cost. The service-scope table of the record is the one list of classes, so this guide names none. Take the class from that table: the use case's `service_class` accepts only those classes.

| User's description | What to clarify |
| --- | --- |
| Appearance model or concept only | Confirm that no fit, functional or service claim is intended. |
| Fit or assembly prototype | Ask which interfaces and assembly evidence are needed. |
| Supervised demonstration with limited loads or use | Record the permitted loads, the use limits and the supervision. |
| Prototype that represents the intended service | Confirm representative loads, environment, duty and life. |
| Production or end-use product | Record the release purpose, the required standards and the scope of evidence. |
| Safety-critical, regulated or high-consequence use | Identify the governing authority, the standards, the risk criteria and the accountable approver. |

If the user says only "prototype", ask whether it is for fit and assembly, for a supervised functional demonstration, or for representative intended service. Keep the answer open until it is resolved. A prototype needs a service class too.

## Rules

- Treat every request for transparency or see-through parts as a hard requirement. Do not claim see-through FDM.
- Distinguish geometry, process planning, simulation and physical evidence. A preview, a heuristic, an envelope fit or a solver result does not prove physical performance.
- Treat a change to the service, the material or its condition, the route, the orientation, the geometry, the interfaces, the criteria or a source as a possible change to the evidence. Recheck from the earliest stage it affects.

## Tools

- `env.doctor`
- `record.read`
- `record.add_requirement`
- `record.write_decision`
