// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The browser tests' `test`: Playwright's, with the model drawn in the Fast preview unless a spec asks for the detailed
// render with `test.use({ look: "detail" })`. The detailed render is the product's default, but CI's software GL
// compiles its shaders and draws its shadow slowly, so only the specs that test how the model looks pay for it: the
// look itself, Shade by and the status cues, and one keyboard walk. This is a test switch only: each new tab starts in
// the preview the way the owner's own toggle puts it there (the `bh.preview` session choice, state.ts), and a test that
// turns the preview off keeps it off across a reload, as the owner's choice does.

import { test as base } from "@playwright/test";

export { expect, type Locator, type Page } from "@playwright/test";

/** Which look a test's pages start in. */
export type Look = "preview" | "detail";

export const test = base.extend<{ look: Look }>({
  look: ["preview", { option: true }],
  context: async ({ context, look }, use) => {
    if (look === "preview")
      await context.addInitScript(() => {
        try {
          // Once per tab: later loads keep whatever the test chose since.
          if (sessionStorage.getItem("bh.test.look")) return;
          sessionStorage.setItem("bh.test.look", "set");
          sessionStorage.setItem("bh.preview", "on");
        } catch {
          // A document with no storage of its own (about:blank): nothing to set.
        }
      });
    await use(context);
  },
});
