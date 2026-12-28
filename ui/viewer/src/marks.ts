// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The marks of a loaded scene GLB (design-v8.8 M6.3a, M6.3b): each node the kernel marked an occurrence, with its
// object, and each joint frame, read from the glTF node's own definition as the host checks it
// (benchhand_core.viewer.marks), never from `userData`, where three.js merges a scene's and a mesh's extras too (PR
// #1443 review r2). The page and the pose harness (scripts/pose.mjs) read a GLB through this one module.

import type { Object3D } from "three";
import type { GLTFParser } from "three/examples/jsm/loaders/GLTFLoader.js";
import type { GlbJointMark, GlbOccurrenceMark } from "../../shared/contracts/viewer/glb-extras";
import { jointMark } from "./joints";
import { occurrenceMark } from "./roles";

/** An occurrence of the scene: its mark and the object three.js made of its node. */
export interface MarkedOccurrence extends GlbOccurrenceMark {
  readonly object: Object3D;
}

/** What the marks of a scene GLB hold: its occurrences and its joint frames, each in the order the scene reaches it. */
export interface SceneMarks {
  readonly occurrences: MarkedOccurrence[];
  readonly joints: GlbJointMark[];
}

/** The mark in the `extras.benchhand` of a glTF node definition, parsed: an occurrence, a joint frame, or neither. */
function markOf(node: unknown): { occurrence?: GlbOccurrenceMark; joint?: GlbJointMark } {
  if (typeof node !== "object" || node === null || !("extras" in node)) return {};
  const extras = node.extras;
  if (typeof extras !== "object" || extras === null || !("benchhand" in extras)) return {};
  return { occurrence: occurrenceMark(extras.benchhand), joint: jointMark(extras.benchhand) };
}

/** The occurrences and the joint frames of the scene `root` that `parser` loaded. A mark the contract refuses is an error. */
export function sceneMarks(root: Object3D, parser: GLTFParser): SceneMarks {
  const nodes: unknown = parser.json.nodes;
  const found: SceneMarks = { occurrences: [], joints: [] };
  root.traverse((object) => {
    const index = parser.associations.get(object)?.nodes;
    if (index === undefined || !Array.isArray(nodes)) return;
    const { occurrence, joint } = markOf(nodes[index]);
    if (occurrence !== undefined) found.occurrences.push({ ...occurrence, object });
    if (joint !== undefined) found.joints.push(joint);
  });
  return found;
}
