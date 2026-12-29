// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The Changes tab claims "No part changed" only from a compare that answered for every part. A compare that could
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
  await expect(panel).toContainText("The compare is not complete");
  await expect(panel.locator("li.row")).toHaveCount(body.parts.length);
  await expect(panel).not.toContainText("No part changed");
});

test("a complete compare with no changed part says no part changed", async ({ page }) => {
  const body = (await fixture("diff/0.4.0-0.5.0")) as Record<string, unknown>;
  site.override("diff/0.4.0-0.5.0", { body: JSON.stringify({ ...body, parts: [], complete: true }) });
  await page.goto(site.url);
  await page.locator('.step[data-v="0.5.0"]').click();
  await page.getByRole("tab", { name: "Changes" }).click();
  await expect(page.locator("#panel-body")).toContainText("No part changed between 0.4.0 and 0.5.0");
  await expect(page.locator("#panel-body")).not.toContainText("Not compared");
});
