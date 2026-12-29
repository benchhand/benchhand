// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Colour is credit: only a `pass` takes the pass colour. A result that is `unknown`, a `warn`ing, `not_applicable` or
// missing reads in its own word and shape, in the timeline and in the Checks tab, and a version passes only when its
// kept build's counts say so.

import { expect, type Page, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

interface Row {
  check: string;
  subject: string;
  status: "pass" | "fail" | "warn" | "unknown" | "not_applicable";
}

const KIND = { pass: "pass", fail: "fail", warn: "caution", unknown: "warn", not_applicable: "na" } as const;
const WORD = {
  pass: "Passed",
  fail: "Failed",
  warn: "Warning",
  unknown: "Not verified",
  not_applicable: "Not applicable",
} as const;

test("each result of a build reads in its own word and shape, and only a pass takes the pass shape", async ({
  page,
}) => {
  await page.goto(site.url);
  await page.getByRole("tab", { name: "Checks" }).click();
  const body = (await fixture("checks/0.6.0")) as { checks: { checks: Row[] } };
  const rows = body.checks.checks;
  expect(new Set(rows.map((r) => r.status))).toEqual(new Set(["pass", "unknown", "warn", "not_applicable"]));
  await expect(page.locator("#panel-body li.check")).toHaveCount(rows.length);
  for (const r of rows) {
    const row = page.locator(`li.check[data-check="${r.check}"][data-subject="${r.subject}"]`);
    await expect(row).toHaveClass(new RegExp(`check-${KIND[r.status]}\\b`));
    await expect(row.locator(".status")).toHaveText(WORD[r.status]);
    await expect(row.locator(".status-pass")).toHaveCount(r.status === "pass" ? 1 : 0);
  }
});

/** The look of a step's result mark: its colour and its pattern, which together are what the owner sees. */
const mark = (page: Page, version: string) =>
  page.locator(`.step[data-v="${version}"] .step-result`).evaluate((el) => {
    const s = getComputedStyle(el);
    return `${s.backgroundColor} ${s.backgroundImage}`;
  });

const ZERO = { pass: 0, fail: 0, warn: 0, unknown: 0, not_applicable: 0 };
const COUNTS = {
  pass: { ...ZERO, pass: 5 },
  "pass and n/a": { ...ZERO, pass: 5, not_applicable: 2 },
  warn: { ...ZERO, pass: 5, warn: 1 },
  unknown: { ...ZERO, pass: 5, unknown: 1 },
  fail: { ...ZERO, pass: 5, fail: 1 },
  "only n/a": { ...ZERO, not_applicable: 3 },
  empty: { ...ZERO },
} as const;
const EXPECTED = {
  pass: "result-pass",
  "pass and n/a": "result-pass",
  warn: "result-caution",
  unknown: "result-warn",
  fail: "result-fail",
  "only n/a": "result-na",
  empty: "result-nodata",
} as const;

test("a timeline step takes the pass shape only from counts that hold a pass and nothing short of one", async ({
  page,
}) => {
  const versions = (await fixture("versions")) as {
    versions: { version: string; build: { counts: Record<string, number> } | null }[];
  };
  const pass = new Set<string>();
  const others = new Set<string>();
  for (const [name, counts] of Object.entries(COUNTS)) {
    const body = structuredClone(versions);
    const last = body.versions.at(-1);
    if (last?.build) last.build.counts = { ...counts };
    site.override("versions", { body: JSON.stringify(body) });
    await page.goto(site.url);
    const step = page.locator('.step[data-v="0.6.0"]');
    await expect(step).toHaveClass(new RegExp(`${EXPECTED[name as keyof typeof EXPECTED]}\\b`));
    (EXPECTED[name as keyof typeof EXPECTED] === "result-pass" ? pass : others).add(await mark(page, "0.6.0"));
  }
  // The pass mark is one look, and no other status wears it.
  expect(pass.size).toBe(1);
  for (const look of others) expect(pass.has(look)).toBe(false);
});

test("a version with no kept build has no result mark at all", async ({ page }) => {
  site.override("versions", { body: JSON.stringify(await fixture("versions")) });
  await page.goto(site.url);
  for (const v of ["0.1.0", "0.3.0", "0.5.0"]) {
    await expect(page.locator(`.step[data-v="${v}"]`)).toHaveClass(/result-nodata\b/);
    await expect(page.locator(`.step[data-v="${v}"]`)).not.toHaveClass(/has-model/);
  }
  await page.locator('.step[data-v="0.5.0"]').click();
  await page.getByRole("tab", { name: "Checks" }).click();
  await expect(page.locator("#panel-body")).toContainText("0.5.0 has no kept build");
  await expect(page.locator(".status-pass")).toHaveCount(0);
});

test("a kept build whose one result is a pass gets the check's Passed, and its version gets a tally, not Passed", async ({
  page,
}) => {
  const versions = (await fixture("versions")) as {
    versions: { version: string; build: { counts: Record<string, number> } | null }[];
  };
  const last = versions.versions.at(-1);
  if (last?.build) last.build.counts = { ...ZERO, pass: 1 };
  site.override("versions", { body: JSON.stringify(versions) });
  const checks = (await fixture("checks/0.6.0")) as { checks: { checks: Record<string, unknown>[] } };
  const only = { ...checks.checks.checks[0], check: "outputs_present", status: "pass" };
  checks.checks.checks = [only];
  site.override("checks/0.6.0", { body: JSON.stringify(checks) });
  await page.goto(site.url);
  const step = page.locator('.step[data-v="0.6.0"]');
  await expect(step).toHaveAttribute("aria-label", /1 check passed, 0 failed/);
  await expect(step).not.toHaveAttribute("aria-label", /\bPassed\b/);
  await expect(step).not.toHaveAttribute("title", /\bPassed\b/);
  await page.getByRole("tab", { name: "Checks" }).click();
  await expect(page.locator('li.check[data-check="outputs_present"] .status')).toHaveText("Passed");
});
