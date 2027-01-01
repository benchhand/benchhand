// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Picking on the model (bhn-oog1i): a ray reaches every part drawn under it, small and nested ones too, in a GLB
// of the kernel's shape, where each part is an occurrence node in metres with its faces and its edge lines.

import * as THREE from "three";
import { describe, expect, it, vi } from "vitest";

// pick.ts reads state.ts, which reads the hash and the stored choices as it loads.
vi.stubGlobal("location", new URL("http://127.0.0.1:4100/"));
vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined });

const { partsAlong } = await import("../../src/pick");

/** An occurrence as the kernel writes it: `<PN>@<occurrence>` holding its faces and its edges, `size` metres across. */
function occurrence(pn: string, size: number, at: [number, number, number]): THREE.Group {
  const node = new THREE.Group();
  node.name = `${pn}@${pn.toLowerCase()}`;
  node.position.set(...at);
  const box = new THREE.BoxGeometry(size, size, size);
  const faces = new THREE.Mesh(box, new THREE.MeshStandardMaterial());
  faces.name = "faces";
  const edges = new THREE.LineSegments(new THREE.EdgesGeometry(box), new THREE.LineBasicMaterial());
  edges.name = "edges";
  node.add(faces, edges);
  return node;
}

/** A ray down the z axis from z = 1 m, through x, y. */
function rayAt(x: number, y: number): THREE.Raycaster {
  return new THREE.Raycaster(new THREE.Vector3(x, y, 1), new THREE.Vector3(0, 0, -1));
}

function assembly(): THREE.Group {
  const root = new THREE.Group();
  root.name = "assembly";
  // A base 100 mm across beside the ray, and a 4 mm bushing nested in a sub-assembly on it.
  const sub = new THREE.Group();
  sub.name = "arm_sub";
  sub.add(occurrence("LMP-0009", 0.004, [0, 0, 0]));
  root.add(occurrence("LMP-0001", 0.1, [0.2, 0, 0.5]), sub);
  root.updateMatrixWorld(true);
  return root;
}

describe("partsAlong", () => {
  it("picks a small nested part under the ray, never a big part whose edges pass within a metre of it", () => {
    expect(partsAlong(rayAt(0, 0), [assembly()], new Set(), () => false)).toEqual(["LMP-0009"]);
  });

  it("finds nothing where no part's faces are, though edge lines are near", () => {
    expect(partsAlong(rayAt(0.05, 0.05), [assembly()], new Set(), () => false)).toEqual([]);
  });

  it("skips a part that is hidden or not drawn, and puts customer equipment after the product's own parts", () => {
    const root = assembly();
    const inFront = occurrence("LMP-0004", 0.02, [0, 0, 0.3]);
    root.add(inFront);
    root.updateMatrixWorld(true);
    expect(partsAlong(rayAt(0, 0), [root], new Set(["LMP-0004"]), () => false)).toEqual(["LMP-0009", "LMP-0004"]);
    expect(partsAlong(rayAt(0, 0), [root], new Set(), (pn) => pn === "LMP-0004")).toEqual(["LMP-0009"]);
    inFront.visible = false;
    expect(partsAlong(rayAt(0, 0), [root], new Set(), () => false)).toEqual(["LMP-0009"]);
  });
});
