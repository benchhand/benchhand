// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model under the owner's hands (the rc.11 walkthrough's beads): the pointer works as a CAD viewer's does, a
// label click selects and frames its part in every mode, every part shows coloured by its real change or check
// status with a legend that matches, and the parts foldout lists every part, a stand-in or a part with no geometry
// said as such. The fixtures' GLBs have the kernel's shape: metres, an occurrence node per part with its role, and
// each part's faces and edge lines.

import { expect, type Page, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

let latch: Site;
let lamp: Site;
test.beforeAll(async () => {
  [latch, lamp] = await Promise.all([startSite(), startSite("lamp")]);
});
test.afterAll(async () => {
  await Promise.all([latch.close(), lamp.close()]);
});
test.afterEach(() => {
  latch.reset();
  lamp.reset();
});

/** A version's check results with `extra` added, as `/api/checks/<version>` answers them. */
async function checksWith(version: string, extra: { subject: string; status: string }[]) {
  const body = (await fixture(`checks/${version}`)) as { checks: { checks: Record<string, unknown>[] } };
  body.checks.checks.push(
    ...extra.map((r) => ({ milestone: "build", check: "fea.strength", message: `${r.subject} ${r.status}`, ...r })),
  );
  return { body: JSON.stringify(body) };
}

/** Open `query` on `site` and wait for every pane's model to load and be painted: the state the viewer sets once it
 * has, under the test's own timeout. The first draw compiles the detailed render's shaders on software GL, which can
 * take seconds, so no wait of its own bounds it. */
async function open(page: Page, site: Site, query: string, panes = 1): Promise<void> {
  await page.goto(`${site.url}?${query}`);
  await page.waitForFunction((n) => {
    const canvases = [...document.querySelectorAll<HTMLCanvasElement>("#views canvas")];
    const busy = document.querySelector("#views")?.getAttribute("aria-busy") === "true";
    return !busy && canvases.length === n && canvases.every((c) => c.dataset.paint !== undefined);
  }, panes);
}

/** Wait until the model's pixels show, for the tests that pick by them: the first frame is drawn after the paint. */
async function drawnOnScreen(page: Page): Promise<void> {
  await expect.poll(() => painted(page), { timeout: 0 }).toMatchObject({ count: expect.any(Number) });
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

/** The painted pixels of the first canvas that `keep` accepts (by default every opaque one; `seen` takes a
 * see-through one too), or null for none. */
function painted(page: Page, keep: "any" | "select" | "seen" = "any"): Promise<Painted | null> {
  return page.evaluate((keep) => {
    const least = keep === "seen" ? 1 : 255;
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
        if ((data[i + 3] ?? 0) < least) continue;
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
    let near: [number, number, number] = [cx, cy, Number.POSITIVE_INFINITY];
    // Best a pixel with drawn pixels all round it: the detailed render's outline lies just outside a part's surface,
    // where a click picks nothing. A part too small for that takes its nearest drawn pixel.
    const R = 6;
    const drawn = (x: number, y: number) => (data[(y * width + x) * 4 + 3] ?? 0) >= least;
    const inside = (x: number, y: number) => drawn(x - R, y) && drawn(x + R, y) && drawn(x, y - R) && drawn(x, y + R);
    for (let y = 0; y < height; y += 2) {
      for (let x = 0; x < width; x += 2) {
        if (!drawn(x, y)) continue;
        const d = (x - cx) ** 2 + (y - cy) ** 2;
        if (d < near[2]) near = [x, y, d];
        if (d < on[2] && inside(x, y)) on = [x, y, d];
      }
    }
    if (on[2] === Number.POSITIVE_INFINITY) on = near;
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

const paintOf = (page: Page, pane = 0) => page.locator("#views canvas").nth(pane).getAttribute("data-paint");
const selectOf = (page: Page, pane = 0) => page.locator("#views canvas").nth(pane).getAttribute("data-select");
const legendKinds = (page: Page) =>
  page
    .locator("#legend .swatch")
    .evaluateAll((els) => els.map((el) => [...el.classList].find((c) => c.startsWith("swatch-"))?.slice(7)));

test("a right-drag pans the model and opens no menu, a left-drag turns it, the wheel zooms, and a left click selects", async ({
  page,
}) => {
  // bhn-id487.
  await open(page, lamp, "version=0.2.0&compare=none");
  await drawnOnScreen(page);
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
  // With Shift held the right drag still pans: OrbitControls would turn instead.
  const shifted = panned ?? before;
  await page.keyboard.down("Shift");
  await page.mouse.move(shifted.x, shifted.y);
  await page.mouse.down({ button: "right" });
  await page.mouse.move(shifted.x, shifted.y + 100, { steps: 8 });
  await page.mouse.up({ button: "right" });
  await page.keyboard.up("Shift");
  await settle(page);
  const again = await painted(page);
  expect((again?.y ?? 0) - shifted.y).toBeGreaterThan(50);
  expect(Math.abs((again?.x ?? 0) - shifted.x)).toBeLessThan(20);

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
    await drawnOnScreen(page);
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
    // Clicking the label again never steps to another part: the selection stays. The foldout closes first: side by
    // side it opens below the first pane's version tag, over the labels there.
    await page.locator("#parts-fold-toggle").click();
    await label.locator(".callout-pn").click();
    await page.locator("#parts-fold-toggle").click();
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
  // The selection is a cue of its own: with both changed parts selected, each still shows its change, and the legend
  // names both the selection and Changed.
  await page.locator("#parts-fold-toggle").click();
  await page.locator('[data-key="fold-pick:DLT-0002"]').click();
  await page.locator('[data-key="fold-pick:DLT-0003"]').click({ modifiers: ["Shift"] });
  await expect.poll(() => selectOf(page)).toBe("DLT-0002 DLT-0003");
  expect(await paintOf(page)).toContain("DLT-0002:changed DLT-0003:changed");
  expect(await legendKinds(page)).toContain("select");
  expect(await legendKinds(page)).toContain("changed");
  await page.locator('[data-key="fold:clear"]').click();
  await page.locator("#parts-fold-toggle").click();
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

test("a failed load case or a failed pair paints its parts failed, and a failure that names no part leaves none passed", async ({
  page,
}) => {
  // Review of PR #1814: DLT-0001 and DLT-0002 pass every check filed under their part numbers, but a load case of
  // DLT-0001 (`<PN>/<case>`) and the pair of DLT-0002 and DLT-0004's occurrences (`<path>+<path>`) fail.
  latch.override(
    "checks/0.6.0",
    await checksWith("0.6.0", [
      { subject: "DLT-0001/drop", status: "fail" },
      { subject: "dlt-0002+dlt-0004", status: "fail" },
    ]),
  );
  await open(page, latch, "version=0.6.0&compare=none&tab=checks");
  await expect
    .poll(() => paintOf(page))
    .toBe("DLT-0001:fail DLT-0002:fail DLT-0003:unknown DLT-0004:fail DLT-0102:own DLT-0901:own");
  await expect(page.locator("#legend")).not.toContainText("All checks passed");
  // A joint side that failed names no part: no part shows passed, and the legend says why.
  latch.override("checks/0.6.0", await checksWith("0.6.0", [{ subject: "hinge/low", status: "fail" }]));
  await open(page, latch, "version=0.6.0&compare=none&tab=checks");
  await expect
    .poll(() => paintOf(page))
    .toBe("DLT-0001:own DLT-0002:own DLT-0003:unknown DLT-0004:warn DLT-0102:own DLT-0901:own");
  await expect(page.locator("#legend")).not.toContainText("All checks passed");
  await expect(page.locator("#legend .legend-note")).toContainText(
    "1 check that didn't pass can't be placed on a part of the model",
  );
});

test("side by side on Checks paints each pane from its own build's checks, and a failed refresh withdraws them", async ({
  page,
}) => {
  // Review of PR #1814: DLT-0001 fails in 0.2.0's build and passes in 0.6.0's. The compared pane (the first) must not
  // take 0.6.0's pass.
  const failed = JSON.parse((await checksWith("0.2.0", [{ subject: "DLT-0001", status: "fail" }])).body) as Record<
    string,
    unknown
  >;
  latch.override("checks/0.2.0", { body: JSON.stringify(failed) });
  await open(page, latch, "version=0.6.0&compare=0.2.0&mode=side&tab=checks", 2);
  await expect.poll(async () => (await paintOf(page, 0))?.split(" ")).toContain("DLT-0001:fail");
  await expect.poll(async () => (await paintOf(page, 1))?.split(" ")).toContain("DLT-0001:pass");
  expect(await legendKinds(page)).toEqual(expect.arrayContaining(["fail", "pass"]));
  // The record can't be read again: the Checks tab withholds its tally, and the model its check colours.
  await expect.poll(() => latch.streams()).toBeGreaterThan(0);
  latch.override("versions", { status: 500, body: '{"status":500,"findings":[]}' });
  latch.emit({ type: "version.saved", version: "0.6.0" });
  await expect.poll(() => paintOf(page, 1)).not.toContain(":pass");
  expect(await paintOf(page, 0)).not.toContain(":fail");
  expect(await legendKinds(page)).not.toContain("pass");
  await expect(page.locator("#legend .legend-note")).toContainText("Check colors are hidden");
});

test("in overlay a removed part stands where it was, and a click on it picks it", async ({ page }) => {
  // Review of PR #1814: 0.6.0 removes DLT-0101, placed at (-34, 8, 20) mm; DLT-0001 sits at the origin. The removed
  // part is in no list of 0.6.0's parts, so Hide all leaves it alone, drawn see-through.
  await open(page, latch, "version=0.6.0&compare=0.2.0&mode=overlay");
  await drawnOnScreen(page);
  await page.locator("#parts-fold-toggle").click();
  await page.locator('[data-key="fold:hide-all"]').click();
  await settle(page);
  const removed = await painted(page, "seen");
  if (!removed) throw new Error("the removed part painted nothing");
  await page.locator('[data-key="fold-vis:DLT-0001"]').click();
  await settle(page);
  const origin = await painted(page);
  if (!origin) throw new Error("DLT-0001 painted nothing");
  expect(Math.hypot(removed.x - origin.x, removed.y - origin.y)).toBeGreaterThan(40);
  await page.locator('[data-key="fold-vis:DLT-0001"]').click();
  await page.keyboard.press("Escape");
  await page.mouse.click(removed.on.x, removed.on.y);
  await expect.poll(() => selectOf(page)).toContain("DLT-0101");
});

test("on a short pane no label sits under the clip where the keyboard could reach it", async ({ page }) => {
  // Review of PR #1814: labels that run past the pane's bottom were still tab stops. Their parts stay in the foldout.
  await page.setViewportSize({ width: 1440, height: 420 });
  await open(page, latch, "version=0.6.0&compare=none");
  await expect(page.locator("#callouts .callout").first()).toBeVisible();
  // The labels ease into place: once they have, none under the clip is a tab stop.
  const reachable = () =>
    page.evaluate(() => {
      const pane = document.querySelector("#views .view")?.getBoundingClientRect();
      if (!pane) return ["no pane"];
      return [...document.querySelectorAll<HTMLElement>("#callouts button")].flatMap((b) => {
        if (b.closest("[inert]") || getComputedStyle(b).visibility === "hidden") return [];
        const r = b.getBoundingClientRect();
        return r.bottom > pane.bottom + 1 ? [b.closest<HTMLElement>(".callout")?.dataset.pn ?? "?"] : [];
      });
    });
  await expect.poll(reachable).toEqual([]);
  expect(await page.locator("#callouts .callout:not([inert])").count()).toBeGreaterThan(0);
});

test("a direct link to the Parts tab says which part has no geometry once the model shows", async ({ page }) => {
  // Review of PR #1814: the note's listener was added after the first model had shown, so a cold link missed it.
  await open(page, lamp, "version=0.2.0&compare=none&tab=parts");
  await expect(page.locator('#panel-body li.part-row[data-pn="LMP-0003"] .part-note')).toHaveText(
    "Not in the 3D model",
  );
});

test("the parts foldout lists every part, says which has no geometry and which is a stand-in, and selects, hides and shows them", async ({
  page,
}) => {
  // bhn-id487's parts panel and bhn-9rurg.
  await open(page, lamp, "version=0.2.0&compare=0.1.0&mode=side", 2);
  await page.locator("#parts-fold-toggle").click();
  const rows = page.locator("#parts-fold li.fold-row");
  await expect(rows).toHaveCount(6);
  await expect(rows.filter({ hasText: "LMP-0003" })).toContainText("Not in the 3D model");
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
    "Not in the 3D model",
  );
  await expect(page.locator('#panel-body li.part-row[data-pn="LMP-0008"] .part-note')).toHaveText("Stand-in");
  await expect(page.locator('#panel-body li.part-row[data-pn="LMP-0004"] .part-note')).toHaveCount(0);
  // Escape closes it and gives focus back to its toggle.
  await page.locator('[data-key="fold-pick:LMP-0001"]').focus();
  await page.keyboard.press("Escape");
  await expect(page.locator("#parts-fold")).toHaveCount(0);
  await expect(page.locator("#parts-fold-toggle")).toBeFocused();
});
