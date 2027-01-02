// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model's look (bhn-jddrf), on the knob: turned parts with curved and filleted faces in four materials, in the
// kernel's own GLB shape, with no normals and no material in the file. The detailed render draws each part smooth in
// the look of the material its record names, with dark edges and a silhouette, over a ground shadow; a status washes
// a part and outlines it, and never repaints its material. The fast preview is the default while the work iterates
// (a build running, a newer version waiting, a loop back), the detailed render for a settled version, and the Detail
// toggle keeps the owner's choice for the session.

import { expect, type Page, test } from "@playwright/test";
import { type Site, startSite } from "./site";

let knob: Site;
test.beforeAll(async () => {
  knob = await startSite("knob");
});
test.afterAll(async () => {
  await knob.close();
});
test.afterEach(() => {
  knob.reset();
});

const OTHERS: Record<string, string> = {
  "KNB-0001": "KNB-0002,KNB-0003,KNB-0101",
  "KNB-0002": "KNB-0001,KNB-0003,KNB-0101",
  "KNB-0003": "KNB-0001,KNB-0002,KNB-0101",
};

/** Open `query` on the knob with every part but `pn` hidden (or none hidden), and wait for the model to draw. */
async function open(page: Page, query: string, pn?: string): Promise<void> {
  // A new hash alone would not load the page again: each open starts from a blank page.
  await page.goto("about:blank");
  await page.goto(`${knob.url}?${query}${pn ? `#hide=${OTHERS[pn]}` : ""}`);
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(page.locator("#views canvas")).toHaveAttribute("data-look", "detail");
  // Software GL compiles the detailed render's shaders on the first frames, which can take seconds.
  await expect.poll(() => stats(page).then((s) => s.opaque), { timeout: 30_000 }).toBeGreaterThan(500);
}

interface Stats {
  /** Opaque pixels, and their mean colour. */
  opaque: number;
  mean: [number, number, number];
  /** Opaque pixels darker than an edge line's limit. */
  dark: number;
  /** See-through near-black pixels: the ground shadow. */
  shadow: number;
  /** Opaque pixels far redder than blue and green: the fail colour. */
  red: number;
  /** The distinct colours along the middle row of the opaque pixels. */
  rowColours: number;
  /** The opaque pixels along that row. */
  rowWidth: number;
}

/** What the first canvas shows, read back from its pixels. */
function stats(page: Page): Promise<Stats> {
  return page.evaluate(() => {
    const canvas = document.querySelector<HTMLCanvasElement>("#views canvas");
    const empty = { opaque: 0, mean: [0, 0, 0], dark: 0, shadow: 0, red: 0, rowColours: 0, rowWidth: 0 };
    if (!canvas?.width || !canvas.height) return empty as Stats;
    const copy = document.createElement("canvas");
    copy.width = canvas.width;
    copy.height = canvas.height;
    const ctx = copy.getContext("2d");
    if (!ctx) return empty as Stats;
    ctx.drawImage(canvas, 0, 0);
    const { data, width, height } = ctx.getImageData(0, 0, copy.width, copy.height);
    const s = { ...empty, mean: [0, 0, 0] as [number, number, number] };
    let [top, bottom] = [height, 0];
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const i = (y * width + x) * 4;
        const [r, g, b, a] = [data[i] ?? 0, data[i + 1] ?? 0, data[i + 2] ?? 0, data[i + 3] ?? 0];
        if (a > 10 && a < 150 && Math.max(r, g, b) < 40) s.shadow += 1;
        if (a < 255) continue;
        s.opaque += 1;
        s.mean[0] += r;
        s.mean[1] += g;
        s.mean[2] += b;
        if (0.2126 * r + 0.7152 * g + 0.0722 * b < 60) s.dark += 1;
        if (r - b > 90 && r - g > 60) s.red += 1;
        top = Math.min(top, y);
        bottom = Math.max(bottom, y);
      }
    }
    if (s.opaque) s.mean = s.mean.map((v) => v / s.opaque) as [number, number, number];
    const row = Math.round((top + bottom) / 2);
    const seen = new Set<string>();
    for (let x = 0; x < width; x += 1) {
      const i = (row * width + x) * 4;
      if ((data[i + 3] ?? 0) < 255) continue;
      s.rowWidth += 1;
      seen.add(`${data[i]},${data[i + 1]},${data[i + 2]}`);
    }
    s.rowColours = seen.size;
    return s as Stats;
  });
}

test("each part is drawn in the look of the material its record names", async ({ page }) => {
  // The knob is PETG, the shaft aluminium and the base PLA (fixtures/knob/api/parts/index.json); the GLB has no
  // material of its own.
  const looks: Record<string, Stats["mean"]> = {};
  for (const pn of ["KNB-0001", "KNB-0002", "KNB-0003"]) {
    await open(page, "version=0.2.0&compare=none", pn);
    looks[pn] = (await stats(page)).mean;
  }
  const [knobR, , knobB] = looks["KNB-0001"] ?? [0, 0, 0];
  const [shaftR, , shaftB] = looks["KNB-0002"] ?? [0, 0, 0];
  const [baseR, , baseB] = looks["KNB-0003"] ?? [0, 0, 0];
  // PETG is drawn blue, PLA a warm sand, aluminium a neutral grey.
  expect(knobB - knobR).toBeGreaterThan(30);
  expect(baseR - baseB).toBeGreaterThan(30);
  expect(Math.abs(shaftR - shaftB)).toBeLessThan(25);
});

test("a curved face is shaded smooth, and the part has dark edges and a silhouette", async ({ page }) => {
  await open(page, "version=0.2.0&compare=none", "KNB-0001");
  const s = await stats(page);
  // Flat shading draws the knob's side as 32 strips, a handful of colours across its middle; smooth shading is a
  // gradient with a colour every few pixels.
  expect(s.rowColours).toBeGreaterThan(s.rowWidth / 6);
  expect(s.dark).toBeGreaterThan(300);
});

test("the model casts a shadow on the ground, and a hidden part casts none", async ({ page }) => {
  await open(page, "version=0.2.0&compare=none");
  const shown = await stats(page);
  expect(shown.shadow).toBeGreaterThan(200);
  await page.locator("#parts-fold-toggle").click();
  await page.locator('[data-key="fold:hide-all"]').click();
  await expect.poll(() => stats(page).then((s) => s.shadow)).toBe(0);
});

test("a failed check outlines its part in the fail colour and leaves the part's own material", async ({ page }) => {
  // 0.1.0's knob fails fdm.min_feature.
  await open(page, "version=0.1.0&compare=none", "KNB-0001");
  const own = await stats(page);
  await open(page, "version=0.1.0&compare=none&tab=checks", "KNB-0001");
  await expect(page.locator("#views canvas")).toHaveAttribute("data-paint", /KNB-0001:fail/);
  const failed = await stats(page);
  expect(failed.red).toBeGreaterThan(200);
  // The PETG still shows: the knob stays bluer than it is red once the outline is left out.
  const inner = failed.mean[2] - failed.mean[0];
  expect(inner).toBeGreaterThan(0);
});

const look = (page: Page) => page.locator("#views canvas").first();
/** Open the newest knob and wait for its event stream. */
async function live(page: Page): Promise<void> {
  await page.goto(`${knob.url}?version=0.2.0&compare=none`);
  await expect(look(page)).toHaveAttribute("data-look", "detail");
  await expect.poll(() => knob.streams()).toBeGreaterThan(0);
}

test("a settled version draws in detail, and the fast preview draws while a build runs", async ({ page }) => {
  await live(page);
  await expect(page.locator("#detail-toggle")).toHaveAttribute("aria-pressed", "true");
  knob.emit({ type: "build.started", version: "0.3.0", job: "job-1" });
  await expect(look(page)).toHaveAttribute("data-look", "preview");
  await expect(page.locator("#detail-toggle")).toHaveAttribute("aria-pressed", "false");
  knob.emit({ type: "build.failed", version: "0.3.0", job: "job-1", reason: "build.kernel_stopped" });
  await expect(look(page)).toHaveAttribute("data-look", "detail");
});

test("a loop back to an earlier stage draws the fast preview until the flow moves forward", async ({ page }) => {
  // The knob's flow goes concept, develop, release, and is at develop.
  await live(page);
  knob.emit({ type: "flow.stage_changed", from: "develop", to: "concept" });
  await expect(look(page)).toHaveAttribute("data-look", "preview");
  await page.reload();
  await expect(look(page)).toHaveAttribute("data-look", "preview");
  await expect.poll(() => knob.streams()).toBeGreaterThan(0);
  knob.emit({ type: "flow.stage_changed", from: "concept", to: "develop" });
  await expect(look(page)).toHaveAttribute("data-look", "detail");
});

test("the Detail toggle keeps the owner's look for the session, whatever the work does", async ({ page }) => {
  await live(page);
  await page.locator("#detail-toggle").click();
  await expect(look(page)).toHaveAttribute("data-look", "preview");
  knob.emit({ type: "build.started", version: "0.3.0", job: "job-2" });
  knob.emit({ type: "build.failed", version: "0.3.0", job: "job-2", reason: "build.kernel_stopped" });
  await page.reload();
  await expect(look(page)).toHaveAttribute("data-look", "preview");
  await expect(page.locator("#detail-toggle")).toHaveAttribute("aria-pressed", "false");
  await page.locator("#detail-toggle").click();
  await expect(look(page)).toHaveAttribute("data-look", "detail");
});
