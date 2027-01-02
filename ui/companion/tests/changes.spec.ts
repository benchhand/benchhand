// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The Changes tab claims "Nothing changed" only from a compare that answered for every part. A compare that could
// not judge a part says so, and the page never reads that as unchanged.

import { expect, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

test("an incomplete compare says what it could not compare, and never that no part changed", async ({ page }) => {
  // 0.5.0 has no kept build, so its compare with 0.4.0 judges no part (the committed fixture).
  const body = (await fixture("diff/0.4.0-0.5.0")) as { complete: boolean; parts: { state: string }[] };
  expect(body.complete).toBe(false);
  expect(body.parts.every((p) => p.state === "unknown")).toBe(true);
  await page.goto(site.url);
  await page.locator('.step[data-v="0.5.0"]').click();
  await page.getByRole("tab", { name: "Changes" }).click();
  const panel = page.locator("#panel-body");
  await expect(panel).toContainText("Not compared");
  await expect(panel).toContainText("The comparison is incomplete");
  await expect(panel.locator("li.row")).toHaveCount(body.parts.length);
  await expect(panel.locator('[data-outcome="unchanged"]')).toHaveCount(0);
});

test("a complete compare with no changed part says no part changed", async ({ page }) => {
  const body = (await fixture("diff/0.4.0-0.5.0")) as Record<string, unknown>;
  site.override("diff/0.4.0-0.5.0", { body: JSON.stringify({ ...body, parts: [], complete: true }) });
  await page.goto(site.url);
  await page.locator('.step[data-v="0.5.0"]').click();
  await page.getByRole("tab", { name: "Changes" }).click();
  await expect(page.locator('#panel-body [data-outcome="unchanged"]')).toHaveText(
    "Nothing changed between 0.4.0 and 0.5.0.",
  );
  await expect(page.locator("#panel-body")).not.toContainText("Not compared");
});

test("a compare that says complete but holds an unknown row is refused as a bad body, never read as no part changed", async ({
  page,
}) => {
  // The contract ties `complete` to the rows (true exactly when none is unknown or an error), so the page's check of
  // the body refuses this one before the Changes tab reads a row: it shows the load error, no list and no empty state.
  const body = (await fixture("diff/0.4.0-0.5.0")) as { parts: { pn: string; state: string }[] };
  const unknown = body.parts.find((p) => p.pn === "DLT-0001");
  expect(unknown?.state).toBe("unknown");
  site.override("diff/0.4.0-0.5.0", { body: JSON.stringify({ ...body, parts: [unknown], complete: true }) });
  await page.goto(site.url);
  await page.locator('.step[data-v="0.5.0"]').click();
  await page.getByRole("tab", { name: "Changes" }).click();
  const panel = page.locator("#panel-body");
  await expect(panel).toContainText("Changes didn't load");
  await expect(panel).toContainText("/complete must be equal to constant");
  await expect(panel.locator('[data-outcome="unchanged"]')).toHaveCount(0);
  await expect(panel.locator("li.row")).toHaveCount(0);
});
