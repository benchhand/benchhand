// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The one smoke test of the page: it opens on the record of `serve` (the stand-in of site.ts, whose bodies are the
// contracts' own), at the desktop width the page is designed at, with no console error, no request to any host but
// 127.0.0.1 and a model on screen.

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

test("the workbench opens on the record at 1440 px: every request on 127.0.0.1, no console errors", async ({
  page,
}) => {
  const problems: string[] = [];
  const hosts = new Set<string>();
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(`console: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`page: ${e.message}`));
  page.on("requestfailed", (r) => problems.push(`request failed: ${r.url()}`));
  page.on("response", (r) => {
    if (r.status() >= 400) problems.push(`${r.status()}: ${r.url()}`);
  });
  // The request log: the host of every request the page makes, but the ones it makes of bytes it holds (blob, data).
  page.on("request", (r) => {
    const url = new URL(r.url());
    if (url.protocol === "http:" || url.protocol === "https:") hosts.add(url.hostname);
  });
  await page.addInitScript(() =>
    document.addEventListener("securitypolicyviolation", (e) =>
      console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`),
    ),
  );

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(site.url);

  // The band, the six versions with the newest shown, the four record tabs and the changes against 0.4.0.
  await expect(page.locator(".project")).toHaveText("demo-latch");
  await expect(page.locator(".stage-title")).toHaveText("Develop and verify");
  await expect(page.locator(".step")).toHaveCount(6);
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "0.6.0");
  await expect(page.getByRole("tab")).toHaveText(["Changes", "Checks", "Parts", "Files"]);
  await expect(page.locator("#panel-body .panel-heading")).toHaveText("Changes from 0.4.0 to 0.6.0");
  await expect(page.locator("#panel-body li.row[data-pn]")).toHaveText([/DLT-0002/, /DLT-0101/]);
  await expect(page.locator(".live")).toContainText("Live");

  // The model is drawn, not only mounted.
  await expect.poll(() => paintedPixels(page)).toBeGreaterThan(1000);

  expect(page.viewportSize()).toEqual({ width: 1440, height: 900 });
  expect([...hosts]).toEqual(["127.0.0.1"]);
  expect(problems).toEqual([]);
});
