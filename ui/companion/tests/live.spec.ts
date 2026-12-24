// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The live band says what feeds the page: "Not connected" with no stream, and "Replay" for the recorded build that
// `?live=replay` plays, never "Live", from the first frame through the replay's events.

import { expect, type Page, test } from "@playwright/test";
import { type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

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
  await page.goto(`${site.url}?live=replay&at=400`);

  // Before the first event.
  await expect(page.locator(".live")).toContainText("Replay");
  // While the events play: the build the replay announces, then its release.
  await expect(page.locator(".live-build")).toContainText("Building v6");
  await expect(page.locator(".live")).toContainText("Replay · playing");
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "v6");
  await expect(page.locator(".live .live-dot")).toHaveClass(/\blive-replay\b/);

  const seen = await words();
  expect(seen.length).toBeGreaterThan(1);
  expect(seen.filter((w) => /\bLive\b/.test(w))).toEqual([]);
  expect(seen.filter((w) => !w.startsWith("Replay"))).toEqual([]);
});
