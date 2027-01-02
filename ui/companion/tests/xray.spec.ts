// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// X-ray (bhn-m43t7): a toggle in the model's tools that draws every part see-through, so hidden and inner parts and
// the fit between parts show. The canvas's `data-opacity` lists each shown part with the opacity it is drawn at.

import { expect, type Page, test } from "@playwright/test";
import { type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite("lamp");
});
test.afterAll(async () => {
  await site.close();
});

async function open(page: Page, query = "version=0.2.0&compare=none"): Promise<void> {
  await page.goto(`${site.url}?${query}`);
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator("#views canvas")).toHaveCount(1);
}

/** The opacity each shown part is drawn at, by part number, in the pane `pane` (0 is the first). */
async function opacities(page: Page, pane = 0): Promise<Record<string, number>> {
  const text = (await page.locator("#views canvas").nth(pane).getAttribute("data-opacity")) ?? "";
  return Object.fromEntries(
    text
      .split(" ")
      .filter(Boolean)
      .map((x) => {
        const [pn, o] = x.split(":");
        return [pn ?? "", Number(o)];
      }),
  );
}

/** How many pixels of the canvas are fully opaque (`solid`), or differ from the background in its corner (`drawn`): a
 * solid part fills its outline, a see-through one doesn't, and a part drawn at all changes pixels. */
const pixels = (page: Page, kind: "solid" | "drawn"): Promise<number> =>
  page.evaluate((kind) => {
    const canvas = document.querySelector<HTMLCanvasElement>("#views canvas");
    if (!canvas) return 0;
    const copy = document.createElement("canvas");
    copy.width = canvas.width;
    copy.height = canvas.height;
    const ctx = copy.getContext("2d");
    if (!ctx) return 0;
    ctx.drawImage(canvas, 0, 0);
    const { data } = ctx.getImageData(0, 0, copy.width, copy.height);
    let n = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (kind === "solid" && data[i + 3] === 255) n += 1;
      if (kind === "drawn" && [0, 1, 2, 3].some((c) => Math.abs((data[i + c] ?? 0) - (data[c] ?? 0)) > 8)) n += 1;
    }
    return n;
  }, kind);
const solid = (page: Page): Promise<number> => pixels(page, "solid");

test("X-ray draws every part see-through, and turning it off draws them at their usual opacity again", async ({
  page,
}) => {
  await open(page);
  const toggle = page.locator('[data-key="xray"]');
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await expect(page.locator("#views canvas")).toHaveAttribute("data-xray", "off");
  const before = await opacities(page);
  const pns = Object.keys(before);
  expect(pns.length).toBeGreaterThan(1);
  const solidBefore = await solid(page);
  expect(solidBefore).toBeGreaterThan(500);

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#views canvas")).toHaveAttribute("data-xray", "on");
  const on = await opacities(page);
  expect(Object.keys(on)).toEqual(pns);
  for (const [pn, o] of Object.entries(on)) expect(o, pn).toBeLessThan(0.3);
  // The pixels agree: far fewer are fully opaque, and the parts still show, not a blank frame.
  await expect.poll(() => solid(page)).toBeLessThan(solidBefore / 3);
  expect(await pixels(page, "drawn")).toBeGreaterThan(500);

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  expect(await opacities(page)).toEqual(before);
  await expect.poll(() => solid(page)).toBeGreaterThan(solidBefore * 0.9);
});

test("X-ray keeps a selected part more solid than the rest, and a hidden part stays hidden", async ({ page }) => {
  await open(page);
  await page.locator('[data-key="xray"]').click();
  await page.locator("#parts-fold-toggle").click();
  await page.locator('[data-key="fold-pick:LMP-0004"]').click();
  await page.locator('[data-key="fold-vis:LMP-0008"]').click();
  const o = await opacities(page);
  expect(o["LMP-0004"]).toBeGreaterThan(0.5);
  expect(o["LMP-0001"]).toBeLessThan(0.3);
  expect(o["LMP-0008"]).toBeUndefined();
});

test("X-ray is remembered, applies in every compare mode, and shows on a page opened later", async ({ page }) => {
  await open(page, "version=0.2.0&compare=0.1.0&mode=overlay");
  await page.locator('[data-key="xray"]').click();
  await page.reload();
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator('[data-key="xray"]')).toHaveAttribute("aria-pressed", "true");
  for (const o of Object.values(await opacities(page))) expect(o).toBeLessThan(0.3);
  await page.locator('[data-key="mode:side"]').click();
  await expect(page.locator("#views canvas")).toHaveCount(2);
  for (const canvas of await page.locator("#views canvas").all()) {
    await expect(canvas).toHaveAttribute("data-xray", "on");
  }
  // Each pane draws its parts see-through, not only marks the toggle.
  for (const pane of [0, 1]) {
    const o = await opacities(page, pane);
    expect(Object.keys(o).length, `pane ${pane}`).toBeGreaterThan(1);
    for (const [pn, x] of Object.entries(o)) expect(x, `${pn} in pane ${pane}`).toBeLessThan(0.3);
  }
});

test("X-ray changes how see-through a part is, never what the Checks tab paints it as", async ({ page }) => {
  await open(page, "version=0.2.0&compare=none&tab=checks");
  const paint = () => page.locator("#views canvas").getAttribute("data-paint");
  await expect(page.locator("#views canvas")).toHaveAttribute("data-paint", /:/);
  const before = await paint();
  await page.locator('[data-key="xray"]').click();
  await expect(page.locator("#views canvas")).toHaveAttribute("data-xray", "on");
  expect(await paint()).toBe(before);
  await page.locator('[data-key="xray"]').click();
  await expect(page.locator("#views canvas")).toHaveAttribute("data-xray", "off");
  expect(await paint()).toBe(before);
});
