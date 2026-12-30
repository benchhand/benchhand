// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page at the four widths it is used at (1440, 1024, 768 and a 375 px phone), in both themes, on every view: the
// four tabs of the workbench and the four pages (design-v8.8-m6 §M6.2, bead bhn-bn3w.9.8). Each test loads every view
// once and asserts one property on all of them, so a failure names the view, the width and the theme.

import { expect, type Page, test } from "@playwright/test";
import { axeViolations, lowContrastMarks, moving, settled, sideways, smallTargets, tabWalk, watchMotion } from "./a11y";
import { type Site, startSite } from "./site";

const WIDTHS = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 768, height: 1024 },
  { width: 375, height: 812 },
] as const;
const THEMES = ["light", "dark"] as const;
const VIEWS = [
  "tab=changes",
  "tab=checks",
  "tab=parts",
  "tab=files",
  "page=brief",
  "page=design",
  "page=develop",
  "page=flow",
] as const;

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

/** `check` on every view at this size and theme: the views whose result is not empty, by name. */
async function onEveryView<T>(
  page: Page,
  size: { width: number; height: number },
  theme: string,
  check: () => Promise<T[]>,
): Promise<Record<string, T[]>> {
  await page.setViewportSize(size);
  const found: Record<string, T[]> = {};
  for (const view of VIEWS) {
    await page.goto(`${site.url}?${view}&theme=${theme}`);
    await settled(page);
    const result = await check();
    if (result.length) found[view] = result;
  }
  return found;
}

for (const size of WIDTHS) {
  for (const theme of THEMES) {
    const at = `${size.width} px, ${theme}`;

    test(`no view scrolls sideways or is cut off at the right edge: ${at}`, async ({ page }) => {
      const found = await onEveryView(page, size, theme, () => sideways(page));
      expect(found).toEqual({});
    });

    test(`no control is smaller than 24 by 24 px: ${at}`, async ({ page }) => {
      expect(await onEveryView(page, size, theme, () => smallTargets(page))).toEqual({});
    });

    test(`axe finds no serious or critical violation: ${at}`, async ({ page }) => {
      expect(await onEveryView(page, size, theme, () => axeViolations(page))).toEqual({});
    });

    test(`what is not text has 3:1 against its ground: ${at}`, async ({ page }) => {
      expect(await onEveryView(page, size, theme, () => lowContrastMarks(page))).toEqual({});
    });

    test(`the keyboard reaches every control in order, each with a focus ring: ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      const walks: Record<string, { missing: string[]; noRing: string[] }> = {};
      for (const view of VIEWS) {
        await page.goto(`${site.url}?${view}&theme=${theme}`);
        await settled(page);
        const walk = await tabWalk(page);
        // The walk reached the stops in document order, and every one of them draws a ring.
        const wrong = walk.stops.filter((s, i) => walk.reached[i] !== s);
        if (wrong.length || walk.noRing.length) walks[view] = { missing: wrong, noRing: walk.noRing };
      }
      expect(walks).toEqual({});
    });
  }
}

test.describe("with reduced motion asked for", () => {
  test.use({ reducedMotion: "reduce" });
  test.beforeEach(({ page }) => watchMotion(page));
  for (const size of [WIDTHS[0], WIDTHS[3]]) {
    test(`no animation or transition runs on any view, at rest or after a pointer, key or toggle: ${size.width} px`, async ({
      page,
    }) => {
      expect(await onEveryView(page, size, "light", () => moving(page))).toEqual({});
    });
  }
});

interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
}
/** The boxes of the model's column and the record column, and of the model's stage. */
const boxes = (page: Page): Promise<{ model: Box; record: Box; stage: Box }> =>
  page.evaluate(() => {
    const box = (sel: string): Box => {
      const r = document.querySelector(sel)?.getBoundingClientRect();
      if (!r) throw new Error(`no ${sel}`);
      return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
    };
    return { model: box(".viewer-col"), record: box("#panel"), stage: box("#viewer .stage") };
  });

for (const width of [375, 719]) {
  test(`below 720 px the model is above the tabs, each as wide as the window: ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 812 });
    await page.goto(site.url);
    await settled(page);
    const { model, record } = await boxes(page);
    expect([model.left, model.width, record.left, record.width]).toEqual([0, width, 0, width]);
    expect(model.bottom).toBeLessThanOrEqual(record.top);
  });
}

test("from 720 px the model and the record column are side by side", async ({ page }) => {
  await page.setViewportSize({ width: 720, height: 812 });
  await page.goto(site.url);
  await settled(page);
  const { model, record } = await boxes(page);
  expect(model.right).toBeLessThanOrEqual(record.left);
  expect(model.top).toBe(record.top);
});

test("on a phone the model keeps at least a quarter of the screen under the band, and the band is short", async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await settled(page);
  const { stage } = await boxes(page);
  const band = await page.locator("#band").boundingBox();
  expect(stage.height).toBeGreaterThanOrEqual(812 / 4);
  expect(band?.height).toBeLessThanOrEqual(812 / 4);
});

test("on a phone the timeline scrolls inside itself and the document does not", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await settled(page);
  // Twenty more versions than the record holds.
  await page.evaluate(() => {
    const steps = document.querySelector(".steps");
    const step = steps?.querySelector(".step");
    for (let i = 0; i < 20 && step; i += 1) steps?.append(step.cloneNode(true));
  });
  const sizes = await page.evaluate(() => {
    const steps = document.querySelector(".steps") as HTMLElement;
    const root = document.documentElement;
    return { steps: [steps.scrollWidth, steps.clientWidth], document: [root.scrollWidth, root.clientWidth] };
  });
  expect(sizes.steps[0]).toBeGreaterThan(sizes.steps[1] ?? 0);
  expect(sizes.document[0]).toBe(sizes.document[1]);
});

test("on a phone the band names the phases in one short word each, and its full names are still the labels", async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await settled(page);
  const strip = await page
    .locator("ol.phases > li")
    // biome-ignore lint/performance/useDomNodeTextContent: the words on screen are the subject, hidden text left out
    .evaluateAll((els) => els.map((el) => (el as HTMLElement).innerText.trim()));
  expect(strip).toEqual(["Brief", "Design", "Develop", "Issue", "Make"]);
  await expect(page.getByRole("button", { name: "Develop and verify" })).toBeVisible();
});

test("on a phone the sheet toggle gives the record the whole height and takes it back, from the keyboard", async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await settled(page);
  const toggle = page.getByRole("button", { name: "Record at full height" });
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  const before = await boxes(page);
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".viewer-col")).toBeHidden();
  const panel = await page.locator("#panel").boundingBox();
  expect(panel?.height).toBeGreaterThan(before.record.height + before.model.height - 1);
  await page.keyboard.press("Space");
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await expect(page.locator(".viewer-col")).toBeVisible();
  expect((await boxes(page)).model.height).toBeCloseTo(before.model.height, 0);
});

test("on a wide screen there is no sheet toggle", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(site.url);
  await settled(page);
  await expect(page.locator("#sheet-toggle")).toBeHidden();
});
