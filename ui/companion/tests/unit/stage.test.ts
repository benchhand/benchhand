// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The scene of one pane at its boundary, the Model the View draws, in Node with no WebGL (bhn-m6bm6): the knob's GLB,
// in the kernel's own shape with no normals and no material in the file, dressed from its parts index. What the
// scene holds is read from `facts()`, the record the canvas carries, so the browser tests keep one WebGL smoke.

import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { describe, expect, it } from "vitest";
import type { MadeOf } from "../../src/look";
import { Model, type PaintSpec } from "../../src/stage";

const knob = path.join(path.dirname(fileURLToPath(import.meta.url)), "../../fixtures/knob");
const words = (list: string) => list.split(" ").filter(Boolean);

/** The knob's 0.2.0 model in a fresh scene: the detailed render's, or the fast preview's. */
async function model(detail: boolean): Promise<Model> {
  const bytes = readFileSync(path.join(knob, "data/glb/0.2.0.glb"));
  const gltf = await new GLTFLoader().parseAsync(
    bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length),
    "",
  );
  const index = JSON.parse(readFileSync(path.join(knob, "api/parts/index@0.2.0.json"), "utf8")) as {
    parts: (MadeOf & { pn: string })[];
  };
  const made = new Map(index.parts.map((p) => [p.pn, p]));
  const m = new Model(detail);
  m.take(gltf.scene as THREE.Object3D, (pn) => made.get(pn));
  return m;
}

/** The viewer's paint with no status: the set screw, a stand-in, see-through; the rest in their own material. */
const standIn =
  (hidden: readonly string[] = []) =>
  (pn: string): PaintSpec | null =>
    hidden.includes(pn) ? { visible: false } : pn === "KNB-0101" ? { opacity: 0.35 } : null;

describe("the detailed render's scene", () => {
  it("dresses each part in the look of its material, smooth over its curves, outlined, edged and casting a shadow", async () => {
    const m = await model(true);
    m.paint(standIn());
    const facts = m.facts();
    // The knob is PETG, the shaft aluminium, the base PLA and the set screw steel (fixtures/knob/api/parts): look.ts's
    // colours of those families. The GLB has no material of its own.
    expect(words(facts.materials)).toEqual([
      "KNB-0001:#6d7b88",
      "KNB-0002:#c3c7cc",
      "KNB-0003:#b3a690",
      "KNB-0101:#9ea3a8",
    ]);
    // Each part has a curved face, shaded smooth from normals worked out per face.
    expect(words(facts.smooth)).toEqual(["KNB-0001", "KNB-0002", "KNB-0003", "KNB-0101"]);
    // Every opaque part has its silhouette and casts a shadow; the see-through set screw has neither, which would show
    // through.
    expect(words(facts.outlined)).toEqual(["KNB-0001", "KNB-0002", "KNB-0003"]);
    expect(words(facts.casters)).toEqual(["KNB-0001", "KNB-0002", "KNB-0003"]);
    expect(words(facts.edged)).toEqual(["KNB-0001", "KNB-0002", "KNB-0003", "KNB-0101"]);
    expect(words(facts.own)).toEqual(["KNB-0001", "KNB-0002", "KNB-0003"]);
  });

  it("casts no shadow, and says nothing of a part, once the part is hidden", async () => {
    const m = await model(true);
    m.paint(standIn(["KNB-0001"]));
    const facts = m.facts();
    expect(words(facts.casters)).toEqual(["KNB-0002", "KNB-0003"]);
    expect(words(facts.materials).some((w) => w.startsWith("KNB-0001:"))).toBe(false);
    m.paint(standIn(["KNB-0001", "KNB-0002", "KNB-0003", "KNB-0101"]));
    expect(m.facts().casters).toBe("");
  });
});

describe("the fast preview's scene", () => {
  it("draws the GLB's own paint and none of the detailed render's material, outline, smoothing or shadow, and keeps the edges", async () => {
    const m = await model(false);
    m.paint(standIn());
    const facts = m.facts();
    // Each part keeps the GLB's own paint, which the knob's file leaves at glTF's default white.
    expect(words(facts.materials)).toEqual([
      "KNB-0001:#ffffff",
      "KNB-0002:#ffffff",
      "KNB-0003:#ffffff",
      "KNB-0101:#ffffff",
    ]);
    for (const name of ["smooth", "outlined", "casters"] as const) expect(words(facts[name]), name).toEqual([]);
    expect(words(facts.edged)).toEqual(["KNB-0001", "KNB-0002", "KNB-0003", "KNB-0101"]);
  });
});
