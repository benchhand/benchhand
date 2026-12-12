<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Specify

Goal: Turn the approved intent into measurable requirements with their evidence, and into functional interfaces with fits, tolerance states and assembly access. Settle the project-start profile with the user.

The lead does this stage itself.

## Steps

1. Ask the project-start questions below, each shown with its default. Record the answers to questions 1 to 7 and 9 in the project's flow profile, with the decision that holds the user's approval. Record the answer to question 8 as a decision and a gate policy entry, never in the profile. Only the user's explicit approval accepts a decision. Never fill in an answer for the user.
2. Record each requirement with its criteria, its source and the way it will be verified. Keep the capability of the shop apart from the requirements.
3. Record the part routes and the evidence obligations. For each part, record whether it is made or bought, its function, its material or an unknown, its service scope, its ordered route and the capability it needs.
4. Record the interfaces, with their fits, tolerance states and assembly access.
5. List the open questions that remain.
6. Leave the stage only when the requirements and the interfaces are recorded and the profile has no finding.

One project holds one product. Each product variant or size class is its own project, and its requirements are recorded there.

## Start questions

Ask all nine questions, and show each one with its default. The motion sweep is not asked: it runs whenever a joint moves.

1. Must any part carry a load where breaking or bending would matter? Should I simulate it?
2. Which fits must not jam or rattle with real, imperfect parts: only the critical ones, all of them, or none?
3. How much review before release: full, a quick re-check of retainers, mounts and walls, or none?
4. Which printer, nozzle and filament? What is the bed size?
5. Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall and smallest-feature limits?
6. Will you pick the print orientation, or should I propose options? Which faces must stay clean?
7. Would you like hinges or joints printed already assembled where that fits?
8. Every gate asks you by default. Should any gate other than brief, layout freeze, design freeze and release go ahead without asking? If so, I'll record a decision and a gate policy entry for it.
9. Should generated results (STEP, GLB, renders) be committed to git?

The gates your profile marks as agent-owned don't ask; question 8 covers the others.

From this stage on, record validation reports a missing, unasked or unapproved profile as an error. A build refuses to run without a settled profile. The commit check refuses it from the staged files.

The answer to question 8 does not go to the profile. Every gate asks unless the gate policy says otherwise. If the user wants a gate to go ahead without asking, record a decision that holds the user's approval, then add the gate's entry to the gate policy, as `gates: {<gate id>: {mode: auto, decision: DR-###}}`. Brief, layout_freeze, design_freeze and release always ask, and the policy refuses auto for them. If the user wants every gate to ask, record nothing.

The answer to question 9 is the storage setting. Without a profile answer, ask the user before the first build, and record the setting with a decision. If both are set, they must agree. Only a true answer tracks generated results in git, with Git LFS for STEP and GLB. With false, they stay out of git and the record stays valid. While the setting is absent, the question is open: ask it, and commit no generated result.

## Requirements

Translate the accepted choices into measurable, sourced requirements and evidence obligations. Each requirement gets criteria that a check or a test can judge, and the method that verifies it. A requirement that binds visibility says so, so that the render check can test it.

```yaml https://benchhand.github.io/benchhand/contracts/record/requirements.schema.json
requirements:
  - id: REQ-004
    text: The structure supports a 0.8 kg head at full horizontal reach.
    rationale: Avoid excessive sag or structural failure in normal use.
    source: Engineering assumption
    priority: must
    verification:
      method: A
      criteria: Static analysis at the worst-case pose shows the required margin.
      step: fea
    subjects:
      - PN: LMP-0001
preferences: []
assumptions: []
open_questions: []
```

## Interfaces

For each critical interface, record its function, its endpoints, its fit, its datums, its dimension states and how it is verified. Use worst-case stacks when a collision, a bind or a lost function matters. A root-sum-square stack needs justified distributions, centering, correlation or independence, coverage and approval.

Include the assembly order, the closure state, the tool access, the engagement, the retention, the adjustment, the inspection, the service and the disassembly. Nominal motion and a final seated geometry do not prove insertion or tool access.

```yaml https://benchhand.github.io/benchhand/contracts/record/interfaces.schema.json
interfaces:
  - id: IF-001
    from: base_sub
    to: lower_link
    type: motion
    description: Base pivot axis. A shoulder pin pressed into the lower-link hub turns in a bushing in the base boss.
    limits:
      rotation_deg: [-10, 80]
```

## Evidence

Evidence has five separate facets:

- `cad_valid`;
- `geometrically_manufacturable`;
- `process_planned`;
- `simulation_supported`;
- `physically_validated`.

Bind each claim to a requirement, a subject, a configuration and a condition. None of these establishes physical function, print success, strength, accuracy, service life or compliance: a CAD preview, a solid model, an envelope fit, a heuristic, nominal motion, a check exit code, an FEA result, the name of a material family, or a coupon test that has not run. A physical claim needs the as-built configuration, a suitable protocol and a calibrated instrument.

Dispatch the checks from each part's declared operation, process, material state, component and function. Check every step of a route with several processes, including the transfer, the allowance and the access. A catalogue purchase needs a sourced identity, dimensions, ratings, compatibility, mounting and availability, and it needs no check of made-part geometry. Outsourced work made to a drawing still needs a route review. An unsupported route gives unknown coverage, never a fallback process or a pass.

## Tools

- `project.questions`
- `project.record_profile`
- `project.check_profile`
- `record.add_requirement`
- `record.add_part`
- `record.add_interface`
- `record.add_evidence`
- `record.write_decision`
