// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model under the owner's hands (the rc.11 walkthrough's beads): the pointer works as a CAD viewer's does, a
// label click selects and frames its part in every mode, every part shows coloured by its real change or check
// status with a legend that matches, and the parts foldout lists every part, a stand-in or a part with no geometry
// said as such. The fixtures' GLBs have the kernel's shape: metres, an occurrence node per part with its role, and
// each part's faces and edge lines.

import { expect, type Page, test } from "@playwright/test";
import { type Site, startSite } from "./site";

let latch: Site;
let lamp: Site;
test.beforeAll(async () => {
  [latch, lamp] = await Promise.all([startSite(), startSite("lamp")]);
});
test.afterAll(async () => {
  await Promise.all([latch.close(), lamp.close()]);
});

/** Open `query` on `site` and wait for every pane's model. */
async function open(page: Page, site: Site, query: string, panes = 1): Promise<void> {
  await page.goto(`${site.url}?${query}`);
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator("#views canvas")).toHaveCount(panes);
  await expect.poll(() => painted(page)).toMatchObject({ count: expect.any(Number) });
}

interface Painted {
  /** Painted pixels, sampled every other pixel each way. */
  count: number;
  /** Their centroid, in client pixels. */
  x: number;
  y: number;
  /** The painted pixel nearest the centroid, in client pixels: a point on a part. */
  on: { x: number; y: number };
  /** The canvas's box, in client pixels. */
  box: { left: number; top: number; width: number; height: number };
}

/** The painted pixels of the first canvas that `keep` accepts (by default every opaque one), or null for none. */
function painted(page: Page, keep: "any" | "select" = "any"): Promise<Painted | null> {
  return page.evaluate((keep) => {
    const canvas = document.querySelector<HTMLCanvasElement>("#views canvas");
    if (!canvas?.width || !canvas.height) return null;
    const copy = document.createElement("canvas");
    copy.width = canvas.width;
    copy.height = canvas.height;
    const ctx = copy.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(canvas, 0, 0);
    const { data, width, height } = ctx.getImageData(0, 0, copy.width, copy.height);
    let [n, sx, sy] = [0, 0, 0];
    for (let y = 0; y < height; y += 2) {
      for (let x = 0; x < width; x += 2) {
        const i = (y * width + x) * 4;
        if ((data[i + 3] ?? 0) < 255) continue;
        // The selection colour is a saturated blue: far more blue than red, whatever the light.
        if (keep === "select" && (data[i + 2] ?? 0) - (data[i] ?? 0) < 90) continue;
        n += 1;
        sx += x;
        sy += y;
      }
    }
    if (!n) return null;
    const [cx, cy] = [sx / n, sy / n];
    let on: [number, number, number] = [cx, cy, Number.POSITIVE_INFINITY];
    for (let y = 0; y < height; y += 2) {
      for (let x = 0; x < width; x += 2) {
        if ((data[(y * width + x) * 4 + 3] ?? 0) < 255) continue;
        const d = (x - cx) ** 2 + (y - cy) ** 2;
        if (d < on[2]) on = [x, y, d];
      }
    }
    const r = canvas.getBoundingClientRect();
    return {
      count: n,
      x: r.left + (sx / n) * (r.width / width),
      y: r.top + (sy / n) * (r.height / height),
      on: { x: r.left + on[0] * (r.width / width), y: r.top + on[1] * (r.height / height) },
      box: { left: r.left, top: r.top, width: r.width, height: r.height },
    };
  }, keep);
}

const settle = (page: Page) =>
  page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));

/** The parts the Parts foldout shows as selected. */
async function selected(page: Page): Promise<string[]> {
  return page
    .locator('#parts-fold .fold-pick[aria-pressed="true"]')
    .evaluateAll((els) => els.map((el) => el.closest("li")?.getAttribute("data-pn") ?? ""));
}

const paintOf = (page: Page) => page.locator("#views canvas").first().getAttribute("data-paint");
const legendKinds = (page: Page) =>
  page
    .locator("#legend .swatch")
    .evaluateAll((els) => els.map((el) => [...el.classList].find((c) => c.startsWith("swatch-"))?.slice(7)));

test("a right-drag pans the model and opens no menu, a left-drag turns it, the wheel zooms, and a left click selects", async ({
  page,
}) => {
  // bhn-id487.
  await open(page, lamp, "version=0.2.0&compare=none");
  await page.evaluate(() => {
    const w = window as unknown as { menus: boolean[] };
    w.menus = [];
    document.addEventListener("contextmenu", (e) => w.menus.push(e.defaultPrevented));
  });
  const before = await painted(page);
  if (!before) throw new Error("the model painted nothing");
  const { x, y } = before;
  await page.mouse.move(x, y);
  await page.mouse.down({ button: "right" });
  await page.mouse.move(x + 120, y, { steps: 8 });
  await page.mouse.up({ button: "right" });
  await settle(page);
  const panned = await painted(page);
  // The model slid with the pointer, the same size: a pan, not a turn or a zoom.
  expect((panned?.x ?? 0) - x).toBeGreaterThan(60);
  expect(Math.abs((panned?.y ?? 0) - y)).toBeLessThan(20);
  expect(Math.abs((panned?.count ?? 0) - before.count) / before.count).toBeLessThan(0.15);
  // The right button opened no menu: the browser's was refused, and the page drew none.
  expect(await page.evaluate(() => (window as unknown as { menus: boolean[] }).menus)).toEqual([true]);
  await expect(page.getByRole("menu")).toHaveCount(0);
  await expect(page.getByRole("tab", { name: "Changes" })).toHaveAttribute("aria-selected", "true");

  // The wheel zooms in: framed again, the model grows on screen.
  await page.locator('[data-key="fit"]').click();
  await settle(page);
  const fitted = (await painted(page))?.count ?? 0;
  const box = before.box;
  await page.mouse.move(box.left + box.width / 2, box.top + box.height / 2);
  await page.mouse.wheel(0, -300);
  await expect.poll(async () => (await painted(page))?.count ?? 0).toBeGreaterThan(fitted * 1.1);

  // A left click on the model selects the part under it, one part, and a left-drag turns without selecting.
  await page.locator("#parts-fold-toggle").click();
  const at = (await painted(page))?.on ?? { x, y };
  await page.mouse.click(at.x, at.y);
  await settle(page);
  expect(await selected(page)).toHaveLength(1);
  const pick = await selected(page);
  await page.mouse.move(at.x, at.y);
  await page.mouse.down();
  await page.mouse.move(at.x + 80, at.y, { steps: 6 });
  await page.mouse.up();
  await settle(page);
  expect(await selected(page)).toEqual(pick);
});

const LABEL_MODES = [
  { name: "with no compare", query: "version=0.2.0&compare=none", panes: 1 },
  { name: "in single with a compare", query: "version=0.2.0&compare=0.1.0&mode=single", panes: 1 },
  { name: "in overlay", query: "version=0.2.0&compare=0.1.0&mode=overlay", panes: 1 },
  { name: "in side by side", query: "version=0.2.0&compare=0.1.0&mode=side", panes: 2 },
  { name: "on the Checks tab", query: "version=0.2.0&compare=0.1.0&tab=checks", panes: 1 },
] as const;

for (const { name, query, panes } of LABEL_MODES) {
  test(`a label click selects its part and frames it, and a second click keeps it selected, ${name}`, async ({
    page,
  }) => {
    // bhn-nl41r, bhn-hrfod.
    await open(page, lamp, query, panes);
    const label = page.locator('#callouts .callout[data-pn="LMP-0004"]').first();
    await expect(label).toBeVisible();
    await page.mouse.wheel(0, 600); // move away, so the frame has something to do
    await settle(page);
    await label.locator(".callout-pn").click();
    await expect(label.locator(".callout-pn")).toHaveAttribute("aria-pressed", "true");
    await page.locator("#parts-fold-toggle").click();
    expect(await selected(page)).toEqual(["LMP-0004"]);
    // Framed: the selected part sits in the middle of the first pane and fills a fair part of it.
    await expect
      .poll(async () => {
        const part = await painted(page, "select");
        if (!part) return null;
        const { left, top, width, height } = part.box;
        return (
          Math.abs(part.x - (left + width / 2)) < width * 0.15 && Math.abs(part.y - (top + height / 2)) < height * 0.2
        );
      })
      .toBe(true);
    // Clicking the label again never steps to another part: the selection stays.
    await label.locator(".callout-pn").click();
    expect(await selected(page)).toEqual(["LMP-0004"]);
  });
}

test("the labels toggle works with no compare, and with labels off no label shows", async ({ page }) => {
  await open(page, lamp, "version=0.2.0&compare=none");
  // Every part the model holds has a label: LMP-0003 has no geometry, so none.
  const pns = await page.locator("#callouts .callout").evaluateAll((els) => els.map((el) => el.dataset.pn).sort());
  expect(pns).toEqual(["LMP-0001", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]);
  // With no compare the stand-ins take the stand-in colour, which the legend names, and say so on their labels.
  await expect
    .poll(() => paintOf(page))
    .toBe("LMP-0001:own LMP-0004:own LMP-0008:standIn LMP-0009:standIn LMP-0010:standIn");
  expect(await legendKinds(page)).toEqual(["stand-in"]);
  await expect(page.locator('#callouts .callout[data-pn="LMP-0008"]')).toContainText("Stand-in");
  await expect(page.locator("#labels-toggle")).toBeEnabled();
  await page.locator("#labels-toggle").click();
  await expect(page.locator("#callouts .callout")).toHaveCount(0);
});

test("comparing the newest version with the first shows every part, each in its real change's colour, and the legend names exactly those", async ({
  page,
}) => {
  // bhn-yo5k5, bhn-nsehl: 0.2.0 → 0.6.0 of the latch adds DLT-0102, removes DLT-0101 and changes DLT-0002 and
  // DLT-0003; the rest are unchanged, DLT-0102 and DLT-0901 are stand-ins.
  const single = "DLT-0001:same DLT-0002:changed DLT-0003:changed DLT-0004:same DLT-0102:added DLT-0901:same";
  await open(page, latch, "version=0.6.0&compare=0.2.0&mode=single");
  await expect.poll(() => paintOf(page)).toBe(single);
  expect((await legendKinds(page)).sort()).toEqual(["added", "changed", "same"]);
  await open(page, latch, "version=0.6.0&compare=0.2.0&mode=overlay");
  await expect.poll(() => paintOf(page)).toBe(`${single.replace(" DLT-0102", " DLT-0101:removed DLT-0102")}`);
  expect((await legendKinds(page)).sort()).toEqual(["added", "changed", "removed", "same"]);
  // Each swatch has the colour its kind paints the model in.
  const mismatched = await page.evaluate(() => {
    const token: Record<string, string> = {
      added: "--color-added",
      changed: "--color-changed",
      removed: "--color-removed",
      same: "--color-same",
    };
    const css = getComputedStyle(document.documentElement);
    return [...document.querySelectorAll<HTMLElement>("#legend .swatch")].flatMap((el) => {
      const kind = [...el.classList].find((c) => c.startsWith("swatch-"))?.slice(7) ?? "";
      const want = token[kind];
      if (!want) return [];
      const probe = document.createElement("span");
      probe.style.color = css.getPropertyValue(want);
      document.body.append(probe);
      const same =
        getComputedStyle(probe).color === getComputedStyle(el.querySelector(".chip") as Element).backgroundColor;
      probe.remove();
      return same ? [] : [kind];
    });
  });
  expect(mismatched).toEqual([]);
  // An unchanged part is drawn: with every other part hidden, DLT-0001 alone still paints pixels.
  await page.locator("#parts-fold-toggle").click();
  await page.locator('[data-key="fold:hide-all"]').click();
  await settle(page);
  expect(await painted(page)).toBeNull();
  await page.locator('[data-key="fold-vis:DLT-0001"]').click();
  await expect.poll(async () => (await painted(page))?.count ?? 0).toBeGreaterThan(50);
});

test("the Checks tab paints each part by the worst status of its checks, a warning apart from one not verified", async ({
  page,
}) => {
  // bhn-i8oin: 0.6.0's DLT-0001 and DLT-0002 pass every check that applies, DLT-0003 has one not verified and DLT-0004
  // a warning; the stand-ins have no check.
  await open(page, latch, "version=0.6.0&compare=none&tab=checks");
  await expect
    .poll(() => paintOf(page))
    .toBe("DLT-0001:pass DLT-0002:pass DLT-0003:unknown DLT-0004:warn DLT-0102:own DLT-0901:own");
  expect((await legendKinds(page)).sort()).toEqual(["pass", "unknown", "warn"]);
  await expect(page.locator("#legend")).toContainText("All checks passed");
  await expect(page.locator("#legend")).toContainText("Warning");
  await expect(page.locator("#legend")).toContainText("Not verified");
  await expect(page.locator("#legend")).not.toContainText("Failed");
  // Each check row says its own status and, when it has one, its reason.
  const row = page.locator('#panel-body li.check[data-subject="DLT-0003"]').filter({ hasText: "Not verified" });
  await expect(row.first().locator(".check-reason")).toContainText("Reason");
});

test("the parts foldout lists every part, says which has no geometry and which is a stand-in, and selects, hides and shows them", async ({
  page,
}) => {
  // bhn-id487's parts panel and bhn-9rurg.
  await open(page, lamp, "version=0.2.0&compare=0.1.0&mode=side", 2);
  await page.locator("#parts-fold-toggle").click();
  const rows = page.locator("#parts-fold li.fold-row");
  await expect(rows).toHaveCount(6);
  await expect(rows.filter({ hasText: "LMP-0003" })).toContainText("No geometry in this model");
  for (const pn of ["LMP-0008", "LMP-0009", "LMP-0010"])
    await expect(rows.filter({ hasText: pn })).toContainText("Stand-in");
  await expect(rows.filter({ hasText: "LMP-0004" }).locator(".fold-note")).toHaveCount(0);
  await page.locator('[data-key="fold:select-all"]').click();
  expect((await selected(page)).sort()).toEqual([
    "LMP-0001",
    "LMP-0003",
    "LMP-0004",
    "LMP-0008",
    "LMP-0009",
    "LMP-0010",
  ]);
  await page.locator('[data-key="fold:clear"]').click();
  expect(await selected(page)).toEqual([]);
  await page.locator('[data-key="fold-pick:LMP-0001"]').click();
  await page.locator('[data-key="fold-pick:LMP-0004"]').click({ modifiers: ["Shift"] });
  expect((await selected(page)).sort()).toEqual(["LMP-0001", "LMP-0004"]);
  await page.locator('[data-key="fold-vis:LMP-0004"]').click();
  await expect(page.locator('[data-key="fold-vis:LMP-0004"]')).toHaveAttribute("aria-pressed", "false");
  await expect.poll(() => paintOf(page)).not.toContain("LMP-0004");
  await page.locator('[data-key="fold:show-all"]').click();
  await expect.poll(() => paintOf(page)).toContain("LMP-0004");
  // The Parts tab says the same of each row, once the model has shown.
  await page.getByRole("tab", { name: "Parts" }).click();
  await expect(page.locator('#panel-body li.part-row[data-pn="LMP-0003"] .part-note')).toHaveText(
    "No geometry in this model",
  );
  await expect(page.locator('#panel-body li.part-row[data-pn="LMP-0008"] .part-note')).toHaveText("Stand-in");
  await expect(page.locator('#panel-body li.part-row[data-pn="LMP-0004"] .part-note')).toHaveCount(0);
  // Escape closes it and gives focus back to its toggle.
  await page.locator('[data-key="fold-pick:LMP-0001"]').focus();
  await page.keyboard.press("Escape");
  await expect(page.locator("#parts-fold")).toHaveCount(0);
  await expect(page.locator("#parts-fold-toggle")).toBeFocused();
});
