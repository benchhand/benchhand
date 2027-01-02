// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Check status is never borrowed from another build or an older read (bhn-6marz): the Checks and Parts lists take a
// part's mark from the rows of the shown version's own kept build, a refresh that fails takes every status away, and a
// rebuild under the same label reaches the timeline, the Checks tally, the lists and the model together. On the latch,
// whose 0.6.0 has one of every status but a failure.

import { expect, type Page, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite("latch");
});
test.afterEach(() => {
  site.reset();
});
test.afterAll(async () => {
  await site.close();
});

async function open(page: Page, query: string): Promise<void> {
  await page.goto(`${site.url}?${query}`);
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator("#views canvas")).toHaveCount(1);
  await expect(page.locator("#panel-body")).not.toHaveAttribute("aria-busy", "true");
}

async function choose(page: Page, key: string, label: string): Promise<void> {
  const select = page.locator(`[data-key="${key}"]`);
  await select.focus();
  await select.selectOption({ label });
}

/** Each part the model draws, with what it is painted as (`PN:kind`). */
async function paint(page: Page): Promise<string[]> {
  return ((await page.locator("#views canvas").getAttribute("data-paint")) ?? "").split(" ").filter(Boolean);
}

interface Row {
  check: string;
  subject: string;
  status: string;
  [k: string]: unknown;
}
interface Checks {
  build_commit: string;
  checks: { checks: Row[] };
}

/** 0.6.0's checks with the result of `check` on `subject` failed, as the build `commit` recorded them. */
async function failing(check: string, subject: string, commit?: string): Promise<Checks> {
  const body = (await fixture("checks/0.6.0")) as Checks;
  const checks = body.checks.checks.map((r) =>
    r.check === check && r.subject === subject ? { ...r, status: "fail", message: `${subject} failed ${check}` } : r,
  );
  return { ...body, build_commit: commit ?? body.build_commit, checks: { ...body.checks, checks } };
}

/** The record's versions with 0.6.0 kept as the build `checks` describes, its tally counted from those rows. */
async function versionsWith(checks: Checks): Promise<string> {
  const body = (await fixture("versions")) as { versions: Record<string, unknown>[] };
  const counts = { pass: 0, fail: 0, warn: 0, unknown: 0, not_applicable: 0 };
  for (const r of checks.checks.checks) counts[r.status as keyof typeof counts] += 1;
  const versions = body.versions.map((v) =>
    v.version === "0.6.0" ? { ...v, build: { build_commit: checks.build_commit, counts } } : v,
  );
  return JSON.stringify({ ...body, versions });
}

test("a refresh that fails takes the Parts tab's statuses away at once, with no change of tab", async ({ page }) => {
  await open(page, "version=0.6.0&tab=parts");
  await expect.poll(() => site.streams()).toBe(1);
  await choose(page, "arrange:group", "Check status");
  await expect(page.locator('.arranged-group[data-group="pass"]')).toBeVisible();
  site.override("versions", { status: 500, body: "{}" });
  site.emit({ type: "resync" });
  await expect(page.locator('.arranged-group[data-group="pass"]')).toHaveCount(0);
  await expect(page.locator("#panel-body .note")).toContainText("the record couldn't be refreshed");
  await expect(page.locator("#panel-body li.part-row")).toHaveCount(6);
});

test("a rebuild that a retry of the flow reads reaches the timeline, the tally, the lists and the model", async ({
  page,
}) => {
  const flow = (await fixture("flow")) as { conditions: object[] };
  const [first, ...rest] = flow.conditions;
  site.override("flow", { body: JSON.stringify({ ...flow, conditions: [{ ...first, reason: null }, ...rest] }) });
  await open(page, "version=0.6.0&tab=checks");
  await expect(page.locator("#band .flow-error")).toBeVisible();
  await choose(page, "arrange:group", "Part");
  await expect(page.locator('.arranged-group[data-group="DLT-0001"] .group-heading .status-pass')).toBeVisible();

  // The same label, another kept build: DLT-0001 is no longer a valid solid.
  const rebuilt = await failing("cad.solid_valid", "DLT-0001", "7d".repeat(20));
  site.reset();
  site.override("versions", { body: await versionsWith(rebuilt) });
  site.override("checks/0.6.0", { body: JSON.stringify(rebuilt) });
  await page.locator('[data-key="retry:flow-error"]').click();
  await expect(page.locator("#band .flow-error")).toHaveCount(0);
  // The retry's button went with the error: focus is on what it brought back, not lost to the page.
  await expect(page.locator("#band .stage")).toBeFocused();

  await expect(page.locator('.step[data-v="0.6.0"]')).toHaveClass(/result-fail\b/);
  await expect(page.locator("#panel-body p.counts").first()).toContainText("1 failed");
  await expect(page.locator('.arranged-group[data-group="DLT-0001"] .group-heading .status-fail')).toBeVisible();
  await expect(page.locator('.arranged-group[data-group="DLT-0001"] .group-heading .status-pass')).toHaveCount(0);
  await expect.poll(() => paint(page)).toContain("DLT-0001:fail");
  await choose(page, "arrange:group", "Status");
  await expect(page.locator('.arranged-group[data-group="pass"] .group-eye')).toHaveAttribute("data-pns", "DLT-0002");
  await expect(page.locator('.arranged-group[data-group="fail"] .group-eye')).toHaveAttribute("data-pns", "DLT-0001");
  // The failed group's eye hides the part the model paints failed, and the Passed eye leaves it.
  await page.locator('.arranged-group[data-group="pass"] .group-eye').click();
  await expect.poll(() => paint(page)).toContain("DLT-0001:fail");
  await page.locator('.arranged-group[data-group="fail"] .group-eye').click();
  await expect.poll(async () => (await paint(page)).some((x) => x.startsWith("DLT-0001:"))).toBe(false);
});

test("checks that name another build than the kept one are refused, never shown as the version's", async ({ page }) => {
  site.override("checks/0.6.0", {
    body: JSON.stringify(await failing("cad.solid_valid", "DLT-0001", "8e".repeat(20))),
  });
  await open(page, "version=0.6.0&tab=checks");
  await expect(page.locator("#panel-body .state-error")).toContainText("not the kept build");
  await expect(page.locator("#panel-body li.check")).toHaveCount(0);
  await expect.poll(() => paint(page)).not.toContain("DLT-0001:pass");
});

test("a compare that fails leaves a part's own failed check on that part in the Checks list", async ({ page }) => {
  site.override("checks/0.6.0", { body: JSON.stringify(await failing("fdm.min_feature", "DLT-0002")) });
  site.override("diff/0.4.0-0.6.0", { status: 500, body: "{}" });
  await open(page, "version=0.6.0&compare=0.4.0&tab=checks");
  await expect(page.locator("#viewer .state-error")).toBeVisible();
  await choose(page, "arrange:group", "Part");
  await expect(page.locator('.arranged-group[data-group="DLT-0002"] .group-heading .status-fail')).toBeVisible();
  await expect(page.locator("#panel-body p.counts").first()).toContainText("1 failed");
});

test("a list redrawn after focus moved on leaves focus where the person put it", async ({ page }) => {
  await open(page, "version=0.6.0&tab=checks");
  await expect.poll(() => site.streams()).toBe(1);
  await page.locator('[data-key="arrange:group"]').focus();
  // A refresh redraws the list; its read of the parts waits until focus has moved to the timeline.
  const release = site.hold("parts/index");
  site.emit({ type: "resync" });
  await expect(page.locator("#panel-body")).toHaveAttribute("aria-busy", "true");
  await page.locator('.step[data-v="0.6.0"]').focus();
  release();
  await expect(page.locator("#panel-body")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator('[data-key="arrange:group"]')).toBeVisible();
  await expect(page.locator('.step[data-v="0.6.0"]')).toBeFocused();
});
