// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Writes fixtures/: the record the companion's tests read, in the bodies `benchhand serve` answers with
// (contracts/serve/). There are three projects. The latch (fixtures/) is a small project of six saved versions, three
// with a kept build and a model, whose checks cover every status. The lamp (fixtures/lamp/) is lamp-fdm's shape: its
// part numbers, three saved versions each built, 0.2.0 with only LMP-0004's `cap_wall` changed and 0.3.0 with only the
// spec's text changed and no STEP kept for LMP-0004 (packages/benchhand-core/tests/preview/test_serve_compare.py builds
// the same three on the in-process kernel). The knob (fixtures/knob/) is what the model's look is tested on: turned
// parts with curved and filleted faces in four materials, in the kernel's own GLB shape (one primitive per B-rep face,
// positions only, no material), two saved versions each built, 0.2.0 with a larger fillet on the knob. The data sits here as plain objects, so a change to a fixture is a change
// to this file and a rerun. Every body under fixtures/**/api/ is checked against its published contract schema by
// packages/benchhand-core/tests/preview/test_companion_fixtures.py; a route's file is `api/<route>.json` (the tests'
// server answers `/api/<route>` with it), `api/parts/index.json` holds the parts of the newest version,
// `api/parts/index@<V>.json` those of each other, and `api/parts/<PN>@<V>.json` one part of one version.
//
// Usage: node scripts/make-fixtures.mjs [outdir]
//
// With no argument it replaces ui/companion/fixtures. `tests/unit/fixtures.test.ts` writes it to a scratch directory and
// compares, so a fixture changed by hand, or a script changed without a rerun, fails.

import { readFile, rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { generate, mm, row } from "./fixture-lib.mjs";

const root = path.resolve(process.argv[2] ?? path.join(path.dirname(fileURLToPath(import.meta.url)), "../fixtures"));

// ---- The latch ----

const PARTS = {
  "DLT-0001": {
    title: "Base plate",
    supply: "make",
    color: "#8a9bb0",
    size: [80, 6, 50],
    at: [0, 0, 0],
  },
  "DLT-0002": {
    title: "Hinge arm",
    supply: "make",
    color: "#b08a8a",
    size: [60, 4, 12],
    at: [0, 12, -14],
  },
  "DLT-0003": {
    title: "Latch hook",
    supply: "make",
    color: "#8ab09a",
    size: [14, 10, 12],
    at: [30, 12, 12],
  },
  "DLT-0004": {
    title: "Cover",
    supply: "make",
    color: "#b0a78a",
    size: [76, 3, 46],
    at: [0, 24, 0],
  },
  "DLT-0101": {
    title: "M4 screw",
    supply: "buy",
    color: "#c4c4c4",
    size: [4, 12, 4],
    at: [-34, 8, 20],
  },
  "DLT-0102": {
    title: "Torsion spring",
    supply: "buy",
    color: "#c4b4a0",
    size: [8, 8, 8],
    at: [24, 14, -4],
  },
  "DLT-0901": {
    title: "Customer rail",
    supply: "existing",
    color: "#9a9a9a",
    size: [120, 6, 16],
    at: [0, -6, 0],
  },
};

const VERSIONS = [
  { n: 1, parts: ["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0101", "DLT-0901"] },
  { n: 2, parts: ["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004", "DLT-0101", "DLT-0901"], model: true },
  { n: 3, parts: ["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004", "DLT-0101", "DLT-0901"] },
  { n: 4, parts: ["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004", "DLT-0101", "DLT-0102", "DLT-0901"], model: true },
  { n: 5, parts: ["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004", "DLT-0101", "DLT-0102", "DLT-0901"] },
  { n: 6, parts: ["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004", "DLT-0102", "DLT-0901"], model: true },
];
// What a version changed in a part: the parameters each version holds, by part.
const PARAMS = {
  "DLT-0001": { plate_l_mm: 80, plate_t_mm: 6, bolt_d_mm: 4 },
  "DLT-0002": { arm_l_mm: 60, arm_t_mm: [3, 3, 3, 3, 3, 3.2], pivot_deg: [80, 80, 80, 80, 80, 85] },
  "DLT-0003": { hook_len_mm: [18, 18, 18, 19, 19, 19], hook_r_mm: 1.5 },
  "DLT-0004": { cover_t_mm: 3 },
  "DLT-0102": { wire_d_mm: 1.2, turns: 5 },
};

const latchChecks = (n, v) => {
  const rows = v.parts
    .filter((pn) => PARTS[pn].supply === "make")
    .map((pn) => row("cad.solid_valid", pn, "pass", `${pn} is a valid closed solid`));
  if (n === 2) {
    rows.push(
      row("fdm.min_feature", "DLT-0002", "pass", "3 mm wall, at least the 1.2 mm nozzle limit", {
        basis: "calibrated",
        measured: mm("min_wall", 3),
      }),
      row("fea.safety_factor", "DLT-0002", "unknown", "no load simulation has run", { reason: "check.not_run" }),
    );
  } else if (n === 4) {
    rows.push(
      row("fdm.min_feature", "DLT-0002", "fail", "1 mm wall, under the 1.2 mm nozzle limit", {
        basis: "calibrated",
        measured: mm("min_wall", 1),
      }),
      row("assembly.part_path", "DLT-0003", "fail", "the hook meets the cover on its way to the pivot"),
      row("fea.safety_factor", "DLT-0002", "unknown", "no load simulation has run", { reason: "check.not_run" }),
    );
  } else if (n === 6) {
    rows.push(
      row("fdm.min_feature", "DLT-0002", "pass", "3.2 mm wall, at least the 1.2 mm nozzle limit", {
        basis: "calibrated",
        measured: mm("min_wall", 3.2),
      }),
      row("assembly.part_path", "DLT-0003", "unknown", "2 segments of the hook's path are not proven clear", {
        reason: "check.not_proven",
      }),
      row("mass_target", "DLT-0004", "warn", "66 g, over the 60 g target", {
        basis: "generic",
        reason: "check.over_target",
      }),
      row("drawing.sheet", "DLT-0001", "not_applicable", "no drawing is asked for", { reason: "check.not_requested" }),
    );
  }
  return rows;
};

const project = {
  project_id: "01KDFZ8Q3M6V0R5T2N7XWJ4C9B",
  root: "/home/dev/demo-latch",
  units: "mm",
  identity: { title: "demo-latch" },
};

const flow = {
  current: "develop",
  stages: [
    { id: "concept", title: "Concept", phase: "design", guides: { lead: "guides/concept.md" }, outputs: [] },
    {
      id: "develop",
      title: "Develop and verify",
      phase: "develop",
      guides: { lead: "guides/develop.md" },
      outputs: ["parts/*/part.toml"],
    },
    { id: "release", title: "Release", phase: "issue", guides: { lead: "guides/release.md" }, outputs: [] },
  ],
  transitions: [
    { from: "concept", to: "develop" },
    {
      from: "develop",
      to: "release",
      when: [
        {
          cel: "build.checks.all(c, c.status == 'pass')",
          message: "A check of the latest build does not pass",
          next: "Fix the failing checks and build again",
        },
      ],
    },
  ],
  conditions: [
    {
      to: "release",
      pointer: "/transitions/1/when/0",
      cel: "build.checks.all(c, c.status == 'pass')",
      message: "A check of the latest build does not pass",
      next: "Fix the failing checks and build again",
      result: "fail",
    },
  ],
};

// The latch's newest version, 0.6.0: one requirement its build measured and none credited, and one decision.
const latchRequirements = [
  {
    id: "REQ-001",
    requirement: { text: "The latch holds the cover shut", priority: "must" },
    pairs: [],
    outcome: {
      credit: "unknown",
      reason: "requirement.not_evaluated",
      message: "requirements_met has not evaluated REQ-001 for this build",
    },
  },
];
const latchDecisions = [
  {
    path: "decisions/DR-001-hook.md",
    decision: { id: "DR-001", title: "A sprung hook", status: "proposed", date: "2026-12-01" },
    body: "## Options\n\n- A sprung hook\n- A magnet\n",
    status: "proposed",
    approval: "none",
  },
];

/** One exploration of the latch, its single round feeding DR-001, which is proposed: no fate is shown. */
const latchExplorations = [
  {
    folder: "EX-001-latch-catch",
    file: { id: "EX-001", title: "Latch catch", question: "How does the hook hold the lid?" },
    rounds: [
      {
        round: 1,
        title: "First ideas",
        date: "2026-12-01",
        decision: "DR-001",
        criteria: [
          { id: "hold", label: "Holding force", weight: 2 },
          { id: "reach", label: "One-hand reach", weight: 1 },
        ],
        concepts: [
          { id: "hook", label: "Sprung hook", scores: { hold: 4, reach: 5 }, status: "chosen", reason: "Holds best" },
          { id: "magnet", label: "Magnet", scores: { hold: 2, reach: 5 }, status: "carried" },
        ],
      },
    ],
  },
];

// ---- The lamp ----

const LAMP_PARTS = {
  "LMP-0001": {
    title: "Base plate and pivot boss",
    supply: "make",
    color: "#8a9bb0",
    size: [100, 12, 100],
    at: [0, 0, 0],
  },
  // The real build of lamp-fdm-full leaves the existing upper link out of its GLB: the model has no geometry of it.
  "LMP-0003": {
    title: "Upper link",
    supply: "existing",
    color: "#9a9a9a",
    size: [300, 10, 24],
    at: [160, 30, 0],
    noModel: true,
  },
  "LMP-0004": {
    title: "Lamp head housing",
    supply: "make",
    color: "#b0a78a",
    size: [70, 60, 70],
    at: [340, 30, 40],
  },
  "LMP-0008": {
    title: "Bushing SPIROL CMPL 4 X 8 EK CL8000",
    supply: "buy",
    color: "#c4b4a0",
    size: [8, 8, 8],
    at: [10, 20, 0],
  },
  "LMP-0009": {
    title: "Bushing SPIROL CMPL 4 X 6 EK CL8100",
    supply: "buy",
    color: "#c4b4a0",
    size: [8, 6, 8],
    at: [330, 30, 0],
  },
  "LMP-0010": {
    title: "Heat-set insert M10x1 x 12.7 OD 12.6",
    supply: "buy",
    color: "#c4c4c4",
    size: [12, 13, 12],
    at: [340, 60, 40],
  },
};
const LAMP_ALL = Object.keys(LAMP_PARTS);
const LAMP_VERSIONS = [
  { n: 1, parts: LAMP_ALL, model: true },
  { n: 2, parts: LAMP_ALL, model: true },
  { n: 3, parts: LAMP_ALL, model: true },
];
const LAMP_PARAMS = {
  "LMP-0001": { base_t: 12, boss_r: 14 },
  "LMP-0004": { cap_wall: [3, 3.25, 3.25], cap_r: 17, knuckle_r: 9 },
};

/** The mass check of the lamp head that the requirements below pair with. */
const headMass = {
  milestone: "build",
  check: "mass_target",
  subject: "LMP-0004",
  status: "pass",
  basis: "generic",
  measured: { quantity: "mass", value: 60, unit: "g" },
  message: "60 g, within 10 % of the 60 g target",
};
/** The lamp's newest version, 0.3.0: a requirement in each of the four credits requirements_met gives. */
const lampRequirements = [
  {
    id: "REQ-004",
    requirement: {
      text: "The base holds a 0.8 kg load at its pivot",
      priority: "must",
      quantity: "safety_factor",
      limit: { min: 2, unit: "dimensionless" },
    },
    pairs: [
      {
        check: "fea.strength",
        subject: "LMP-0001",
        result: {
          milestone: "build",
          check: "fea.strength",
          subject: "LMP-0001",
          status: "unknown",
          reason: "fea.not_converged",
          message: "the solve did not converge",
        },
      },
    ],
    outcome: {
      credit: "waived",
      evaluation: {
        milestone: "release",
        check: "requirements_met",
        subject: "REQ-004",
        status: "unknown",
        reason: "fea.not_converged",
        message: "safety factor not measured: the solve did not converge",
      },
      waiver_reason: "a bench test of the base held 2 kg",
    },
  },
  {
    id: "REQ-007",
    requirement: {
      text: "The head weighs at most 65 g",
      priority: "must",
      quantity: "mass",
      limit: { max: 65, unit: "g" },
    },
    pairs: [{ check: "mass_target", subject: "LMP-0004", result: headMass }],
    outcome: {
      credit: "credited",
      evaluation: {
        milestone: "release",
        check: "requirements_met",
        subject: "REQ-007",
        status: "pass",
        measured: { quantity: "mass", value: 60, unit: "g" },
        message: "measured, met: 60 g against at most 65 g",
      },
    },
  },
  {
    id: "REQ-101",
    requirement: {
      text: "The head weighs at most 50 g",
      priority: "must",
      quantity: "mass",
      limit: { max: 50, unit: "g" },
    },
    pairs: [{ check: "mass_target", subject: "LMP-0004", result: headMass }],
    outcome: {
      credit: "not_credited",
      evaluation: {
        milestone: "release",
        check: "requirements_met",
        subject: "REQ-101",
        status: "fail",
        measured: { quantity: "mass", value: 60, unit: "g" },
        message: "measured, not met: 60 g against at most 50 g",
      },
    },
  },
  {
    id: "REQ-102",
    requirement: { text: "The lamp stands on a 10 degree slope", priority: "should", status: "met" },
    pairs: [],
    outcome: {
      credit: "unknown",
      reason: "requirement.not_evaluated",
      message: "requirements_met has not evaluated REQ-102 for this build",
    },
  },
];
/** Three decisions of the lamp, each with the status the server says it reads as (test_companion_fixtures.py takes
 * it again from each file with `read_status`): one proposed, one accepted whose approval binds its file, and one whose
 * file carries a copy of that approval, which doesn't bind it, so it reads as proposed. */
const lampDecisions = [
  {
    path: "decisions/DR-001-hinge.md",
    decision: {
      id: "DR-001",
      title: "A printed living hinge for the head",
      status: "proposed",
      date: "2026-12-22",
      affects: ["LMP-0004"],
    },
    body: "## Options\n\n- A printed living hinge\n- A bought pin hinge\n",
    status: "proposed",
    approval: "none",
  },
  {
    path: "decisions/DR-002-base.md",
    decision: {
      id: "DR-002",
      title: "A weighted round base",
      status: "accepted",
      date: "2026-12-20",
      approval: {
        by: "owner",
        channel: "chat",
        quote: "Yes, the round base",
        at: "2026-12-20T10:00:00Z",
        status: "accepted",
        decision_sha256: "fbf39ce235275faf408c8fe2eb80d38bf2163112244eec01c594db88f11aa44c",
      },
    },
    body: "The base is round and weighted.\n",
    status: "accepted",
    approval: "valid",
  },
  {
    path: "decisions/DR-003-cable.md",
    decision: {
      id: "DR-003",
      title: "A cloth-covered cable",
      status: "accepted",
      date: "2026-12-21",
      // DR-002's approval block, copied: it names DR-002's digest, not this file's, so it binds nothing here and the
      // owner never approved this decision.
      approval: {
        by: "owner",
        channel: "chat",
        quote: "Yes, the round base",
        at: "2026-12-20T10:00:00Z",
        status: "accepted",
        decision_sha256: "fbf39ce235275faf408c8fe2eb80d38bf2163112244eec01c594db88f11aa44c",
      },
    },
    body: "The cable is covered in cloth, in grey.\n",
    status: "proposed",
    approval: "stale",
  },
];

/** Two explorations of the lamp. EX-001's round 1 feeds no decision and its round 2 feeds DR-001, which is proposed;
 * EX-002's round 1 feeds DR-002, accepted by an approval that binds, so its fates show, and its round 2 feeds DR-003,
 * whose copied approval doesn't bind it, so it reads as proposed and shows no fate. Between them: a concept that lacks
 * a score (incomplete, no total), one with no sketch, a dropped and a merged concept with their reasons. */
const lampExplorations = [
  {
    folder: "EX-001-head-hinge",
    file: { id: "EX-001", title: "Head hinge", question: "How does the lamp head tilt on the arm?", scale: 5 },
    rounds: [
      {
        round: 1,
        title: "First sketches",
        date: "2026-12-18",
        summary: "Three ways to let the head tilt, sketched before any criteria were agreed.",
        criteria: [
          { id: "stiffness", label: "Stiffness", weight: 3 },
          { id: "print", label: "Printability", weight: 2 },
          { id: "look", label: "Look", weight: 1 },
        ],
        concepts: [
          {
            id: "living-hinge",
            label: "Printed living hinge",
            summary: "A thin web of the print, folded.",
            sketch: "sketches/living-hinge.png",
            scores: { stiffness: 3, print: 5, look: 4 },
            status: "chosen",
            reason: "Prints in one piece",
          },
          {
            id: "pin-hinge",
            label: "Bought pin hinge",
            sketch: "sketches/pin-hinge.png",
            scores: { stiffness: 5, print: 2, look: 3 },
            status: "carried",
          },
          {
            id: "snap-ball",
            label: "Snap-in ball joint",
            scores: { stiffness: 2, print: 4 },
            status: "dropped",
            reason: "Loosens within a week of use",
          },
        ],
      },
      {
        round: 2,
        title: "Hinge detail",
        date: "2026-12-21",
        decision: "DR-001",
        criteria: [
          { id: "stiffness", label: "Stiffness", weight: 3 },
          { id: "print", label: "Printability", weight: 2 },
        ],
        concepts: [
          {
            id: "living-hinge",
            label: "Printed living hinge",
            sketch: "sketches/living-hinge-2.png",
            scores: { stiffness: 4, print: 5 },
            status: "chosen",
            reason: "Stiff enough with a 1.2 mm web",
          },
          {
            id: "pin-hinge",
            label: "Bought pin hinge",
            scores: { stiffness: 5, print: 2 },
            status: "dropped",
            reason: "Needs a bought part",
          },
        ],
      },
    ],
  },
  {
    folder: "EX-002-round-base",
    file: { id: "EX-002", title: "Round base", scale: 10 },
    rounds: [
      {
        round: 1,
        title: "Weight and shape",
        date: "2026-12-19",
        decision: "DR-002",
        criteria: [
          { id: "tip", label: "Tip resistance", weight: 4 },
          { id: "print", label: "Printability", weight: 1 },
        ],
        concepts: [
          {
            id: "weighted",
            label: "Weighted round base",
            sketch: "sketches/weighted.png",
            scores: { tip: 9, print: 6 },
            status: "chosen",
            reason: "Steel washers in the base resist tipping",
          },
          {
            id: "flat",
            label: "Flat plate",
            sketch: "sketches/flat.png",
            scores: { tip: 3, print: 9 },
            status: "dropped",
            reason: "Tips when the arm is out",
          },
          {
            id: "ring",
            label: "Ring base",
            scores: { tip: 7, print: 7 },
            status: "merged",
            into: "weighted",
            reason: "Its ring became the weighted base's rim",
          },
        ],
      },
      {
        round: 2,
        title: "Cable",
        date: "2026-12-21",
        decision: "DR-003",
        criteria: [{ id: "feel", label: "Feel", weight: 1 }],
        concepts: [
          {
            id: "cloth",
            label: "Cloth-covered cable",
            scores: { feel: 8 },
            status: "chosen",
            reason: "Soft and quiet",
          },
          { id: "pvc", label: "Plain PVC cable", scores: { feel: 4 }, status: "dropped", reason: "Stiff and shiny" },
        ],
      },
    ],
  },
];

/** The checks of each lamp build, as the lamp's own checks word them: a sampled wall is never a pass. 0.2.0's thicker
 * cap leaves the head's thinnest wall nearer its limit, and 0.3.0 changed no part. The mass check carries a typed
 * `measured`; `fdm.min_feature` carries none, so its figure and its limit are in its message. */
const lampChecks = (n) => {
  const wall =
    n === 1
      ? row("fdm.min_feature", "LMP-0004", "fail", "a sampled wall of 0.35 mm is under the 0.4 mm limit", {
          basis: "calibrated",
        })
      : row("fdm.min_feature", "LMP-0004", "warn", "a sampled wall of 0.6 mm is under the 0.8 mm limit", {
          basis: "machine",
        });
  return [
    row("cad.solid_valid", "LMP-0001", "pass", "LMP-0001 is a valid closed solid"),
    row("cad.solid_valid", "LMP-0004", "pass", "LMP-0004 is a valid closed solid"),
    wall,
    row(
      "fdm.min_feature",
      "LMP-0001",
      "unknown",
      "no sampled wall is thin, but sampling bounds nothing: the sampled minimum is 3 mm over 4096 samples",
      {
        basis: "machine",
        reason: "wall.sampled",
      },
    ),
    row(
      "mass_target",
      "LMP-0004",
      "pass",
      n === 1 ? "58.4 g, within the 62 g target" : "60.1 g, within the 62 g target",
      {
        basis: "generic",
        measured: { quantity: "mass", value: n === 1 ? 58.4 : 60.1, unit: "g" },
      },
    ),
    row("fea.safety_factor", "LMP-0004", "unknown", "no load simulation has run", { reason: "check.not_run" }),
    row("drawing.sheet", "LMP-0001", "not_applicable", "no drawing is asked for", { reason: "check.not_requested" }),
  ];
};

const lamp = {
  PARTS: LAMP_PARTS,
  VERSIONS: LAMP_VERSIONS,
  PARAMS: LAMP_PARAMS,
  checkRows: (n) => lampChecks(n),
  messageOf: (n) => ["the lamp", "a thicker cap", "the spec"][n - 1],
  entityChanges: true,
  partFiles: true,
  noStep: { n: 3, pn: "LMP-0004" },
  project: {
    project_id: "01KDFZ8Q3M6V0R5T2N7XWJ4C9C",
    root: "/home/dev/lamp-fdm",
    units: "mm",
    identity: { title: "Lamp arm" },
  },
  // The real body of `GET /api/flow` on a copy of lamp-fdm at `specify` with its requirements.toml emptied, as
  // packages/benchhand-core/tests/preview/test_companion_fixtures.py reads it from the host, which compares the two.
  flow: JSON.parse(await readFile(path.join(path.dirname(fileURLToPath(import.meta.url)), "lamp-flow.json"), "utf8")),
  requirements: lampRequirements,
  decisions: lampDecisions,
  explorations: lampExplorations,
};

// ---- The knob ----

/** A turned part's profile, in (r, y) mm from its axis: a disc under it, its side up to `h - f`, a fillet of radius `f`
 * over the top edge (none when `f` is 0), and a disc on top. */
const filleted = (r, h, f) => [
  { kind: "line", from: [0, 0], to: [r, 0] },
  { kind: "line", from: [r, 0], to: [r, h - f] },
  ...(f > 0 ? [{ kind: "arc", centre: [r - f, h - f], radius: f, from: 0, to: 90 }] : []),
  { kind: "line", from: [r - f, h], to: [0, h] },
];

const KNOB_PARTS = {
  "KNB-0001": {
    title: "Knob",
    supply: "make",
    material: "petg",
    process: "fdm",
    size: [40, 16, 40],
    at: [0, 10, 0],
    profile: (n) => filleted(20, 16, n === 1 ? 4 : 6),
  },
  "KNB-0002": {
    title: "Shaft",
    supply: "make",
    material: "aluminium_6061",
    process: "cnc",
    size: [6, 34.5, 6],
    at: [0, -20, 0],
    profile: () => [
      { kind: "line", from: [0, 0], to: [3, 0] },
      { kind: "line", from: [3, 0], to: [3, 34] },
      { kind: "line", from: [3, 34], to: [2.5, 34.5] },
      { kind: "line", from: [2.5, 34.5], to: [0, 34.5] },
    ],
  },
  "KNB-0003": {
    title: "Base",
    supply: "make",
    material: "pla",
    process: "fdm",
    size: [70, 8, 70],
    at: [0, -28, 0],
    profile: () => filleted(35, 8, 3),
  },
  // Its axis turned from y to x, so it enters the knob from the side.
  "KNB-0101": {
    title: "Set screw M3x5",
    supply: "buy",
    material: "steel",
    size: [5, 3, 3],
    at: [18, 18, 0],
    rotation: [0, 0, -Math.SQRT1_2, Math.SQRT1_2],
    profile: () => filleted(1.5, 5, 0),
  },
};
const KNOB_ALL = Object.keys(KNOB_PARTS);
const knobChecks = (n) => [
  row("cad.solid_valid", "KNB-0001", "pass", "KNB-0001 is a valid closed solid"),
  n === 1
    ? row("fdm.min_feature", "KNB-0001", "fail", "a 0.3 mm rim is under the 0.4 mm limit", { basis: "calibrated" })
    : row("fdm.min_feature", "KNB-0001", "pass", "no wall is under the 0.4 mm limit", { basis: "calibrated" }),
  row("cad.solid_valid", "KNB-0002", "pass", "KNB-0002 is a valid closed solid"),
  // Both versions fail the bought set screw, a see-through stand-in, and 0.1.0 leaves the base unassessed: the status
  // cues are tested on a part with no mark, a passing part and a failed see-through one.
  row("cad.solid_valid", "KNB-0101", "fail", "the vendor's KNB-0101 shape is not a closed solid"),
  ...(n === 1 ? [] : [row("cad.solid_valid", "KNB-0003", "pass", "KNB-0003 is a valid closed solid")]),
];
const knob = {
  PARTS: KNOB_PARTS,
  VERSIONS: [
    { n: 1, parts: KNOB_ALL, model: true },
    { n: 2, parts: KNOB_ALL, model: true },
  ],
  PARAMS: { "KNB-0001": { fillet_mm: [4, 6] } },
  checkRows: (n) => knobChecks(n),
  messageOf: (n) => ["the knob", "a larger fillet"][n - 1],
  entityChanges: true,
  partFiles: true,
  project: {
    project_id: "01KDFZ8Q3M6V0R5T2N7XWJ4C9D",
    root: "/home/dev/volume-knob",
    units: "mm",
    identity: { title: "Volume knob" },
  },
  flow,
  requirements: [],
  decisions: [],
  explorations: [
    {
      folder: "EX-001-grip",
      file: { id: "EX-001", title: "Grip", question: "How does a finger find the knob's edge?" },
      rounds: [
        {
          round: 1,
          title: "Edges",
          date: "2026-12-22",
          concepts: [
            { id: "fillet", label: "A rounded top edge", status: "carried" },
            { id: "knurl", label: "A knurled side", status: "carried" },
          ],
        },
      ],
    },
  ],
};

// ---- Write ----

await rm(path.join(root, "api"), { recursive: true, force: true });
await rm(path.join(root, "data"), { recursive: true, force: true });
await rm(path.join(root, "lamp"), { recursive: true, force: true });
await rm(path.join(root, "knob"), { recursive: true, force: true });
await generate(
  {
    PARTS,
    VERSIONS,
    PARAMS,
    checkRows: (n, v) => latchChecks(n, v),
    messageOf: (n) => `Version 0.${n}.0 of the latch`,
    entityChanges: false,
    project,
    flow,
    requirements: latchRequirements,
    decisions: latchDecisions,
    explorations: latchExplorations,
  },
  root,
);
await generate(lamp, path.join(root, "lamp"));
await generate(knob, path.join(root, "knob"));
