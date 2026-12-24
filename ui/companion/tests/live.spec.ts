// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The live band says what feeds the page: "Not connected" with no stream, and "Replay" for the recorded build that
// `?live=replay` plays, never "Live", from the first frame through the replay's events. A release is offered or
// followed only when its version has a model the page may load, and the page says the model shows it only once the
// model has loaded.

import { expect, type Page, test } from "@playwright/test";
import { type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

/** Record every announcement the page makes (dom.ts `announce`), from the page's first script on. */
async function recordAnnouncements(page: Page): Promise<() => Promise<string[]>> {
  await page.addInitScript(() => {
    const said: string[] = [];
    (window as unknown as { __said: string[] }).__said = said;
    new MutationObserver(() => {
      const text = document.getElementById("announce")?.textContent;
      if (text) said.push(text);
    }).observe(document, { subtree: true, childList: true, characterData: true });
  });
  return () => page.evaluate(() => (window as unknown as { __said: string[] }).__said);
}

/** Replay a build of `version` that releases it at the end. */
async function replayBuildOf(page: Page, version: string): Promise<void> {
  const build = [
    { at: 0, type: "build.started", data: { version } },
    { at: 300, type: "glb.released", data: { version } },
  ];
  await page.route(`${site.url}api/events.json`, (r) => r.fulfill({ json: { build } }));
}

/** Record every text the band's live group shows, from the page's first script on. */
async function recordLiveWords(page: Page): Promise<() => Promise<string[]>> {
  await page.addInitScript(() => {
    const seen: string[] = [];
    (window as unknown as { __liveWords: string[] }).__liveWords = seen;
    const note = () => {
      const word = document.querySelector(".live .live-dot")?.nextElementSibling;
      const text = word?.querySelector(".term-text")?.textContent ?? word?.textContent ?? null;
      if (text !== null && seen.at(-1) !== text) seen.push(text);
    };
    new MutationObserver(note).observe(document, { subtree: true, childList: true, characterData: true });
  });
  return () => page.evaluate(() => (window as unknown as { __liveWords: string[] }).__liveWords);
}

test("with no stream the band says Not connected", async ({ page }) => {
  const words = await recordLiveWords(page);
  await page.goto(site.url);

  await expect(page.locator(".live")).toContainText("Not connected");
  expect((await words()).filter((w) => /\bLive\b/.test(w))).toEqual([]);
});

test("a replay says Replay, never Live, before and while it plays its events", async ({ page }) => {
  const words = await recordLiveWords(page);
  const said = await recordAnnouncements(page);
  await page.goto(`${site.url}?live=replay&at=400`);

  // Before the first event.
  await expect(page.locator(".live")).toContainText("Replay");
  // While the events play: the build the replay announces, then its release.
  await expect(page.locator(".live-build")).toContainText("Building v6");
  await expect(page.locator(".live")).toContainText("Replay · playing");
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "v6");
  await expect(page.locator(".live .live-dot")).toHaveClass(/\blive-replay\b/);

  // The model loaded, and only then the page says it shows v6.
  await expect(page.locator("#views canvas").first()).toBeVisible();
  await expect.poll(() => said()).toContain("v6 released. The model now shows v6.");

  const seen = await words();
  expect(seen.length).toBeGreaterThan(1);
  expect(seen.filter((w) => /\bLive\b/.test(w))).toEqual([]);
  expect(seen.filter((w) => !w.startsWith("Replay"))).toEqual([]);
});

test("a release of a version with no model, with Follow off, offers no Ready button and leaves the view", async ({
  page,
}) => {
  await replayBuildOf(page, "v5");
  await page.goto(`${site.url}?live=replay&at=1500`);
  const follow = page.locator('[data-key="follow"]');
  await follow.click();
  await expect(follow).toHaveAttribute("aria-pressed", "false");

  // The release ends the build: v5 joins the timeline, which held it back until then, and no button offers it.
  await expect(page.locator('.step[data-v="v5"]')).toHaveCount(1);
  await expect(page.locator(".live-build")).toHaveCount(0);
  await expect(page.locator('[data-key="ready"]')).toHaveCount(0);
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "v4");
});

test("a followed release whose model fails to load shows the load error and never says the model shows it", async ({
  page,
}) => {
  const said = await recordAnnouncements(page);
  await page.route(`${site.url}data/glb/v6.glb`, (r) => r.fulfill({ status: 500, body: "" }));
  await page.goto(`${site.url}?live=replay&at=400`);

  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "v6");
  await expect(page.locator("#views .state-error")).toContainText("The v6 model didn't load");
  // The replay is over: every announcement it led to has been made.
  await expect(page.locator(".live .live-dot")).toHaveClass(/\blive-replay\b/);
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  expect((await said()).filter((s) => /model now shows/.test(s))).toEqual([]);
});
