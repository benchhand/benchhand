// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Poses a scene GLB in Node with the viewer's own code (src/marks.ts, src/joints.ts; design-v8.8 M6.3b) and reports
// what it gives, as JSON on stdout: the moving joints, and for each pose asked, the value each joint takes and where
// each point named lands in the glTF world, or why the pose is refused. It reads the GLB through three.js's
// GLTFLoader, as the page does, so the pose math is checked where no Chrome runs; the page's sliders are
// scripts/probe.mjs's. packages/benchhand-core/tests/viewer drives it.
//
// Usage: node pose.mjs <glb-path> <plan-json>, where the plan is
// [{"values": {"<joint>": <value>}, "points": [["<occurrence>", [x, y, z]]]}], each point in mm of its occurrence.

import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { build } from "esbuild";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const entry = `
export { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
export { sceneMarks } from "./src/marks.ts";
export { pointIn, rig } from "./src/joints.ts";
`;
const bundled = await build({
  stdin: { contents: entry, resolveDir: root, loader: "ts" },
  bundle: true,
  format: "esm",
  platform: "node",
  write: false,
  logLevel: "warning",
});
const viewer = await import(
  `data:text/javascript;base64,${Buffer.from(bundled.outputFiles[0].contents).toString("base64")}`
);

const [glbPath, planText] = process.argv.slice(2);
const bytes = await readFile(glbPath);
const plan = JSON.parse(planText);
const gltf = await new viewer.GLTFLoader().parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength),
  "",
);
gltf.scene.updateMatrixWorld(true);

function report() {
  let marks;
  let posing;
  try {
    marks = viewer.sceneMarks(gltf.scene, gltf.parser);
    posing = viewer.rig(
      marks.joints,
      new Map(marks.occurrences.map((each) => [each.occurrence, each.object.matrixWorld.clone()])),
    );
  } catch (error) {
    return { error: error.message };
  }
  const poses = plan.map(({ values, points }) => {
    try {
      const taken = Object.fromEntries(
        Object.entries(values).map(([joint, value]) => [joint, posing.clamp(joint, value)]),
      );
      const placed = posing.pose(new Map(Object.entries(values)));
      return {
        taken,
        points: points.map(([occurrence, point]) => viewer.pointIn(placed.get(occurrence), point).toArray()),
      };
    } catch (error) {
      return { error: error.message };
    }
  });
  return { moving: posing.moving.map((joint) => joint.joint), poses };
}

console.log(JSON.stringify(report()));
