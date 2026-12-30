// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Writes fixtures/: the record the companion's tests read, in the bodies `benchhand serve` answers with
// (contracts/serve/). There are two projects. The latch (fixtures/) is a small project of six saved versions, three
// with a kept build and a model, whose checks cover every status. The lamp (fixtures/lamp/) is lamp-fdm's shape: its
// part numbers, three saved versions each built, 0.2.0 with only LMP-0004's `cap_wall` changed and 0.3.0 with only the
// spec's text changed and no STEP kept for LMP-0004 (packages/benchhand-core/tests/preview/test_serve_compare.py builds
// the same three on the in-process kernel). The data sits here as plain objects, so a change to a fixture is a change
// to this file and a rerun. Every body under fixtures/**/api/ is checked against its published contract schema by
// packages/benchhand-core/tests/preview/test_companion_fixtures.py; a route's file is `api/<route>.json` (the tests'
// server answers `/api/<route>` with it), `api/parts/index.json` holds the parts of the newest version,
// `api/parts/index@<V>.json` those of each other, and `api/parts/<PN>@<V>.json` one part of one version.
//
// Usage: node scripts/make-fixtures.mjs [outdir]
//
// With no argument it replaces ui/companion/fixtures. `tests/unit/fixtures.test.ts` writes it to a scratch directory and
// compares, so a fixture changed by hand, or a script changed without a rerun, fails.

import { rm } from "node:fs/promises";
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
    { id: "concept", title: "Concept", guides: { lead: "guides/concept.md" }, outputs: [] },
    {
      id: "develop",
      title: "Develop and verify",
      guides: { lead: "guides/develop.md" },
      outputs: ["parts/*/part.toml"],
    },
    { id: "release", title: "Release", guides: { lead: "guides/release.md" }, outputs: [] },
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

// ---- The lamp ----

const LAMP_PARTS = {
  "LMP-0001": {
    title: "Base plate and pivot boss",
    supply: "make",
    color: "#8a9bb0",
    size: [100, 12, 100],
    at: [0, 0, 0],
  },
  "LMP-0003": { title: "Upper link", supply: "existing", color: "#9a9a9a", size: [300, 10, 24], at: [160, 30, 0] },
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
  flow,
};

// ---- Write ----

await rm(path.join(root, "api"), { recursive: true, force: true });
await rm(path.join(root, "data"), { recursive: true, force: true });
await rm(path.join(root, "lamp"), { recursive: true, force: true });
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
  },
  root,
);
await generate(lamp, path.join(root, "lamp"));
