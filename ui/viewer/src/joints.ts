// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Joint playback (design-v8.8 M6.3b): the scene GLB's joint frames, each a `GlbJointMark` of
// `contracts/viewer/glb-extras.tsp` that holds the joint as the record has it, pose the scene at a value of each
// revolute or prismatic joint. It is the kinematics the kernel's Pinocchio model takes (benchhand_kernel.kinematics),
// so the viewer shows the pose the sweep checks, and it claims nothing: no check reads it.
//
// - What moves with a joint: an occurrence rides on the nearest joint whose `child` is the occurrence or holds it
//   (`arm` holds `arm/ring`). A fixed joint's child rides on whatever its parent rides on. An occurrence no joint's
//   child covers stays where the scene places it.
// - The motion: a revolute joint turns its riders by its value less `nominal`, in degrees, about its `axis` through
//   its `origin`, both in the parent's frame at the parent's pose; a prismatic joint slides them along the axis by the
//   value less `nominal`, in mm. A joint below another moves with it.
// - A value outside `range` is clamped to it. A value that isn't a number, or one for a joint that is fixed or that
//   the scene doesn't hold, is refused.
// - Refusals: a joint whose parent or child names no occurrence, a child two joints share, a loop through the joints,
//   an axis of no length and a nominal outside the range, where a slider over the range couldn't start where the scene
//   shows it (PR #1464 review r1), are each a `JointsError`. Nothing is guessed.
//
// The pivot and the axis are taken from the parent occurrence's world matrix as the GLB places it, which the host
// holds to the scene's placement before it writes the page (benchhand_core.viewer.marks, PR #1464 review r1).
//
// glTF is in metres with Y up, the record in mm with Z up: a point (x, y, z) mm of a frame is (x, z, -y) / 1000 in
// its node's own space.

import { Matrix4, Vector3 } from "three";
import type { GlbJointMark, GlbJointType } from "../../shared/contracts/viewer/glb-extras";

const TYPES: readonly GlbJointType[] = ["revolute", "prismatic", "fixed"];

/** A joint table the scene can't be posed from, or a value no joint takes. */
export class JointsError extends Error {}

/** Whether a joint moves: a revolute or a prismatic one. */
export function moves(joint: GlbJointMark): boolean {
  return joint.type !== "fixed";
}

/** The unit of a joint's values: degrees for a revolute joint, mm for a prismatic one. */
export function unitOf(joint: GlbJointMark): string {
  return joint.type === "revolute" ? "deg" : "mm";
}

function isVector(value: unknown, length: number): value is number[] {
  return Array.isArray(value) && value.length === length && value.every((each) => Number.isFinite(each));
}

function whole(held: Record<string, unknown>): held is Record<string, unknown> & GlbJointMark {
  return (
    typeof held.joint === "string" &&
    TYPES.some((type) => type === held.type) &&
    typeof held.parent === "string" &&
    typeof held.child === "string" &&
    isVector(held.axis, 3) &&
    isVector(held.origin, 3) &&
    Number.isFinite(held.nominal) &&
    isVector(held.range, 2) &&
    held.range[0] <= held.range[1] &&
    typeof held.hidden === "boolean"
  );
}

/**
 * The joint mark of a node's `extras.benchhand`: undefined when the node is no joint frame, and an error when it
 * claims to be one and the mark isn't whole, so a frame the contract refuses never poses the scene.
 */
export function jointMark(mark: unknown): GlbJointMark | undefined {
  if (typeof mark !== "object" || mark === null || !("kind" in mark) || mark.kind !== "joint") return undefined;
  const held = mark as Record<string, unknown>;
  if (!whole(held)) throw new JointsError("a joint frame's mark doesn't hold the whole joint");
  const { joint, type, parent, child, axis, origin, nominal, range, hidden } = held;
  return { kind: "joint", joint, type, parent, child, axis, origin, nominal, range, hidden };
}

/** A point or direction given in mm of a record frame, Z up, in the glTF space of its node: metres, Y up. */
function gltf(value: readonly number[], scale: number): Vector3 {
  return new Vector3(value[0], value[2], -value[1]).multiplyScalar(scale);
}

/** The point `point`, in mm of the frame whose glTF world matrix is `world`, in the glTF world: metres, Y up. */
export function pointIn(world: Matrix4, point: readonly number[]): Vector3 {
  return gltf(point, 1 / 1000).applyMatrix4(world);
}

/** What a scene can be posed at: its moving joints, in the order the GLB lists them, and the poses they give. */
export interface Rig {
  readonly moving: ReadonlyArray<GlbJointMark>;
  /** The value `joint` takes for `value`: clamped to its range. A JointsError for a value or a joint it can't take. */
  clamp(joint: string, value: number): number;
  /** Each occurrence's glTF world matrix with each joint of `values` at its value, clamped, and the rest at nominal. */
  pose(values: ReadonlyMap<string, number>): Map<string, Matrix4>;
}

function covers(child: string, path: string): boolean {
  return path === child || path.startsWith(`${child}/`);
}

/** The joint whose child is `path` or its nearest ancestor. */
function covering(joints: ReadonlyArray<GlbJointMark>, path: string): GlbJointMark | undefined {
  let found: GlbJointMark | undefined;
  for (const joint of joints) {
    if (covers(joint.child, path) && (found === undefined || joint.child.length > found.child.length)) found = joint;
  }
  return found;
}

/** The moving joint `path` rides on, or undefined for the world. */
function ride(joints: ReadonlyArray<GlbJointMark>, path: string, seen: ReadonlySet<string>): string | undefined {
  const joint = covering(joints, path);
  if (joint === undefined) return undefined;
  if (seen.has(joint.joint)) throw new JointsError(`the joints loop through joint ${joint.joint}`);
  if (moves(joint)) return joint.joint;
  return ride(joints, joint.parent, new Set([...seen, joint.joint]));
}

function checkEnds(joints: ReadonlyArray<GlbJointMark>, frames: ReadonlyMap<string, Matrix4>): void {
  const children = new Map<string, string>();
  for (const joint of joints) {
    for (const [side, path] of [
      ["parent", joint.parent],
      ["child", joint.child],
    ] as const) {
      if (!frames.has(path)) throw new JointsError(`the ${side} of joint ${joint.joint}, ${path}, names no occurrence`);
    }
    const other = children.get(joint.child);
    if (other !== undefined) throw new JointsError(`joints ${other} and ${joint.joint} share the child ${joint.child}`);
    children.set(joint.child, joint.joint);
    if (moves(joint) && Math.hypot(...joint.axis) === 0) {
      throw new JointsError(`the axis of joint ${joint.joint} has no length`);
    }
    const [low, high] = joint.range;
    if (!(low <= joint.nominal && joint.nominal <= high)) {
      throw new JointsError(
        `the nominal of joint ${joint.joint}, ${joint.nominal}, is outside its range [${low}, ${high}]`,
      );
    }
  }
}

/** The moving joints, each after the joint its parent rides on. */
function order(byId: ReadonlyMap<string, GlbJointMark>, carrier: ReadonlyMap<string, string | undefined>): string[] {
  const done: string[] = [];
  const visit = (ident: string, path: ReadonlySet<string>): void => {
    if (done.includes(ident)) return;
    if (path.has(ident)) throw new JointsError(`the joints loop through joint ${ident}`);
    const joint = byId.get(ident) as GlbJointMark;
    const above = carrier.get(joint.parent);
    if (above !== undefined) visit(above, new Set([...path, ident]));
    done.push(ident);
  };
  for (const [ident, joint] of byId) if (moves(joint)) visit(ident, new Set());
  return done;
}

/** The motion of `joint` at `value`, in the glTF world, with its parent at its nominal pose `parent`. */
function motion(joint: GlbJointMark, parent: Matrix4, value: number): Matrix4 {
  const axis = gltf(joint.axis, 1).transformDirection(parent);
  const travel = value - joint.nominal;
  if (joint.type === "prismatic") {
    const shift = axis.multiplyScalar(travel / 1000);
    return new Matrix4().makeTranslation(shift.x, shift.y, shift.z);
  }
  const pivot = pointIn(parent, joint.origin);
  return new Matrix4()
    .makeTranslation(pivot.x, pivot.y, pivot.z)
    .multiply(new Matrix4().makeRotationAxis(axis, (travel * Math.PI) / 180))
    .multiply(new Matrix4().makeTranslation(-pivot.x, -pivot.y, -pivot.z));
}

/**
 * The rig of `joints`, the scene GLB's joint frames, over `frames`, each occurrence's glTF world matrix at nominal by
 * its instance path. A JointsError when the joints can't pose the scene.
 */
export function rig(joints: ReadonlyArray<GlbJointMark>, frames: ReadonlyMap<string, Matrix4>): Rig {
  const byId = new Map<string, GlbJointMark>();
  for (const joint of joints) {
    if (byId.has(joint.joint)) throw new JointsError(`the scene has two frames of joint ${joint.joint}`);
    byId.set(joint.joint, joint);
  }
  checkEnds(joints, frames);
  const carrier = new Map<string, string | undefined>();
  for (const path of frames.keys()) carrier.set(path, ride(joints, path, new Set()));
  const sequence = order(byId, carrier);
  const clamp = (ident: string, value: number): number => {
    const joint = byId.get(ident);
    if (joint === undefined) throw new JointsError(`the scene has no joint ${ident}`);
    if (!moves(joint)) throw new JointsError(`joint ${ident} is fixed, so it doesn't move`);
    if (!Number.isFinite(value)) throw new JointsError(`joint ${ident} takes a number, not ${value}`);
    return Math.min(joint.range[1], Math.max(joint.range[0], value));
  };
  const pose = (values: ReadonlyMap<string, number>): Map<string, Matrix4> => {
    const taken = new Map<string, number>();
    for (const [ident, value] of values) taken.set(ident, clamp(ident, value));
    const moved = new Map<string, Matrix4>();
    for (const ident of sequence) {
      const joint = byId.get(ident) as GlbJointMark;
      const above = carrier.get(joint.parent);
      const base = above === undefined ? new Matrix4() : (moved.get(above) as Matrix4).clone();
      const at = taken.get(ident) ?? joint.nominal;
      moved.set(ident, base.multiply(motion(joint, frames.get(joint.parent) as Matrix4, at)));
    }
    const placed = new Map<string, Matrix4>();
    for (const [path, world] of frames) {
      const on = carrier.get(path);
      placed.set(path, on === undefined ? world.clone() : (moved.get(on) as Matrix4).clone().multiply(world));
    }
    return placed;
  };
  return { moving: joints.filter(moves), clamp, pose };
}
