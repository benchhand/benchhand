// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// How the record column and the timeline read the record: a check earns pass credit only with an explicit, complete
// pass (src/status.ts), on both surfaces alike, and the Changes tab shows a record-only diff.

import { expect, type Page, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

interface Versions {
  latest: string;
  versions: { label: string; checks: Record<string, unknown>[] }[];
}

/** Serve versions.json with v2's one CAD check replaced by `cad`. */
async function withV2Cad(page: Page, cad: Record<string, unknown>): Promise<void> {
  const body = (await fixture("versions")) as Versions;
  const versions = body.versions.map((v) => (v.label === "v2" ? { ...v, checks: [{ family: "cad", ...cad }] } : v));
  await page.route(`${site.url}api/versions.json`, (r) => r.fulfill({ json: { ...body, versions } }));
}

/** Open v2's Checks and return its CAD row and its timeline step. */
async function openV2Checks(page: Page) {
  await page.goto(site.url);
  const step = page.locator('.step[data-v="v2"]');
  await step.click();
  await page.getByRole("tab", { name: "Checks" }).click();
  const row = page.locator("#check-cad");
  await expect(row).toBeVisible();
  return { row, step };
}

test("a pass the record calls incomplete, over fewer outcomes than expected, reads Incomplete in Checks and on the timeline", async ({
  page,
}) => {
  await withV2Cad(page, { result: "pass", complete: false, outcomes: 8, expected: 12, outcome_counts: { pass: 8 } });
  const { row, step } = await openV2Checks(page);

  await expect(row.locator(".row-end .status")).toHaveText("Incomplete");
  await expect(row).toHaveClass(/\bcheck-incomplete\b/);
  await expect(row).not.toHaveClass(/\bcheck-pass\b/);
  await expect(row.locator(".status-pass")).toHaveCount(0);
  await expect(step).toHaveClass(/\bresult-incomplete\b/);
  await expect(step).not.toHaveClass(/\bresult-pass\b/);
  await expect(step).toHaveAttribute("aria-label", /Incomplete/);
  await expect(step).not.toHaveAttribute("aria-label", /Passed/);
});

for (const [name, cad] of [
  ["no result", { complete: true, outcomes: 12, expected: 12, outcome_counts: { pass: 12 } }],
  ["a result the page doesn't know", { result: "passed", complete: true, outcomes: 12, expected: 12 }],
  [
    "a pass whose counts hold a failure",
    { result: "pass", complete: true, outcomes: 12, expected: 12, outcome_counts: { pass: 11, fail: 1 } },
  ],
  [
    "a pass whose counts don't add up to its outcomes",
    { result: "pass", complete: true, outcomes: 12, expected: 12, outcome_counts: { pass: 10 } },
  ],
  ["a pass with a bool for its outcomes", { result: "pass", complete: true, outcomes: true, expected: 12 }],
] as const) {
  test(`a check with ${name} earns no pass in Checks or on the timeline`, async ({ page }) => {
    await withV2Cad(page, cad);
    const { row, step } = await openV2Checks(page);

    await expect(row).not.toHaveClass(/\bcheck-pass\b/);
    await expect(row.locator(".status-pass")).toHaveCount(0);
    await expect(step).not.toHaveClass(/\bresult-pass\b/);
    await expect(step).not.toHaveAttribute("aria-label", /Passed/);
  });
}

test("the fixture's complete pass still reads Passed on both surfaces", async ({ page }) => {
  const { row, step } = await openV2Checks(page);

  await expect(row.locator(".row-end .status")).toHaveText("Passed");
  await expect(step).toHaveClass(/\bresult-pass\b/);
});

test("a diff that changes only a record field shows the field in Changes", async ({ page }) => {
  await page.route(`${site.url}api/diff/v4-v6.json`, (r) =>
    r.fulfill({
      json: {
        from: "v4",
        to: "v6",
        parts: [],
        record: [
          {
            file: "decisions.json",
            count: 1,
            changes: [{ path: "decisions[0].summary", from: "Spring hook", to: "Cam latch" }],
          },
        ],
      },
    }),
  );
  await page.goto(site.url);

  await expect(page.locator("#panel-body .panel-heading")).toHaveText("v4 → v6");
  await expect(page.locator("#panel-body .state-title")).toHaveText("No part changed between v4 and v6");
  const field = page.locator("#panel-body li.record-field");
  await expect(field).toHaveCount(1);
  await expect(field).toContainText("decisions.json");
  await expect(field).toContainText("summary");
  await expect(field.locator("del")).toContainText("Spring hook");
  await expect(field.locator("ins")).toContainText("Cam latch");
});
