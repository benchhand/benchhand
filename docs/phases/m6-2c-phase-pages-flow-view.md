<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.2c: phase pages and the flow view

Bead bhn-bn3w.9.7, from design-v8.8-m6 §M6.2 (O31 (b), O30, O3) and the mockups `companion-ui/06` to `08`. It builds on M6.2b (`m6-2b-companion-workbench.md`) and keeps its guarantees. Every body is checked against its contract before the page reads it, a late read never paints over a newer one, and only `pass` takes the pass colour.

## What it does

- **Each stage has a phase.** `project/flow` 0.2.0 gives every stage a required `phase`, one of `brief`, `design`, `develop`, `issue` and `make` (`FlowStagePhase`). A stage with no phase, or with one outside the five, is refused as `flow.load.contract`. The shipped `flow.toml` puts ground, intent and specify under Brief, concept and layout under Design, parts to reconcile under Develop and verify, and design freeze and release under Issue a revision. No shipped stage is a Make and test stage.
- **The flow route and the guide carry it.** `GET /api/flow` (`serve/flow` 0.2.0) lists the stages with their phase. `flow.guide` (`flow/guide` 0.6.0) names the phase of the project's current stage for live guidance, and none for reference guidance.
- **The band shows the five phases** with the stages of each inside, the current stage marked. A phase no stage names says "No stage".
- **"N conditions unmet"** replaces the prototype's "Design freeze blocked", because v8's conditions are advice (O3). Its popover lists each condition out of the current stage that fails or is unknown, as `flow.condition_unmet`, with the stage it leads to, its message, its reason and its next action. An unknown condition is never counted as met. Nothing on the page says "blocked".
- **Brief** shows the newest version's `spec.md`, read only when the version's tree lists it, and each requirement with its credit from `requirements_met`. Credited takes the pass colour; not credited, not verified and waived each have their own colour and word.
- **Design** shows each decision with its status and the approval its file states. It has no concept cards (O30).
- **Develop and verify** lists every saved version with the tally of its kept build's checks, or "No kept build". A row opens the version in the workbench.
- **The flow view** (`?page=flow`) draws each stage with its phase and each transition as one edge, marks the current stage, and lists each unmet condition.
- `?page=` keeps the open page in the URL. The Workbench button or Escape goes back.

## Acceptance

| Acceptance | Test |
|---|---|
| On a lamp-fdm copy with `requirements.toml` emptied at `specify`, the popover lists `flow.condition_unmet` with its message and `next`, and no element reads "blocked" | `phases.spec.ts` (the popover), on the lamp fixture that `test_companion_fixtures.py` proves is the host's own `/api/flow` for that copy |
| After `flow.advance` through the MCP server, the band moves within 5 s | `test_serve_events.py` (`flow.advance` through `benchhand mcp` reaches a `serve` client as `flow.stage_changed`), and `phases.spec.ts` (the band moves on that event within Playwright's 5 s expect timeout) |
| The flow view shows one edge per transition of the shipped `flow.toml` | `phases.spec.ts` (the flow view), `flow.test.ts` |
| Every stage of the shipped `flow.toml` has a `phase`, and a stage with none is refused by the contract | `test_loader.py` (two tests) |
| The band lists each stage under its phase, and none sits outside the five | `phases.spec.ts`, `flow.test.ts` |
| `flow.guide` and the `flow` route carry the phase | `test_advisory_flow.py` (three tests), `test_serve_events.py` |
| Brief, Design, Develop and verify | `phases.spec.ts` (five tests) |

## Verified against a real record

A copy of `tests/fixtures/lamp-fdm`, opened, saved as 0.1.0, at `specify` with `requirements.toml` emptied, served by `benchhand serve` and read in headless Chromium. The band showed the five phases with the 13 stages, Specify current and "2 conditions unmet". The popover listed both conditions out of `specify` as `flow.condition_unmet`, unknown, with `record.edit(requirements.toml)` and `record.edit(interfaces.toml)`. Brief showed the lamp's `spec.md`, Design "0.1.0 holds no decision", Develop and verify the one version with no kept build, and the flow view the 13 stages and 12 edges. No page error, and no text said "blocked".

## Known gaps

- **The 5 s bound isn't a clock in the tests.** The owner's test rules forbid wall-clock ceilings (bead bhn-5zvbq). The Python test waits for the event under pytest-timeout, and the browser test uses Playwright's default 5 s expect timeout. The bound comes from the event source's 1 s poll and one read of the record.
- **No Make and test stage.** The shipped flow ends at release, so the band's Make and test phase is empty until a flow adds one.
- **Phase pages read the newest version**, as the band does, not the version the workbench shows.
- **`spec.md` is shown as text**, not rendered Markdown.
- **The browser can't go back to a page.** Opening a page replaces the history entry rather than adding one.
- Phone layout is M6.2d. Only Linux and Chromium were tried.
