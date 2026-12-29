// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Colour is credit, read from computed styles: set each status in a build's checks.json and nothing but `pass` is
// drawn in the pass colour. The contract's statuses are pass, fail, warn, unknown and not_applicable. `not_assessed`
// and `waived` are no status of a serve check result (a waiver is a requirement's outcome, serve/requirements), so a
// body that carries one is a body the page refuses to read, and it draws no result at all, in the pass colour or any.

import { expect, type Page, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

const WORD = {
  pass: "Passed",
  fail: "Failed",
  warn: "Warning",
  unknown: "Not verified",
  not_applicable: "Not applicable",
} as const;
const OUT_OF_CONTRACT = ["not_assessed", "waived"] as const;

/** Every row of 0.6.0's checks.json set to `status`. */
async function withStatus(status: string): Promise<string> {
  const body = (await fixture("checks/0.6.0")) as { checks: { checks: Record<string, unknown>[] } };
  body.checks.checks = body.checks.checks.map((r) => ({ ...r, status, reason: r.reason ?? "check.not_requested" }));
  return JSON.stringify(body);
}

/** The pass colour as the browser computes it, in the theme the page is in. */
const passColour = (page: Page): Promise<string> =>
  page.evaluate(() => {
    const probe = document.createElement("span");
    probe.style.color = getComputedStyle(document.documentElement).getPropertyValue("--color-pass");
    document.body.append(probe);
    const colour = getComputedStyle(probe).color;
    probe.remove();
    return colour;
  });

/** The elements of the record column with any colour property equal to `colour`. */
const wearing = (page: Page, colour: string): Promise<string[]> =>
  page.locator("#panel-body").evaluate((panel, want) => {
    const props = [
      "color",
      "backgroundColor",
      "borderTopColor",
      "borderLeftColor",
      "borderBottomColor",
      "outlineColor",
    ] as const;
    const found: string[] = [];
    for (const el of [panel, ...panel.querySelectorAll("*")]) {
      const style = getComputedStyle(el);
      for (const p of props) if (style[p] === want) found.push(`${el.tagName.toLowerCase()}.${el.className} ${p}`);
    }
    return found;
  }, colour);

for (const theme of ["light", "dark"]) {
  test(`only a pass takes the pass colour in ${theme}: each other status of a result draws without it`, async ({
    page,
  }) => {
    const seen = new Map<string, string>();
    for (const status of ["pass", "fail", "warn", "unknown", "not_applicable"] as const) {
      site.override("checks/0.6.0", { body: await withStatus(status) });
      await page.goto(`${site.url}?theme=${theme}&version=0.6.0&tab=checks`);
      const rows = page.locator("#panel-body li.check");
      await expect(rows.first()).toBeVisible();
      await expect(rows.locator(".status")).toHaveText(Array(await rows.count()).fill(WORD[status]));
      const pass = await passColour(page);
      const found = await wearing(page, pass);
      if (status === "pass") {
        // Not vacuous: a pass result does wear it, in its status.
        expect(found.some((f) => f.startsWith("span.status status-pass"))).toBe(true);
      } else {
        expect(found, `${status} is drawn in the pass colour`).toEqual([]);
      }
      seen.set(
        status,
        await rows
          .first()
          .locator(".status")
          .evaluate((el) => getComputedStyle(el).color),
      );
    }
    // And no two kinds of result that read differently are drawn the same as a pass.
    const pass = seen.get("pass");
    for (const [status, colour] of seen) if (status !== "pass") expect(colour, status).not.toBe(pass);
  });
}

for (const status of OUT_OF_CONTRACT) {
  test(`a result with the status ${status} is no result the page draws, and none is drawn as a pass`, async ({
    page,
  }) => {
    site.override("checks/0.6.0", { body: await withStatus(status) });
    await page.goto(`${site.url}?version=0.6.0&tab=checks`);
    const panel = page.locator("#panel-body");
    await expect(panel).toContainText("didn't load");
    await expect(panel).toContainText("/checks/checks/0/status must be equal to one of the allowed values");
    await expect(panel.locator("li.check")).toHaveCount(0);
    expect(await wearing(page, await passColour(page))).toEqual([]);
  });
}
