// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model's look (bhn-jddrf), on the knob: turned parts with curved and filleted faces in four materials, in the
// kernel's own GLB shape, with no normals and no material in the file. The detailed render is the default: each part
// smooth in the look of the material its record names, with dark edges and a silhouette, over a ground shadow. The
// Fast preview toggle, for a slow computer, draws a plainer model for the rest of the tab's session. In both looks a
// status shows apart from the material and the selection: an outline, or a see-through part's edges, in the status
// colour, and a label naming it. The assertions read what the scene holds (the canvas's data attributes), not pixels.

import { expect, type Locator, type Page, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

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
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await expect(canvas(page)).toHaveAttribute("data-look", look);
  // The first load of a run compiles the detailed render's shaders on software GL, which can take seconds.
  await expect.poll(() => data(page, "paint"), { timeout: 30_000 }).not.toBe(null);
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

test("a hidden part that fails a check says so beside the hidden count", async ({ page }) => {
  await open(page, "version=0.1.0&compare=none#hide=KNB-0101,KNB-0003");
  await expect(page.locator(".hidden-count")).toHaveText("2 hidden");
  await expect(page.locator("#hidden-failed")).toHaveText("1 of them fails a check");
  await page.locator('[data-key="show-all"]').click();
  await expect(page.locator("#hidden-failed")).toHaveCount(0);
});

for (const look of LOOKS) {
  test(`a removed part drawn see-through over the overlay shows its status on its edges: ${look}`, async ({ page }) => {
    // The latch's 0.6.0 over 0.2.0 removes DLT-0101, which the GLB draws without edge lines of its own.
    await open(page, "version=0.6.0&compare=0.2.0&mode=overlay", look, latch);
    expect(await words(page, "paint")).toContain("DLT-0101:removed");
    expect(await words(page, "cue")).toContain("DLT-0101:edges");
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

// ---- Shade by ----

type Row = { pn: string; supply?: string };
type CheckRow = { subject: string; status: string };
const RANK = ["fail", "unknown", "warn", "pass"];

/** The count of each category a mode's legend should show, worked out from the fixture's own rows: the parts index,
 * the checks and the compare. */
async function expected(mode: string, version: string, base?: string): Promise<Record<string, number>> {
  const parts = ((await fixture(`parts/index@${version}`, "knob")) as { parts: Row[] }).parts;
  const out: Record<string, number> = {};
  const add = (c: string) => {
    out[c] = (out[c] ?? 0) + 1;
  };
  if (mode === "kind")
    for (const p of parts)
      add(p.supply === "buy" ? "bought" : ["existing", "context", "tooling"].includes(p.supply ?? "") ? "standIn" : "made");
  if (mode === "status") {
    const rows = ((await fixture(`checks/${version}`, "knob")) as { checks: { checks: CheckRow[] } }).checks.checks;
    for (const p of parts) {
      const marks = rows.filter((r) => r.subject === p.pn && r.status !== "not_applicable").map((r) => r.status);
      add(RANK.find((m) => marks.includes(m)) ?? "none");
    }
  }
  if (mode === "change" && base) {
    const diff = (await fixture(`diff/${base}-${version}`, "knob")) as { parts: { pn: string; state: string }[] };
    for (const p of diff.parts) add(p.state === "unchanged" ? "same" : p.state);
  }
  return out;
}

/** The legend's counts, and the same counts over the parts the canvases say they shaded. */
async function legendCounts(page: Page): Promise<{ legend: Record<string, number>; drawn: Record<string, number> }> {
  const legend = await page
    .locator("#shade-legend [data-shade]")
    .evaluateAll(
      (els) =>
        Object.fromEntries(
          els.map((el) => [(el as HTMLElement).dataset.shade ?? "", Number((el as HTMLElement).dataset.count)]),
        ) as Record<string, number>,
    );
  const shaded = await page
    .locator("#views canvas")
    .evaluateAll((els) => els.flatMap((el) => ((el as HTMLElement).dataset.shade ?? "").split(" ").filter(Boolean)));
  // Side by side shades a part in each pane; the legend counts it once, by the shown version's pane (the last).
  const byPart = new Map(shaded.map((w) => w.split(":") as [string, string]));
  const drawn: Record<string, number> = {};
  for (const c of byPart.values()) drawn[c] = (drawn[c] ?? 0) + 1;
  return { legend: Object.fromEntries(Object.entries(legend).filter(([, n]) => n > 0)), drawn };
}

for (const look of LOOKS)
  for (const mode of ["status", "change", "kind"]) {
    test(`Shade by ${mode} counts the rows in its legend and keeps the failure cue: ${look}`, async ({ page }) => {
      // 0.2.0 against 0.1.0, side by side: the knob changed, and 0.2.0 fails the set screw.
      await open(page, "version=0.2.0&compare=0.1.0&mode=side&tab=checks", look);
      await page.locator("#shade-select").selectOption(mode);
      const want = await expected(mode, "0.2.0", "0.1.0");
      await expect.poll(async () => (await legendCounts(page)).legend).toEqual(want);
      expect((await legendCounts(page)).drawn).toEqual(want);
      // The failure cue is the same in every mode: the see-through set screw's edges, and its label naming it.
      const shown = page.locator("#views canvas").last();
      expect(((await shown.getAttribute("data-cue")) ?? "").split(" ")).toContain("KNB-0101:edges");
      await expect(page.locator('#callouts .callout[data-pn="KNB-0101"] .status-fail').last()).toHaveText("Failed");
    });
  }

test("Shade by holds for the session, in overlay too, and Off leaves each part its own material", async ({ page }) => {
  await open(page, "version=0.2.0&compare=0.1.0&mode=overlay");
  await page.locator("#shade-select").selectOption("change");
  await expect
    .poll(() => words(page, "shade"))
    .toEqual(["KNB-0001:changed", "KNB-0002:same", "KNB-0003:same", "KNB-0101:same"]);
  await page.reload();
  await expect(page.locator("#shade-select")).toHaveValue("change");
  await expect.poll(() => words(page, "shade")).toContain("KNB-0001:changed");
  await page.locator("#shade-select").selectOption("off");
  await expect.poll(() => words(page, "shade")).toEqual([]);
  await expect(page.locator("#shade-legend")).toHaveCount(0);
});
