// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The band's phases and the conditions out of the current stage, the phase pages and the flow view (design-v8.8-m6
// §M6.2, bead bhn-bn3w.9.7), on the lamp: its `/api/flow` is the real body of lamp-fdm at `specify` with its
// requirements.toml emptied (test_companion_fixtures.py compares the two), so it is the shipped flow.

import { expect, type Page, test } from "@playwright/test";
import { fixture, type Site, startSite } from "./site";

interface FlowBody {
  current: string;
  stages: { id: string; title: string; phase: string }[];
  transitions: { from: string; to: string }[];
  conditions: { pointer: string; message: string; next: string; result: string; reason?: string }[];
}
interface VersionsBody {
  versions: { version: string; build: { counts: Record<string, number> } | null }[];
}

let site: Site;
test.beforeEach(async () => {
  site = await startSite("lamp");
});
test.afterEach(async () => {
  await site.close();
});

/** The lamp's 0.3.0 tree with a spec.md listed in it, as `/api/files/0.3.0` gives it. */
async function withSpec(): Promise<void> {
  const files = (await fixture("files/0.3.0", "lamp")) as { files: { path: string; size: number }[] };
  site.override("files/0.3.0", {
    body: JSON.stringify({ ...files, files: [...files.files, { path: "spec.md", size: 24 }] }),
  });
}

const lampFlow = async (): Promise<FlowBody> => (await fixture("flow", "lamp")) as FlowBody;

/** Every element of the page whose text, title or accessible label says "blocked", in any case. */
const blockedWords = (page: Page): Promise<string[]> =>
  page.evaluate(() =>
    [...document.querySelectorAll("*")].flatMap((el) =>
      [el.textContent, el.getAttribute("title"), el.getAttribute("aria-label")].some((t) => t && /blocked/i.test(t))
        ? [el.tagName]
        : [],
    ),
  );

test("the band lists each stage under its own phase, and none outside the five", async ({ page }) => {
  const flow = await lampFlow();
  await page.goto(site.url);
  const phases = page.locator("ol.phases > li.phase");
  await expect(phases).toHaveCount(5);
  expect(await phases.evaluateAll((els) => els.map((el) => el.getAttribute("data-phase")))).toEqual([
    "brief",
    "design",
    "develop",
    "issue",
    "make",
  ]);
  const shown = await page
    .locator("li.phase li.phase-stage")
    .evaluateAll((els) =>
      els.map((el) => [el.getAttribute("data-stage"), el.closest("li.phase")?.getAttribute("data-phase")]),
    );
  expect(shown).toEqual(flow.stages.map((s) => [s.id, s.phase]));
  await expect(page.locator("li.phase-stage.is-current")).toHaveAttribute("data-stage", "specify");
  await expect(page.locator('li.phase[data-phase="brief"]')).toHaveAttribute("aria-current", "step");
  await expect(page.locator('li.phase[data-phase="make"] .phase-empty')).toHaveText("No stage");
});

test("the popover lists each unmet condition as flow.condition_unmet with its message and next, and nothing reads blocked", async ({
  page,
}) => {
  const flow = await lampFlow();
  await page.goto(site.url);
  const toggle = page.locator('[data-key="unmet-toggle"]');
  await expect(toggle).toHaveText("2 conditions unmet");
  await expect(page.locator("#unmet-pop")).toBeHidden();
  await toggle.click();
  const lines = page.locator("#unmet-pop li.unmet-line");
  await expect(lines).toHaveCount(2);
  for (const [i, c] of flow.conditions.entries()) {
    const line = lines.nth(i);
    await expect(line).toHaveAttribute("data-code", "flow.condition_unmet");
    await expect(line.locator(".code")).toHaveText("flow.condition_unmet");
    await expect(line.locator(".unmet-message")).toHaveText(c.message);
    await expect(line.locator(".unmet-next-action")).toHaveText(c.next);
    await expect(line.locator(".unmet-result")).toHaveText("Not known");
  }
  expect(await blockedWords(page)).toEqual([]);
  await page.keyboard.press("Escape");
  await expect(page.locator("#unmet-pop")).toBeHidden();
  await expect(toggle).toBeFocused();
});

test("a condition that passes is not counted, and with none unmet the band shows no count", async ({ page }) => {
  const flow = await lampFlow();
  const [first, second] = flow.conditions;
  site.override("flow", {
    body: JSON.stringify({ ...flow, conditions: [{ ...first, result: "pass", reason: undefined }, second] }),
  });
  await page.goto(site.url);
  await expect(page.locator('[data-key="unmet-toggle"]')).toHaveText("1 condition unmet");
  site.override("flow", {
    body: JSON.stringify({
      ...flow,
      conditions: flow.conditions.map(({ reason: _r, ...c }) => ({ ...c, result: "pass" })),
    }),
  });
  await page.reload();
  await expect(page.locator(".stage-title")).toHaveText("Specify");
  await expect(page.locator('[data-key="unmet-toggle"]')).toHaveCount(0);
});

test("the band moves to the stage the flow moved to when the stream tells flow.stage_changed", async ({ page }) => {
  const flow = await lampFlow();
  await page.goto(site.url);
  await expect.poll(() => site.streams()).toBe(1);
  await expect(page.locator("li.phase-stage.is-current")).toHaveAttribute("data-stage", "specify");
  site.override("flow", { body: JSON.stringify({ ...flow, current: "concept", conditions: [] }) });
  site.emit({ type: "flow.stage_changed", from: "specify", to: "concept" });
  // The default expect timeout is 5 s: the band moves within it (M6.1c).
  await expect(page.locator("li.phase-stage.is-current")).toHaveAttribute("data-stage", "concept");
  await expect(page.locator(".stage-title")).toHaveText("Concept");
  await expect(page.locator('li.phase[data-phase="design"]')).toHaveAttribute("aria-current", "step");
  await expect(page.locator('[data-key="unmet-toggle"]')).toHaveCount(0);
});

test("the flow view shows one edge per transition of the shipped flow, the current stage and each unmet condition", async ({
  page,
}) => {
  const flow = await lampFlow();
  await page.goto(site.url);
  await page.locator('[data-key="page:flow"]').click();
  await expect(page.locator("#page")).toBeVisible();
  await expect(page.locator("#main")).toBeHidden();
  const edges = page.locator("li.flow-edge");
  await expect(edges).toHaveCount(flow.transitions.length);
  expect(
    await edges.evaluateAll((els) => els.map((el) => [el.getAttribute("data-from"), el.getAttribute("data-to")])),
  ).toEqual(flow.transitions.map((t) => [t.from, t.to]));
  await expect(page.locator("li.flow-stage")).toHaveCount(13);
  await expect(page.locator("li.flow-stage.is-current")).toHaveAttribute("data-stage", "specify");
  const unmetLines = page.locator("li.flow-unmet-line");
  await expect(unmetLines).toHaveCount(2);
  await expect(unmetLines.locator(".unmet-message")).toHaveText(flow.conditions.map((c) => c.message));
  await expect(page.locator('li.flow-edge[data-transition="2"] li.flow-condition')).toHaveCount(2);
  expect(await blockedWords(page)).toEqual([]);
  expect(new URL(page.url()).searchParams.get("page")).toBe("flow");
  await page.keyboard.press("Escape");
  await expect(page.locator("#main")).toBeVisible();
  await expect(page.locator("#page")).toBeHidden();
  expect(new URL(page.url()).searchParams.get("page")).toBeNull();
});

test("Brief shows spec.md and each requirement with its credit, and only a credited one takes the pass colour", async ({
  page,
}) => {
  await withSpec();
  site.override("files/0.3.0/spec.md", {
    headers: { "content-type": "text/plain" },
    body: "# Lamp arm\n\nA desk lamp.\n",
  });
  await page.goto(`${site.url}?page=brief`);
  await expect(page.locator(".spec-text")).toHaveText("# Lamp arm\n\nA desk lamp.\n");
  const rows = page.locator("tr.requirement");
  await expect(rows).toHaveCount(4);
  expect(
    await rows.evaluateAll((els) =>
      els.map((el) => [el.getAttribute("data-requirement"), el.querySelector(".status")?.textContent]),
    ),
  ).toEqual([
    ["REQ-004", "Waived"],
    ["REQ-007", "Credited"],
    ["REQ-101", "Not credited"],
    ["REQ-102", "Not verified"],
  ]);
  const colours = await rows.evaluateAll((els) => {
    const probe = document.createElement("span");
    probe.style.color = getComputedStyle(document.documentElement).getPropertyValue("--color-pass");
    document.body.append(probe);
    const pass = getComputedStyle(probe).color;
    probe.remove();
    return els.map((el) => {
      const status = el.querySelector(".status");
      return status ? getComputedStyle(status).color === pass : null;
    });
  });
  expect(colours).toEqual([false, true, false, false]);
});

test("Brief says a version holds no spec.md only when its tree doesn't list one", async ({ page }) => {
  // Listed but unreadable: the page says it didn't load, never that there is none.
  await withSpec();
  site.override("files/0.3.0/spec.md", { status: 500, body: "{}" });
  await page.goto(`${site.url}?page=brief`);
  await expect(page.locator(".page-body")).toContainText("Brief didn't load");
  await expect(page.locator(".page-body")).not.toContainText("holds no spec.md");
  await expect(page.locator("tr.requirement")).toHaveCount(0);
  // Not listed: the version holds none.
  const files = (await fixture("files/0.3.0", "lamp")) as { files: { path: string }[] };
  site.override("files/0.3.0", { body: JSON.stringify(files) });
  await page.reload();
  await expect(page.locator(".brief-spec")).toContainText("0.3.0 holds no spec.md");
  await expect(page.locator("tr.requirement")).toHaveCount(4);
});

test("Design shows each decision with its status and approval, and no concept cards", async ({ page }) => {
  await page.goto(site.url);
  await page.locator('[data-key="page:design"]').click();
  const rows = page.locator("tr.decision");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0).locator("td").nth(1)).toHaveText("Proposed");
  await expect(rows.nth(0).locator("td").nth(2)).toHaveText("No approval");
  await expect(rows.nth(1).locator("td").nth(1)).toHaveText("Accepted");
  await expect(rows.nth(1).locator("td").nth(2)).toHaveText("Accepted by owner on 2026-12-20T10:00:00Z");
  await expect(page.locator(".concept, .concepts, img")).toHaveCount(0);
});

test("Develop and verify lists every version with its counts, and a row opens it in the workbench", async ({
  page,
}) => {
  const { versions } = (await fixture("versions", "lamp")) as VersionsBody;
  await page.goto(`${site.url}?page=develop`);
  const rows = page.locator("tr.iteration");
  await expect(rows).toHaveCount(versions.length);
  const shown = await rows.evaluateAll((els) =>
    els.map((el) => [
      el.getAttribute("data-version"),
      [...el.querySelectorAll("td[data-count]")].map((td) => [td.getAttribute("data-count"), Number(td.textContent)]),
    ]),
  );
  expect(shown).toEqual(
    [...versions]
      .reverse()
      .map((v) => [
        v.version,
        ["pass", "fail", "warn", "unknown", "not_applicable"].map((k) => [k, v.build?.counts[k] ?? Number.NaN]),
      ]),
  );
  await page.locator('[data-key="iteration:0.1.0"]').click();
  await expect(page.locator("#main")).toBeVisible();
  await expect.poll(() => new URL(page.url()).searchParams.get("version")).toBe("0.1.0");
  expect(new URL(page.url()).searchParams.get("page")).toBeNull();
});

test("a page's read that answers after another page was asked paints nothing over it", async ({ page }) => {
  await page.goto(site.url);
  const release = site.hold("decisions");
  await page.locator('[data-key="page:design"]').click();
  await expect(page.locator(".page-design")).toHaveAttribute("aria-busy", "true");
  await page.locator('[data-key="page:develop"]').click();
  await expect(page.locator("tr.iteration")).toHaveCount(3);
  const answered = page.waitForResponse((r) => r.url().includes("/api/decisions"));
  release();
  await answered;
  await expect(page.locator(".page-develop")).toHaveCount(1);
  await expect(page.locator("tr.decision")).toHaveCount(0);
  await expect(page.locator(".page-title")).toHaveText("Develop and verify");
});

test("the flow view open when the stream tells flow.stage_changed marks the stage the flow moved to", async ({
  page,
}) => {
  const flow = await lampFlow();
  await page.goto(`${site.url}?page=flow`);
  await expect.poll(() => site.streams()).toBe(1);
  await expect(page.locator("li.flow-stage.is-current")).toHaveAttribute("data-stage", "specify");
  site.override("flow", { body: JSON.stringify({ ...flow, current: "concept", conditions: [] }) });
  site.emit({ type: "flow.stage_changed", from: "specify", to: "concept" });
  await expect(page.locator("li.flow-stage.is-current")).toHaveAttribute("data-stage", "concept");
  await expect(page.locator("li.flow-unmet-line")).toHaveCount(0);
  await expect(page.locator("span.flow-unmet")).toHaveCount(0);
  await expect(page.locator("section.flow-unmet")).toContainText("No condition out of Concept is unmet.");
});
