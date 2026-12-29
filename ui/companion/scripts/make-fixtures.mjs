// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Writes fixtures/: the record the companion's tests read, in the bodies `benchhand serve` answers with
// (contracts/serve/). The project is a small latch: six saved versions, three with a kept build and a model. The data
// sits here as plain objects, so a change to a fixture is a change to this file and a rerun, and the output is the
// same bytes every time (no clock, no random numbers). Every body under fixtures/api/ is checked against its published
// contract schema by packages/benchhand-core/tests/preview/test_companion_fixtures.py; a route's file is
// `api/<route>.json` (the tests' server answers `/api/<route>` with it), and `api/parts/index.json` holds the parts of
// the newest version, `api/parts/index@<V>.json` those of each other.
//
// Usage: node scripts/make-fixtures.mjs [outdir]
//
// With no argument it replaces ui/companion/fixtures. `tests/unit/fixtures.test.ts` writes it to a scratch directory and
// compares, so a fixture changed by hand, or a script changed without a rerun, fails.

import { mkdir, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(process.argv[2] ?? path.join(path.dirname(fileURLToPath(import.meta.url)), "../fixtures"));

const PARTS = {
  "DLT-0001": {
    title: "Base plate",
    make: true,
    material: "PETG, generic",
    color: "#8a9bb0",
    size: [80, 6, 50],
    at: [0, 0, 0],
  },
  "DLT-0002": {
    title: "Hinge arm",
    make: true,
    material: "PETG, generic",
    color: "#b08a8a",
    size: [60, 4, 12],
    at: [0, 12, -14],
  },
  "DLT-0003": {
    title: "Latch hook",
    make: true,
    material: "PETG, generic",
    color: "#8ab09a",
    size: [14, 10, 12],
    at: [30, 12, 12],
  },
  "DLT-0004": {
    title: "Cover",
    make: true,
    material: "PETG, generic",
    color: "#b0a78a",
    size: [76, 3, 46],
    at: [0, 24, 0],
  },
  "DLT-0101": {
    title: "M4 screw",
    make: false,
    material: "stainless steel A2",
    color: "#c4c4c4",
    size: [4, 12, 4],
    at: [-34, 8, 20],
  },
  "DLT-0102": {
    title: "Torsion spring",
    make: false,
    material: "spring steel",
    color: "#c4b4a0",
    size: [8, 8, 8],
    at: [24, 14, -4],
  },
  "DLT-0901": {
    title: "Customer rail",
    make: false,
    material: "aluminium",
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
const labelOf = (n) => `0.${n}.0`;
const hash = (n, digit) => `${n}${digit}`.repeat(20);

// What a version changed in a part: the parameters each version holds, by part.
const PARAMS = {
  "DLT-0001": { plate_l_mm: 80, plate_t_mm: 6, bolt_d_mm: 4 },
  "DLT-0002": { arm_l_mm: 60, arm_t_mm: [3, 3, 3, 3, 3, 3.2], pivot_deg: [80, 80, 80, 80, 80, 85] },
  "DLT-0003": { hook_len_mm: [18, 18, 18, 19, 19, 19], hook_r_mm: 1.5 },
  "DLT-0004": { cover_t_mm: 3 },
  "DLT-0102": { wire_d_mm: 1.2, turns: 5 },
};
const paramAt = (pn, n) =>
  Object.fromEntries(Object.entries(PARAMS[pn] ?? {}).map(([k, v]) => [k, Array.isArray(v) ? v[n - 1] : v]));

const round = (x) => Math.round(x * 1000) / 1000;

// ---- Checks: the rows of each kept build's checks.json, and the counts the versions route tallies from them ----

const row = (check, subject, status, message, extra = {}) => ({
  milestone: "build",
  check,
  subject,
  status,
  ...extra,
  message,
});
const mm = (quantity, value) => ({ quantity, value, unit: "mm" });

function checkRows(n) {
  const v = VERSIONS[n - 1];
  const rows = v.parts
    .filter((pn) => PARTS[pn].make)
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
}
const countsOf = (rows) => {
  const counts = { pass: 0, fail: 0, warn: 0, unknown: 0, not_applicable: 0 };
  for (const r of rows) counts[r.status] += 1;
  return counts;
};

const versions = VERSIONS.map((v) => ({
  version: labelOf(v.n),
  tag: `v${labelOf(v.n)}`,
  tag_object: hash(v.n, "a"),
  version_commit: hash(v.n, "b"),
  previous: v.n === 1 ? null : labelOf(v.n - 1),
  message: `Version ${labelOf(v.n)} of the latch`,
  author: "agent",
  created_at: `2026-12-2${v.n}T10:00:00Z`,
  summary: `Version ${labelOf(v.n)} of the latch`,
  build: v.model ? { build_commit: hash(v.n, "c"), counts: countsOf(checkRows(v.n)) } : null,
}));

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

const partsIndex = (n) => ({
  version: labelOf(n),
  parts: VERSIONS[n - 1].parts.map((pn) => {
    const p = PARTS[pn];
    if (p.make) return { pn, title: p.title, supply: "make", material: "petg", process: "fdm" };
    return { pn, title: p.title, supply: pn === "DLT-0901" ? "existing" : "buy" };
  }),
});

const filesOf = (n) => ({
  version: labelOf(n),
  version_commit: hash(n, "b"),
  files: [
    { path: "benchhand.toml", size: 412 },
    ...VERSIONS[n - 1].parts
      .filter((pn) => PARTS[pn].make)
      .flatMap((pn) => [
        { path: `parts/${pn}/model.py`, size: 1800 + n * 10 },
        { path: `parts/${pn}/part.toml`, size: 380 },
      ]),
  ],
});

/** The compare of versions a < b, as `/api/diff/<A>-<B>` gives it. A part of a version with no kept build is
 * `unknown`, never unchanged. */
const compareOf = (a, b) => {
  const va = VERSIONS[a - 1];
  const vb = VERSIONS[b - 1];
  const pa = new Set(va.parts);
  const pb = new Set(vb.parts);
  const built = Boolean(va.model && vb.model);
  const rows = [];
  for (const pn of Object.keys(PARTS)) {
    if (pb.has(pn) && !pa.has(pn)) rows.push({ pn, state: "added" });
    else if (pa.has(pn) && !pb.has(pn)) rows.push({ pn, state: "removed" });
    else if (pa.has(pn) && pb.has(pn)) {
      const from = paramAt(pn, a);
      const to = paramAt(pn, b);
      const changed = Object.keys(to).some((k) => from[k] !== to[k]);
      if (!built) {
        rows.push({
          pn,
          state: "unknown",
          method: "unknown",
          reason: "diff.no_geometry",
          message:
            `${built ? "" : "a version in this compare has no kept build, so"} ${pn} has no geometry to compare`.trim(),
        });
      } else if (changed) {
        const [w, h, d] = PARTS[pn].size;
        const volume = w * h * d;
        rows.push({
          pn,
          state: "changed",
          method: "exact",
          shared_mm3: round(volume * 0.9),
          a_only_mm3: round(volume * 0.02),
          b_only_mm3: round(volume * 0.08),
        });
      } else rows.push({ pn, state: "unchanged", method: "hash" });
    }
  }
  const side = (n) => ({
    version: labelOf(n),
    version_commit: hash(n, "b"),
    build_commit: VERSIONS[n - 1].model ? hash(n, "c") : null,
  });
  return {
    a: side(a),
    b: side(b),
    entities: { changes: [], machines: [], reasons: [], bump: null },
    parts: rows,
    budget_s: 25,
    complete: built,
  };
};

// ---- Models: one box per part, in a binary glTF. The node name is `<PN> <title>`, as the page reads it. ----

const hex = (c) => [1, 3, 5].map((i) => round(Number.parseInt(c.slice(i, i + 2), 16) / 255));

function boxGeometry([w, h, d]) {
  const [x, y, z] = [w / 2, h / 2, d / 2];
  const faces = [
    [
      [1, 0, 0],
      [
        [x, -y, z],
        [x, -y, -z],
        [x, y, -z],
        [x, y, z],
      ],
    ],
    [
      [-1, 0, 0],
      [
        [-x, -y, -z],
        [-x, -y, z],
        [-x, y, z],
        [-x, y, -z],
      ],
    ],
    [
      [0, 1, 0],
      [
        [-x, y, z],
        [x, y, z],
        [x, y, -z],
        [-x, y, -z],
      ],
    ],
    [
      [0, -1, 0],
      [
        [-x, -y, -z],
        [x, -y, -z],
        [x, -y, z],
        [-x, -y, z],
      ],
    ],
    [
      [0, 0, 1],
      [
        [-x, -y, z],
        [x, -y, z],
        [x, y, z],
        [-x, y, z],
      ],
    ],
    [
      [0, 0, -1],
      [
        [x, -y, -z],
        [-x, -y, -z],
        [-x, y, -z],
        [x, y, -z],
      ],
    ],
  ];
  const position = [];
  const normal = [];
  const index = [];
  for (const [n, quad] of faces) {
    const base = position.length / 3;
    for (const p of quad) {
      position.push(...p);
      normal.push(...n);
    }
    index.push(base, base + 1, base + 2, base, base + 2, base + 3);
  }
  return { position, normal, index, min: [-x, -y, -z], max: [x, y, z] };
}

function glb(pns) {
  const chunks = [];
  const views = [];
  const accessors = [];
  const push = (typed, target) => {
    const bytes = Buffer.from(typed.buffer, typed.byteOffset, typed.byteLength);
    const offset = chunks.reduce((sum, c) => sum + c.length, 0);
    chunks.push(bytes);
    const pad = (4 - (bytes.length % 4)) % 4;
    if (pad) chunks.push(Buffer.alloc(pad));
    views.push({ buffer: 0, byteOffset: offset, byteLength: bytes.length, target });
    return views.length - 1;
  };
  const meshes = [];
  const nodes = [];
  const materials = [];
  for (const pn of pns) {
    const part = PARTS[pn];
    const g = boxGeometry(part.size);
    const at = accessors.length;
    accessors.push(
      {
        bufferView: push(new Float32Array(g.position), 34962),
        componentType: 5126,
        count: g.position.length / 3,
        type: "VEC3",
        min: g.min,
        max: g.max,
      },
      {
        bufferView: push(new Float32Array(g.normal), 34962),
        componentType: 5126,
        count: g.normal.length / 3,
        type: "VEC3",
      },
      { bufferView: push(new Uint16Array(g.index), 34963), componentType: 5123, count: g.index.length, type: "SCALAR" },
    );
    materials.push({
      pbrMetallicRoughness: { baseColorFactor: [...hex(part.color), 1], metallicFactor: 0.1, roughnessFactor: 0.7 },
    });
    meshes.push({
      primitives: [{ attributes: { POSITION: at, NORMAL: at + 1 }, indices: at + 2, material: materials.length - 1 }],
    });
    nodes.push({ name: `${pn} ${part.title}`, mesh: meshes.length - 1, translation: part.at });
  }
  const bin = Buffer.concat(chunks);
  const json = Buffer.from(
    JSON.stringify({
      asset: { version: "2.0", generator: "benchhand companion fixtures" },
      scene: 0,
      scenes: [{ nodes: nodes.map((_, i) => i) }],
      nodes,
      meshes,
      materials,
      accessors,
      bufferViews: views,
      buffers: [{ byteLength: bin.length }],
    }),
  );
  const jsonPadded = Buffer.concat([json, Buffer.alloc((4 - (json.length % 4)) % 4, 0x20)]);
  const binPadded = Buffer.concat([bin, Buffer.alloc((4 - (bin.length % 4)) % 4)]);
  const header = Buffer.alloc(12);
  header.write("glTF", 0, "ascii");
  header.writeUInt32LE(2, 4);
  header.writeUInt32LE(12 + 8 + jsonPadded.length + 8 + binPadded.length, 8);
  const chunkHead = (length, type) => {
    const b = Buffer.alloc(8);
    b.writeUInt32LE(length, 0);
    b.write(type, 4, "ascii");
    return b;
  };
  return Buffer.concat([
    header,
    chunkHead(jsonPadded.length, "JSON"),
    jsonPadded,
    chunkHead(binPadded.length, "BIN\0"),
    binPadded,
  ]);
}

// ---- Write ----

const out = async (file, body) => {
  const target = path.join(root, file);
  await mkdir(path.dirname(target), { recursive: true });
  await writeFile(target, body);
};
const json = (file, value) => out(file, `${JSON.stringify(value, null, 2)}\n`);

await rm(root, { recursive: true, force: true });
await json("api/project.json", project);
await json("api/versions.json", { versions, previous: labelOf(VERSIONS.length) });
await json("api/flow.json", flow);
await json("api/parts/index.json", partsIndex(VERSIONS.length));
for (const v of VERSIONS) {
  await json(`api/parts/index@${labelOf(v.n)}.json`, partsIndex(v.n));
  await json(`api/files/${labelOf(v.n)}.json`, filesOf(v.n));
  if (v.model) {
    const rows = checkRows(v.n);
    await json(`api/checks/${labelOf(v.n)}.json`, {
      version: labelOf(v.n),
      build_commit: hash(v.n, "c"),
      checks: { format: "benchhand.checks/1", version_commit: hash(v.n, "b"), checks: rows },
    });
    await out(`data/glb/${labelOf(v.n)}.glb`, glb(v.parts));
  }
}
for (let a = 1; a <= VERSIONS.length; a += 1)
  for (let b = a + 1; b <= VERSIONS.length; b += 1)
    await json(`api/diff/${labelOf(a)}-${labelOf(b)}.json`, compareOf(a, b));
