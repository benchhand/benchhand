// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The workbench on a lamp-fdm copy (design-v8.8-m6 M6.2b, bhn-bn3w.9.6): the lamp's three saved versions as `benchhand
// serve` answers for them (fixtures/lamp, whose bodies the Python suite checks against the contracts). 0.2.0 changes
// only LMP-0004's `cap_wall`, and 0.3.0's build holds no STEP for LMP-0004. Comparing 0.1.0 and 0.2.0 tints and labels
// LMP-0004 alone in each mode; the URL reopens the same view; the Checks tab shows each result as the build recorded it.

import { expect, type Page, test } from "./fixture";
import { fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite("lamp");
});
test.afterAll(async () => {
  await site.close();
});

const MODES = [
  { mode: "single", panes: 1 },
  { mode: "overlay", panes: 1 },
  { mode: "side", panes: 2 },
] as const;

/** Open the page at `query` and wait for the model: every pane's canvas drawn and the views no longer busy. */
async function open(page: Page, query: string, panes = 1): Promise<void> {
  await page.goto(`${site.url}?${query}`);
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator("#views canvas")).toHaveCount(panes);
}

/** Two animation frames: every task the page queued before them has run. */
const settle = (page: Page) =>
  page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));

for (const { mode, panes } of MODES) {
  test(`comparing 0.1.0 and 0.2.0 tints and labels LMP-0004 alone in ${mode}`, async ({ page }) => {
    await open(page, `version=0.2.0&compare=0.1.0&mode=${mode}`, panes);
    await expect(page.locator(`[data-key="mode:${mode}"]`)).toHaveAttribute("aria-pressed", "true");
    // Every pane tints LMP-0004 as changed and no other part, except where its build's checks failed it: side by side's
    // first pane draws 0.1.0 with 0.1.0's results, and a known failure keeps its tint on every tab.
    const canvases = await page.locator("#views canvas").all();
    for (const [i, canvas] of canvases.entries()) {
      const failed = mode === "side" && i === 0;
      await expect(canvas).toHaveAttribute("data-tinted", failed ? "" : "LMP-0004:changed");
      if (failed) await expect(canvas).toHaveAttribute("data-paint", /(^| )LMP-0004:fail( |$)/);
    }
    // One label per pane, on LMP-0004, and on no other part.
    await expect(page.locator("#callouts .callout")).toHaveCount(panes);
    const labelled = await page
      .locator("#callouts .callout")
      .evaluateAll((els) => els.map((el) => el.getAttribute("data-pn")));
    expect(new Set(labelled)).toEqual(new Set(["LMP-0004"]));
    // The Changes tab lists LMP-0004 alone, with its parameter and what the compare measured.
    const rows = page.locator("#panel-body ul.rows > li.row");
    await expect(rows).toHaveCount(1);
    await expect(rows.first()).toHaveAttribute("data-pn", "LMP-0004");
    await expect(rows.first().locator('[data-param="cap_wall"] del')).toHaveText("3");
    await expect(rows.first().locator('[data-param="cap_wall"] ins')).toHaveText("3.25");
    await expect(rows.first()).toContainText("Added 23520 mm³");
    await expect(rows.first()).toContainText("Removed 5880 mm³");
    await expect(page.locator('#panel-body [data-outcome="unchanged"]')).toHaveCount(0);
  });
}

test("a label carries the parameter's change in one pane and each version's value in side by side", async ({
  page,
}) => {
  await open(page, "version=0.2.0&compare=0.1.0");
  await expect(page.locator("#callouts .callout .callout-list li").first()).toHaveText("cap_wall 3 → 3.25");
  await open(page, "version=0.2.0&compare=0.1.0&mode=side", 2);
  const labels = page.locator("#callouts .callout");
  await expect(labels).toHaveCount(2);
  const lines = await labels.evaluateAll((els) =>
    els.map((el) => el.querySelector(".callout-list li")?.textContent?.replace(/\s+/g, " ").trim()),
  );
  expect(lines.sort()).toEqual(["cap_wall 3", "cap_wall 3.25"]);
});

test("a compare that could not judge LMP-0004 tints nothing and never says no part changed", async ({ page }) => {
  // 0.3.0's build holds no STEP for LMP-0004, so 0.2.0 → 0.3.0 has no answer for it.
  await open(page, "version=0.3.0&compare=0.2.0");
  await expect(page.locator("#views canvas")).toHaveAttribute("data-tinted", "");
  await expect(page.locator("#callouts .callout")).toHaveCount(0);
  const panel = page.locator("#panel-body");
  await expect(panel).toContainText("Not compared");
  await expect(panel).toContainText("The comparison is incomplete");
  await expect(panel.locator("li.row[data-pn='LMP-0004']")).toContainText("holds no STEP for LMP-0004");
  await expect(panel.locator('[data-outcome="unchanged"]')).toHaveCount(0);
});

test("the URL reopens the same view: version, compare, mode, tab and the hidden parts", async ({ page }) => {
  await open(page, "version=0.2.0&compare=0.1.0");
  await page.locator('[data-key="mode:overlay"]').click();
  await page.getByRole("tab", { name: "Parts" }).click();
  await page.locator('[data-vis="LMP-0008"]').click();
  await page.locator('[data-vis="LMP-0010"]').click();
  await expect(page.locator('[data-vis="LMP-0008"]')).toHaveAttribute("aria-pressed", "false");
  const url = page.url();
  expect(new URL(url).searchParams.get("version")).toBe("0.2.0");
  expect(new URL(url).searchParams.get("compare")).toBe("0.1.0");
  expect(new URL(url).searchParams.get("mode")).toBe("overlay");
  expect(new URL(url).searchParams.get("tab")).toBe("parts");
  expect(new URL(url).hash).toBe("#hide=LMP-0008,LMP-0010");

  const again = await page.context().newPage();
  await again.goto(url);
  await expect(again.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(again.locator("#viewer-title")).toContainText("0.2.0");
  await expect(again.locator("#viewer-title")).toContainText("compared with 0.1.0");
  await expect(again.locator("#base-select")).toHaveValue("0.1.0");
  await expect(again.locator('[data-key="mode:overlay"]')).toHaveAttribute("aria-pressed", "true");
  await expect(again.getByRole("tab", { name: "Parts" })).toHaveAttribute("aria-selected", "true");
  await expect(again.locator('[data-vis="LMP-0008"]')).toHaveAttribute("aria-pressed", "false");
  await expect(again.locator('[data-vis="LMP-0010"]')).toHaveAttribute("aria-pressed", "false");
  await expect(again.locator('[data-vis="LMP-0001"]')).toHaveAttribute("aria-pressed", "true");
  await expect(again.locator("#views canvas")).toHaveAttribute("data-tinted", "LMP-0004:changed");
  await again.close();
});

test("a version, a compare or a mode the URL names that the record cannot show is left out, never guessed", async ({
  page,
}) => {
  await open(page, "version=9.9.9&compare=7.7.7&mode=sideways&tab=nowhere");
  // The newest version with a model, its closest earlier version, single, Changes.
  await expect(page.locator("#viewer-title .v")).toHaveText("0.3.0");
  await expect(page.locator("#base-select")).toHaveValue("0.2.0");
  await expect(page.locator('[data-key="mode:single"]')).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("tab", { name: "Changes" })).toHaveAttribute("aria-selected", "true");
  // A compare with a version that is not earlier than the shown one is not taken either.
  await open(page, "version=0.1.0&compare=0.3.0");
  await expect(page.locator("#viewer-title .v")).toHaveText("0.1.0");
  await expect(page.locator("#base-select")).toHaveCount(0);
  await open(page, "version=0.2.0&compare=none");
  await expect(page.locator("#base-select")).toHaveValue("none");
  await expect(page.locator("#views canvas")).toHaveAttribute("data-tinted", "");
});

test("the Checks tab shows fdm.min_feature's result as the build recorded it, and a measured value beside its type", async ({
  page,
}) => {
  await open(page, "version=0.2.0&compare=0.1.0&tab=checks");
  const wall = page.locator('li.check[data-check="fdm.min_feature"][data-subject="LMP-0004"]');
  await expect(wall.locator(".status")).toHaveText("Warning");
  await expect(wall).toContainText("a sampled wall of 0.6 mm is under the 0.8 mm limit");
  await expect(wall).toContainText("Limit from the machine");
  const mass = page.locator('li.check[data-check="mass_target"]');
  await expect(mass.locator(".check-measured")).toHaveText("Measured mass 60.1 g");
  await expect(mass.locator(".status")).toHaveText("Passed");
  // The wall check of the build before it failed, against a limit from its calibration.
  await page.locator('.step[data-v="0.1.0"]').click();
  const before = page.locator('li.check[data-check="fdm.min_feature"][data-subject="LMP-0004"]');
  await expect(before.locator(".status")).toHaveText("Failed");
  await expect(before).toContainText("a sampled wall of 0.35 mm is under the 0.4 mm limit");
  await expect(before).toContainText("Limit from its calibration");
  // A sampled wall that is no pass keeps its reason code.
  await expect(
    page.locator('li.check[data-check="fdm.min_feature"][data-subject="LMP-0001"] .check-reason'),
  ).toContainText("wall.sampled");
});

test("the Parts tab opens a part's parameters beside the compared version's, and marks the one that changed", async ({
  page,
}) => {
  await open(page, "version=0.2.0&compare=0.1.0&tab=parts");
  await page.locator('[data-key="expand:LMP-0004"]').click();
  const table = page.locator('[data-detail="LMP-0004"] table');
  await expect(table.locator("thead th")).toHaveText(["Parameter", "0.1.0", "0.2.0"]);
  const wall = table.locator('tr[data-param="cap_wall"]');
  await expect(wall.locator("td")).toHaveText(["3", "3.25"]);
  await expect(wall).toHaveClass(/is-changed/);
  await expect(table.locator('tr[data-param="cap_r"]')).not.toHaveClass(/is-changed/);
  await page.locator('[data-key="expand:LMP-0004"]').click();
  await expect(page.locator('[data-detail="LMP-0004"]')).toHaveCount(0);
});

test("an entity change that no part line holds is listed under Other changes, saying what changed and where", async ({
  page,
}) => {
  // Entity changes the part lines don't hold are shown as the record holds them, under Record.
  const body = (await fixture("diff/0.1.0-0.2.0", "lamp")) as {
    entities: { changes: Record<string, unknown>[] };
  };
  body.entities.changes.push(
    { kind: "requirement", key: "REQ-004", field: "limit", op: "changed", before: "62 g", after: "60 g", reasons: [] },
    { kind: "parameter", key: "LMP-0001/base_t", field: "value", op: "changed", before: 12, after: 14, reasons: [] },
  );
  site.override("diff/0.1.0-0.2.0", { body: JSON.stringify(body) });
  try {
    await open(page, "version=0.2.0&compare=0.1.0");
    const record = page.locator("li.record-change");
    await expect(record).toHaveCount(2);
    await expect(record.first()).toContainText("Requirement REQ-004");
    await expect(record.first().locator("del")).toHaveText("62 g");
    await expect(record.first().locator("ins")).toHaveText("60 g");
    // LMP-0001's parameter changed but its geometry did not: it is listed as a record change, and not tinted.
    await expect(record.first()).toContainText("in limit");
    await expect(record.nth(1)).toContainText("Parameter LMP-0001/base_t");
    // The tab says what changed where at a glance: one part changed, and two changes belong to no part.
    await expect(page.locator(".changes-summary")).toHaveText("1 part changed · 2 other changes");
    await expect(page.locator("#panel-body .group-heading").filter({ hasText: "Other changes" })).toBeVisible();
    await expect(page.locator("#panel-body .group-heading").filter({ hasText: "Parts that changed" })).toBeVisible();
    await expect(page.locator("#views canvas")).toHaveAttribute("data-tinted", "LMP-0004:changed");
  } finally {
    site.override("diff/0.1.0-0.2.0", { body: JSON.stringify(await fixture("diff/0.1.0-0.2.0", "lamp")) });
  }
});

test("a compare that answers after a newer version is shown never tints or labels it", async ({ page }) => {
  // Hold 0.1.0 → 0.2.0 and 0.3.0's model, choose 0.2.0, then 0.3.0, and release the stale compare once 0.3.0 is shown.
  let releaseDiff: () => void = () => {};
  const diffHeld = new Promise<void>((done) => {
    releaseDiff = done;
  });
  let releaseModel: () => void = () => {};
  const modelHeld = new Promise<void>((done) => {
    releaseModel = done;
  });
  await page.route(`${site.url}api/diff/0.1.0-0.2.0`, async (r) => {
    await diffHeld;
    await r.continue();
  });
  await page.route(`${site.url}api/model/0.3.0`, async (r) => {
    await modelHeld;
    await r.continue();
  });
  await open(page, "version=0.1.0");
  await page.locator('.step[data-v="0.2.0"]').click();
  await page.locator('.step[data-v="0.3.0"]').click();
  await expect(page.locator("#viewer-title .v")).toHaveText("0.3.0");
  await expect(page.locator("#viewer-title")).toContainText("compared with 0.2.0");

  const answered = page.waitForEvent("requestfinished", (r) => r.url().endsWith("/api/diff/0.1.0-0.2.0"));
  releaseDiff();
  await answered;
  await settle(page);
  releaseModel();
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await settle(page);

  // The 0.2.0 → 0.3.0 compare has no answer for LMP-0004: nothing is tinted, labelled or said to have changed.
  await expect(page.locator("#views canvas")).toHaveAttribute("data-tinted", "");
  await expect(page.locator("#callouts .callout")).toHaveCount(0);
  await expect(page.locator("#panel-body")).toContainText("Not compared");
  await expect(page.locator("#panel-body")).not.toContainText("cap_wall");
});

/** Answer the detail of `pn` at `version` with `answer`, whatever else the page asks. */
async function answerPart(page: Page, version: string, pn: string, answer: { status: number; body: unknown }) {
  await page.route(
    (url) => url.pathname.endsWith(`/api/parts/${pn}`) && url.searchParams.get("version") === version,
    (r) =>
      r.fulfill({
        status: answer.status,
        contentType: "application/json",
        body: JSON.stringify(answer.body),
      }),
  );
}

test.describe("a part's parameters", () => {
  const detail = (page: Page) => page.locator('[data-detail="LMP-0004"]');
  const opened = async (page: Page, query: string) => {
    await open(page, query);
    await page.locator('[data-key="expand:LMP-0004"]').click();
  };

  test("never read as none when the shown version's part did not load", async ({ page }) => {
    await answerPart(page, "0.2.0", "LMP-0004", {
      status: 404,
      body: { status: 404, findings: [{ code: "serve.not_found", severity: "error", message: "gone" }] },
    });
    await opened(page, "version=0.2.0&compare=none&tab=parts");
    await expect(detail(page)).toContainText("didn't load");
    await expect(detail(page)).not.toContainText("This part has no parameters");
    await expect(detail(page).locator("table")).toHaveCount(0);
  });

  test("never read as none when the part's body holds null for its parameters", async ({ page }) => {
    const body = (await fixture("parts/LMP-0004@0.2.0", "lamp")) as { part: Record<string, unknown> };
    body.part.parameters = null;
    await answerPart(page, "0.2.0", "LMP-0004", { status: 200, body });
    await opened(page, "version=0.2.0&compare=none&tab=parts");
    await expect(detail(page)).toContainText("didn't load");
    await expect(detail(page)).not.toContainText("This part has no parameters");
  });

  test("never read as none when the part's body breaks its contract, with its parameters omitted too", async ({
    page,
  }) => {
    // A part that makes names the process that makes it: without one the body is not a part of the contract, and its
    // omitted `parameters` is not the part's word that it has none.
    const body = (await fixture("parts/LMP-0004@0.2.0", "lamp")) as { part: Record<string, unknown> };
    expect(body.part.supply).toBe("make");
    delete body.part.process;
    delete body.part.parameters;
    await answerPart(page, "0.2.0", "LMP-0004", { status: 200, body });
    await opened(page, "version=0.2.0&compare=none&tab=parts");
    await expect(detail(page)).toContainText("didn't load");
    await expect(detail(page)).not.toContainText("This part has no parameters");
  });

  test("says none for a part whose body omits its parameters", async ({ page }) => {
    const body = (await fixture("parts/LMP-0004@0.2.0", "lamp")) as { part: Record<string, unknown> };
    delete body.part.parameters;
    await answerPart(page, "0.2.0", "LMP-0004", { status: 200, body });
    await opened(page, "version=0.2.0&compare=none&tab=parts");
    await expect(detail(page)).toContainText("This part has no parameters");
  });

  test("never read as not in the compared version when that version's part did not load", async ({ page }) => {
    await answerPart(page, "0.1.0", "LMP-0004", {
      status: 404,
      body: { status: 404, findings: [{ code: "serve.not_found", severity: "error", message: "gone" }] },
    });
    await opened(page, "version=0.2.0&compare=0.1.0&tab=parts");
    await expect(detail(page)).toContainText("didn't load");
    await expect(detail(page)).not.toContainText("not in 0.1.0");
  });
});

test.describe("a compared version's index of parts", () => {
  test("never reads as not in the compared version when it lists the part under a malformed number", async ({
    page,
  }) => {
    const body = (await fixture("parts/index@0.1.0", "lamp")) as { parts: { pn: string }[] };
    const row = body.parts.find((p) => p.pn === "LMP-0004");
    if (!row) throw new Error("the fixture's 0.1.0 index lists LMP-0004");
    row.pn = row.pn.toLowerCase();
    await page.route(
      (url) => url.pathname.endsWith("/api/parts/index") && url.searchParams.get("version") === "0.1.0",
      (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) }),
    );
    await open(page, "version=0.2.0&compare=0.1.0&tab=parts");
    await page.locator('[data-key="expand:LMP-0004"]').click();
    const detail = page.locator('[data-detail="LMP-0004"]');
    await expect(detail).toContainText("didn't load");
    await expect(detail).not.toContainText("not in 0.1.0");
  });
});

test("a vector parameter's element and a machine's change are listed, as the record holds them", async ({ page }) => {
  const body = (await fixture("diff/0.1.0-0.2.0", "lamp")) as {
    entities: { changes: Record<string, unknown>[]; machines: Record<string, unknown>[] };
  };
  body.entities.changes.push({
    kind: "parameter",
    key: "LMP-0004/size",
    field: "value",
    index: 1,
    op: "changed",
    before: 4,
    after: 5,
    reasons: [],
  });
  body.entities.machines.push({
    process: "fdm",
    field: "nozzle_mm",
    op: "changed",
    before: 0.4,
    after: 0.6,
    reasons: [],
  });
  await page.route(`${site.url}api/diff/0.1.0-0.2.0`, (r) =>
    r.fulfill({ contentType: "application/json", body: JSON.stringify(body) }),
  );
  await open(page, "version=0.2.0&compare=0.1.0");
  const row = page.locator('li.row[data-pn="LMP-0004"]');
  await expect(row.locator('[data-param="size[1]"] del')).toHaveText("4");
  await expect(row.locator('[data-param="size[1]"] ins')).toHaveText("5");
  await expect(page.locator("#callouts .callout-list li").filter({ hasText: "size[1] 4 → 5" })).toHaveCount(1);
  const machine = page.locator('li.record-change[data-entity="machine:fdm"]');
  await expect(machine).toContainText("nozzle_mm");
  await expect(machine.locator("del")).toHaveText("0.4");
  await expect(machine.locator("ins")).toHaveText("0.6");
});
