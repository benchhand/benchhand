// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { expect, type Page, test } from "@playwright/test";
import { type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

/** The number of pixels the first 3D canvas has painted: a model on screen leaves some, an empty canvas none. */
async function paintedPixels(page: Page): Promise<number> {
  return page.evaluate(() => {
    const canvas = document.querySelector<HTMLCanvasElement>("#views canvas");
    if (!canvas?.width || !canvas.height) return 0;
    const copy = document.createElement("canvas");
    copy.width = canvas.width;
    copy.height = canvas.height;
    const ctx = copy.getContext("2d");
    if (!ctx) return 0;
    ctx.drawImage(canvas, 0, 0);
    const { data } = ctx.getImageData(0, 0, copy.width, copy.height);
    let n = 0;
    for (let i = 3; i < data.length; i += 4) if ((data[i] ?? 0) > 0) n += 1;
    return n;
  });
}

test("the workbench opens on the fixtures at 1440 px with no console errors", async ({ page }) => {
  const problems: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(`console: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`page: ${e.message}`));
  page.on("requestfailed", (r) => problems.push(`request failed: ${r.url()}`));
  page.on("response", (r) => {
    if (r.status() >= 400) problems.push(`${r.status()}: ${r.url()}`);
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(site.url);

  // The band, the six versions with the latest shown, the four record tabs and the changes against v4.
  await expect(page.locator(".project")).toHaveText("demo-latch");
  await expect(page.locator(".step")).toHaveCount(6);
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "v6");
  await expect(page.getByRole("tab")).toHaveText(["Changes", "Checks", "Parts", "Files"]);
  await expect(page.locator("#panel-body .panel-heading")).toHaveText("v4 → v6");
  await expect(page.locator("#panel-body li.row[data-pn]")).toHaveText([/DLT-0002/, /DLT-0101/]);

  // The model is drawn, not only mounted.
  await expect.poll(() => paintedPixels(page)).toBeGreaterThan(1000);

  expect(page.viewportSize()).toEqual({ width: 1440, height: 900 });
  expect(problems).toEqual([]);
});

test("part labels hold finite positions when the page opens on v4, compared with v2", async ({ page }) => {
  const problems: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });

  // The replay holds back v5 and v6 and starts an hour later, so the page opens on v4 against v2: the first frame of
  // the labels has a part on the camera's z = 0 plane, which projects to NaN until the camera matrix is updated.
  await page.goto(`${site.url}?live=replay&at=3600000`);
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "v4");
  await expect(page.locator(".callout")).toHaveCount(2);
  await expect(page.locator(".callout-line")).toHaveCount(2);

  const points = await page.locator(".callout-line").evaluateAll((lines) => lines.map((l) => l.getAttribute("points")));
  expect(points.join(" ")).not.toContain("NaN");
  expect(problems).toEqual([]);
});

test("the phase pages and the lightbox open under the page's CSP with no console errors", async ({ page }) => {
  const problems: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(`console: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`page: ${e.message}`));
  await page.addInitScript(() =>
    document.addEventListener("securitypolicyviolation", (e) =>
      console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`),
    ),
  );

  await page.goto(`${site.url}#/brief`);
  await expect(page.locator("#page")).toBeVisible();
  await page.goto(`${site.url}#/develop`);
  await expect(page.locator("#page .iterations-table tbody tr")).toHaveCount(6);
  await page.goto(`${site.url}#/design`);
  const pictures = page.locator("#page button.lightbox-open img");
  await expect(pictures).toHaveCount(3);
  await expect
    .poll(() => pictures.evaluateAll((imgs) => imgs.every((i) => (i as HTMLImageElement).naturalWidth > 0)))
    .toBe(true);
  await page.locator("#page button.lightbox-open").first().click();
  await expect(page.locator("#lightbox .lightbox-frame img")).toBeVisible();

  expect(problems).toEqual([]);
});
