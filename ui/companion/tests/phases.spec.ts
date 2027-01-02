// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The band's timeline of phases and the conditions out of the current stage, and the phase pages (design-v8.8-m6
// §M6.2, bead bhn-bn3w.9.7), on the lamp: its `/api/flow` is the real body of lamp-fdm at `specify` with its
// requirements.toml emptied (test_companion_fixtures.py compares the two), so it is the shipped flow.

import { readFile } from "node:fs/promises";
import path from "node:path";
import { expect, type Page, test } from "@playwright/test";
import { fixture, root, type Site, startSite } from "./site";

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

test("the band lists each stage under its own phase, and leaves out a phase the flow gives no stage", async ({
  page,
}) => {
  const flow = await lampFlow();
  await page.goto(site.url);
  const phases = page.locator("ol.phases > li.phase");
  // The shipped flow has no Make and test stage, and that phase has no page: it isn't drawn (the owner's rc walkthrough).
  expect(await phases.evaluateAll((els) => els.map((el) => el.getAttribute("data-phase")))).toEqual([
    "brief",
    "design",
    "develop",
    "issue",
  ]);
  const shown = await page
    .locator("li.phase li.phase-stage")
    .evaluateAll((els) =>
      els.map((el) => [el.getAttribute("data-stage"), el.closest("li.phase")?.getAttribute("data-phase")]),
    );
  expect(shown).toEqual(flow.stages.map((s) => [s.id, s.phase]));
  await expect(page.locator("li.phase-stage.is-current")).toHaveAttribute("data-stage", "specify");
  await expect(page.locator('li.phase[data-phase="brief"]')).toHaveAttribute("aria-current", "step");
  await expect(page.locator("ol.phases")).not.toContainText("No stages");
});

test("a phase shows its row of stages only when it holds more than one, in the flows the host serves", async ({
  page,
}) => {
  // The lamp's flow, as the host's GET /api/flow gives it, holds several stages in each phase: each keeps its row.
  const flow = await lampFlow();
  await page.goto(site.url);
  // Each phase the flow gives a stage, with the stages its row shows; a phase shown for its page alone is left out.
  const rows = (f: FlowBody) => async () => {
    const shown = await page
      .locator("li.phase")
      .evaluateAll((els) =>
        els.map((el) => [
          el.getAttribute("data-phase") ?? "",
          [...el.querySelectorAll("li.phase-stage")].map((s) => s.getAttribute("data-stage")),
        ]),
      );
    return shown.filter(([phase]) => f.stages.some((s) => s.phase === phase));
  };
  const grouped = (f: FlowBody): [string, string[]][] =>
    [...new Set(f.stages.map((s) => s.phase))].map((phase) => {
      const ids = f.stages.filter((s) => s.phase === phase).map((s) => s.id);
      return [phase, ids.length > 1 ? ids : []];
    });
  expect(grouped(flow).some(([, ids]) => ids.length > 1)).toBe(true);
  await expect.poll(rows(flow)).toEqual(grouped(flow));
  // The latch's served flow gives each phase one stage, Develop and verify's named as the phase is: no phase shows a
  // row that only repeats it, and the current phase is still marked.
  const single = (await fixture("flow", "latch")) as FlowBody;
  expect(grouped(single).every(([, ids]) => ids.length === 0)).toBe(true);
  site.override("flow", { body: JSON.stringify(single) });
  await page.reload();
  await expect.poll(rows(single)).toEqual(grouped(single));
  await expect(page.locator("ol.phase-stages")).toHaveCount(0);
  const at = single.stages.find((s) => s.id === single.current)?.phase ?? "";
  await expect(page.locator(`li.phase[data-phase="${at}"]`)).toHaveAttribute("aria-current", "step");
});

test("a flow that skips a stage marks only the current one, and no stage done", async ({ page }) => {
  // A custom flow may move from A straight to C (flow/loader.py checks an edge's ends, not that they are next to each
  // other), and the record holds no history of the stages passed: B was never visited and must not read as done.
  const flow = await lampFlow();
  const stages = [
    { ...flow.stages[0], id: "a", title: "Stage A", phase: "brief" },
    { ...flow.stages[0], id: "b", title: "Stage B", phase: "brief" },
    // In one phase, so its row of stages shows: a phase with one stage shows none.
    { ...flow.stages[0], id: "c", title: "Stage C", phase: "brief" },
  ];
  const skipped = {
    ...flow,
    current: "c",
    stages,
    transitions: [{ ...flow.transitions[0], from: "a", to: "c" }],
    conditions: [],
  };
  site.override("flow", { body: JSON.stringify(skipped) });
  await page.goto(site.url);
  const steps = page.locator("ol.phases li.phase-stage");
  await expect(steps).toHaveCount(3);
  expect(await steps.evaluateAll((els) => els.map((el) => el.className))).toEqual([
    "phase-stage",
    "phase-stage",
    "phase-stage is-current",
  ]);
  await expect(page.locator('li.phase-stage[aria-current="step"]')).toHaveAttribute("data-stage", "c");
  // Neither its look nor its words say B is done, to the eye or to a screen reader.
  const b = page.locator('li.phase-stage[data-stage="b"]');
  await expect(b).not.toContainText(/done/i);
  await expect(page.locator("ol.phases")).not.toContainText(/done/i);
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
  // The band draws before the page has finished booting (the model, the timeline, the stream). Reloading then cuts the
  // boot short and, under load, races the new page's own: wait for the boot's last step, the stream, as the stream
  // tests do, and again after the reload.
  await expect(page.locator(".live")).toContainText("Live");
  site.override("flow", {
    body: JSON.stringify({
      ...flow,
      conditions: flow.conditions.map(({ reason: _r, ...c }) => ({ ...c, result: "pass" })),
    }),
  });
  await page.reload();
  await expect(page.locator(".stage-title")).toHaveText("Specify");
  await expect(page.locator(".live")).toContainText("Live");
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

test("the band is one timeline: the phases as groups with their steps inside, no step drawn as a control, and no Flow page", async ({
  page,
}) => {
  // bhn-r6sao, bhn-7xvk5.
  const flow = await lampFlow();
  await page.goto(`${site.url}?page=flow`);
  // The flow view is gone, with its button: a link to it opens the workbench.
  await expect(page.locator('[data-key="page:flow"]')).toHaveCount(0);
  await expect(page.locator("#main")).toBeVisible();
  await expect(page.locator("#page")).toBeHidden();
  // One list of groups, each step inside its phase, in flow order: only specify is marked, as the current stage.
  const steps = page.locator("ol.phases li.phase-stage");
  await expect(steps).toHaveCount(flow.stages.length);
  expect(await steps.evaluateAll((els) => els.map((el) => el.className))).toEqual(
    flow.stages.map((s) => (s.id === "specify" ? "phase-stage is-current" : "phase-stage")),
  );
  // A step does nothing, so it looks like a point on the line: no control inside it, no border, no pointer.
  expect(await steps.evaluateAll((els) => els.filter((el) => el.querySelector("button, a")).length)).toBe(0);
  const looks = await steps.first().evaluate((el) => {
    const cs = getComputedStyle(el);
    return { border: cs.borderTopWidth, cursor: cs.cursor, role: el.getAttribute("role") };
  });
  expect(looks).toEqual({ border: "0px", cursor: "default", role: null });
});

/** Whether the open tooltip is on screen and on top at its middle and near each corner: a box an ancestor clips, or
 * one another element covers, fails, where `toBeVisible` accepts any nonempty box. */
const tipReadable = (page: Page): Promise<boolean> =>
  page.evaluate(() => {
    const tip = document.querySelector<HTMLElement>(".band-top .term.open .tip");
    if (!tip) return false;
    const r = tip.getBoundingClientRect();
    if (r.width < 20 || r.height < 10) return false;
    const points: [number, number][] = [
      [r.left + r.width / 2, r.top + r.height / 2],
      [r.left + 3, r.top + 3],
      [r.right - 3, r.top + 3],
      [r.left + 3, r.bottom - 3],
      [r.right - 3, r.bottom - 3],
    ];
    return points.every(([x, y]) => tip.contains(document.elementFromPoint(x, y)));
  });

test("the Stage term says on hover and on focus what the stage is and what it still needs, where it can be read", async ({
  page,
}) => {
  // bhn-ndvco: the definition opens on hover and names the stage, its phase, what it writes and what is unmet. It
  // opens below the band, outside the stage element, so nothing the band holds may clip it.
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(site.url);
  await page.locator('[data-key="stage"]').hover();
  const tip = page.locator(".band-top .term.open .tip");
  await expect(tip).toBeVisible();
  await expect.poll(() => tipReadable(page)).toBe(true);
  await expect(tip).toContainText("Specify, in Brief");
  await expect(tip).toContainText(
    "The flow declares these outputs for this stage: requirements.toml, interfaces.toml.",
  );
  await expect(tip).toContainText("2 conditions for moving on are unmet");
  // The unmet count is a disclosure, not a question mark that promises a tooltip.
  await expect(page.locator('[data-key="unmet-toggle"] .icon-circle-help')).toHaveCount(0);
  // From the keyboard: the pointer leaves, focus comes to the term, and the same tooltip opens readable.
  await page.mouse.move(700, 600);
  await expect(tip).toBeHidden();
  await page.locator('[data-key="stage"]').focus();
  await expect(tip).toBeVisible();
  await expect.poll(() => tipReadable(page)).toBe(true);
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

test("Design shows the status each decision reads as, and names an approver only for an approval that binds", async ({
  page,
}) => {
  await page.goto(site.url);
  await page.locator('[data-key="page:design"]').click();
  const rows = page.locator("tr.decision");
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0).locator("td").nth(1)).toHaveText("Proposed");
  await expect(rows.nth(0).locator("td").nth(2)).toHaveText("No approval");
  // The positive control: DR-002's approval names its file's digest, so it reads as accepted.
  await expect(rows.nth(1).locator("td").nth(1)).toHaveText("Accepted");
  await expect(rows.nth(1).locator("td").nth(2)).toHaveText("Accepted by owner on 2026-12-20T10:00:00Z");
  // DR-003's file carries a copy of DR-002's approval block: it doesn't bind DR-003, so the server reads it as
  // proposed, and the page names nobody as having approved it.
  await expect(rows.nth(2)).toHaveAttribute("data-status", "proposed");
  await expect(rows.nth(2).locator("td").nth(1)).toHaveText("Proposed");
  await expect(rows.nth(2).locator("td").nth(2)).toHaveAttribute("data-approval", "stale");
  await expect(rows.nth(2).locator("td").nth(2)).toHaveText(
    "Approval does not match this decision, so it reads as proposed",
  );
  await expect(rows.nth(2)).not.toContainText("owner");
  await expect(page.locator("tr.decision td", { hasText: /^Accepted$/ })).toHaveCount(1);
  await expect(page.locator("tr.decision", { hasText: "Accepted by owner" })).toHaveCount(1);
  await expect(page.locator("tr.decision", { hasText: "Accepted by owner" })).toHaveAttribute(
    "data-decision",
    "DR-002",
  );
});

test("a page whose read fails says so in the band, never Live, while the stream is open", async ({ page }) => {
  site.override("decisions?version=0.3.0", { body: JSON.stringify({ version: "0.3.0", decisions: "none" }) });
  await page.goto(site.url);
  await expect.poll(() => site.streams()).toBe(1);
  await expect(page.locator(".live > span:not(.live-dot)").first()).toHaveText("Live");
  await page.locator('[data-key="page:design"]').click();
  await expect(page.locator(".page-body .state-error")).toContainText("Design didn't load");
  await expect(page.locator(".live")).toContainText("Design didn't load");
  await expect(page.locator(".live .live-open")).toHaveCount(0);
  await expect(page.locator(".live")).not.toContainText(/^Live$/);
  await expect(page.getByText("Live", { exact: true })).toHaveCount(0);
  // Back on the workbench, the failed read is no longer the band's.
  await page.keyboard.press("Escape");
  await expect(page.locator(".live .live-open")).toHaveCount(1);
});

/** Make the next read of the record fail: a `/api/versions` body that breaks its contract, then a resync. */
async function failRefresh(): Promise<void> {
  const versions = (await fixture("versions", "lamp")) as { versions: Record<string, unknown>[] };
  site.override("versions", {
    body: JSON.stringify({ ...versions, versions: versions.versions.map((v) => ({ ...v, version: "not a version" })) }),
  });
  site.emit({ type: "resync" });
}

test("a Brief read a failed refresh made out of date never paints a credited row", async ({ page }) => {
  await page.goto(site.url);
  await expect.poll(() => site.streams()).toBe(1);
  const release = site.hold("requirements");
  await page.locator('[data-key="page:brief"]').click();
  await expect(page.locator(".page-brief")).toHaveAttribute("aria-busy", "true");
  await page.evaluate(() => {
    const host = document.getElementById("page");
    if (!host) throw new Error("no page");
    Object.assign(window, { creditedSeen: false });
    new MutationObserver(() => {
      if (host.querySelector('[data-credit="credited"]')) Object.assign(window, { creditedSeen: true });
    }).observe(host, { subtree: true, childList: true });
  });
  await failRefresh();
  await expect(page.locator(".live")).toContainText("Record out of date");
  await expect(page.locator(".page-body .state-error")).toContainText("The record didn't load");
  const answered = page.waitForResponse((r) => r.url().includes("/api/requirements"));
  release();
  await (await answered).finished();
  // Let the page parse the body and run what follows it: a draw that would paint has done so by then.
  await page.evaluate(() => new Promise((done) => setTimeout(done, 300)));
  expect(await page.evaluate(() => (window as unknown as { creditedSeen: boolean }).creditedSeen)).toBe(false);
  await expect(page.locator("tr.requirement")).toHaveCount(0);
  await expect(page.locator(".live")).toContainText("Record out of date");
});

test("Develop and verify shows no tally as current once a refresh fails, or while the feed is degraded", async ({
  page,
}) => {
  await page.goto(`${site.url}?page=develop`);
  await expect.poll(() => site.streams()).toBe(1);
  await expect(page.locator("td[data-count]")).toHaveCount(15);
  site.emit({ type: "feed.degraded" });
  await expect(page.locator(".live")).toContainText("Live updates unavailable");
  await expect(page.locator("tr.iteration")).toHaveCount(3);
  await expect(page.locator("td[data-count]")).toHaveCount(0);
  await expect(page.locator("td.tally-unconfirmed")).toHaveCount(3);
  site.emit({ type: "resync" });
  await expect(page.locator("td[data-count]")).toHaveCount(15);
  await failRefresh();
  await expect(page.locator(".live")).toContainText("Record out of date");
  await expect(page.locator("td[data-count]")).toHaveCount(0);
  await expect(page.locator(".page-body .state-error")).toContainText("The record didn't load");
});

test("Brief credits no requirement whose evidence is of another build than the version's kept build", async ({
  page,
}) => {
  // The version label agrees and the build doesn't: 0.3.0 was built again as B, and the requirements are of A.
  const versions = (await fixture("versions", "lamp")) as VersionsBody & { versions: { build: object | null }[] };
  const rebuilt = versions.versions.map((v) =>
    v.version === "0.3.0" && v.build ? { ...v, build: { ...v.build, build_commit: "b".repeat(40) } } : v,
  );
  site.override("versions", { body: JSON.stringify({ ...versions, versions: rebuilt }) });
  await page.goto(`${site.url}?page=brief`);
  await expect(page.locator("tr.requirement")).toHaveCount(4);
  await expect(page.locator(".credit-note")).toContainText("another build than 0.3.0's kept build");
  await expect.poll(() => site.streams()).toBe(1);
  await expect(page.locator('tr.requirement[data-credit="unconfirmed"]')).toHaveCount(4);
  await expect(page.locator("tr.requirement .status", { hasText: /Credited|Waived|Not credited/ })).toHaveCount(0);
  // Once the two agree, the credit shows.
  site.override("versions", { body: JSON.stringify(versions) });
  site.emit({ type: "resync" });
  await expect(page.locator('tr.requirement[data-credit="credited"]')).toHaveCount(1);
  await expect(page.locator(".credit-note")).toHaveCount(0);
  // While the feed is degraded, no credit is shown as current either.
  site.emit({ type: "feed.degraded" });
  await expect(page.locator(".credit-note")).toContainText("Live updates are unavailable");
  await expect(page.locator('tr.requirement[data-credit="unconfirmed"]')).toHaveCount(4);
});

type Requirements = { build_commit: string | null; requirements: Record<string, unknown>[] };

/** The requirements of a version with no kept build, as the contract has them: no pair has a result, and every outcome
 * is unknown. */
function unbuilt(body: Requirements): Requirements {
  return {
    ...body,
    build_commit: null,
    requirements: body.requirements.map((r) => ({
      ...r,
      pairs: (r.pairs as object[]).map((p) => ({ ...p, result: null })),
      outcome: { credit: "unknown", reason: "serve.not_built", message: `${r.id as string} has no kept build` },
    })),
  };
}

test("Brief says the two reads disagree, not that there is no kept build, when only one names a build", async ({
  page,
}) => {
  const versions = (await fixture("versions", "lamp")) as VersionsBody & { versions: { build: object | null }[] };
  const requirements = (await fixture("requirements", "lamp")) as Requirements;
  // The versions list names a kept build for 0.3.0, and the requirements say it has none.
  site.override("requirements?version=0.3.0", { body: JSON.stringify(unbuilt(requirements)) });
  await page.goto(`${site.url}?page=brief`);
  await expect(page.locator(".credit-note")).toContainText("disagree on whether 0.3.0 has a kept build");
  await expect(page.locator(".brief-requirements")).not.toContainText("has no kept build");
  await expect(page.locator(".brief-requirements")).not.toContainText("another build than");
  await expect(page.locator('tr.requirement[data-credit="unconfirmed"]')).toHaveCount(4);
  await expect.poll(() => site.streams()).toBe(1);
  // The reverse: the requirements name a build, and the versions list says 0.3.0 has none.
  site.override("requirements?version=0.3.0", { body: JSON.stringify(requirements) });
  const bare = versions.versions.map((v) => (v.version === "0.3.0" ? { ...v, build: null } : v));
  site.override("versions", { body: JSON.stringify({ ...versions, versions: bare }) });
  site.emit({ type: "resync" });
  await expect(page.locator(".credit-note")).toContainText("disagree on whether 0.3.0 has a kept build");
  await expect(page.locator(".brief-requirements")).not.toContainText("has no kept build");
  // Both reads agree on none: the version has no kept build.
  site.override("requirements?version=0.3.0", { body: JSON.stringify(unbuilt(requirements)) });
  site.emit({ type: "resync" });
  await expect(page.locator(".brief-requirements")).toContainText("0.3.0 has no kept build");
  await expect(page.locator(".credit-note")).toHaveCount(0);
});

test("a flow read that lacks a condition's evaluation, or whose stage isn't in the flow, is never a clean status", async ({
  page,
}) => {
  const flow = await lampFlow();
  const tip = page.locator(".band-top .term.open .tip");
  // The two evaluations out of specify are gone while its transition still holds both conditions.
  site.override("flow", { body: JSON.stringify({ ...flow, conditions: [] }) });
  await page.goto(site.url);
  await expect(page.locator(".unmet-unknown")).toContainText("Conditions not known");
  await page.locator('[data-key="stage"]').hover();
  await expect(tip).toContainText("Which conditions are unmet isn't known");
  await expect(tip).not.toContainText("is met");
  // One of the two: what is listed is unmet, and the rest is still not known.
  site.override("flow", { body: JSON.stringify({ ...flow, conditions: flow.conditions.slice(0, 1) }) });
  await page.reload();
  await expect(page.locator(".unmet-unknown")).toContainText("Conditions not known");
  // A stage the project names that the flow doesn't hold, as the producer gives it: no conditions. The band says
  // no stage is set, never a blank or a made-up one, and no step is current (bhn-j7bc7).
  site.override("flow", { body: JSON.stringify({ ...flow, current: "sketch", conditions: [] }) });
  await page.reload();
  await expect(page.locator(".unmet-unknown")).toContainText("Conditions not known");
  await expect(page.locator(".band-top .stage-title")).toHaveText("None set");
  await expect(page.locator("li.phase-stage.is-current")).toHaveCount(0);
  await expect(page.locator('[data-key="unmet-toggle"]')).toHaveCount(0);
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

test("a page's read that answers after another page was asked moves no focus and changes nothing", async ({ page }) => {
  await page.goto(site.url);
  const release = site.hold("decisions");
  await page.locator('[data-key="page:design"]').click();
  await expect(page.locator(".page-design")).toHaveAttribute("aria-busy", "true");
  // Keep Design's body, which the next page replaces, to see whether its late read still writes to it.
  await page.evaluate(() => {
    const old = document.querySelector(".page-design");
    if (!old) throw new Error("no Design body");
    Object.assign(window, { oldWrites: 0 });
    new MutationObserver((records) => {
      const w = window as unknown as { oldWrites: number };
      w.oldWrites += records.length;
    }).observe(old, { subtree: true, childList: true, attributes: true });
  });
  await page.locator('[data-key="page:develop"]').click();
  await expect(page.locator("tr.iteration")).toHaveCount(3);
  const button = page.locator('[data-key="iteration:0.2.0"]');
  await button.focus();
  const answered = page.waitForResponse((r) => r.url().includes("/api/decisions"));
  release();
  await (await answered).finished();
  await page.evaluate(() => new Promise((done) => setTimeout(done, 300)));
  await expect(button).toBeFocused();
  expect(await page.evaluate(() => (window as unknown as { oldWrites: number }).oldWrites)).toBe(0);
  await expect(page.locator(".page-develop")).toHaveCount(1);
  await expect(page.locator("tr.decision")).toHaveCount(0);
  await expect(page.locator(".page-title")).toHaveText("Develop and verify");
});
test("the record loads at a stage whose conditions have no reason: the host leaves reason out, never null (bhn-6fq7v)", async ({
  page,
}) => {
  // The real body of lamp-fdm at `specify` with its requirements as they are: both conditions pass and carry no
  // reason (test_companion_fixtures.py compares the file with a fresh capture). The page's validator takes a reason
  // that is a string or absent, so a null there blanked the whole record.
  const flow = JSON.parse(await readFile(path.join(root, "tests/flow-met.json"), "utf8")) as FlowBody;
  site.override("flow", { body: JSON.stringify(flow) });
  await page.goto(site.url);

  await expect(page.locator(".step")).toHaveCount(3);
  await expect(page.locator(".stage-title")).not.toBeEmpty();
  await expect(page.locator("#panel-body")).not.toContainText("didn't load");
  await expect(page.locator("body")).not.toContainText("didn't load");
});
