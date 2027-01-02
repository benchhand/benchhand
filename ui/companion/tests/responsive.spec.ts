// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page at the four widths it is used at (1440, 1024, 768 and a 375 px phone), in both themes, on every view: the
// four tabs of the workbench and the four pages (design-v8.8-m6 §M6.2, bead bhn-bn3w.9.8). Each test loads every view
// once and asserts one property on all of them, so a failure names the view, the width and the theme.

import { expect, type Locator, type Page, test } from "@playwright/test";
import { axeViolations, lowContrastMarks, moving, settled, sideways, smallTargets, tabWalk, watchMotion } from "./a11y";
import { fixture, type Site, startSite } from "./site";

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
] as const;

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterEach(() => {
  site.reset();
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
      // It checks the controls, not the picture: the fast preview spares software GL the detailed render's shader
      // start on every view, and its toggle is in the bar either way.
      await page.addInitScript(() => sessionStorage.setItem("bh.preview", "on"));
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
      // It checks the controls, not the picture: the fast preview spares software GL the detailed render's shader
      // start on every view, and its toggle is in the bar either way.
      await page.addInitScript(() => sessionStorage.setItem("bh.preview", "on"));
      expect(await onEveryView(page, size, "light", () => moving(page))).toEqual({});
    });
  }
});

// The matrix above runs the fast preview; the detailed render, the default, gets one phone case of each.
const PHONE = WIDTHS[3];
test(`the keyboard reaches every viewer control in order, each with a focus ring, in the detailed render: ${PHONE.width} px`, async ({
  page,
}) => {
  await page.setViewportSize(PHONE);
  await page.goto(`${site.url}?tab=changes`);
  await settled(page);
  await expect(page.locator("#preview-toggle")).toHaveAttribute("aria-pressed", "false");
  const walk = await tabWalk(page);
  expect(walk.stops.filter((s, i) => walk.reached[i] !== s)).toEqual([]);
  expect(walk.noRing).toEqual([]);
});

test.describe("with reduced motion asked for, in the detailed render", () => {
  test.use({ reducedMotion: "reduce" });
  test.beforeEach(({ page }) => watchMotion(page));
  test(`no animation or transition runs on the model, at rest or after a pointer, key or toggle: ${PHONE.width} px`, async ({
    page,
  }) => {
    await page.setViewportSize(PHONE);
    await page.goto(`${site.url}?tab=changes`);
    await settled(page);
    await expect(page.locator("#preview-toggle")).toHaveAttribute("aria-pressed", "false");
    expect(await moving(page)).toEqual([]);
  });
});

/** The boxes on screen that overlap a pane's version tag: a control, a label or the legend, by what each is. */
async function onTags(page: Page, also: string[] = []): Promise<string[]> {
  return page.evaluate((extra) => {
    const shown = (el: Element) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden" ? r : null;
    };
    const tags = [...document.querySelectorAll(".view .tag")].flatMap((el) => {
      const r = shown(el);
      return r ? [{ name: el.textContent ?? "", r }] : [];
    });
    const others = [
      ...document.querySelectorAll(
        ["#viewer button", "#viewer select", "#viewer summary", "#legend", ".callout", ...extra].join(", "),
      ),
    ];
    const meets = (a: DOMRect, b: DOMRect) =>
      a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    return tags.flatMap(({ name, r }) =>
      others.flatMap((el) => {
        const o = shown(el);
        const what = el.id || el.getAttribute("data-key") || el.className;
        return o && meets(r, o) ? [`${name} meets ${what}`] : [];
      }),
    );
  }, also);
}

for (const mode of ["side", "overlay"]) {
  const size = WIDTHS[0];
  test(`no pane's version tag meets a control, a label or the legend, ${mode}: ${size.width} px`, async ({ page }) => {
    // Shade by status gives the legend its most keys; every part's label shows.
    await page.addInitScript(() => sessionStorage.setItem("bh.shade", "status"));
    await page.setViewportSize(size);
    await page.goto(`${site.url}?version=0.6.0&compare=0.2.0&mode=${mode}&tab=checks`);
    await settled(page);
    await expect(page.locator("#shade-legend")).toBeVisible();
    // Side by side shows a tag in each pane; the overlay shows none.
    await expect(page.locator(".view .tag:visible")).toHaveCount(mode === "side" ? 2 : 0);
    await expect.poll(() => onTags(page)).toEqual([]);
    // The parts foldout opens below the first pane's tag.
    await page.locator("#parts-fold-toggle").click();
    await expect(page.locator(".parts-fold")).toBeVisible();
    expect(await onTags(page, [".parts-fold"])).toEqual([]);
  });
}

/** Every pair of the things over or around the model that meet: the version tags, the part labels, the tools, the
 * legend and the Parts list, by what each is. A label that has left the pane (inert, hidden) is out of the count. */
async function crowded(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const groups = {
      tag: ".view .tag",
      label: "#callouts .callout",
      tools: ".viewer-tools",
      legend: "#legend",
      parts: ".parts-fold",
    };
    const items = Object.entries(groups).flatMap(([group, sel]) =>
      [...document.querySelectorAll<HTMLElement>(sel)].flatMap((el, i) => {
        const r = el.getBoundingClientRect();
        const on = r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden" && !el.inert;
        return on ? [{ name: `${group} ${el.dataset.pn ?? el.textContent?.trim().slice(0, 8) ?? i}`, group, r }] : [];
      }),
    );
    const meets = (a: DOMRect, b: DOMRect) =>
      a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    return items.flatMap((a, i) =>
      items
        .slice(i + 1)
        .flatMap((b) =>
          (a.group === b.group && a.group !== "label") || !meets(a.r, b.r) ? [] : [`${a.name} meets ${b.name}`],
        ),
    );
  });
}

// bhn-hl0si, bhn-oj2ht: on a narrow model column (a phone, 768 px) the stacked panes are short, and nothing may sit
// on another or leave the model no room: the tags, the labels, the tools, the legend and the open Parts list.
for (const size of [
  { width: 390, height: 844 },
  { width: 768, height: 1024 },
])
  for (const mode of ["side", "overlay"])
    for (const fold of ["shut", "open"])
      test(`on a narrow model column nothing over the model meets anything else, ${mode}, Parts ${fold}: ${size.width} px`, async ({
        page,
      }) => {
        await page.addInitScript(() => sessionStorage.setItem("bh.shade", "status"));
        await page.setViewportSize(size);
        await page.goto(`${site.url}?version=0.6.0&compare=0.2.0&mode=${mode}&tab=checks`);
        await settled(page);
        await expect(page.locator("#shade-legend")).toBeVisible();
        await expect(page.locator(".view .tag:visible")).toHaveCount(mode === "side" ? 2 : 0);
        if (fold === "open") {
          await page.locator("#parts-fold-toggle").click();
          await expect(page.locator(".parts-fold")).toBeVisible();
        }
        await expect.poll(() => crowded(page)).toEqual([]);
        // Each pane keeps room for the model: at least 8rem (128 px at the phone's root size) tall, all of it in the
        // stage.
        const panes = await page.evaluate(() => {
          const stage = document.querySelector("#viewer .stage")?.getBoundingClientRect();
          return [...document.querySelectorAll(".view")].map((v) => {
            const r = v.getBoundingClientRect();
            const inside = !!stage && r.top >= stage.top - 1 && r.bottom <= stage.bottom + 1;
            return { height: Math.round(r.height), inside };
          });
        });
        expect(panes).toHaveLength(mode === "side" ? 2 : 1);
        for (const p of panes) {
          expect(p.inside).toBe(true);
          expect(p.height).toBeGreaterThanOrEqual(128);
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
  // The shipped flow has no Make and test stage, and that phase has no page: it is left out.
  expect(strip).toEqual(["Brief", "Design", "Develop", "Issue"]);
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

interface Stop {
  name: string;
  left: number;
  top: number;
  height: number;
}

/** The band's tab stops in the order Tab reaches them, each with its box: Tab from the skip link until focus leaves
 * the band. */
async function bandStops(page: Page): Promise<Stop[]> {
  await page.locator("#skip").focus();
  const stops: Stop[] = [];
  for (let i = 0; i < 40; i += 1) {
    await page.keyboard.press("Tab");
    const at = await page.evaluate(() => {
      const el = document.activeElement;
      if (!el?.closest("#band")) return null;
      const r = el.getBoundingClientRect();
      const name = (el.getAttribute("aria-label") ?? el.textContent ?? "").trim();
      return { name, left: r.left, top: r.top, height: r.height };
    });
    if (at) stops.push(at);
    else if (stops.length) break;
  }
  return stops;
}

/** Whether `next` is drawn after `prev` in reading order: on a lower row, or on the same row and to the right. */
const readsAfter = (prev: Stop, next: Stop): boolean => {
  const sameRow = Math.abs(next.top - prev.top) < Math.min(next.height, prev.height) / 2;
  return sameRow ? next.left >= prev.left : next.top > prev.top;
};

for (const width of [375, 719, 1440]) {
  test(`Tab walks the band in the order it is drawn, left to right and top to bottom: ${width} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 812 });
    await page.goto(site.url);
    await settled(page);
    const stops = await bandStops(page);
    expect(stops.map((s) => s.name)).toEqual([
      "Stage",
      "1 condition unmet",
      "Follow latest",
      "Dark theme",
      "Brief",
      "Design",
      "Develop and verify",
    ]);
    const backwards = stops.flatMap((s, i) => {
      const prev = stops[i - 1];
      return prev && !readsAfter(prev, s) ? [`${prev.name} then ${s.name}`] : [];
    });
    expect(backwards).toEqual([]);
  });
}

/** Make the last read of the record fail, so the timeline shows its notice and Try again. */
async function goStale(page: Page): Promise<() => Promise<void>> {
  const good = (await fixture("versions")) as { versions: Record<string, unknown>[] };
  const broken = { ...good, versions: good.versions.map((v) => ({ ...v, version: "not a version" })) };
  site.override("versions", { body: JSON.stringify(broken) });
  site.emit({ type: "feed.degraded" });
  await expect(page.locator(".live")).toContainText("Record out of date");
  return async () => void site.override("versions", { body: JSON.stringify(good) });
}

test("on a phone the timeline's Try again stays visible and reachable with the sheet expanded", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await settled(page);
  await expect.poll(() => site.streams()).toBe(1);
  const fixedRead = await goStale(page);
  const toggle = page.getByRole("button", { name: "Record at full height" });
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");

  // The model is out of the way, the record has the rest of the height and the notice is on screen.
  await expect(page.locator("#viewer")).toBeHidden();
  const retry = page.getByRole("navigation").getByRole("button", { name: "Try again" });
  await expect(retry).toBeVisible();
  await expect(retry).toBeInViewport({ ratio: 1 });
  const [notice, panel] = await Promise.all([
    page.locator("#timeline").boundingBox(),
    page.locator("#panel").boundingBox(),
  ]);
  expect((notice?.y ?? 0) + (notice?.height ?? 0)).toBeLessThanOrEqual(panel?.y ?? 0);
  expect((panel?.y ?? 0) + (panel?.height ?? 0)).toBeCloseTo(812, 0);

  // Tab reaches it from the keyboard, and pressing it reads the record again.
  await page.locator("#skip").focus();
  for (let i = 0; i < 40 && !(await retry.evaluate((el) => el === document.activeElement)); i += 1)
    await page.keyboard.press("Tab");
  await expect(retry).toBeFocused();
  await fixedRead();
  await page.keyboard.press("Enter");
  await expect(page.locator(".live")).not.toContainText("out of date");

  // Read again, there is nothing to retry: the sheet has the whole height, as before.
  await expect(page.locator(".viewer-col")).toBeHidden();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  const whole = await page.locator("#panel").boundingBox();
  expect(whole?.height).toBeGreaterThan(812 - 203);
});

/** Whether the whole of `el` is on screen now, as the browser draws it (clipped by every scroll area it sits in). */
const inView = (el: Locator) =>
  el.evaluate(
    (n) =>
      new Promise<boolean>((done) => {
        const watch = new IntersectionObserver((seen) => {
          watch.disconnect();
          done(seen[0]?.intersectionRatio === 1);
        });
        watch.observe(n);
      }),
  );

/** Wheel over the sheet, a step at a time, until `el` is wholly on screen. */
async function wheelTo(page: Page, el: Locator, step: number): Promise<void> {
  for (let i = 0; i < 40 && !(await inView(el)); i += 1) {
    await page.mouse.wheel(0, step);
    await scrolled(page);
  }
}

/** Wait until neither scroll area of the sheet has moved for a few frames: a wheel step may animate. */
const scrolled = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<void>((done) => {
        const at = () =>
          `${document.getElementById("main")?.scrollTop} ${document.getElementById("panel-body")?.scrollTop}`;
        let last = at();
        let still = 0;
        const frame = () => {
          const now = at();
          still = now === last ? still + 1 : 0;
          last = now;
          if (still >= 3) done();
          else requestAnimationFrame(frame);
        };
        requestAnimationFrame(frame);
      }),
  );

test("on a short phone the sheet scrolls so both Try again and a Files refusal can be reached", async ({ page }) => {
  site.override("files/0.6.0/benchhand.toml", { status: 500, body: "no" });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await settled(page);
  await expect.poll(() => site.streams()).toBe(1);
  await page.getByRole("tab", { name: "Files" }).click();
  await page.locator("li.file", { hasText: "benchhand.toml" }).getByRole("button").click();
  const refusal = page.getByRole("alert").filter({ hasText: "benchhand.toml didn't download" });
  await expect(refusal).toBeVisible();
  await goStale(page);
  await page.getByRole("button", { name: "Record at full height" }).click();
  await expect(page.locator("#sheet-toggle")).toHaveAttribute("aria-pressed", "true");

  // Now the screen is short. Wheeling over the sheet brings each of the two into view, as a finger would.
  await page.setViewportSize({ width: 375, height: 340 });
  const retry = page.getByRole("navigation").getByRole("button", { name: "Try again" });
  await page.mouse.move(187, 300);
  await wheelTo(page, refusal, 30);
  await expect(refusal).toBeInViewport({ ratio: 1 });
  // The sheet's own scroll area is done and the notice is under the finger now: wheel back up over it.
  await page.mouse.move(187, 200);
  await wheelTo(page, retry, -30);
  await expect(retry).toBeInViewport({ ratio: 1 });
});

test("on a short phone, wheeling back up with the pointer still over the sheet reaches Try again", async ({ page }) => {
  site.override("files/0.6.0/benchhand.toml", { status: 500, body: "no" });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(site.url);
  await settled(page);
  await expect.poll(() => site.streams()).toBe(1);
  await page.getByRole("tab", { name: "Files" }).click();
  await page.locator("li.file", { hasText: "benchhand.toml" }).getByRole("button").click();
  const refusal = page.getByRole("alert").filter({ hasText: "benchhand.toml didn't download" });
  await expect(refusal).toBeVisible();
  await goStale(page);
  await page.getByRole("button", { name: "Record at full height" }).click();
  await expect(page.locator("#sheet-toggle")).toHaveAttribute("aria-pressed", "true");
  await page.setViewportSize({ width: 375, height: 340 });

  // Down to the refusal, then back up without moving the pointer: it stays over the open tabpanel throughout.
  const retry = page.getByRole("navigation").getByRole("button", { name: "Try again" });
  await page.mouse.move(187, 300);
  await wheelTo(page, refusal, 30);
  await expect(refusal).toBeInViewport({ ratio: 1 });
  const overPanel = await page.evaluate(() => document.elementFromPoint(187, 300)?.closest("#panel-body") !== null);
  expect(overPanel).toBe(true);
  await wheelTo(page, retry, -30);
  await expect(retry).toBeInViewport({ ratio: 1 });
});
