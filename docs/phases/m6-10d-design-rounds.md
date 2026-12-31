<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.10d: the Design page's round strip, open round and phone list

Bead bhn-bn3w.9.30, from the exploration proposal (§2, §3) and the mockups `07-design.png`, `11-phone-design.png` and `phone/04-design.png`. It reads the routes of M6.10c (`docs/phases/m6-1bcd-serve-compare-events-mcp.md`) on the Design page of M6.2c, and keeps its page-health model and the phone checks of M6.2d.

## What it does

- **The reads** (`adapter/api.ts`, `adapter/parse.ts`). `getExplorations` and `getExploration` read `GET /api/explorations?version=` and `GET /api/explorations/<EX>?version=`, each checked by the generated validator of its contract and held to the version and the id it was asked for. The page reads the first eight explorations and says "Showing 8 of N explorations" for the rest, since each is a request.
- **The view** (`explorations.ts`). A round file's concepts and serve's concepts are joined by position and checked by id. A body that counts rounds wrongly, numbers them out of order, serves other concepts than the file's, shows fates under a decision that isn't accepted or rejected, or gives `chosen` under one that isn't accepted is an error, never a page.
- **The page** (`rounds.ts`, `pages.ts`). Each exploration is a strip of its rounds (tabs with one tab stop; the arrow keys, Home and End open the round they land on) and the open round under it, the newest by default. A concept shows its sketch, label, fate and reason, total and the breakdown. A concept's fate and reason show only while the round's decision is accepted or rejected, so a stale approval attributes nothing. A concept that lacks a score reads "Not scored", never 0. A fate is drawn in the page's ink, never in a check colour. Below 720 px the concepts are a list with a small sketch, the label and the score.
- **Fixtures** (`scripts/make-fixtures.mjs`). The lamp holds two explorations covering a round with no decision, a proposed decision, an accepted one and one whose copied approval doesn't bind it. `test_companion_fixtures.py` checks their totals against `concept_total` and their fates against the decisions fixture.

## Acceptance

| Acceptance | Test | Fails on origin/main |
|---|---|---|
| The round strip and the open round on M6.10c's data | `rounds.spec.ts` "Design lists each exploration...", "a round of an accepted decision...", "a round of a proposed decision...", "a decision whose approval doesn't bind its file...", "a round that feeds no decision..." | yes |
| No fate in a check colour | `rounds.spec.ts` "no fate, tab or score is drawn in a check colour..." (light and dark) | yes |
| The keyboard moves between rounds | `rounds.spec.ts` "the arrow keys, Home and End move between rounds..." | yes |
| The phone list | `rounds.spec.ts` "on a phone the concepts of a round are a list..." | yes |
| No sideways scroll, AA contrast, 3:1 marks, focus rings, at 1440, 1024, 768 and 375, light and dark | `rounds.spec.ts` "Design with every round open reads at N px, theme" (eight tests) and `responsive.spec.ts` on the latch's exploration | yes |
| A body that can't be trusted is an error | `rounds.spec.ts` "a read that fails or can't be trusted..." and `unit/explorations.test.ts` | yes |

## Not done

- The proposal's §2 and §3 were not reachable from the worker host. The page follows the bead's words, the mockups and the contracts' descriptions.
- The open round is not in the URL.
