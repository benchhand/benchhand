// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Checks and Parts arranged (bhn-6marz, bhn-4r4ww): the Checks tab lists every result, passed ones too, and groups them
// by status, check or part, sorted; the Parts tab groups by kind, check status or change. A group's eye hides or shows
// the parts it stands for on the model. On the latch, whose 0.6.0 has one of every status.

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

const groupNames = (page: Page): Promise<string[]> =>
  page
    .locator("#panel-body .arranged-group > .group-bar .group-heading")
    .evaluateAll((els) => els.map((el) => (el.firstChild?.textContent ?? el.textContent ?? "").trim()));

/** The part numbers the model draws, from the canvas's own record of its paint. */
async function drawn(page: Page): Promise<string[]> {
  const paint = (await page.locator("#views canvas").getAttribute("data-paint")) ?? "";
  return paint
    .split(" ")
    .filter(Boolean)
    .map((x) => x.split(":")[0] ?? "");
}

/** Choose an option of a list's own select, as a person does: focus it, then pick. */
async function choose(page: Page, key: string, label: string): Promise<void> {
  const select = page.locator(`[data-key="${key}"]`);
  await select.focus();
  await select.selectOption({ label });
}

test.describe("Checks", () => {
  test("lists the results that passed as well as the failures, grouped by status with the worst first", async ({
    page,
  }) => {
    await open(page, "version=0.6.0&tab=checks");
    await expect(page.locator('[data-key="arrange:group"]')).toHaveValue("status");
    // 0.6.0 holds one result not verified, one warning, five passed and one not applicable.
    expect(await groupNames(page)).toEqual(["Not verified", "Warning", "Passed", "Not applicable"]);
    const passed = page.locator('.arranged-group[data-group="pass"] li.check');
    await expect(passed).toHaveCount(5);
    const subjects = await passed.evaluateAll((els) => els.map((el) => el.getAttribute("data-subject")));
    expect(subjects.sort()).toEqual(["DLT-0001", "DLT-0002", "DLT-0002", "DLT-0003", "DLT-0004"]);
    await expect(page.locator('.arranged-group[data-group="pass"] .group-count')).toContainText("5 results");
    await expect(page.locator('.arranged-group[data-group="pass"] .group-count')).toContainText("2 parts");
  });

  test("groups by part, with each part's mark, and by check without repeating the check in a row", async ({ page }) => {
    await open(page, "version=0.6.0&tab=checks");
    await choose(page, "arrange:group", "Part");
    await expect(page.locator('[data-key="arrange:group"]')).toBeFocused();
    expect(await groupNames(page)).toEqual(["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004"]);
    // DLT-0001 passed its check, and a check not applicable to it marks nothing.
    const first = page.locator('.arranged-group[data-group="DLT-0001"]');
    await expect(first.locator(".group-heading .status-pass")).toBeVisible();
    await expect(first.locator("li.check")).toHaveCount(2);
    await expect(first.locator("li.check .ref")).toHaveCount(0);
    await expect(page.locator('.arranged-group[data-group="DLT-0003"] .group-heading .status-warn')).toBeVisible();
    await choose(page, "arrange:group", "Check");
    expect(await groupNames(page)).toEqual([
      "assembly.part_path",
      "cad.solid_valid",
      "drawing.sheet",
      "fdm.min_feature",
      "mass_target",
    ]);
    await expect(page.locator('.arranged-group[data-group="cad.solid_valid"] li.check')).toHaveCount(4);
    await expect(page.locator('.arranged-group[data-group="cad.solid_valid"] li.check .check-name')).toHaveCount(0);
  });

  test("sorts a list with no groups by status, by part and by check", async ({ page }) => {
    await open(page, "version=0.6.0&tab=checks");
    await choose(page, "arrange:group", "No grouping");
    const rows = () =>
      page
        .locator("#panel-body li.check")
        .evaluateAll((els) => els.map((el) => `${el.getAttribute("data-check")}|${el.getAttribute("data-subject")}`));
    await choose(page, "arrange:sort", "Status");
    const byStatus = await rows();
    expect(byStatus[0]).toBe("assembly.part_path|DLT-0003");
    expect(byStatus[1]).toBe("mass_target|DLT-0004");
    expect(byStatus.at(-1)).toBe("drawing.sheet|DLT-0001");
    await choose(page, "arrange:sort", "Part");
    const byPart = await rows();
    expect(byPart.map((r) => r.split("|")[1])).toEqual([...byPart.map((r) => r.split("|")[1])].sort());
    await choose(page, "arrange:sort", "Check");
    const byCheck = await rows();
    expect(byCheck.map((r) => r.split("|")[0])).toEqual([...byCheck.map((r) => r.split("|")[0])].sort());
  });

  test("a status group's eye hides and shows exactly the parts painted in that status on the model", async ({
    page,
  }) => {
    await open(page, "version=0.6.0&tab=checks");
    const before = await drawn(page);
    expect(before).toEqual(expect.arrayContaining(["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004"]));
    const eye = page.locator('.arranged-group[data-group="pass"] .group-eye');
    await expect(eye).toHaveAttribute("aria-pressed", "true");
    await eye.click();
    await expect(eye).toHaveAttribute("aria-pressed", "false");
    // DLT-0001 and DLT-0002 are painted passed; the parts of the other groups stay.
    await expect.poll(() => drawn(page)).toEqual(before.filter((pn) => pn !== "DLT-0001" && pn !== "DLT-0002"));
    expect(new URL(page.url()).hash).toBe("#hide=DLT-0001,DLT-0002");
    await expect(page.locator('.arranged-group[data-group="unknown"] .group-eye')).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    // The same parts show hidden in the Parts tab and in the foldout.
    await page.getByRole("tab", { name: "Parts" }).click();
    await expect(page.locator('[data-vis="DLT-0001"]')).toHaveAttribute("aria-pressed", "false");
    await expect(page.locator('[data-vis="DLT-0003"]')).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("tab", { name: "Checks" }).click();
    await page.locator('.arranged-group[data-group="pass"] .group-eye').click();
    await expect.poll(() => drawn(page)).toEqual(before);
    expect(new URL(page.url()).hash).toBe("");
  });

  test("a group's eye is mixed while only some of its parts are hidden", async ({ page }) => {
    await open(page, "version=0.6.0&tab=checks#hide=DLT-0001");
    const eye = page.locator('.arranged-group[data-group="pass"] .group-eye');
    await expect(eye).toHaveAttribute("aria-pressed", "mixed");
    await eye.click();
    await expect(eye).toHaveAttribute("aria-pressed", "true");
  });

  test("a part's group keeps a subject that says more than the part's number: a load case shows", async ({ page }) => {
    const body = (await fixture("checks/0.6.0")) as { checks: { checks: Record<string, unknown>[] } };
    const loadCase = {
      milestone: "build",
      check: "fea.stress",
      subject: "DLT-0002/drop",
      status: "pass",
      message: "m",
    };
    site.override("checks/0.6.0", {
      body: JSON.stringify({ ...body, checks: { ...body.checks, checks: [...body.checks.checks, loadCase] } }),
    });
    await open(page, "version=0.6.0&tab=checks");
    await choose(page, "arrange:group", "Part");
    const group = page.locator('.arranged-group[data-group="DLT-0002"]');
    await expect(group.locator('li.check[data-subject="DLT-0002/drop"] .row-head')).toContainText("DLT-0002/drop");
    await expect(
      group.locator('li.check[data-subject="DLT-0002"] .row-head .muted, li.check[data-subject="DLT-0002"] .ref'),
    ).toHaveCount(0);
  });

  test("keeps the choice when the version changes", async ({ page }) => {
    await open(page, "version=0.6.0&tab=checks");
    await choose(page, "arrange:group", "Check");
    await page.locator("#timeline button.step").nth(3).click();
    await expect(page.locator('[data-key="arrange:group"]')).toHaveValue("check");
  });
});

test.describe("Parts", () => {
  test("groups, sorts and hides with the keyboard alone", async ({ page }) => {
    await open(page, "version=0.6.0&compare=0.4.0&tab=parts");
    // From the tab, Tab reaches the list's Group by control; arrow keys change a native select as a person would.
    await page.getByRole("tab", { name: "Parts" }).focus();
    const group = page.locator('[data-key="arrange:group"]');
    for (let i = 0; i < 10 && !(await group.evaluate((el) => el === document.activeElement)); i += 1) {
      await page.keyboard.press("Tab");
    }
    await expect(group).toBeFocused();
    await page.keyboard.press("ArrowDown");
    await expect(group).toHaveValue("status");
    expect(await groupNames(page)).toEqual(["Not verified", "Warning", "Passed", "No result"]);
    await expect(group).toBeFocused();
    await page.keyboard.press("Tab");
    const sort = page.locator('[data-key="arrange:sort"]');
    await expect(sort).toBeFocused();
    await page.keyboard.press("ArrowDown");
    await expect(sort).toHaveValue("title");
    await expect(sort).toBeFocused();
    // Tab moves on to the first group's eye, and Space hides its parts on the model.
    await page.keyboard.press("Tab");
    const eye = page.locator(".arranged-group").first().locator(".group-eye");
    await expect(eye).toBeFocused();
    await page.keyboard.press("Space");
    await expect(eye).toHaveAttribute("aria-pressed", "false");
    await expect.poll(() => drawn(page)).not.toContain("DLT-0003");
  });
  test("groups by kind by default, and by check status, change or not at all", async ({ page }) => {
    await open(page, "version=0.6.0&compare=0.4.0&tab=parts");
    await expect(page.locator('[data-key="arrange:group"]')).toHaveValue("kind");
    expect(await groupNames(page)).toEqual(["Made", "Bought", "Existing"]);
    await choose(page, "arrange:group", "Check status");
    expect(await groupNames(page)).toEqual(["Not verified", "Warning", "Passed", "No result"]);
    await choose(page, "arrange:group", "Change");
    expect(await groupNames(page)).toEqual(["Changed", "Unchanged"]);
    await choose(page, "arrange:group", "No grouping");
    await expect(page.locator("#panel-body .arranged-group")).toHaveCount(0);
    await expect(page.locator("#panel-body li.part-row")).toHaveCount(6);
  });

  test("sorts by part number, title, check status and change", async ({ page }) => {
    await open(page, "version=0.6.0&compare=0.4.0&tab=parts");
    await choose(page, "arrange:group", "No grouping");
    const order = () =>
      page.locator("#panel-body li.part-row").evaluateAll((els) => els.map((el) => el.getAttribute("data-pn")));
    expect((await order())[0]).toBe("DLT-0001");
    await choose(page, "arrange:sort", "Change");
    expect((await order())[0]).toBe("DLT-0002");
    await choose(page, "arrange:sort", "Check status");
    expect((await order())[0]).toBe("DLT-0003");
    await choose(page, "arrange:sort", "Title");
    const titles = await page.locator("#panel-body li.part-row .row-title").allTextContents();
    expect(titles).toEqual([...titles].sort((a, b) => a.localeCompare(b, undefined, { numeric: true })));
  });

  test("a change group's eye hides its parts on the model: hiding Unchanged leaves only the changed part", async ({
    page,
  }) => {
    await open(page, "version=0.6.0&compare=0.4.0&tab=parts");
    await choose(page, "arrange:group", "Change");
    await page.locator('.arranged-group[data-group="same"] .group-eye').click();
    await expect.poll(() => drawn(page)).toEqual(["DLT-0002"]);
    await expect(page.locator('.arranged-group[data-group="changed"] .group-eye')).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(page.locator('.arranged-group[data-group="same"] .group-eye')).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    await page.locator('.arranged-group[data-group="same"] .group-eye').click();
    await expect.poll(() => drawn(page)).toHaveLength(6);
  });

  test("a kind group's eye hides the bought parts, and the status group holds the parts the model paints in it", async ({
    page,
  }) => {
    await open(page, "version=0.6.0&tab=parts");
    await page.locator('.arranged-group[data-group="buy"] .group-eye').click();
    await expect.poll(() => drawn(page)).not.toContain("DLT-0102");
    await choose(page, "arrange:group", "Check status");
    // DLT-0102 is bought and has no check that names it: it has no status, which is its own group.
    await expect(page.locator('.arranged-group[data-group="none"] li.part-row')).toHaveCount(2);
  });

  test("says why no part has a status when the checks can't be read, and still lists every part", async ({ page }) => {
    site.override("checks/0.6.0", { status: 500, body: "{}" });
    await open(page, "version=0.6.0&tab=parts");
    await choose(page, "arrange:group", "Check status");
    await expect(page.locator("#panel-body .note")).toContainText("The checks didn't load, so no part has a status");
    await expect(page.locator("#panel-body li.part-row")).toHaveCount(6);
    site.reset();
  });

  test("a version with no kept build says no part has a status", async ({ page }) => {
    await page.goto(`${site.url}?version=0.3.0&tab=parts&compare=none`);
    await expect(page.locator("#panel-body li.part-row").first()).toBeVisible();
    await choose(page, "arrange:group", "Check status");
    await expect(page.locator("#panel-body .note")).toContainText("has no kept build, so no part has a status");
  });
});
