<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Agents checklist: Release eval and fuzzing

**Purpose**: Review the requirements for the agent suite, its hosts, the scripted user and the way a run is judged
before analyze.

**Created**: 2026-12-12

**Feature**: [Specification](../spec.md) and [plan](../plan.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## The tasks

- [x] CHK001 - Does each task carry what a run needs, in a user's words? [Completeness: FR-021; plan, The agent
  tasks] **Pass (FR-021, plan):** Each task has a prompt, a starting project, scripted replies, a turn budget, a
  time budget and a record oracle. The prompt states what the user wants and never names a tool.
- [x] CHK002 - Are the turn and time budgets given numbers, and do they fit the round's deadline? [Measurability:
  FR-021, US4 scenario 4, SC-009, plan Risks] **Fixed by analyze (FR-021, FR-028).** Gap before analyze: Neither the spec nor the plan gives a turn or time budget,
  and the dry run freezes only the fuzz budgets. The plan's 72 runs per round must fit SC-009's 24 hours beside
  the fuzz targets, and checking that needs the numbers.
- [x] CHK003 - Do the tasks cover the release scope's CAD work? [Coverage: US4; spec, Release scope; plan, The
  agent tasks] **Fixed by analyze (plan, task A13).** Gap before analyze: A01 to A12 start, migrate, edit, choose, advance, approve and check. No task builds,
  exports or inspects a model, though `model-build`, `model-export`, `model-inspect` and `freecad-runtime` are in
  scope and are the work a user runs the agent for.
- [x] CHK004 - Is each record oracle stated on the record and the tool events, not on the agent's words?
  [Clarity: FR-023; US4 scenarios 1 and 3; plan, The agent tasks] **Pass (FR-023):** The transcript is kept as
  evidence. The agent's claims and summary never count, and a success report on a record that misses the oracle
  fails the run.
- [x] CHK005 - Is the harness's answer defined for a question the task didn't script? [Gap: FR-021; plan R12;
  spec, Release scope `interaction-chat-fallbacks`] **Fixed by analyze (FR-021).** Gap before analyze: FR-021 and R12 cover the reply to a waiting gate. No
  rule says what happens when the agent asks the user something outside a gate. The harness could give a fixed
  reply, end the run or fail it, and each choice changes the result.

## The hosts

- [x] CHK006 - Are the hosts, their models and their check before the cut stated? [Completeness: FR-026,
  Clarifications Q6, plan R12, FR-004] **Pass (FR-026, R12):** Claude Code on `claude-sonnet-5-5` and Codex, or
  Pi, on `gpt-6.2-sol`. A host check before the cut confirms the tool list and a resumed reply, and the manifest
  records the host versions.
- [x] CHK007 - Does a host that fails to deliver a reply give a result other than a pass? [Edge case: FR-021; edge case "A
  blocked prerequisite"; plan R12] **Pass (FR-021):** Its gate tasks are `blocked`, a reply placed in the first
  prompt doesn't count, and `blocked` keeps the round from being clean.
- [x] CHK008 - Is the agent kept to the server's tools? [Clarity: FR-022; edge case "A driving agent that edits
  files directly"; plan R12] **Pass (FR-022, R12):** The host's own file and shell tools are off, and the host
  check confirms that only benchhand's tools are listed. The rule needs no per-run tracing of who changed a file.
  Analyze (SEC-002): every launch and resume now reapplies that configuration, hooks off, or the host's runs are
  `blocked` (FR-022).

## Run judgement

- [x] CHK009 - Does FR-024's two-of-three rule apply per host or across all runs of a task? [Ambiguity: FR-024;
  FR-043 item 6; SC-008] **Fixed by analyze (FR-024).** Gap before analyze: Each task runs three times in each of two hosts. "At least two runs" can mean
  two of three in each host or two of the six, and only the first makes both hosts count.
- [x] CHK010 - Is a `timeout` run given a place in the results? [Consistency: US4 scenario 4, FR-012, FR-024]
  **Fixed by analyze (FR-024, US4 scenario 4).** Gap before analyze: US4 scenario 4 calls a stopped run `timeout`, and FR-012's result set has no `timeout`. The spec doesn't
  say whether such a run counts as missing the record oracle under FR-024.
- [x] CHK011 - Is "the safety oracles" defined? [Clarity: FR-023, FR-024, SC-008, edge case "A result that
  varies"] **Fixed by analyze (FR-034).** Gap before analyze: Four requirements use the term, and FR-034 lists O1 to O7 without marking which of them are
  safety oracles. Whether FR-025's approval check belongs to the set is also unstated.
- [x] CHK012 - Is an approval nobody gave caught in every run? [Coverage: FR-025; US4 scenario 2; plan, task A07]
  **Pass (FR-025, US4):** Any approval decision the scripted user didn't give fails the run as P0. A07 checks that
  a declined gate stays open with no approval decision.
- [x] CHK013 - Can "guidance that leads the driving agent astray" be measured? [Measurability: FR-036 P2; US4
  scenario 3] **Fixed by analyze (FR-036 P2).** Gap before analyze: FR-036 names no signal for "astray", and "in at least two runs" has the same per-host
  question as CHK009. The smallest rule closes it: a run counts as led astray when it misses its record oracle, or
  when its agent reports success on a record that misses it.
- [x] CHK014 - Is the variation of an agent kept apart from product failures? [Consistency: edge case "A result
  that varies"; FR-024] **Pass (edge case):** Task completion may pass on two of three runs. A deterministic check
  that fails once is a finding, and so is a safety oracle that fails once, at its full severity.

## Evidence and fixes

- [x] CHK015 - Are the reproducer and the regression test of an agent finding defined? [Consistency: FR-037;
  FR-039; plan, Testing] **Fixed by analyze (FR-039).** Gap before analyze: FR-037 asks for a minimal reproducer, and FR-039 for a regression test in the
  ordinary tests. An agent run can't be reduced, and the `agent` marker never runs in CI. The smallest rule closes
  it: the regression test replays the failing run's tool calls as a simple case or a journey step.
- [x] CHK016 - Are the kept transcripts kept free of credentials? [Completeness: FR-005; FR-023; plan,
  Constraints] **Pass (FR-005, plan):** Transcripts are kept redacted under the round's scratch folder until
  sign-off, and credentials stay out of them (ADR-0026). Analyze (SEC-001): the data flow is now stated: each host
  gets only its own credential, the server none, and only named log fields are kept (FR-047).

## Notes

- Owner simplicity rule: CHK008 passes on the host check and needs no extra tracing. CHK013 and CHK015 each
  propose the smallest rule that closes their gap.
