// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model's look (bhn-jddrf), on the knob: turned parts with curved and filleted faces in four materials, in the
// kernel's own GLB shape, with no normals and no material in the file. The detailed render is the default: each part
// smooth in the look of the material its record names, with dark edges and a silhouette, over a ground shadow. The
// Fast preview toggle, for a slow computer, draws a plainer model for the rest of the tab's session. In both looks a
// status shows apart from the material and the selection: an outline, or a see-through part's edges, in the status
// colour, and a label naming it. The assertions read what the scene holds (the canvas's data attributes), not pixels.

import { moving, settled, watchMotion } from "./a11y";
import { expect, type Locator, type Page, test } from "./fixture";
import { fixture, type Project, type Site, startSite } from "./site";

// This spec tests the look itself, so its pages start in the detailed render, the product's default (fixture.ts).
test.use({ look: "detail" });

let knob: Site;
let latch: Site;
test.beforeAll(async () => {
  [knob, latch] = await Promise.all([startSite("knob"), startSite("latch")]);
});
test.afterAll(async () => {
  await Promise.all([knob.close(), latch.close()]);
});
test.afterEach(() => {
  knob.reset();
  latch.reset();
});

type Look = "detail" | "preview";
const LOOKS: Look[] = ["detail", "preview"];
const canvas = (page: Page): Locator => page.locator("#views canvas").first();
const data = (page: Page, name: string) => canvas(page).getAttribute(`data-${name}`);
const words = async (page: Page, name: string) => ((await data(page, name)) ?? "").split(" ").filter(Boolean);

/** Open `query` on `site` in `look` (the preview by the session choice the toggle stores), and wait for the model. */
async function open(page: Page, query: string, look: Look = "detail", site: Site = knob): Promise<void> {
  if (look === "preview") await page.addInitScript(() => sessionStorage.setItem("bh.preview", "on"));
  await page.goto(`${site.url}?${query}`);
  // Wait for the state the viewer sets once every pane is loaded and painted, under the test's own timeout: the first
  // load of a run compiles the detailed render's shaders on software GL, which can take seconds.
  await page.waitForFunction(() => {
    const canvases = [...document.querySelectorAll<HTMLCanvasElement>("#views canvas")];
    const busy = document.querySelector("#views")?.getAttribute("aria-busy") === "true";
    return !busy && canvases.length > 0 && canvases.every((c) => c.dataset.paint !== undefined);
  });
  await expect(canvas(page)).toHaveAttribute("data-look", look);
}

test("the detailed render is the default: each part in its material, smooth, outlined and edged, over a shadow", async ({
  page,
}) => {
  await open(page, "version=0.2.0&compare=none");
  await expect(page.locator("#preview-toggle")).toHaveAttribute("aria-pressed", "false");
  // The knob is PETG, the shaft aluminium, the base PLA and the set screw steel (fixtures/knob/api/parts/index.json):
  // look.ts's colours of those families. The GLB has no material of its own.
  expect(await words(page, "materials")).toEqual([
    "KNB-0001:#6d7b88",
    "KNB-0002:#c3c7cc",
    "KNB-0003:#b3a690",
    "KNB-0101:#9ea3a8",
  ]);
  // Each part has a curved face, shaded smooth from normals worked out per face.
  expect(await words(page, "smooth")).toEqual(["KNB-0001", "KNB-0002", "KNB-0003", "KNB-0101"]);
  // Every opaque part has its silhouette; the set screw, a see-through stand-in, has none, which would show through.
  expect(await words(page, "outlined")).toEqual(["KNB-0001", "KNB-0002", "KNB-0003"]);
  expect(await words(page, "edged")).toEqual(["KNB-0001", "KNB-0002", "KNB-0003", "KNB-0101"]);
  expect(await words(page, "casters")).toEqual(["KNB-0001", "KNB-0002", "KNB-0003"]);
  // A hidden part casts no shadow.
  await page.locator("#parts-fold-toggle").click();
  await page.locator('[data-key="fold:hide-all"]').click();
  await expect.poll(() => words(page, "casters")).toEqual([]);
});

test("the fast preview draws none of the detailed render's material, outline, smoothing or shadow", async ({
  page,
}) => {
  await open(page, "version=0.2.0&compare=none", "preview");
  await expect(page.locator("#preview-toggle")).toHaveAttribute("aria-pressed", "true");
  for (const name of ["smooth", "outlined", "casters"]) expect(await words(page, name), name).toEqual([]);
  expect(await words(page, "edged")).toEqual(["KNB-0001", "KNB-0002", "KNB-0003", "KNB-0101"]);
});

for (const look of LOOKS) {
  test(`a check's result shows apart from the material and the selection, named on its label: ${look}`, async ({
    page,
  }) => {
    // 0.1.0 fails the knob and the set screw, a see-through stand-in; the shaft passes; the base has no check.
    await open(page, "version=0.1.0&compare=none&tab=checks", look);
    const statusCues = async () => {
      expect(await words(page, "paint")).toEqual(["KNB-0001:fail", "KNB-0002:pass", "KNB-0003:own", "KNB-0101:fail"]);
      // The opaque knob shows its status on its outline (the preview paints it); the see-through set screw on its
      // edges; the base, with no mark, shows none.
      const opaque = look === "detail" ? "hull" : "paint";
      const cues = await words(page, "cue");
      expect(cues).toContain("KNB-0101:edges");
      expect(cues.some((c) => c.startsWith("KNB-0003:"))).toBe(false);
      return { cues, opaque };
    };
    const label = (pn: string) => page.locator(`#callouts .callout[data-pn="${pn}"]`);
    const named = async () => {
      await expect(label("KNB-0101")).toHaveAttribute("data-result", "fail");
      await expect(label("KNB-0101").locator(".status-fail")).toHaveText("Failed");
      await expect(label("KNB-0002").locator(".status-pass")).toHaveText("Passed");
      await expect(label("KNB-0003").locator(".status")).toHaveCount(0);
    };
    const { cues, opaque } = await statusCues();
    expect(cues).toContain(`KNB-0001:${opaque}`);
    await named();
    // Selected, the failed set screw keeps its failure cue and its label: the selection is a glow of its own.
    await label("KNB-0101").locator(".callout-pn").click();
    await expect.poll(() => words(page, "select")).toEqual(["KNB-0101"]);
    expect((await statusCues()).cues).toContain("KNB-0101:edges");
    await named();
    // With the labels off, the labels that name a result stay; the base's goes.
    await page.locator("#labels-toggle").click();
    await expect(label("KNB-0003")).toHaveCount(0);
    await expect(label("KNB-0101").locator(".status-fail")).toBeVisible();
  });
}

// ---- A known failure, from the build that owns the geometry ----

type CheckRow = { subject: string; status: string; [field: string]: unknown };
type DiffRow = { pn: string; state: string; [field: string]: unknown };
const listOf = async (el: Locator, name: string) =>
  ((await el.getAttribute(`data-${name}`)) ?? "").split(" ").filter(Boolean);
const shownCanvas = (page: Page): Locator => page.locator("#views canvas").last();

/** Answer `version`'s checks on `site` with its fixture's rows, edited. */
async function withChecks(site: Site, project: Project, version: string, edit: (rows: CheckRow[]) => CheckRow[]) {
  const body = (await fixture(`checks/${version}`, project)) as { checks: { checks: CheckRow[] } };
  const checks = { ...body.checks, checks: edit(body.checks.checks) };
  site.override(`checks/${version}`, { body: JSON.stringify({ ...body, checks }) });
}
/** A row like `like`, failed, of part `pn`. */
const failed = (like: CheckRow, pn: string): CheckRow => ({
  ...like,
  subject: pn,
  status: "fail",
  message: `${pn} fails`,
});

/** Answer the compare `pair` on `site` with its fixture, with `states` as the parts' changes. */
async function withDiff(site: Site, project: Project, pair: string, states: Record<string, string>) {
  const body = (await fixture(`diff/${pair}`, project)) as { parts: DiffRow[] };
  const parts = body.parts.map((p) => (states[p.pn] ? { pn: p.pn, state: states[p.pn] } : p));
  site.override(`diff/${pair}`, { body: JSON.stringify({ ...body, parts }) });
}

for (const look of LOOKS)
  for (const layout of ["overlay", "side"]) {
    test(`a failed added part stays named and marked failed on every tab, shade and selection: ${look}, ${layout}`, async ({
      page,
    }) => {
      // 0.2.0 adds the shaft, an opaque part, and it fails: the colour of an addition is a pass's, so it must never
      // show in place of the failure.
      await withDiff(knob, "knob", "0.1.0-0.2.0", { "KNB-0002": "added" });
      await withChecks(knob, "knob", "0.2.0", (rows) =>
        rows.map((r) => (r.subject === "KNB-0002" ? failed(r, "KNB-0002") : r)),
      );
      await open(page, `version=0.2.0&compare=0.1.0&mode=${layout}&tab=checks`, look);
      const shown = shownCanvas(page);
      const label = page.locator('#callouts .callout[data-pn="KNB-0002"]').last();
      await label.locator(".callout-pn").click();
      await expect.poll(() => listOf(shown, "select")).toContain("KNB-0002");
      await page.locator("#labels-toggle").click();
      await page.getByRole("tab", { name: "Changes" }).click();
      for (const shade of ["off", "status", "change", "kind"]) {
        await page.locator("#shade-select").selectOption(shade);
        await expect.poll(() => listOf(shown, "paint"), shade).toContain("KNB-0002:fail");
        expect(await listOf(shown, "tinted"), shade).not.toContain("KNB-0002:added");
        expect(
          (await listOf(shown, "cue")).some((c) => c.startsWith("KNB-0002:")),
          shade,
        ).toBe(true);
        expect(await listOf(shown, "select"), shade).toContain("KNB-0002");
        await expect(label, shade).toHaveAttribute("data-result", "fail");
        await expect(label.locator(".status-fail"), shade).toHaveText("Failed");
      }
    });
  }

for (const look of LOOKS) {
  test(`the overlay's removed part takes the compared build's failure: ${look}`, async ({ page }) => {
    // The latch's 0.6.0 over 0.2.0 removes DLT-0101, which 0.2.0 fails: its geometry and its result are 0.2.0's.
    await withChecks(latch, "latch", "0.2.0", (rows) => [...rows, failed(rows[0] as CheckRow, "DLT-0101")]);
    await open(page, "version=0.6.0&compare=0.2.0&mode=overlay", look, latch);
    const removed = page.locator('#callouts .callout[data-pn="DLT-0101"]');
    await expect.poll(() => words(page, "paint")).toContain("DLT-0101:fail");
    expect(await words(page, "cue")).toContain("DLT-0101:edges");
    await expect(removed).toHaveAttribute("data-result", "fail");
    // On Checks the fast preview paints the failure on the part itself; the detailed render, with no hull for a part
    // brought across, on its edges.
    await page.getByRole("tab", { name: "Checks" }).click();
    await expect.poll(() => words(page, "paint")).toContain("DLT-0101:fail");
    expect(await words(page, "cue")).toContain(look === "detail" ? "DLT-0101:edges" : "DLT-0101:paint");
    await page.locator("#shade-select").selectOption("status");
    await expect.poll(() => words(page, "shade")).toContain("DLT-0101:fail");
    const row = page.locator('#shade-legend .shade-row[data-version="0.2.0"] [data-shade="fail"]');
    await expect(row).toHaveAttribute("data-count", "1");
  });

  test(`a hidden part that fails in either pane's build says so beside the hidden count: ${look}`, async ({ page }) => {
    // 0.2.0 fails DLT-0001, which passes in 0.6.0: hidden, it fails a check of a build that shows only side by side.
    await withChecks(latch, "latch", "0.2.0", (rows) =>
      rows.map((r) => (r.subject === "DLT-0001" ? failed(r, "DLT-0001") : r)),
    );
    await open(page, "version=0.6.0&compare=0.2.0&mode=side#hide=DLT-0001", look, latch);
    await expect(page.locator(".hidden-count")).toHaveText("1 hidden");
    await expect(page.locator("#hidden-failed")).toHaveText("1 of them fails a check");
    await page.locator('[data-key="mode:single"]').click();
    await expect(page.locator(".hidden-count")).toHaveText("1 hidden");
    await expect(page.locator("#hidden-failed")).toHaveCount(0);
    await page.locator('[data-key="show-all"]').click();
    await expect(page.locator(".hidden-count")).toHaveCount(0);
  });
}

test("the Fast preview toggle works from the keyboard and holds for the tab's session", async ({ page }) => {
  await open(page, "version=0.2.0&compare=none");
  const toggle = page.locator("#preview-toggle");
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(canvas(page)).toHaveAttribute("data-look", "preview");
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(toggle).toBeFocused();
  // A running build changes nothing: the look is the owner's alone.
  await expect.poll(() => knob.streams()).toBeGreaterThan(0);
  knob.emit({ type: "build.started", version: "0.3.0", job: "job-1" });
  await expect(page.locator(".live-build")).toHaveText("Building 0.3.0");
  await expect(canvas(page)).toHaveAttribute("data-look", "preview");
  await page.reload();
  await expect(canvas(page)).toHaveAttribute("data-look", "preview");
  await page.locator("#preview-toggle").focus();
  await page.keyboard.press("Space");
  await expect(canvas(page)).toHaveAttribute("data-look", "detail");
  await expect(page.locator("#preview-toggle")).toBeFocused();
  // A new tab starts from the detailed render.
  await page.keyboard.press("Space");
  await expect(canvas(page)).toHaveAttribute("data-look", "preview");
  const other = await page.context().newPage();
  await other.goto(`${knob.url}?version=0.2.0&compare=none`);
  await expect(other.locator("#views canvas").first()).toHaveAttribute("data-look", "detail");
});

for (const look of LOOKS)
  test(`side by side on a phone, every part that fails is named by a label inside its pane: ${look}`, async ({
    page,
  }) => {
    // bhn-pn11j: the stacked panes are short, and a label that runs past the clip goes out of sight and of the tab
    // order. 0.1.0 fails the knob and the set screw; 0.2.0 the set screw.
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, "version=0.2.0&compare=0.1.0&mode=side", look);
    const failing = async (version: string) => {
      const rows = ((await fixture(`checks/${version}`, "knob")) as { checks: { checks: CheckRow[] } }).checks.checks;
      return [...new Set(rows.filter((r) => r.status === "fail").map((r) => r.subject))].sort();
    };
    const named = (pane: number) =>
      page.evaluate((i) => {
        const box = document.querySelectorAll("#views .view")[i]?.getBoundingClientRect();
        if (!box) return ["no pane"];
        return [...document.querySelectorAll<HTMLElement>("#callouts .callout")]
          .filter((el) => {
            const r = el.getBoundingClientRect();
            const inside = r.top >= box.top - 1 && r.bottom <= box.bottom + 1 && r.left >= box.left - 1;
            return inside && !el.inert && el.querySelector(".status-fail");
          })
          .map((el) => el.dataset.pn ?? "")
          .sort();
      }, pane);
    await expect.poll(() => named(0)).toEqual(await failing("0.1.0"));
    await expect.poll(() => named(1)).toEqual(await failing("0.2.0"));
  });

// ---- Shade by ----

type Part = { pn: string; supply?: string };
const RANK = ["fail", "unknown", "warn", "pass"];

/** The count of each category a mode's legend should show for `version`'s geometry, worked out from the fixture's own
 * rows: its parts index, its checks and the compare. `passes` says what a part whose checks all pass falls under. */
async function expected(
  mode: string,
  version: string,
  pair?: string,
  passes = "pass",
): Promise<Record<string, number>> {
  const parts = ((await fixture(`parts/index@${version}`, "knob")) as { parts: Part[] }).parts;
  const out: Record<string, number> = {};
  const add = (c: string) => {
    out[c] = (out[c] ?? 0) + 1;
  };
  const stand = ["existing", "context", "tooling"];
  if (mode === "kind")
    for (const p of parts) add(p.supply === "buy" ? "bought" : stand.includes(p.supply ?? "") ? "standIn" : "made");
  if (mode === "status") {
    const rows = ((await fixture(`checks/${version}`, "knob")) as { checks: { checks: CheckRow[] } }).checks.checks;
    for (const p of parts) {
      const marks = rows.filter((r) => r.subject === p.pn && r.status !== "not_applicable").map((r) => r.status);
      const mark = RANK.find((m) => marks.includes(m)) ?? "none";
      add(mark === "pass" ? passes : mark);
    }
  }
  if (mode === "change" && pair) {
    const diff = (await fixture(`diff/${pair}`, "knob")) as { parts: DiffRow[] };
    const here = new Set(parts.map((p) => p.pn));
    for (const p of diff.parts) if (here.has(p.pn)) add(p.state === "unchanged" ? "same" : p.state);
  }
  return out;
}

/** One legend row's counts, by category, with the zero counts left out. */
async function rowCounts(page: Page, version?: string): Promise<Record<string, number>> {
  const row = version ? `.shade-row[data-version="${version}"]` : ".shade-row";
  const counts = await page
    .locator(`#shade-legend ${row} [data-shade]`)
    .evaluateAll((els) =>
      els.map((el) => [(el as HTMLElement).dataset.shade ?? "", Number((el as HTMLElement).dataset.count)] as const),
    );
  return Object.fromEntries(counts.filter(([, n]) => n > 0));
}
/** The same counts over the parts one canvas says its surfaces show. */
async function drawnCounts(el: Locator): Promise<Record<string, number>> {
  const out: Record<string, number> = {};
  for (const w of await listOf(el, "shade")) {
    const c = w.split(":")[1] ?? "";
    out[c] = (out[c] ?? 0) + 1;
  }
  return out;
}

for (const look of LOOKS)
  for (const mode of ["status", "change", "kind"]) {
    test(`Shade by ${mode} counts each pane's own build on its own row: ${look}`, async ({ page }) => {
      // 0.2.0 against 0.1.0, side by side: 0.1.0 fails the knob, which passes in 0.2.0, so the rows differ.
      await open(page, "version=0.2.0&compare=0.1.0&mode=side&tab=checks", look);
      await page.locator("#shade-select").selectOption(mode);
      const panes = page.locator("#views canvas");
      for (const [i, version] of ["0.1.0", "0.2.0"].entries()) {
        const want = await expected(mode, version, "0.1.0-0.2.0");
        await expect.poll(() => rowCounts(page, version), version).toEqual(want);
        expect(await drawnCounts(panes.nth(i)), version).toEqual(want);
      }
      // One key per category: no status or change the shade counts has a second key of its own.
      const keys = await page
        .locator("#legend .legend-outlines [data-key]")
        .evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.key));
      const counted = await page
        .locator("#shade-legend [data-shade]")
        .evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.shade));
      expect(keys.filter((k) => counted.includes(k))).toEqual([]);
      // The failure cue is the same in every mode: the see-through set screw's edges, and its label naming it.
      expect(await listOf(shownCanvas(page), "cue")).toContain("KNB-0101:edges");
      await expect(page.locator('#callouts .callout[data-pn="KNB-0101"] .status-fail').last()).toHaveText("Failed");
    });
  }

for (const look of LOOKS)
  test(`Shade by status keeps each pane's own result, under selection, and says when a result can't be shown: ${look}`, async ({
    page,
  }) => {
    // The knob fails in 0.1.0 and passes in 0.2.0.
    await open(page, "version=0.2.0&compare=0.1.0&mode=side", look);
    await page.locator("#shade-select").selectOption("status");
    const [base, shown] = [page.locator("#views canvas").first(), shownCanvas(page)];
    const before = await expected("status", "0.1.0");
    const now = await expected("status", "0.2.0");
    await expect.poll(() => rowCounts(page, "0.1.0")).toEqual(before);
    expect(await rowCounts(page, "0.2.0")).toEqual(now);
    expect(await listOf(base, "shade")).toContain("KNB-0001:fail");
    expect(await listOf(shown, "shade")).toContain("KNB-0001:pass");
    // Selected, each pane's surface keeps its own shade, and the counts hold: the selection only glows.
    await page.locator('#callouts .callout[data-pn="KNB-0001"] .callout-pn').last().click();
    await expect.poll(() => listOf(shown, "select")).toContain("KNB-0001");
    expect(await listOf(base, "shade")).toContain("KNB-0001:fail");
    expect(await listOf(shown, "shade")).toContain("KNB-0001:pass");
    expect(await rowCounts(page, "0.1.0")).toEqual(before);
    expect(await rowCounts(page, "0.2.0")).toEqual(now);
    // The compared build's checks don't load: its pane's parts have no result to show, not "no check".
    knob.override("checks/0.1.0", { status: 500, body: "{}" });
    await page.reload();
    const parts01 = ((await fixture("parts/index@0.1.0", "knob")) as { parts: Part[] }).parts.length;
    // The reload draws the model again, and the detailed render's first draw on software GL can take longer than an
    // expect's own wait: the test's timeout bounds it.
    await expect.poll(() => rowCounts(page, "0.1.0"), { timeout: 0 }).toEqual({ unavailable: parts01 });
    expect(await rowCounts(page, "0.2.0")).toEqual(now);
    // The record can't be read again: no pane shows a result.
    await expect.poll(() => knob.streams()).toBeGreaterThan(0);
    knob.override("versions", { status: 500, body: "{}" });
    knob.emit({ type: "resync" });
    const parts02 = ((await fixture("parts/index@0.2.0", "knob")) as { parts: Part[] }).parts.length;
    await expect.poll(() => rowCounts(page, "0.2.0")).toEqual({ unavailable: parts02 });
  });

for (const look of LOOKS)
  test(`a failure that names no part withholds the passes as unavailable, not as no check: ${look}`, async ({
    page,
  }) => {
    await withChecks(knob, "knob", "0.2.0", (rows) => [...rows, failed(rows[0] as CheckRow, "a joint no part names")]);
    await open(page, "version=0.2.0&compare=none", look);
    await page.locator("#shade-select").selectOption("status");
    await expect.poll(() => rowCounts(page)).toEqual(await expected("status", "0.2.0", undefined, "unavailable"));
  });

for (const look of LOOKS)
  test(`a model that stands in for an unbuilt compared version gets no change shade: ${look}`, async ({ page }) => {
    // 0.1.0 has no kept build and no base; 0.2.0 adds it, and its model is the only one, so it stands in.
    const versions = (await fixture("versions", "knob")) as { versions: Record<string, unknown>[] };
    const unbuilt = versions.versions.map((v) => (v.version === "0.1.0" ? { ...v, build: null } : v));
    knob.override("versions", { body: JSON.stringify({ ...versions, versions: unbuilt }) });
    await withDiff(knob, "knob", "0.1.0-0.2.0", { "KNB-0003": "added" });
    await open(page, "version=0.2.0&compare=0.1.0&mode=side", look);
    await page.locator("#shade-select").selectOption("change");
    await expect.poll(() => listOf(shownCanvas(page), "shade")).toContain("KNB-0003:added");
    expect(await listOf(page.locator("#views canvas").first(), "shade")).toEqual([]);
    expect(await page.locator("#shade-legend .shade-row").count()).toBe(1);
    expect((await rowCounts(page)).added).toBe(1);
    // The overlay still reads as the chosen pair: the compared version named, and the addition tinted.
    await page.locator('[data-key="mode:overlay"]').click();
    await expect(page.locator("#viewer-title")).toContainText("compared with 0.1.0");
    await expect.poll(() => words(page, "tinted")).toContain("KNB-0003:added");
    expect(await words(page, "shade")).toContain("KNB-0003:added");
  });

test("Shade by holds for the session, in overlay too, and Off puts each part back in its own material", async ({
  page,
}) => {
  await open(page, "version=0.2.0&compare=0.1.0&mode=overlay");
  await page.locator("#shade-select").selectOption("change");
  await expect
    .poll(() => words(page, "shade"))
    .toEqual(["KNB-0001:changed", "KNB-0002:same", "KNB-0003:same", "KNB-0101:same"]);
  await page.reload();
  await expect(page.locator("#shade-select")).toHaveValue("change");
  await expect.poll(() => words(page, "shade")).toContain("KNB-0001:changed");
  // With no compare, nothing paints the parts but the shade: Off leaves every one in its own material again.
  await page.locator("#base-select").selectOption("none");
  await page.locator("#shade-select").selectOption("kind");
  await expect.poll(() => words(page, "shade")).toHaveLength(4);
  expect(await words(page, "own")).toEqual([]);
  await page.locator("#shade-select").selectOption("off");
  await expect.poll(() => words(page, "shade")).toEqual([]);
  // The set screw, a stand-in, keeps its see-through fade, as it does before any shade.
  expect(await words(page, "own")).toEqual(["KNB-0001", "KNB-0002", "KNB-0003"]);
  await expect(page.locator("#shade-legend")).toHaveCount(0);
});

test.describe("with reduced motion asked for", () => {
  test.use({ reducedMotion: "reduce" });
  test.beforeEach(({ page }) => watchMotion(page));
  test("no animation or transition runs on the model, at rest or after a pointer, key or toggle: 375 px", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto(`${latch.url}?tab=changes`);
    await settled(page);
    await expect(page.locator("#preview-toggle")).toHaveAttribute("aria-pressed", "false");
    expect(await moving(page)).toEqual([]);
  });
});
