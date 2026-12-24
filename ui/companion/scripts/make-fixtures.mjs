// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Writes fixtures/: the record the companion shows until the record server serves it (M6.2a). The project is a
// small latch: six versions, three with a model. The data sits here as plain objects, so a change to a fixture is a
// change to this file and a rerun, and the output is the same bytes every time (no clock, no random numbers).
//
// TODO(M6.1a0): the fixtures take the shape of M6.1a0's contracts once those land (src/adapter/types.ts).
//
// Usage: node scripts/make-fixtures.mjs

import { mkdir, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "../fixtures");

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

const counts = (pass, fail = 0, unknown = 0, na = 0) => {
  const c = { pass };
  if (fail) c.fail = fail;
  if (unknown) c.unknown = unknown;
  if (na) c.not_applicable = na;
  return c;
};
const cad = (result, pass, unknown = 0) => ({
  family: "cad",
  result,
  producer: "cad-model check",
  complete: true,
  outcomes: pass + unknown,
  findings: [],
  expected: pass + unknown,
  outcome_counts: counts(pass, 0, unknown),
});
const ACCESS_FINDINGS = [
  {
    id: "hook_insert_blocked",
    code: "assembly.part_path_blocked",
    severity: "critical",
    outcome: "fail",
    subject: { assembly_operation: "op-hook" },
    uncertainty: "the hook meets the cover on its way to the pivot",
    consequence: "the hook can't be fitted after the cover",
    remedy: "fit the hook before the cover, or move the pivot 2 mm",
  },
  {
    id: "spring_tool_unknown",
    code: "assembly.access_unknown",
    severity: "major",
    outcome: "unknown",
    subject: { assembly_operation: "op-spring" },
    uncertainty: "tool 'needle-nose pliers' is a name only: its reach and envelope are unknown",
    consequence: "whether the spring reaches its seat is not established",
    remedy: "record the pliers' envelope solid, then rerun",
  },
  {
    id: "cover_path_unknown",
    code: "assembly.access_unknown",
    severity: "minor",
    outcome: "unknown",
    subject: { assembly_operation: "op-cover" },
    uncertainty: "op-cover/part/cover: 2 segment(s) not proven clear",
    consequence: "whether the cover reaches its place is not established",
    remedy: "record the approach direction, then rerun",
  },
];
const access = (result, findings, c) => ({
  family: "assembly-access",
  result,
  producer: "cad-motion access.py",
  complete: true,
  outcomes: Object.values(c).reduce((a, b) => a + b, 0),
  findings,
  expected: Object.values(c).reduce((a, b) => a + b, 0),
  outcome_counts: c,
});
const CHECKS = {
  1: [cad("pass", 10)],
  2: [cad("pass", 12)],
  3: [cad("unknown", 10, 2)],
  4: [cad("pass", 14), access("fail", ACCESS_FINDINGS.slice(0, 1), counts(30, 1, 0, 4))],
  5: [cad("pass", 14)],
  6: [cad("pass", 13), access("fail", ACCESS_FINDINGS, counts(28, 1, 2, 4))],
};
const GATE_EVENTS = { 4: [{ decision: "DR-003", gate: "layout", state: "approved", version: "v4" }] };

const versions = VERSIONS.map((v) => ({
  label: `v${v.n}`,
  number: v.n,
  parts: v.parts,
  glb: v.model ? `data/glb/v${v.n}.glb` : null,
  gate_events: GATE_EVENTS[v.n] ?? [],
  sealed: false,
  checks: CHECKS[v.n],
}));

const flow = {
  stage: "detail",
  stages: ["ground", "intent", "concept", "layout", "detail", "verify", "issue", "make"].map((id, index) => ({
    id,
    index,
    title: id[0].toUpperCase() + id.slice(1),
  })),
  phases: [
    { id: "brief", title: "Brief", stages: ["ground", "intent"] },
    { id: "choose", title: "Choose a design", stages: ["concept", "layout"] },
    { id: "develop", title: "Develop and verify", stages: ["detail", "verify"] },
    { id: "issue", title: "Issue a revision", stages: ["issue"] },
    { id: "make", title: "Make and test", stages: ["make"], optional: true, enabled: false },
  ],
  milestones: ["design_freeze", "release"],
  gates: [
    {
      id: "intent",
      stage: "intent",
      state: "approved",
      history: [
        {
          decision: "DR-001",
          title: "INTENT gate: a latch for the toolbox lid",
          date: "2026-11-23",
          state: "approved",
          version: null,
        },
      ],
    },
    {
      id: "variant",
      stage: "concept",
      state: "approved",
      history: [
        {
          decision: "DR-002",
          title: "VARIANT gate: B Cam latch",
          date: "2026-11-24",
          state: "approved",
          version: null,
        },
      ],
    },
    {
      id: "layout",
      stage: "layout",
      state: "approved",
      history: [
        {
          decision: "DR-003",
          title: "LAYOUT gate: hook on the long side",
          date: "2026-11-27",
          state: "approved",
          version: "v4",
        },
      ],
    },
    { id: "design_freeze", stage: "verify", state: "open", history: [] },
    { id: "release", stage: "issue", state: "open", history: [] },
  ],
  commitments: [
    {
      decision: "DR-002",
      version: "v2",
      invalidations: [{ observed_on: "v6", changed: ["scores:A", "interface:IF-002"] }],
    },
  ],
};

const decisions = {
  decisions: [
    {
      id: "DR-001",
      title: "INTENT gate: a latch for the toolbox lid",
      date: "2026-11-23",
      summary: "A printed latch holds the toolbox lid shut against the lid's own spring and releases with one hand.",
      refs: ["REQ-001", "REQ-002"],
    },
    {
      id: "DR-002",
      title: "VARIANT gate: B Cam latch",
      date: "2026-11-24",
      summary: "The cam latch carries the highest weighted score and needs no tool to fit.",
      refs: ["REQ-002"],
    },
    {
      id: "DR-003",
      title: "LAYOUT gate: hook on the long side",
      date: "2026-11-27",
      summary: "The hook sits on the long side, where the lid's spring force is lowest.",
    },
  ],
};

const requirements = {
  requirements: [
    {
      id: "REQ-001",
      text: "The latch holds the lid shut against a 20 N lid spring.",
      priority: "must",
      verification: { method: "T" },
    },
    { id: "REQ-002", text: "The latch opens with one hand.", priority: "must", verification: { method: "D" } },
    { id: "REQ-003", text: "The latch needs no tool to fit.", priority: "should", verification: { method: "I" } },
  ],
};

const CANDIDATES = [
  ["A Spring hook", "spring-hook", [4, 3, 5]],
  ["B Cam latch", "cam-latch", [5, 4, 4]],
  ["C Magnet catch", "magnet-catch", [2, 5, 3]],
];
const CRITERIA = [
  ["Hold against the lid spring, REQ-001", 50],
  ["One-hand release, REQ-002", 30],
  ["Fits without a tool, REQ-003", 20],
];
const scoring = CRITERIA.map(([criterion, weight], i) => ({
  criterion,
  weight: String(weight),
  ...Object.fromEntries(CANDIDATES.map(([name, , s]) => [name, String(s[i])])),
}));
scoring.push({
  criterion: "total",
  weight: "100",
  ...Object.fromEntries(
    CANDIDATES.map(([name, , s]) => [name, String(s.reduce((sum, x, i) => sum + (x * CRITERIA[i][1]) / 5, 0))]),
  ),
});
const concepts = {
  study: "study-latch-concepts",
  images: CANDIDATES.map(([name, slug]) => `data/concepts/concept-${name[0]}-${slug}.svg`),
  scoring,
  handoff: {
    variant: { label: "B · Cam latch" },
    alternatives: [{ label: "A · Spring hook", disposition: "not-chosen" }],
  },
};

const assembly = {
  subassemblies: [
    {
      id: "latch",
      title: "Latch kit",
      parts: ["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004", "DLT-0101", "DLT-0102"],
    },
    { id: "customer-equipment", title: "Customer-furnished reference geometry (not supplied)", parts: ["DLT-0901"] },
  ],
  occurrences: [
    { id: "hook-1", PN: "DLT-0003" },
    { id: "spring-1", PN: "DLT-0102" },
    { id: "cover-1", PN: "DLT-0004" },
  ],
  operations: [
    { id: "op-hook", part: "@hook-1" },
    { id: "op-spring", part: "@spring-1" },
    { id: "op-cover", part: "@cover-1" },
  ],
};

const project = {
  id: "demo-latch",
  use_case: {
    purpose: { value: "Hold the toolbox lid shut and release it with one hand." },
    users: { value: "The owner, at the bench, with one hand free." },
  },
};

const FILES = (label) => ({
  version: label,
  files: [
    {
      id: `${label}/base-plate.stl`,
      name: "base-plate.stl",
      kind: "model",
      format: "STL",
      stage: "detail",
      size: 372,
      url: "data/files/base-plate.stl",
      part: "DLT-0001",
    },
    {
      id: `${label}/cad-result.json`,
      name: "cad-result.json",
      kind: "report",
      format: "JSON",
      stage: "detail",
      size: 61,
      url: "data/files/cad-result.json",
      check: "cad",
    },
    {
      id: `${label}/assembly-guide.md`,
      name: "assembly-guide.md",
      kind: "guide",
      format: "MD",
      stage: "detail",
      size: 93,
      url: "data/files/assembly-guide.md",
    },
    { id: `${label}/assembly.step`, name: "assembly.step", kind: "model", format: "STEP", stage: "layout" },
  ],
});

const round = (x) => Math.round(x * 1000) / 1000;
const metricsOf = (v) => ({
  version: `v${v.n}`,
  parts: Object.fromEntries(
    v.parts.map((pn) => {
      const [x, y, z] = PARTS[pn].size;
      const grow = pn === "DLT-0002" && v.n === 6 ? 1.1 : 1;
      const size = [round(x), round(y * grow), round(z)];
      return [
        pn,
        {
          volume_mm3: round(size[0] * size[1] * size[2]),
          area_mm2: round(2 * (size[0] * size[1] + size[1] * size[2] + size[0] * size[2])),
          bbox_mm: { size },
        },
      ];
    }),
  ),
});

const diffOf = (a, b) => {
  const pa = new Set(VERSIONS[a - 1].parts);
  const pb = new Set(VERSIONS[b - 1].parts);
  const parts = [];
  for (const pn of Object.keys(PARTS)) {
    if (pb.has(pn) && !pa.has(pn)) parts.push({ PN: pn, change: "added", params: [] });
    else if (pa.has(pn) && !pb.has(pn)) parts.push({ PN: pn, change: "removed", params: [] });
    else if (pa.has(pn) && pb.has(pn)) {
      const from = paramAt(pn, a);
      const to = paramAt(pn, b);
      const params = Object.keys(to)
        .filter((k) => from[k] !== to[k])
        .map((name) => ({ name, from: from[name], to: to[name] }));
      if (params.length) parts.push({ PN: pn, change: "changed", params });
    }
  }
  const record = [{ file: "hw/product.yaml", count: 0, changes: [] }];
  if (b === 6) {
    record.push({
      file: "hw/decisions/DR-003.md",
      count: 1,
      changes: [
        {
          path: "summary",
          from: "The hook sits on the long side, where the lid's spring force is lowest.",
          to: "The hook sits on the long side, where the lid's spring force is lowest and the cover clears it.",
        },
      ],
    });
  }
  return { from: `v${a}`, to: `v${b}`, parts, record };
};

const EVENTS = {
  build: [
    { at: 0, type: "record.changed", data: {} },
    { at: 400, type: "build.started", data: { version: "v6" } },
    { at: 900, type: "build.progress", data: { version: "v6", percent: 40, step: "kernel" } },
    { at: 1400, type: "build.progress", data: { version: "v6", percent: 80, step: "checks" } },
    { at: 1900, type: "job.finished", data: { kind: "check", family: "cad", version: "v6", result: "pass" } },
    { at: 2200, type: "glb.released", data: { version: "v6" } },
  ],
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

const sketch = (
  slug,
  shape,
) => `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240" viewBox="0 0 320 240" role="img" aria-label="${slug}">
  <rect width="320" height="240" fill="#f4f1e8"/>
  ${shape}
</svg>
`;
const SKETCHES = {
  "spring-hook": '<path d="M60 180h200M100 180V90q0-30 40-30h40" fill="none" stroke="#222" stroke-width="6"/>',
  "cam-latch":
    '<circle cx="160" cy="110" r="50" fill="none" stroke="#222" stroke-width="6"/><path d="M160 110l70 40" stroke="#222" stroke-width="6"/>',
  "magnet-catch":
    '<rect x="90" y="90" width="60" height="60" fill="none" stroke="#222" stroke-width="6"/><rect x="170" y="90" width="60" height="60" fill="none" stroke="#222" stroke-width="6"/>',
};

// ---- Write ----

const out = async (file, body) => {
  const target = path.join(root, file);
  await mkdir(path.dirname(target), { recursive: true });
  await writeFile(target, body);
};
const json = (file, value) => out(file, `${JSON.stringify(value, null, 2)}\n`);

await rm(root, { recursive: true, force: true });
await json("api/versions.json", { latest: "v6", versions });
await json("api/flow.json", flow);
await json("api/assembly.json", assembly);
await json("api/project.json", project);
await json("api/decisions.json", decisions);
await json("api/requirements.json", requirements);
await json("api/concepts.json", concepts);
await json("api/events.json", EVENTS);
await json("api/parts/index.json", {
  parts: Object.entries(PARTS).map(([PN, p]) => ({ PN, title: p.title, make_buy: p.make ? "make" : "buy" })),
});
for (const [PN, p] of Object.entries(PARTS)) {
  await json(`api/parts/${PN}.json`, {
    part: { PN, make_buy: p.make ? "make" : "buy", material: p.material },
    params: paramAt(PN, 6),
  });
}
for (const v of VERSIONS) {
  await json(`api/files/v${v.n}.json`, FILES(`v${v.n}`));
  await json(`api/metrics/v${v.n}.json`, metricsOf(v));
  if (v.model) await out(`data/glb/v${v.n}.glb`, glb(v.parts));
}
for (const [a, b] of [
  [2, 4],
  [4, 6],
  [2, 6],
])
  await json(`api/diff/v${a}-v${b}.json`, diffOf(a, b));
for (const [name, slug] of CANDIDATES.map(([n, s]) => [n, s]))
  await out(`data/concepts/concept-${name[0]}-${slug}.svg`, sketch(slug, SKETCHES[slug]));
await out(
  "data/files/base-plate.stl",
  `solid base-plate
  facet normal 0 0 -1
    outer loop
      vertex 0 0 0
      vertex 80 0 0
      vertex 0 50 0
    endloop
  endfacet
  facet normal 0 0 1
    outer loop
      vertex 0 0 6
      vertex 0 50 6
      vertex 80 0 6
    endloop
  endfacet
endsolid base-plate
`,
);
await json("data/files/cad-result.json", { family: "cad", result: "pass", outcomes: 13 });
await out("data/files/assembly-guide.md", "# Assembly guide\n\nFit the hook before the cover.\n");
