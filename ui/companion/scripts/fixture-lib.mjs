// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The fixture generator: one project spec in, the bodies `benchhand serve` answers with (contracts/serve/) out, and a
// binary glTF of boxes, or of turned parts, for each version with a kept build. The specs are in make-fixtures.mjs.
// The output is the same bytes every time (no clock, no random numbers).

import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const round = (x) => Math.round(x * 1000) / 1000;
const labelOf = (n) => `0.${n}.0`;
const hash = (n, digit) => `${n}${digit}`.repeat(20);

/** A check result row, in the contract's field order. */
export const row = (check, subject, status, message, extra = {}) => ({
  milestone: "build",
  check,
  subject,
  status,
  ...extra,
  message,
});
export const mm = (quantity, value) => ({ quantity, value, unit: "mm" });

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

/** The twelve edges of a box, as line-segment pairs over its eight corners. */
function boxEdges([w, h, d]) {
  const [x, y, z] = [w / 2, h / 2, d / 2];
  const c = [
    [-x, -y, -z],
    [x, -y, -z],
    [x, y, -z],
    [-x, y, -z],
    [-x, -y, z],
    [x, -y, z],
    [x, y, z],
    [-x, y, z],
  ];
  const pairs = [0, 1, 1, 2, 2, 3, 3, 0, 4, 5, 5, 6, 6, 7, 7, 4, 0, 4, 1, 5, 2, 6, 3, 7];
  return { position: c.flat(), index: pairs };
}

/** What the kernel's assemble stage calls a part's role in the GLB (contracts/viewer/glb-extras): its supply, and
 * `context` for equipment the product is checked against. */
const roleOf = (part) => part.role ?? part.supply;

// ---- Turned parts, in the shape the kernel writes a part: one primitive per B-rep face, positions only, and one LINES
// primitive per B-rep edge, with no material (providers/kernel/src/benchhand_kernel/glb.py). ----

/** Points around the axis of a turned part: every circle is cut into this many steps. */
const TURNS = 32;
/** Steps along a fillet's arc. */
const ARC_STEPS = 6;

/** The (r, y) points of one profile segment, in mm: a `line` from `from` to `to`, or an `arc` round `centre` of
 * `radius` from angle `from` to `to`, in degrees. */
function segmentPoints(seg) {
  if (seg.kind === "line") return [seg.from, seg.to];
  const out = [];
  for (let i = 0; i <= ARC_STEPS; i += 1) {
    const a = ((seg.from + ((seg.to - seg.from) * i) / ARC_STEPS) * Math.PI) / 180;
    out.push([seg.centre[0] + seg.radius * Math.cos(a), seg.centre[1] + seg.radius * Math.sin(a)]);
  }
  return out;
}

/** A profile point turned to angle step `j`, in metres. Every face computes a shared point the same way, so two faces
 * that meet hold the same coordinates there, as the kernel's do. */
const turned = ([r, y], j, M) => {
  const a = (2 * Math.PI * j) / TURNS;
  return [round(r * Math.cos(a)) * M, round(y) * M, round(-r * Math.sin(a)) * M];
};

/** The triangles of one face of a turned part, wound so their normal points away from the axis side the profile
 * leaves on its left. */
function turnedFace(points, M) {
  const position = [];
  for (const p of points) for (let j = 0; j < TURNS; j += 1) position.push(...turned(p, j, M));
  const at = (i, j) => i * TURNS + (j % TURNS);
  const index = [];
  for (let i = 0; i + 1 < points.length; i += 1) {
    const [[r0, y0], [r1, y1]] = [points[i], points[i + 1]];
    if (r0 === 0 && r1 === 0) continue;
    // The outward normal of the profile segment, turned to the quad's middle angle.
    const [nr, ny] = [y1 - y0, -(r1 - r0)];
    for (let j = 0; j < TURNS; j += 1) {
      const a = (2 * Math.PI * (j + 0.5)) / TURNS;
      const want = [nr * Math.cos(a), ny, -nr * Math.sin(a)];
      const quad = [
        [at(i, j), at(i + 1, j), at(i + 1, j + 1)],
        [at(i, j), at(i + 1, j + 1), at(i, j + 1)],
      ];
      for (const tri of quad) {
        const [pa, pb, pc] = tri.map((k) => position.slice(k * 3, k * 3 + 3));
        const u = pb.map((v, k) => v - pa[k]);
        const w = pc.map((v, k) => v - pa[k]);
        const n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]];
        if (Math.hypot(...n) === 0) continue;
        const facing = n[0] * want[0] + n[1] * want[1] + n[2] * want[2];
        index.push(...(facing >= 0 ? tri : [tri[0], tri[2], tri[1]]));
      }
    }
  }
  return { position, index };
}

/** The circle a profile point turns into, as line-segment pairs: a B-rep edge where two faces meet. */
function turnedEdge(point, M) {
  const position = [];
  for (let j = 0; j < TURNS; j += 1) position.push(...turned(point, j, M));
  const index = [];
  for (let j = 0; j < TURNS; j += 1) index.push(j, (j + 1) % TURNS);
  return { position, index };
}

/** A turned part: one face per profile segment, and an edge circle at each point where two segments meet off the
 * axis. */
function turnedPart(profile, M) {
  const faces = profile.map((seg) => turnedFace(segmentPoints(seg), M));
  const edges = [];
  for (let i = 0; i + 1 < profile.length; i += 1) {
    const joint = segmentPoints(profile[i]).at(-1);
    if (joint[0] > 0) edges.push(turnedEdge(joint, M));
  }
  return { faces, edges };
}

const bounds = (position) => {
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < position.length; i += 3)
    for (let k = 0; k < 3; k += 1) {
      min[k] = Math.min(min[k], position[i + k]);
      max[k] = Math.max(max[k], position[i + k]);
    }
  return { min, max };
};

/** Write a turned part's faces and edges into the GLB being built, and give its occurrence node's index. `profile(n)`
 * is the part's profile in version `n`, and `rotation` an optional quaternion of its occurrence. */
function turnedNode(pn, part, n, { push, accessors, meshes, nodes }, M) {
  const shape = turnedPart(part.profile(n), M);
  const primitive = (g, mode) => {
    const at = accessors.length;
    const { min, max } = bounds(g.position);
    accessors.push(
      {
        bufferView: push(new Float32Array(g.position), 34962),
        componentType: 5126,
        count: g.position.length / 3,
        type: "VEC3",
        min,
        max,
      },
      { bufferView: push(new Uint16Array(g.index), 34963), componentType: 5123, count: g.index.length, type: "SCALAR" },
    );
    return { attributes: { POSITION: at }, indices: at + 1, mode };
  };
  meshes.push({ name: "faces", primitives: shape.faces.map((f) => primitive(f, 4)) });
  nodes.push({ name: "faces", mesh: meshes.length - 1 });
  const faces = nodes.length - 1;
  meshes.push({ name: "edges", primitives: shape.edges.map((e) => primitive(e, 1)) });
  nodes.push({ name: "edges", mesh: meshes.length - 1 });
  const occurrence = part.occurrence ?? pn.toLowerCase();
  nodes.push({
    name: `${pn}@${occurrence}`,
    translation: part.at.map((v) => v * M),
    ...(part.rotation ? { rotation: part.rotation } : {}),
    children: [faces, nodes.length - 1],
    extras: { benchhand: { kind: "occurrence", pn, occurrence, role: roleOf(part), hidden: false } },
  });
  return nodes.length - 1;
}

/** A version's GLB in the shape the kernel's assemble stage writes it: in metres, one `assembly` group, and per
 * placed part an occurrence node `<PN>@<occurrence>` with its `extras.benchhand` mark (kind, pn, role, hidden), whose
 * children are its `faces` (triangles) and its `edges` (lines). A part marked `noModel` is left out, as the real
 * lamp-fdm-full build leaves out its existing upper link. */
function glb(PARTS, pns, n) {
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
  const M = 0.001; // mm to the GLB's metres
  const occurrences = [];
  for (const pn of pns) {
    const part = PARTS[pn];
    if (part.noModel) continue;
    if (part.profile) {
      occurrences.push(turnedNode(pn, part, n, { push, accessors, meshes, nodes }, M));
      continue;
    }
    const size = part.size.map((v) => v * M);
    const g = boxGeometry(size);
    const e = boxEdges(size);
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
    nodes.push({ name: "faces", mesh: meshes.length - 1 });
    const faces = nodes.length - 1;
    const lines = accessors.length;
    accessors.push(
      {
        bufferView: push(new Float32Array(e.position), 34962),
        componentType: 5126,
        count: e.position.length / 3,
        type: "VEC3",
        min: g.min,
        max: g.max,
      },
      { bufferView: push(new Uint16Array(e.index), 34963), componentType: 5123, count: e.index.length, type: "SCALAR" },
    );
    meshes.push({ primitives: [{ attributes: { POSITION: lines }, indices: lines + 1, mode: 1 }] });
    nodes.push({ name: "edges", mesh: meshes.length - 1 });
    const occurrence = part.occurrence ?? pn.toLowerCase();
    nodes.push({
      name: `${pn}@${occurrence}`,
      translation: part.at.map((v) => v * M),
      children: [faces, nodes.length - 1],
      extras: { benchhand: { kind: "occurrence", pn, occurrence, role: roleOf(part), hidden: false } },
    });
    occurrences.push(nodes.length - 1);
  }
  nodes.push({
    name: "assembly",
    children: occurrences,
    extras: { benchhand: { kind: "group", key: "product", hidden: false } },
  });
  const bin = Buffer.concat(chunks);
  const json = Buffer.from(
    JSON.stringify({
      asset: { version: "2.0", generator: "benchhand companion fixtures" },
      scene: 0,
      scenes: [{ nodes: [nodes.length - 1] }],
      nodes,
      meshes,
      ...(materials.length ? { materials } : {}),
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

/** The fate serve shows of a concept whose round file says `status`: none while the decision is neither accepted nor
 * rejected, and `chosen` only under an accepted one (preview/api_explorations.py `_fate`). */
const fateOf = (status, decisionStatus) => {
  if (decisionStatus !== "accepted" && decisionStatus !== "rejected") return null;
  return status === "chosen" && decisionStatus !== "accepted" ? null : status;
};

/** The weighted total of a concept as a percentage, null when a criterion has no score (project/explorations.py
 * `concept_total`). */
const totalOf = (concept, criteria, scale) => {
  const scores = concept.scores ?? {};
  const scored = criteria.filter((c) => Object.hasOwn(scores, c.id)).length;
  if (!criteria.length || scored < criteria.length) return { percent: null, scored, of: criteria.length };
  const weighted = criteria.reduce((sum, c) => sum + c.weight * scores[c.id], 0);
  const weights = criteria.reduce((sum, c) => sum + c.weight, 0);
  return { percent: (100 * weighted) / (scale * weights), scored, of: criteria.length };
};

const encoded = (version, filePath) =>
  `/api/files/${[version, ...filePath.split("/")].map(encodeURIComponent).join("/")}`;

/** The bodies of `/api/explorations` and of `/api/explorations/<EX>` for the explorations of `version`, whose decisions
 * read as `decisions` (each with the status the server gives it). `first` is the version that holds them first. */
export function explorationBodies(version, first, explorations, decisions) {
  const statusOf = (id) => (id ? (decisions.find((d) => d.decision.id === id)?.status ?? null) : null);
  const entries = explorations.map((e) => ({
    id: e.file.id,
    path: `explorations/${e.folder}`,
    file: e.file,
    rounds: e.rounds.length,
    first_version: first,
  }));
  const details = explorations.map((e, at) => ({
    version,
    exploration: entries[at],
    rounds: e.rounds.map((r) => {
      const status = statusOf(r.decision);
      const scale = e.file.scale ?? 5;
      const criteria = r.criteria ?? [];
      return {
        path: `explorations/${e.folder}/round-${String(r.round).padStart(2, "0")}.toml`,
        round: r,
        decision_status: status,
        fate_shown: status === "accepted" || status === "rejected",
        concepts: r.concepts.map((c) => {
          const total = totalOf(c, criteria, scale);
          return {
            id: c.id,
            fate: fateOf(c.status, status),
            total,
            incomplete: total.of > 0 && total.percent === null,
            sketch: c.sketch
              ? {
                  path: `explorations/${e.folder}/${c.sketch}`,
                  url: encoded(version, `explorations/${e.folder}/${c.sketch}`),
                }
              : null,
          };
        }),
        first_version: first,
      };
    }),
  }));
  return { list: { version, explorations: entries }, details };
}

const countsOf = (rows) => {
  const counts = { pass: 0, fail: 0, warn: 0, unknown: 0, not_applicable: 0 };
  for (const r of rows) counts[r.status] += 1;
  return counts;
};

/**
 * Write `spec` below `root`. A spec holds:
 * - `PARTS`: by part number, `title`, `supply` (make, buy or existing), `color`, `size` and `at` of its box, and
 *   optionally `material` and `process` (a made part's default to petg and fdm), and a turned part's `profile(n)` in
 *   version `n` and its `rotation`, which replace the box with faces in the kernel's own GLB shape;
 * - `VERSIONS`: `n`, `parts` and `model` (a kept build, so a model and check rows);
 * - `PARAMS`: by part, each parameter's value, or a list of its value in each version;
 * - `checkRows(n)`, `project`, `flow`, `messageOf(n)`;
 * - `requirements` and `decisions`: the rows of the newest version's `/api/requirements` and `/api/decisions`;
 * - `entityChanges`: whether a compare lists the parameter changes as entity changes, as the real server does;
 * - `partFiles`: whether each version has a `parts/<PN>` body for each of its parts;
 * - `noStep`: `{ n, pn }`, a build that holds no STEP for a part, so its compare of that part is unknown;
 * - `explorations`: each exploration of the newest version as `{ folder, file, rounds }`, `rounds` the round files as
 *   they are in the tree; `/api/explorations` and `/api/explorations/<EX>` are made from them (`explorationBodies`).
 */
export async function generate(spec, root) {
  const { PARTS, VERSIONS, PARAMS } = spec;
  const paramAt = (pn, n) =>
    Object.fromEntries(Object.entries(PARAMS[pn] ?? {}).map(([k, v]) => [k, Array.isArray(v) ? v[n - 1] : v]));
  const checkRows = (n) => spec.checkRows(n, VERSIONS[n - 1]);

  const versions = VERSIONS.map((v) => ({
    version: labelOf(v.n),
    tag: `v${labelOf(v.n)}`,
    tag_object: hash(v.n, "a"),
    version_commit: hash(v.n, "b"),
    previous: v.n === 1 ? null : labelOf(v.n - 1),
    message: spec.messageOf(v.n),
    author: "agent",
    created_at: `2026-12-2${v.n}T10:00:00Z`,
    summary: spec.messageOf(v.n),
    build: v.model ? { build_commit: hash(v.n, "c"), counts: countsOf(checkRows(v.n)) } : null,
  }));

  const partsIndex = (n) => ({
    version: labelOf(n),
    parts: VERSIONS[n - 1].parts.map((pn) => {
      const p = PARTS[pn];
      if (p.supply === "make")
        return { pn, title: p.title, supply: "make", material: p.material ?? "petg", process: p.process ?? "fdm" };
      return { pn, title: p.title, supply: p.supply, ...(p.material ? { material: p.material } : {}) };
    }),
  });

  /** A parts-index row as a part.toml: the row without its part number, which the file name carries. */
  const partFile = ({ pn: _pn, ...fields }) => fields;

  const filesOf = (n) => ({
    version: labelOf(n),
    version_commit: hash(n, "b"),
    files: [
      { path: "benchhand.toml", size: 412 },
      ...VERSIONS[n - 1].parts
        .filter((pn) => PARTS[pn].supply === "make")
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
    const entityChanges = [];
    for (const pn of Object.keys(PARTS)) {
      if (pb.has(pn) && !pa.has(pn)) rows.push({ pn, state: "added" });
      else if (pa.has(pn) && !pb.has(pn)) rows.push({ pn, state: "removed" });
      else if (pa.has(pn) && pb.has(pn)) {
        const from = paramAt(pn, a);
        const to = paramAt(pn, b);
        const changed = Object.keys(to).some((k) => JSON.stringify(from[k]) !== JSON.stringify(to[k]));
        if (spec.entityChanges) {
          for (const k of Object.keys(to)) {
            if (JSON.stringify(from[k]) !== JSON.stringify(to[k])) {
              entityChanges.push({
                kind: "parameter",
                key: `${pn}/${k}`,
                field: "value",
                op: "changed",
                before: from[k],
                after: to[k],
                reasons: [],
              });
            }
          }
        }
        const missing = spec.noStep && [a, b].includes(spec.noStep.n) && spec.noStep.pn === pn;
        if (!built || missing) {
          rows.push({
            pn,
            state: "unknown",
            method: "unknown",
            reason: "diff.no_geometry",
            message: missing
              ? `the kept build of ${labelOf(spec.noStep.n)} holds no STEP for ${pn}`
              : `a version in this compare has no kept build, so ${pn} has no geometry to compare`,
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
      entities: { changes: entityChanges, machines: [], reasons: [], bump: null },
      parts: rows,
      budget_s: 25,
      complete: rows.every((r) => r.state !== "unknown" && r.state !== "error"),
    };
  };

  const out = async (file, body) => {
    const target = path.join(root, file);
    await mkdir(path.dirname(target), { recursive: true });
    await writeFile(target, body);
  };
  const json = (file, value) => out(file, `${JSON.stringify(value, null, 2)}\n`);

  await json("api/project.json", spec.project);
  await json("api/versions.json", { versions, previous: labelOf(VERSIONS.length) });
  await json("api/flow.json", spec.flow);
  const newest = VERSIONS.at(-1);
  await json("api/requirements.json", {
    version: labelOf(newest.n),
    build_commit: newest.model ? hash(newest.n, "c") : null,
    requirements: spec.requirements,
  });
  await json("api/decisions.json", { version: labelOf(newest.n), decisions: spec.decisions });
  const bodies = explorationBodies(labelOf(newest.n), labelOf(1), spec.explorations, spec.decisions);
  await json("api/explorations.json", bodies.list);
  for (const body of bodies.details) await json(`api/explorations/${body.exploration.id}.json`, body);
  await json("api/parts/index.json", partsIndex(VERSIONS.length));
  for (const v of VERSIONS) {
    await json(`api/parts/index@${labelOf(v.n)}.json`, partsIndex(v.n));
    await json(`api/files/${labelOf(v.n)}.json`, filesOf(v.n));
    for (const pn of spec.partFiles ? v.parts : []) {
      const body = {
        version: labelOf(v.n),
        pn,
        part: { ...partFile(partsIndex(v.n).parts.find((p) => p.pn === pn)), parameters: paramAt(pn, v.n) },
        entities: [],
      };
      if (Object.keys(body.part.parameters).length === 0) delete body.part.parameters;
      await json(`api/parts/${pn}@${labelOf(v.n)}.json`, body);
    }
    if (v.model) {
      await json(`api/checks/${labelOf(v.n)}.json`, {
        version: labelOf(v.n),
        build_commit: hash(v.n, "c"),
        checks: { format: "benchhand.checks/1", version_commit: hash(v.n, "b"), checks: checkRows(v.n) },
      });
      await out(`data/glb/${labelOf(v.n)}.glb`, glb(PARTS, v.parts, v.n));
    }
  }
  for (let a = 1; a <= VERSIONS.length; a += 1)
    for (let b = a + 1; b <= VERSIONS.length; b += 1)
      await json(`api/diff/${labelOf(a)}-${labelOf(b)}.json`, compareOf(a, b));
}
