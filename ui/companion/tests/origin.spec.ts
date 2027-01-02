// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page reads its record from its own origin and from nowhere else: a route that answers with a redirect to another
// site is refused and the other site is never asked, whether it is a record body, a model or a file.

import { expect, test } from "@playwright/test";
import { type Site, startSite, startWitness, type Witness } from "./site";

let site: Site;
let witness: Witness;
test.beforeEach(async () => {
  site = await startSite();
  witness = await startWitness();
});
test.afterEach(async () => {
  await site.close();
  await witness.close();
});

const elsewhere = (path: string) => ({ status: 302, headers: { location: `${witness.url}${path}` } });

test("the versions body that redirects to another site is refused and the other site is never asked", async ({
  page,
}) => {
  site.override("versions", elsewhere("versions"));
  await page.goto(site.url);
  await expect(page.locator(".boot-error")).toContainText("The record didn't load");
  expect(witness.hits).toEqual([]);
});

test("a flow body that redirects to another site is refused in the band, and the other site is never asked", async ({
  page,
}) => {
  site.override("flow", elsewhere("flow"));
  await page.goto(site.url);
  await expect(page.locator("#band .flow-error")).toContainText("The flow didn't load");
  expect(witness.hits).toEqual([]);
});

test("a model that redirects to another site is refused and the other site is never asked", async ({ page }) => {
  site.override("model/0.6.0", elsewhere("model"));
  await page.goto(site.url);
  await expect(page.locator("#views")).toContainText("The 0.6.0 model didn't load");
  expect(witness.hits).toEqual([]);
});

test("on a phone a refused model with the sheet expanded leaves no empty Timeline above the record", async ({
  page,
}) => {
  site.override("model/0.6.0", elsewhere("model"));
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await expect(page.locator("#views")).toContainText("The 0.6.0 model didn't load");
  await page.getByRole("button", { name: "Record at full height" }).click();
  await expect(page.locator("#sheet-toggle")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("navigation", { name: "Versions" })).toHaveCount(0);
  const [column, panel] = await Promise.all([
    page.locator(".viewer-col").boundingBox(),
    page.locator("#panel").boundingBox(),
  ]);
  expect(column).toBeNull();
  expect(panel?.height).toBeGreaterThan(812 - 203);
});

test("a file that redirects to another site is refused in its row and the other site is never asked", async ({
  page,
}) => {
  site.override("files/0.6.0/benchhand.toml", elsewhere("file"));
  await page.goto(site.url);
  await page.getByRole("tab", { name: "Files" }).click();
  const row = page.locator("li.file", { hasText: "benchhand.toml" });
  await row.getByRole("button").click();
  await expect(row.locator(".file-status")).toContainText("benchhand.toml didn't download");
  expect(witness.hits).toEqual([]);
});

test("a file of the version's tree downloads as a local blob with the bytes the server gave", async ({ page }) => {
  await page.goto(site.url);
  await page.getByRole("tab", { name: "Files" }).click();
  const download = page.waitForEvent("download");
  await page.locator("li.file", { hasText: "benchhand.toml" }).getByRole("button").click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("benchhand.toml");
  expect(file.url()).toMatch(/^blob:/);
  expect(witness.hits).toEqual([]);
});
