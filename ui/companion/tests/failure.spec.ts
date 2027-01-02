// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A body that fails its contract (bhn-vixme): the one field that broke is named in the panel that reads the body, and
// the rest of the record stays on screen. The owner's walkthrough blanked the whole page with "The record didn't load:
// /conditions/0/reason must be string", because serve sent `reason: null` for a condition with no reason.

import { expect, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

// One build for the file; each test's overrides are dropped after it, so none leaks into the next.
let site: Site;
test.beforeAll(async () => {
  site = await startSite("lamp");
});
test.afterEach(() => {
  site.reset();
});
test.afterAll(async () => {
  await site.close();
});

interface FlowBody {
  conditions: object[];
}

/** The lamp's flow with `reason: null` on its first condition: what breaks the flow's validator. */
async function brokenFlow(): Promise<string> {
  const flow = (await fixture("flow", "lamp")) as FlowBody;
  const [first, ...rest] = flow.conditions;
  return JSON.stringify({ ...flow, conditions: [{ ...first, reason: null }, ...rest] });
}

test("a flow field that fails its validator is named in the band and the rest of the record stays on screen", async ({
  page,
}) => {
  site.override("flow", { body: await brokenFlow() });
  await page.goto(site.url);
  // The band names the body, the route and the field, and says the rest still shows.
  const error = page.locator("#band .flow-error");
  await expect(error).toContainText("The flow didn't load");
  await expect(error).toContainText("/conditions/0/reason must be string");
  await expect(error).toContainText("The rest of the record still shows");
  // The rest of the record is on screen: the project, the model, the timeline and the open tab.
  await expect(page.locator("#band .project")).toHaveText("Lamp arm");
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator("#views canvas")).toHaveCount(1);
  await expect(page.locator("#timeline button.step")).toHaveCount(3);
  await expect(page.locator("#panel-body .panel-heading")).toBeVisible();
  // The page holds no stage it could not read, and the phases that have a page stay reachable.
  await expect(page.locator("#band .stage")).toHaveCount(0);
  await expect(page.locator("#band .unmet-item")).toHaveCount(0);
  await page.locator('[data-key="page:brief"]').click();
  await expect(page.locator("#page")).toBeVisible();
});

test("Try again reads the flow again and the band recovers once the flow is valid", async ({ page }) => {
  site.override("flow", { body: await brokenFlow() });
  await page.goto(site.url);
  await expect(page.locator("#band .flow-error")).toBeVisible();
  site.reset();
  await page.locator('[data-key="retry:flow-error"]').click();
  await expect(page.locator("#band .flow-error")).toHaveCount(0);
  await expect(page.locator("#band .stage")).toBeVisible();
});

test("a project field that fails its validator is named where the project is, and the flow and model still show", async ({
  page,
}) => {
  const project = (await fixture("project", "lamp")) as Record<string, unknown>;
  site.override("project", { body: JSON.stringify({ ...project, project_id: 7 }) });
  await page.goto(site.url);
  const error = page.locator("#band .project-error");
  await expect(error).toContainText("The project's name didn't load");
  await expect(error).toContainText("/project_id must be string");
  await expect(page.locator("#band .stage")).toBeVisible();
  await expect(page.locator("#views canvas")).toHaveCount(1);
});

test("a versions body that fails its validator is still the page's own failure: there is no record to show", async ({
  page,
}) => {
  site.override("versions", { body: JSON.stringify({ versions: [{ version: "not a version" }] }) });
  await page.goto(site.url);
  await expect(page.locator(".boot-error")).toContainText("The record didn't load");
});
