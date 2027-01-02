// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// How the model looks (bhn-jddrf): each part in its own material, smooth-shaded at the record's tessellation, with
// dark edges and a silhouette outline, lit by a soft room light over a ground shadow. A status (a check's mark, a
// change) never repaints a part: it draws the part's outline and edges in the status colour, and a label names it
// (labels.ts). The materials are muted, below `MATERIAL_SATURATION`, so no material reads as a status colour.
//
// The kernel writes a part's GLB as one primitive per B-rep face, positions only, with one LINES primitive per B-rep
// edge and no material (providers/kernel/src/benchhand_kernel/glb.py). Vertex normals worked out per primitive are
// therefore smooth inside a face and break at every face border, where the B-rep has its edge.

import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { mergeGeometries, mergeVertices } from "three/examples/jsm/utils/BufferGeometryUtils.js";

/** A part's surface: its colour (sRGB hex), how metallic and how rough it is. */
export interface Appearance {
  color: string;
  metalness: number;
  roughness: number;
}
/** What the record says a part is made of: its `part.toml` `material` and `supply`, as `/api/parts/index` serves them. */
export interface MadeOf {
  material?: string | undefined;
  supply?: string | undefined;
}

const plastic = (color: string, roughness = 0.55): Appearance => ({ color, metalness: 0, roughness });
const metal = (color: string, roughness = 0.35): Appearance => ({ color, metalness: 1, roughness });

/** The look of each material family, by a word of a material id. The record holds no colour of its own (neither
 * `project/part` nor `project/materials` has one), so a material id is matched word by word against this table. */
const FAMILIES: ReadonlyArray<readonly [readonly string[], Appearance]> = [
  [["petg", "pet"], plastic("#6d7b88", 0.45)],
  [["pla"], plastic("#b3a690")],
  [["abs", "asa"], plastic("#d4d0c6")],
  [["pc", "polycarbonate"], plastic("#aab6bd", 0.35)],
  [["tpu", "rubber"], plastic("#3b3d40", 0.8)],
  [["pa", "pa6", "pa12", "nylon"], plastic("#dcd8ce", 0.6)],
  [["pom", "acetal", "delrin", "pp", "hdpe"], plastic("#e3e1dc", 0.5)],
  [["aluminium", "aluminum", "al", "6061", "6082", "7075"], metal("#c3c7cc", 0.4)],
  [["steel", "stainless", "ss", "a2", "a4", "304", "316", "zinc"], metal("#9ea3a8", 0.32)],
  [["brass"], metal("#a89d80", 0.3)],
  [["copper"], metal("#a08a7e", 0.3)],
  [["bronze"], metal("#9a8c76", 0.35)],
  [["titanium"], metal("#8f9192", 0.4)],
  [["wood", "plywood", "birch", "oak", "mdf"], plastic("#a8977f", 0.75)],
];
/** A bought part with no material: hardware, drawn as steel. */
const HARDWARE = metal("#9ea3a8", 0.32);
/** A part whose material the record doesn't name, or one that is there already: a neutral matte grey. */
const NEUTRAL = plastic("#a7a39b", 0.7);
/** Muted colours for a material id no family knows, picked by the id's hash so it always looks the same. */
const UNKNOWN = ["#8a8f84", "#8f8690", "#858d8d", "#948a80", "#84899a", "#8f8b7e", "#8d8282", "#808a84"];
/** The most HSL saturation a material colour has. The status colours (tokens.css) are well above it, so a part's own
 * material never reads as a check's mark or a change. */
export const MATERIAL_SATURATION = 0.2;
/** Every colour a part's own material can take. */
export const MATERIAL_COLOURS: readonly string[] = [
  ...FAMILIES.map(([, look]) => look.color),
  HARDWARE.color,
  NEUTRAL.color,
  ...UNKNOWN,
];

const hashOf = (text: string): number =>
  [...text].reduce((h, ch) => Math.imul(h ^ ch.charCodeAt(0), 16777619), 2166136261);

/** The look of a part from what the record says it is made of. */
export function appearanceOf(part: MadeOf | undefined): Appearance {
  const id = part?.material?.trim().toLowerCase();
  if (!id) return part?.supply === "buy" ? HARDWARE : NEUTRAL;
  const words = new Set(id.split(/[^a-z0-9]+/).filter(Boolean));
  for (const [names, look] of FAMILIES) if (names.some((n) => words.has(n))) return look;
  return plastic(UNKNOWN[(hashOf(id) >>> 0) % UNKNOWN.length] ?? NEUTRAL.color);
}

// ---- Materials ----

/** The colour of the edges and the silhouette of a part that no status marks. */
export const EDGE_COLOUR = "#1f2329";
/** How strongly the selection shows on a part: the emissive intensity of its glow in each look, and how far the
 * detailed render turns the surface toward the selection colour. */
export const SELECT_GLOW = { detail: 0.4, preview: 0.3, blend: 0.6 };
/** The outline width in CSS pixels: a plain part's silhouette, and a part a status marks. */
export const OUTLINE_PX = { plain: 1.25, status: 3 };

const faceMaterials = new Map<string, THREE.MeshStandardMaterial>();
/** The one material of each look: the part's face material before any paint. Faces sit a hair behind their edge lines
 * in the depth buffer, so an edge is never cut up by the face it borders. */
export function faceMaterial(look: Appearance): THREE.MeshStandardMaterial {
  const key = `${look.color}|${look.metalness}|${look.roughness}`;
  let m = faceMaterials.get(key);
  if (!m) {
    m = new THREE.MeshStandardMaterial({
      color: new THREE.Color(look.color),
      metalness: look.metalness,
      roughness: look.roughness,
      polygonOffset: true,
      polygonOffsetFactor: 1,
      polygonOffsetUnits: 1,
    });
    faceMaterials.set(key, m);
  }
  return m;
}

const lineMaterials = new Map<string, THREE.LineBasicMaterial>();
/** The material of an edge line, in `colour`. */
export function edgeMaterial(colour: string = EDGE_COLOUR): THREE.LineBasicMaterial {
  let m = lineMaterials.get(colour);
  if (!m) {
    m = new THREE.LineBasicMaterial({ color: new THREE.Color(colour), transparent: true, opacity: 0.85 });
    lineMaterials.set(colour, m);
  }
  return m;
}

/** The silhouette: a part's hull drawn from behind, pushed out along its averaged normals by a fixed number of screen
 * pixels, so it shows as a line round the part's outline and its folds whatever the zoom. */
const HULL_VERTEX = `
uniform float width;
uniform float scale;
uniform vec2 resolution;
void main() {
  vec4 clip = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  vec3 n = normalize(normalMatrix * normal);
  vec2 dir = (projectionMatrix * vec4(n, 0.0)).xy;
  float len = length(dir);
  if (len > 1e-6) clip.xy += dir / len * width * scale * 2.0 / resolution * clip.w;
  gl_Position = clip;
}`;
const HULL_FRAGMENT = `
uniform vec3 colour;
void main() {
  gl_FragColor = vec4(colour, 1.0);
  #include <colorspace_fragment>
}`;

/** The outline material of one colour and width in CSS pixels. The drawing buffer's resolution and pixel ratio are set
 * before each draw. */
export function outlineMaterial(colour: string, widthPx: number): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    uniforms: {
      colour: { value: new THREE.Color(colour) },
      width: { value: widthPx },
      scale: { value: 1 },
      resolution: { value: new THREE.Vector2(1, 1) },
    },
    vertexShader: HULL_VERTEX,
    fragmentShader: HULL_FRAGMENT,
    side: THREE.BackSide,
  });
}

// ---- Geometry ----

/** Give a face primitive its smooth normals, unless the file gave it some. A geometry shared by several occurrences is
 * worked out once. */
export function smooth(geometry: THREE.BufferGeometry): void {
  if (!geometry.getAttribute("normal")) geometry.computeVertexNormals();
}

/** The points of two faces that meet are merged when they lie within this of each other, in metres (1 µm). */
const WELD_M = 1e-6;
const hulls = new WeakMap<THREE.BufferGeometry, THREE.BufferGeometry>();

/** One part's hull: its face primitives merged into one welded mesh with normals averaged over the faces that meet, so
 * the pushed-out hull has no crack along an edge. Null when the faces can't be merged. Kept per first face geometry,
 * so the occurrences of a part share one hull. */
export function hullOf(faces: readonly THREE.Mesh[]): THREE.BufferGeometry | null {
  const first = faces[0]?.geometry;
  if (!first) return null;
  const known = hulls.get(first);
  if (known) return known;
  const parts = faces.map((m) => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", m.geometry.getAttribute("position"));
    if (m.geometry.index) g.setIndex(m.geometry.index);
    return g;
  });
  // Merging needs every part indexed or none.
  const merged = mergeGeometries(
    parts.every((g) => g.index) ? parts : parts.map((g) => (g.index ? g.toNonIndexed() : g)),
  );
  if (!merged) return null;
  const hull = mergeVertices(merged, WELD_M);
  hull.computeVertexNormals();
  hulls.set(first, hull);
  return hull;
}

/** A face's borders as lines: each B-rep face is its own primitive, so its open border is where the B-rep has its
 * edges. Kept per face geometry, so the occurrences of a part share them. */
const borders = new WeakMap<THREE.BufferGeometry, THREE.EdgesGeometry>();
export function bordersOf(face: THREE.BufferGeometry): THREE.EdgesGeometry {
  let b = borders.get(face);
  if (!b) {
    // Borders always show; inside a face, only a fold sharper than this (a flat face's tessellation has none).
    b = new THREE.EdgesGeometry(face, 40);
    borders.set(face, b);
  }
  return b;
}

// ---- Light and ground ----

/** The room light for a renderer: soft light from every side, which also gives metal something to reflect. */
const rooms = new WeakMap<THREE.WebGLRenderer, THREE.Texture>();
export function roomLight(renderer: THREE.WebGLRenderer): THREE.Texture {
  let room = rooms.get(renderer);
  if (!room) {
    const pmrem = new THREE.PMREMGenerator(renderer);
    const scene = new RoomEnvironment();
    room = pmrem.fromScene(scene, 0.04, 0.1, 100, { size: 64 }).texture;
    pmrem.dispose();
    rooms.set(renderer, room);
  }
  return room;
}

/** The ground under the model: a plane that shows only the shadow the model casts on it. */
export function groundPlane(): THREE.Mesh {
  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(1, 1),
    new THREE.ShadowMaterial({ opacity: 0.2, depthWrite: false }),
  );
  ground.name = "ground";
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;
  ground.renderOrder = -1;
  ground.raycast = () => {};
  return ground;
}

/** Put the ground just under `box` and the key light above it, with a shadow camera that covers the box. */
export function placeGround(ground: THREE.Object3D, key: THREE.DirectionalLight, box: THREE.Box3): void {
  if (box.isEmpty()) return;
  const size = box.getSize(new THREE.Vector3());
  const centre = box.getCenter(new THREE.Vector3());
  const reach = Math.max(size.x, size.y, size.z);
  ground.position.set(centre.x, box.min.y - reach * 0.002, centre.z);
  ground.scale.setScalar(reach * 6);
  key.target.position.copy(centre);
  // Nearly overhead and a little behind, so the shadow lies under the model and a little toward the viewer, where it
  // grounds the model instead of falling out of sight behind it.
  key.position.copy(centre).add(new THREE.Vector3(-0.2, 1, -0.25).normalize().multiplyScalar(reach * 2));
  const cam = key.shadow.camera;
  cam.left = -reach;
  cam.right = reach;
  cam.top = reach;
  cam.bottom = -reach;
  cam.near = reach * 0.1;
  cam.far = reach * 4;
  cam.updateProjectionMatrix();
  key.shadow.bias = -0.0005;
  key.shadow.normalBias = reach * 0.002;
}
