<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.2d: phone layout and accessibility

Bead bhn-bn3w.9.8, from design-v8.8-m6 §M6.2 and the phone mockups `companion-ui/10` and `11`. It builds on M6.2b (`m6-2b-companion-workbench.md`) and M6.2c (`m6-2c-phase-pages-flow-view.md`) and changes no data the page reads. The phone is a follow-and-check view: it doesn't edit, and it doesn't open the 3D viewer at full size.

## What it does

- **One column below 720 px.** The model is on top, with its timeline, and the record is a sheet under it (`app.css`, "A phone"). The timeline's steps scroll inside their own row, never the document. The sheet's toggle gives the record the whole height and brings the model back. It is a real button with a pressed state, so a keyboard and a screen reader reach it.
- **A short band.** The band is drawn in the order Tab walks it, so the keyboard never jumps back. Row one holds the product and the project (cut with an ellipsis). Row two holds the stage and the unmet conditions, and row three Live, Follow latest and the theme. Row four is the five phases in one short word each (Brief, Design, Develop, Issue, Make); a screen reader and the page links still carry the full names. Follow latest and Flow keep their names and show only their icons.
- **The sheet keeps the timeline's notice.** With the record at full height the model and the timeline's steps are out of the way. A failed read of the record still shows its notice and Try again above the record, in the tab order before it, and the notice goes once the read succeeds.
- **Left to a wider screen.** Side by side, the camera pad, full screen and the resizable handle aren't drawn. A `?mode=side` link on a phone stacks the two panes. One finger orbits and two zoom, which the orbit controls already do.
- **Phase pages reflow.** Brief's requirements and Design's decisions are cards below 720 px, with the table roles kept for a screen reader. Develop and verify keeps its table.
- **Controls are at least 24 by 24 px, at every width.** The record column's handle is a 24 px box of its own and the part label's "more" button has a minimum width. On a phone the buttons are 40 px.
- **Tests.** `tests/responsive.spec.ts` measures every view (the four workbench tabs and the Brief, Design, Develop and Flow pages) at 1440, 1024, 768 and 375 px, in both themes, through `tests/a11y.ts`. `axe-core` 4.14.1 is a dev dependency of the page, run in the page with Playwright.

## Acceptance

| Acceptance | Test |
|---|---|
| Below 720 px one column, the model above the tabs | `responsive.spec.ts`: "below 720 px the model is above the tabs" (375 and 719 px), "from 720 px the model and the record column are side by side" |
| The timeline scrolls inside itself | "on a phone the timeline scrolls inside itself and the document does not" |
| The phase pages reflow | "no view scrolls sideways or is cut off at the right edge" on Brief, Design, Develop and Flow at 375 px |
| No sideways scroll of the document at 1440, 1024, 768 and 375, light and dark, on every page | "no view scrolls sideways or is cut off at the right edge" (8 tests), which also fails on a control cut off at the edge |
| No control narrower than 24 px | "no control is smaller than 24 by 24 px" (8 tests) |
| Contrast is AA for text and UI | axe's serious and critical rules, `color-contrast` included (8 tests), and "what is not text has 3:1 against its ground" for borders, icons, status marks and each colour stop of a gradient mark (8 tests) |
| A keyboard walk reaches every control in order, with a focus ring | "the keyboard reaches every control in order, each with a focus ring" (8 tests): Tab through the stops in document order, each with a drawn outline of 2 px or more at 3:1, its alpha composited over its background, and a hidden or transparent one counts as none |
| Reduced motion | "no animation or transition runs on any view, at rest or after a pointer, key or toggle" (1440 and 375 px): `document.getAnimations()`, pseudo-elements included, after each interaction. JavaScript easing is not measured |
| Tab follows the band as drawn | `responsive.spec.ts`: "Tab walks the band in the order it is drawn" (375, 719 and 1440 px) |
| The timeline's Try again stays reachable with the sheet expanded | "on a phone the timeline's Try again stays visible and reachable with the sheet expanded" |
| The 375 shots | below |

## Verified against a real record

A copy of `tests/fixtures/lamp-fdm`, opened, saved as 0.1.0 and served by `benchhand serve`, read at 375 px in headless Chromium with the committed bundle. Each of the four tabs and the four pages had no sideways overflow, no control under 24 px, no serious or critical axe violation, no mark under 3:1, every tab stop reached in order and a focus ring on each. That record has no kept build, so it shows no model.

## 375 px shots

Beside `companion-ui/10-phone-workbench.png` and `11-phone-design.png`, from the page's own fixtures (the latch):

| | |
|---|---|
| ![Changes](m6-2d/375-workbench-changes.png) | ![Checks](m6-2d/375-workbench-checks.png) |
| ![Parts](m6-2d/375-workbench-parts.png) | ![Files](m6-2d/375-workbench-files.png) |
| ![Brief](m6-2d/375-brief.png) | ![Design](m6-2d/375-design.png) |
| ![Develop and verify](m6-2d/375-develop.png) | ![Flow](m6-2d/375-flow.png) |
| ![Dark, Changes](m6-2d/375-dark-workbench-changes.png) | ![Dark, Develop and verify](m6-2d/375-dark-develop.png) |

## Known gaps

- **No peek height or drag.** The sheet has two states, the model with a part of the record and the record alone. The mock's three heights and drag need a pull-up component of their own.
- **Part labels stay open, as on the desktop.** The mock folds them to the part number until tapped, and adds a long-press stack menu and a select mode. None of these is built.
- **Side by side isn't offered on a phone**, and the stacked fallback for a `?mode=side` link is untested beyond the layout rules.
- **Real devices.** Safari's toolbars and safe areas, and a sheet on iOS, were not tried; these are Chromium at an emulated width.
- **The target size is measured on the control's own box.** An inline link in running text isn't separately exempted; none failed.
- **No kept build in the real record**, so the model on a phone was seen on the fixtures' boxes only.
