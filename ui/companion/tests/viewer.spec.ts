// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model view keeps up with the owner: a draw that resumes after a newer one leaves the newer view in place, and a
// model rebuilt for another version or mode picks parts as the first one did.

import { expect, type Page, test } from "@playwright/test";
import { settled } from "./a11y";
import { fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

/** Two animation frames: every task the page queued before them has run. */
const settle = (page: Page) =>
  page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));

test("a comparison that answers late does not replace the version chosen after it", async ({ page }) => {
  // Hold 0.2.0 → 0.4.0's compare until 0.5.0 is on screen.
  let release: () => void = () => {};
  const held = new Promise<void>((done) => {
    release = done;
  });
  await page.route(`${site.url}api/diff/0.2.0-0.4.0`, async (r) => {
    await held;
    await r.continue();
  });
  await page.goto(site.url);
  await expect(page.locator("#viewer-title .v")).toHaveText("0.6.0");

  await page.locator('.step[data-v="0.4.0"]').click();
  await page.locator('.step[data-v="0.5.0"]').click();
  await expect(page.locator("#viewer-title .v")).toHaveText("0.5.0");
  await expect(page.locator(".views.no-model")).toBeVisible();

  const answered = page.waitForEvent("requestfinished", (r) => r.url().endsWith("/api/diff/0.2.0-0.4.0"));
  release();
  await answered;
  await settle(page);
  await settle(page);

  await expect(page.locator("#viewer-title .v")).toHaveText("0.5.0");
  await expect(page.locator(".views.no-model")).toBeVisible();
  await expect(page.locator("#views canvas")).toHaveCount(0);
});

/** The client point of a painted pixel of the first canvas, the one nearest its centre, or null when none is. */
async function paintedPoint(page: Page): Promise<{ x: number; y: number } | null> {
  return page.evaluate(() => {
    const canvas = document.querySelector<HTMLCanvasElement>("#views canvas");
    if (!canvas?.width || !canvas.height) return null;
    const copy = document.createElement("canvas");
    copy.width = canvas.width;
    copy.height = canvas.height;
    const ctx = copy.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(canvas, 0, 0);
    const { data, width, height } = ctx.getImageData(0, 0, copy.width, copy.height);
    let best: [number, number, number] | null = null;
    for (let y = 0; y < height; y += 2) {
      for (let x = 0; x < width; x += 2) {
        if ((data[(y * width + x) * 4 + 3] ?? 0) < 255) continue;
        const d = (x - width / 2) ** 2 + (y - height / 2) ** 2;
        if (!best || d < best[2]) best = [x, y, d];
      }
    }
    if (!best) return null;
    const r = canvas.getBoundingClientRect();
    return { x: r.left + (best[0] * r.width) / width, y: r.top + (best[1] * r.height) / height };
  });
}

/** Click a painted part of the model and return the parts the record column shows as selected. */
async function pickOnModel(page: Page): Promise<string[]> {
  await expect.poll(() => paintedPoint(page)).not.toBeNull();
  const at = await paintedPoint(page);
  if (!at) throw new Error("the model painted nothing");
  await page.mouse.click(at.x, at.y);
  await settle(page);
  return page
    .locator('#panel-body button.ref[aria-pressed="true"]')
    .evaluateAll((refs) => [...new Set(refs.map((r) => r.getAttribute("data-pn") ?? ""))]);
}

test("a part picked on the model selects it after the model is rebuilt for another version and mode", async ({
  page,
}) => {
  await page.goto(site.url);
  await page.getByRole("tab", { name: "Parts" }).click();
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  // The first model picks: the test's way of clicking a part works.
  expect(await pickOnModel(page)).toHaveLength(1);

  // 0.4.0, then side by side, then back to 0.6.0 alone: each builds a new #views.
  await page.locator('.step[data-v="0.4.0"]').click();
  await expect(page.locator("#viewer-title .v")).toHaveText("0.4.0");
  await page.locator('[data-key="mode:side"]').click();
  await expect(page.locator("#views.side")).toBeVisible();
  await page.locator('.step[data-v="0.6.0"]').click();
  await page.locator('[data-key="mode:single"]').click();
  await expect(page.locator("#viewer-title .v")).toHaveText("0.6.0");
  await expect(page.locator("#views:not(.side)")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator('#panel-body button.ref[aria-pressed="true"]')).toHaveCount(0);

  expect(await pickOnModel(page)).toHaveLength(1);
});

test("the button to the nearest version with a model opens the same view from the URL it leaves", async ({ page }) => {
  await page.goto(`${site.url}?version=0.5.0`);
  await page.getByRole("button", { name: "Show 0.4.0" }).click();
  await expect(page.locator("#viewer-title .v")).toHaveText("0.4.0");
  const shown = await page.locator("#base-select").inputValue();

  const again = await page.context().newPage();
  await again.goto(page.url());
  await expect(again.locator("#viewer-title .v")).toHaveText("0.4.0");
  await expect(again.locator("#base-select")).toHaveValue(shown);
  await again.close();
});

/** Count the full screen requests the page makes, and grant none. */
const countFullScreen = (page: Page) =>
  page.addInitScript(() => {
    (window as unknown as { asked: number }).asked = 0;
    Element.prototype.requestFullscreen = () => {
      (window as unknown as { asked: number }).asked += 1;
      return Promise.resolve();
    };
  });
const asked = (page: Page) => page.evaluate(() => (window as unknown as { asked: number }).asked);

test("F with the model hidden by the expanded sheet makes no full screen request", async ({ page }) => {
  await countFullScreen(page);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await settled(page);
  await page.getByRole("button", { name: "Record at full height" }).click();
  await expect(page.locator("#viewer")).toBeHidden();
  await page.keyboard.press("f");
  await settle(page);
  expect(await asked(page)).toBe(0);
});

test("F with focus on the model's own full screen button still asks for the full screen", async ({ page }) => {
  await countFullScreen(page);
  await page.goto(site.url);
  await settled(page);
  await page.locator("#full-toggle").focus();
  await page.keyboard.press("f");
  await expect.poll(() => asked(page)).toBe(1);
});

test("F with focus on the timeline's Try again makes no full screen request", async ({ page }) => {
  await countFullScreen(page);
  await page.setViewportSize({ width: 375, height: 812 });
  const good = (await fixture("versions")) as { versions: Record<string, unknown>[] };
  await page.goto(site.url);
  await settled(page);
  await expect.poll(() => site.streams()).toBe(1);
  site.override("versions", {
    body: JSON.stringify({ ...good, versions: good.versions.map((v) => ({ ...v, version: "not a version" })) }),
  });
  site.emit({ type: "feed.degraded" });
  await page.getByRole("button", { name: "Record at full height" }).click();
  const retry = page.getByRole("navigation").getByRole("button", { name: "Try again" });
  await retry.focus();
  await expect(retry).toBeFocused();
  await page.keyboard.press("f");
  await settle(page);
  expect(await asked(page)).toBe(0);
});
