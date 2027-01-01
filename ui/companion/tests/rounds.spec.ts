// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The explorations on the Design page (bead bhn-bn3w.9.30, M6.10d), on the lamp: a strip of each exploration's rounds,
// the open round with its concepts, and on a phone the concepts as a list. EX-001's round 1 feeds no decision and its
// round 2 feeds DR-001, proposed; EX-002's round 1 feeds DR-002, accepted by an approval that binds, and its round 2
// feeds DR-003, whose copied approval doesn't bind it (fixtures/lamp, checked against the route's rules by
// test_companion_fixtures.py). The bodies are read through the page's own validators, so a body that breaks its contract
// is an error here as on the real server.

import { expect, type Page, test } from "@playwright/test";
import { axeViolations, lowContrastMarks, settled, sideways, smallTargets, tabWalk } from "./a11y";
import { fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeEach(async () => {
  site = await startSite("lamp");
});
test.afterEach(async () => {
  await site.close();
});

const design = async (page: Page, query = ""): Promise<void> => {
  await page.goto(`${site.url}?page=design${query}`);
  await settled(page);
};
const section = (page: Page, id: string) => page.locator(`section.exploration[data-exploration="${id}"]`);
const tabOf = (page: Page, id: string, round: number) => section(page, id).getByRole("tab", { name: `Round ${round}` });
const concept = (page: Page, id: string, key: string) => section(page, id).locator(`.concept[data-concept="${key}"]`);

test("Design lists each exploration of the newest version with a tab for each round, the newest round open", async ({
  page,
}) => {
  const requests = site.requests.length;
  await design(page);
  await expect(page.locator("#ex-title")).toHaveText("Explorations · 2");
  await expect(section(page, "EX-001").getByRole("tab")).toHaveText(["Round 1 2026-12-18", "Round 2 2026-12-21"]);
  await expect(section(page, "EX-002").getByRole("tab")).toHaveText(["Round 1 2026-12-19", "Round 2 2026-12-21"]);
  await expect(tabOf(page, "EX-001", 2)).toHaveAttribute("aria-selected", "true");
  await expect(tabOf(page, "EX-001", 1)).toHaveAttribute("aria-selected", "false");
  await expect(section(page, "EX-001").getByRole("tabpanel")).toContainText("Round 2 · Hinge detail");
  expect(site.requests.slice(requests)).toEqual(
    expect.arrayContaining([
      "/api/explorations?version=0.3.0",
      "/api/explorations/EX-001?version=0.3.0",
      "/api/explorations/EX-002?version=0.3.0",
    ]),
  );
});

test("a round of an accepted decision shows each concept's fate and reason, merged into its target by name", async ({
  page,
}) => {
  await design(page);
  await tabOf(page, "EX-002", 1).click();
  await expect(section(page, "EX-002").locator(".round-meta")).toHaveText("2026-12-19 · Feeds DR-002 · Accepted");
  await expect(concept(page, "EX-002", "weighted").locator(".fate")).toHaveText("Chosen");
  await expect(concept(page, "EX-002", "weighted")).toContainText("Steel washers in the base resist tipping");
  await expect(concept(page, "EX-002", "flat").locator(".fate")).toHaveText("Dropped");
  await expect(concept(page, "EX-002", "ring").locator(".fate")).toHaveText("Merged into Weighted round base");
  await expect(section(page, "EX-002").locator(".fates-hidden")).toHaveCount(0);
});

test("a round of a proposed decision shows no fate and none of the file's reasons, and says why", async ({ page }) => {
  await design(page);
  const hint = "No concept has a fate yet: DR-001 is not accepted or rejected.";
  await expect(section(page, "EX-001").locator(".fates-hidden")).toHaveText(hint);
  await expect(section(page, "EX-001").locator(".fate")).toHaveCount(0);
  await expect(section(page, "EX-001")).not.toContainText("Stiff enough with a 1.2 mm web");
  await expect(section(page, "EX-001")).not.toContainText("Needs a bought part");
  await expect(section(page, "EX-001").locator(".round-meta")).toHaveText("2026-12-21 · Feeds DR-001 · Proposed");
});

test("a decision whose approval doesn't bind its file shows no fate, never an approval's", async ({ page }) => {
  await design(page);
  await expect(section(page, "EX-002").getByRole("tab", { name: "Round 2" })).toHaveAttribute("aria-selected", "true");
  await expect(section(page, "EX-002").locator(".round-meta")).toHaveText("2026-12-21 · Feeds DR-003 · Proposed");
  await expect(section(page, "EX-002").locator(".fate")).toHaveCount(0);
  await expect(section(page, "EX-002")).not.toContainText("Soft and quiet");
  await expect(section(page, "EX-002")).not.toContainText("owner");
});

test("a round that feeds no decision shows no fate and says so", async ({ page }) => {
  await design(page);
  await tabOf(page, "EX-001", 1).click();
  await expect(section(page, "EX-001").locator(".round-meta")).toHaveText("2026-12-18 · Feeds no decision");
  await expect(section(page, "EX-001").locator(".fates-hidden")).toHaveText(
    "No concept has a fate yet: the round feeds no decision that is accepted or rejected.",
  );
  await expect(section(page, "EX-001").locator(".fate")).toHaveCount(0);
});

test("a concept's score is its total, a gap in its scores is Not scored and never a 0, and a round's summary shows", async ({
  page,
}) => {
  await design(page);
  await tabOf(page, "EX-001", 1).click();
  await expect(section(page, "EX-001")).toContainText("Three ways to let the head tilt");
  await expect(concept(page, "EX-001", "living-hinge").locator(".concept-score")).toHaveText("Score 77");
  await expect(concept(page, "EX-001", "pin-hinge").locator(".concept-score")).toHaveText("Score 73");
  const gap = concept(page, "EX-001", "snap-ball");
  await expect(gap.locator(".concept-score")).toHaveText("Not scored: 2 of 3 criteria");
  await gap.locator("summary").click();
  await expect(gap.locator('dd[data-mark="stiffness"]')).toHaveText("2 of 5");
  await expect(gap.locator('dd[data-mark="look"]')).toHaveText("Not scored");
  await expect(gap.locator("summary")).toHaveText("Score breakdown, 3 criteria");
  // The exploration's own scale is the denominator.
  await tabOf(page, "EX-002", 1).click();
  await concept(page, "EX-002", "weighted").locator("summary").click();
  await expect(concept(page, "EX-002", "weighted").locator('dd[data-mark="tip"]')).toHaveText("9 of 10");
});

test("a sketch is the image of the file route, and a concept with none says so", async ({ page }) => {
  await design(page);
  await tabOf(page, "EX-001", 1).click();
  const img = concept(page, "EX-001", "living-hinge").locator("img");
  await expect(img).toHaveAttribute(
    "src",
    /^http:\/\/127\.0\.0\.1:\d+\/api\/files\/0\.3\.0\/explorations\/EX-001-head-hinge\/sketches\/living-hinge\.png$/,
  );
  await expect(img).toHaveAttribute("alt", "Sketch of Printed living hinge");
  await expect.poll(() => img.evaluate((el) => (el as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
  await expect(concept(page, "EX-001", "snap-ball").locator(".concept-sketch")).toHaveText("No sketch");
  await expect(concept(page, "EX-001", "snap-ball").locator("img")).toHaveCount(0);
});

test("the arrow keys, Home and End move between rounds and open the round they land on, with one tab stop", async ({
  page,
}) => {
  await design(page);
  const ex = section(page, "EX-001");
  await expect(ex.locator('[role="tab"][tabindex="0"]')).toHaveCount(1);
  await tabOf(page, "EX-001", 2).focus();
  await page.keyboard.press("ArrowLeft");
  await expect(tabOf(page, "EX-001", 1)).toBeFocused();
  await expect(tabOf(page, "EX-001", 1)).toHaveAttribute("aria-selected", "true");
  await expect(ex.getByRole("tabpanel")).toContainText("Round 1 · First sketches");
  await expect(ex.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", "round-tab-EX-001-1");
  // Past the first round wraps to the last.
  await page.keyboard.press("ArrowLeft");
  await expect(tabOf(page, "EX-001", 2)).toBeFocused();
  await page.keyboard.press("Home");
  await expect(tabOf(page, "EX-001", 1)).toBeFocused();
  await page.keyboard.press("End");
  await expect(tabOf(page, "EX-001", 2)).toBeFocused();
  await expect(ex.getByRole("tabpanel")).toContainText("Round 2 · Hinge detail");
  // The strip is one stop: Tab leaves it, and the other exploration's strip is the next one reached.
  await expect(ex.locator('[role="tab"][tabindex="0"]')).toHaveCount(1);
  // Moving in one exploration leaves the other's open round alone.
  await expect(tabOf(page, "EX-002", 2)).toHaveAttribute("aria-selected", "true");
});

test("a chosen concept of a rejected decision reads as a recommendation, not a choice", async ({ page }) => {
  const body = (await fixture("explorations/EX-002", "lamp")) as {
    rounds: { decision_status: string; concepts: { fate: string | null }[] }[];
  };
  const round = body.rounds[0];
  if (!round) throw new Error("no round");
  round.decision_status = "rejected";
  // What the route gives under a rejected decision: the other fates shown, `chosen` none.
  const chosen = round.concepts[0];
  if (chosen) chosen.fate = null;
  site.override("explorations/EX-002?version=0.3.0", { body: JSON.stringify(body) });
  await design(page);
  await tabOf(page, "EX-002", 1).click();
  await expect(concept(page, "EX-002", "weighted").locator(".fate")).toHaveText(
    "Recommended, not chosen: the decision was rejected",
  );
  await expect(concept(page, "EX-002", "weighted").locator(".fate")).toHaveAttribute("data-fate", "recommended");
  await expect(concept(page, "EX-002", "flat").locator(".fate")).toHaveText("Dropped");
});

test("a version with no exploration says so", async ({ page }) => {
  site.override("explorations?version=0.3.0", { body: JSON.stringify({ version: "0.3.0", explorations: [] }) });
  await design(page);
  await expect(page.locator("#ex-title")).toHaveText("Explorations · 0");
  await expect(page.locator(".design-explorations")).toContainText("0.3.0 holds no exploration");
  await expect(page.locator("tr.decision")).toHaveCount(3);
});

test("past eight explorations the page reads eight and says how many it shows", async ({ page }) => {
  const list = (await fixture("explorations", "lamp")) as { explorations: { id: string }[] };
  const one = list.explorations[0];
  if (!one) throw new Error("no exploration");
  const many = Array.from({ length: 9 }, (_, i) => ({ ...one, id: `EX-${String(i + 1).padStart(3, "0")}` }));
  site.override("explorations?version=0.3.0", { body: JSON.stringify({ ...list, explorations: many }) });
  for (const e of many) {
    const body = (await fixture("explorations/EX-001", "lamp")) as { exploration: { id: string } };
    body.exploration = { ...body.exploration, id: e.id };
    site.override(`explorations/${e.id}?version=0.3.0`, { body: JSON.stringify(body) });
  }
  const before = site.requests.length;
  await design(page);
  await expect(page.locator("#ex-title")).toHaveText("Explorations · 9");
  await expect(page.locator(".design-explorations > p.muted")).toHaveText("Showing 8 of 9 explorations.");
  await expect(page.locator("section.exploration")).toHaveCount(8);
  const reads = site.requests.slice(before).filter((r) => r.startsWith("/api/explorations/"));
  expect(new Set(reads).size).toBe(8);
  expect(reads).not.toContain("/api/explorations/EX-009?version=0.3.0");
  for (const e of many) site.override(`explorations/${e.id}?version=0.3.0`, { status: 404 });
  site.override("explorations/EX-001?version=0.3.0", {
    body: JSON.stringify(await fixture("explorations/EX-001", "lamp")),
  });
});

/** Make a read of the explorations fail, as `what` says, and check the page says so and the band is never Live. */
async function failsWith(page: Page, route: string, body: unknown): Promise<void> {
  site.override(route, { body: JSON.stringify(body) });
  await page.goto(`${site.url}?page=design`);
  await expect(page.locator(".page-body .state-error")).toContainText("Design didn't load");
  await expect(page.locator(".live")).toContainText("Design didn't load");
  await expect(page.getByText("Live", { exact: true })).toHaveCount(0);
  await expect(page.locator(".exploration")).toHaveCount(0);
}

test.describe("a read that fails or can't be trusted is an error, never an empty or a partial Design page", () => {
  test("the list breaks its contract", async ({ page }) => {
    await failsWith(page, "explorations?version=0.3.0", { version: "0.3.0", explorations: "none" });
  });

  test("the list is about another version", async ({ page }) => {
    const list = (await fixture("explorations", "lamp")) as object;
    await failsWith(page, "explorations?version=0.3.0", { ...list, version: "0.2.0" });
  });

  test("an exploration is the other one's body", async ({ page }) => {
    await failsWith(page, "explorations/EX-001?version=0.3.0", await fixture("explorations/EX-002", "lamp"));
  });

  test("a round's served concepts are not the file's", async ({ page }) => {
    const body = (await fixture("explorations/EX-001", "lamp")) as { rounds: { concepts: unknown[] }[] };
    body.rounds[0]?.concepts.reverse();
    await failsWith(page, "explorations/EX-001?version=0.3.0", body);
  });

  test("a round file renamed to another number and not edited is not the newest round", async ({ page }) => {
    const body = (await fixture("explorations/EX-001", "lamp")) as { rounds: { path: string }[] };
    const last = body.rounds.at(-1);
    if (!last) throw new Error("no round");
    last.path = last.path.replace("round-02.toml", "round-03.toml");
    await failsWith(page, "explorations/EX-001?version=0.3.0", body);
  });

  test("an exploration counts more rounds than it serves", async ({ page }) => {
    const body = (await fixture("explorations/EX-001", "lamp")) as { exploration: { rounds: number } };
    body.exploration.rounds = 3;
    await failsWith(page, "explorations/EX-001?version=0.3.0", body);
  });
});

// The check colours are the checks': pass, fail, warn, waived and no-data. A fate, a round tab and a score are none of
// them, in either theme, so the colour of a concept's card never reads as a check's result.
for (const theme of ["light", "dark"] as const) {
  test(`no fate, tab or score is drawn in a check colour or carries a check's status: ${theme}`, async ({ page }) => {
    await design(page, `&theme=${theme}`);
    await tabOf(page, "EX-002", 1).click();
    const found = await page.evaluate(() => {
      const probe = document.createElement("span");
      document.body.append(probe);
      const checkColours = ["--color-pass", "--color-fail", "--color-warn", "--color-waived", "--color-nodata"].map(
        (name) => {
          probe.style.color = `var(${name})`;
          return getComputedStyle(probe).color;
        },
      );
      probe.remove();
      const bad: string[] = [];
      const scope = document.querySelectorAll(".design-explorations, .design-explorations *");
      for (const el of scope) {
        const style = getComputedStyle(el);
        for (const prop of ["color", "borderTopColor", "backgroundColor", "outlineColor"] as const) {
          const value = style[prop];
          if (el.matches(".muted, .muted *") && prop === "color") continue;
          if (checkColours.includes(value))
            bad.push(`${el.tagName.toLowerCase()}.${[...el.classList].join(".")} ${prop}`);
        }
        if (el.matches('[class*="status-"], .status')) bad.push(`${el.tagName.toLowerCase()} is a status`);
      }
      return { bad, fates: document.querySelectorAll(".fate").length, checkColours: new Set(checkColours).size };
    });
    expect(found.fates).toBe(3);
    expect(found.checkColours).toBeGreaterThan(1);
    expect(found.bad).toEqual([]);
  });
}

const WIDTHS = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 768, height: 1024 },
  { width: 375, height: 812 },
] as const;

for (const size of WIDTHS) {
  for (const theme of ["light", "dark"] as const) {
    test(`Design with every round open reads at ${size.width} px, ${theme}: no sideways scroll, AA contrast, 3:1 marks, reachable keys`, async ({
      page,
    }) => {
      test.setTimeout(120_000);
      await page.setViewportSize(size);
      const found: Record<string, unknown> = {};
      for (const [id, round] of [
        ["EX-001", 1],
        ["EX-001", 2],
        ["EX-002", 1],
        ["EX-002", 2],
      ] as const) {
        await design(page, `&theme=${theme}`);
        // By the keyboard, so the focus ring the walk looks for is the one a keyboard user gets: a script's focus after a
        // pointer is not a focus-visible one.
        await tabOf(page, id, 1).focus();
        await page.keyboard.press(round === 1 ? "Home" : "End");
        await expect(tabOf(page, id, round)).toHaveAttribute("aria-selected", "true");
        // Each concept's breakdown open, so what is under it is measured too.
        for (const summary of await section(page, id).locator("summary").all()) {
          await summary.focus();
          await page.keyboard.press("Enter");
        }
        const probes = {
          sideways: await sideways(page),
          targets: await smallTargets(page),
          axe: await axeViolations(page),
          marks: await lowContrastMarks(page),
        };
        const walk = await tabWalk(page);
        const wrong = walk.stops.filter((s, i) => walk.reached[i] !== s);
        const broken = { ...probes, keys: wrong, noRing: walk.noRing };
        for (const [name, list] of Object.entries(broken))
          if (list.length) found[`${id} round ${round} ${name}`] = list;
      }
      expect(found).toEqual({});
    });
  }
}

test("on a wide screen the concepts of a round are cards side by side, with the sketch above the label", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await design(page);
  await tabOf(page, "EX-002", 1).click();
  const boxes = await section(page, "EX-002")
    .locator(".concept")
    .evaluateAll((els) =>
      els.map((el) => {
        const r = el.getBoundingClientRect();
        const sketch = el.querySelector(".concept-sketch")?.getBoundingClientRect();
        const label = el.querySelector(".concept-label")?.getBoundingClientRect();
        return { left: r.left, top: r.top, sketchAbove: (sketch?.bottom ?? 1e9) <= (label?.top ?? 0) };
      }),
    );
  expect(boxes).toHaveLength(3);
  expect(boxes[1]?.top).toBe(boxes[0]?.top);
  expect(boxes[1]?.left).toBeGreaterThan(boxes[0]?.left ?? 1e9);
  expect(boxes.every((b) => b.sketchAbove)).toBe(true);
});

test("on a wide screen six concepts, the most a round keeps open, read as three columns of two rows", async ({
  page,
}) => {
  // EX-002's round 1 with three more dropped concepts, copies of its `flat` one under ids of their own.
  const body = (await fixture("explorations/EX-002", "lamp")) as {
    rounds: { round: { concepts: { id: string; label: string }[] }; concepts: { id: string }[] }[];
  };
  const first = body.rounds[0];
  if (!first) throw new Error("no round");
  const at = first.concepts.findIndex((each) => each.id === "flat");
  for (const n of [2, 3, 4]) {
    first.round.concepts.push({ ...first.round.concepts[at]!, id: `flat-${n}`, label: `Flat base ${n}` });
    first.concepts.push({ ...first.concepts[at]!, id: `flat-${n}` });
  }
  // The page the server ships, not a build of the source: a stale bundle would pass a test that builds its own.
  const shipped = await startSite("lamp", true);
  try {
    shipped.override("explorations/EX-002?version=0.3.0", { body: JSON.stringify(body) });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${shipped.url}?page=design`);
    await settled(page);
    await tabOf(page, "EX-002", 1).click();
    await expectSixInTwoRows(page);
  } finally {
    await shipped.close();
  }
});

async function expectSixInTwoRows(page: Page): Promise<void> {
  const boxes = await section(page, "EX-002")
    .locator(".concept")
    .evaluateAll((els) =>
      els.map((el) => ({ left: Math.round(el.getBoundingClientRect().left), top: el.getBoundingClientRect().top })),
    );
  expect(boxes).toHaveLength(6);
  const rows = [...new Set(boxes.map((b) => b.top))];
  expect(rows).toHaveLength(2);
  expect(rows.map((top) => boxes.filter((b) => b.top === top).length)).toEqual([3, 3]);
  expect(new Set(boxes.map((b) => b.left)).size).toBe(3);
  expect(await sideways(page)).toEqual([]);
}

test("on a phone the concepts of a round are a list, a small sketch beside the label and the score at the end", async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await design(page);
  await tabOf(page, "EX-002", 1).click();
  const rows = await section(page, "EX-002")
    .locator(".concept")
    .evaluateAll((els) =>
      els.map((el) => {
        const r = el.getBoundingClientRect();
        const sketch = el.querySelector(".concept-sketch")?.getBoundingClientRect();
        const label = el.querySelector(".concept-label")?.getBoundingClientRect();
        const score = el.querySelector(".concept-score")?.getBoundingClientRect();
        return {
          top: r.top,
          left: r.left,
          sketchWidth: sketch?.width ?? 0,
          sketchBesideLabel: (sketch?.right ?? 1e9) <= (label?.left ?? 0),
          // Beside the label: right of it and on its line, not beneath it; at the end: flush with the row's trailing edge.
          scoreBesideLabel:
            !!score && !!label && score.left >= label.right - 1 && score.top < label.bottom && score.bottom > label.top,
          scoreAtEnd: !!score && Math.abs(score.right - r.right) <= 1,
        };
      }),
    );
  expect(rows).toHaveLength(3);
  // One column: each row under the one before, all from the same left edge.
  expect(rows[1]?.top).toBeGreaterThan(rows[0]?.top ?? 1e9);
  expect(new Set(rows.map((r) => r.left)).size).toBe(1);
  expect(rows.every((r) => r.sketchWidth <= 80 && r.sketchBesideLabel)).toBe(true);
  expect(rows.map((r) => [r.scoreBesideLabel, r.scoreAtEnd])).toEqual([
    [true, true],
    [true, true],
    [true, true],
  ]);
});

test("a criterion named constructor with no score is Not scored, not the object's inherited constructor", async ({
  page,
}) => {
  const body = (await fixture("explorations/EX-001", "lamp")) as {
    rounds: {
      round: { criteria: { id: string; label: string; weight: number }[]; concepts: { id: string; scores: object }[] };
      concepts: { id: string; total: object; incomplete: boolean }[];
    }[];
  };
  const first = body.rounds[0];
  const file = first?.round.concepts[0];
  const served = first?.concepts[0];
  if (!first || !file || !served) throw new Error("no concept");
  first.round.criteria = [
    { id: "print", label: "Printable", weight: 1 },
    { id: "constructor", label: "Constructor fit", weight: 1 },
  ];
  file.scores = { print: 4 };
  served.total = { percent: null, scored: 1, of: 2 };
  served.incomplete = true;
  site.override("explorations/EX-001?version=0.3.0", { body: JSON.stringify(body) });
  await design(page);
  await tabOf(page, "EX-001", 1).click();
  const card = concept(page, "EX-001", file.id);
  await expect(card.locator(".concept-score")).toHaveText("Not scored: 1 of 2 criteria");
  await card.locator("summary").click();
  await expect(card.locator('dd[data-mark="print"]')).toHaveText("4 of 5");
  await expect(card.locator('dd[data-mark="constructor"]')).toHaveText("Not scored");
});
