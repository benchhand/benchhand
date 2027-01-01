// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The 3D view: three.js over a version's GLB. Meshes carry the instance name `<PN> <title>` that the record's
// part map records, so picking resolves a mesh to a part number. One or two views share one camera and one set of
// orbit controls.

import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { type GLTF, GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { fetchRecord, isLocalUrl, LIMITS, recordUrl } from "./url";

// A URL a GLB names for a buffer or an image goes through the same origin rule as the GLB itself (url.ts): the
// loader may read what the page made from the GLB's own bytes, and what the record server serves, and nothing else.
// A refused URL becomes one no request is made for, so the load fails instead of reaching another origin.
const manager = new THREE.LoadingManager();
manager.setURLModifier((url) => (isLocalUrl(url) || recordUrl(url) ? url : "about:invalid"));
const loader = new GLTFLoader(manager);

/** A version's model: fetched on the page's origin with no redirect followed (url.ts), then parsed. */
async function loadModel(url: string): Promise<GLTF> {
  const bytes = await fetchRecord(url, LIMITS.file);
  const base = THREE.LoaderUtils.extractUrlBase(recordUrl(url) ?? url);
  return loader.parseAsync(bytes.buffer, base);
}
const PN = /[A-Z]{2,5}-\d{4}/;

/** The part number a picked object belongs to: the nearest ancestor whose name carries one. */
export function partOf(object: THREE.Object3D | null): string | null {
  for (let o = object; o; o = o.parent) {
    const match = o.name.match(PN);
    if (match) return match[0];
  }
  return null;
}

/** What an occurrence is to the viewer, as the GLB's `extras.benchhand` mark names it (contracts/viewer/glb-extras):
 * `make`, `buy`, `existing`, `context`, `tooling` or `construction`. Null when no ancestor carries a mark. */
export function roleOf(object: THREE.Object3D | null): string | null {
  for (let o = object; o; o = o.parent) {
    const mark = (o.userData as { benchhand?: { kind?: unknown; role?: unknown } }).benchhand;
    if (mark?.kind === "occurrence" && typeof mark.role === "string") return mark.role;
  }
  return null;
}

/** The roles whose geometry stands in for a part the product doesn't make: a bought part's vendor shape, a part that
 * already exists, and the environment the product is checked against. They are drawn in the stand-in style. */
export const STAND_IN_ROLES: ReadonlySet<string> = new Set(["buy", "existing", "context", "tooling"]);

/** How one part is drawn: a colour and an opacity, a glow, or hidden; `dim` fades the part's own colour toward it. */
export interface PaintSpec {
  color?: string;
  opacity?: number;
  visible?: boolean;
  emissive?: string;
  glow?: number;
  dim?: string;
}
export type Look = (pn: string) => PaintSpec | null | undefined;

/** A mesh with the material the GLB gave it, kept so a part can return to its own paint. */
export type PartMesh = THREE.Mesh<THREE.BufferGeometry, THREE.Material | THREE.Material[]>;
const baseOf = (mesh: PartMesh): THREE.Material => {
  const base = mesh.userData.base as THREE.Material | undefined;
  if (!base) throw new Error("a part mesh lost its own material");
  return base;
};

export class View {
  readonly container: HTMLElement;
  readonly renderer: THREE.WebGLRenderer;
  readonly scene = new THREE.Scene();
  readonly camera: THREE.PerspectiveCamera;
  root: THREE.Object3D | null = null;
  parts = new Map<string, PartMesh[]>();
  /** Each part's edge lines, which show and hide with its faces. */
  edges = new Map<string, THREE.Object3D[]>();
  /** Each part's role, from its occurrence mark. */
  roles = new Map<string, string>();
  /** Each occurrence's instance path -> its part, from its occurrence mark: a pair result names its two paths. */
  occurrences = new Map<string, string>();

  constructor(container: HTMLElement, camera: THREE.PerspectiveCamera, label: string) {
    this.container = container;
    this.camera = camera;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    const el = this.renderer.domElement;
    el.tabIndex = 0;
    el.setAttribute("role", "application");
    el.setAttribute("aria-roledescription", "3D view");
    el.setAttribute(
      "aria-label",
      `${label}. Arrow keys orbit, Shift with the arrows pans, plus and minus zoom, 0 resets.`,
    );
    container.append(el);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8a80, 2.2));
    const key = new THREE.DirectionalLight(0xffffff, 1.6);
    key.position.set(1, 2, 1.5);
    this.scene.add(key);
    new ResizeObserver(() => this.resize()).observe(container);
  }

  resize(): void {
    const { clientWidth: w, clientHeight: h } = this.container;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  /** Load a GLB into this view, replacing the last one. The camera is shared and left where it is. */
  async load(url: string): Promise<THREE.Object3D> {
    const gltf = await loadModel(url);
    if (this.root) this.scene.remove(this.root);
    this.root = gltf.scene;
    this.parts = new Map();
    this.edges = new Map();
    this.roles = new Map();
    this.occurrences = new Map();
    this.root.traverse((o) => {
      const mark = (o.userData as { benchhand?: { kind?: unknown; pn?: unknown; occurrence?: unknown } }).benchhand;
      if (mark?.kind === "occurrence" && typeof mark.pn === "string" && typeof mark.occurrence === "string")
        this.occurrences.set(mark.occurrence, mark.pn);
      const pn = partOf(o);
      if (o instanceof THREE.Line || o instanceof THREE.Points) {
        if (pn) this.edges.set(pn, [...(this.edges.get(pn) ?? []), o]);
        return;
      }
      if (!(o instanceof THREE.Mesh)) return;
      const mesh = o as PartMesh;
      mesh.userData.pn = pn;
      mesh.userData.base = mesh.material;
      if (!pn) return;
      this.parts.set(pn, [...(this.parts.get(pn) ?? []), mesh]);
      const role = roleOf(mesh);
      if (role) this.roles.set(pn, role);
    });
    this.scene.add(this.root);
    return this.root;
  }

  /** Paint every mesh: `look(pn)` returns a paint spec, or null for the GLB's own material. */
  paint(look: Look): void {
    for (const [pn, meshes] of this.parts) {
      const spec = look(pn);
      for (const mesh of meshes) {
        mesh.visible = spec?.visible ?? true;
        const own = !spec || (!spec.color && !spec.dim && spec.opacity === undefined);
        mesh.material = own || !spec ? baseOf(mesh) : materialFor(spec, baseOf(mesh));
      }
      for (const line of this.edges.get(pn) ?? []) line.visible = spec?.visible ?? true;
    }
  }

  render(): void {
    this.renderer.render(this.scene, this.camera);
  }
  dispose(): void {
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
  }
}

/** A material for one paint spec. `dim` names a colour the part's own colour fades toward. */
function materialFor(spec: PaintSpec, base: THREE.Material): THREE.MeshStandardMaterial {
  const baseColor = base instanceof THREE.MeshStandardMaterial ? base.color.clone() : new THREE.Color(0x999999);
  const color = spec.color ? new THREE.Color(spec.color) : baseColor;
  if (spec.dim) color.lerp(new THREE.Color(spec.dim), 0.4);
  const opacity = spec.opacity ?? 1;
  return new THREE.MeshStandardMaterial({
    color,
    transparent: opacity < 1,
    opacity,
    depthWrite: opacity >= 1,
    metalness: 0.1,
    roughness: 0.7,
    emissive: spec.emissive ? new THREE.Color(spec.emissive) : new THREE.Color(0),
    emissiveIntensity: spec.emissive ? (spec.glow ?? 0.35) : 0,
  });
}

/** Load a GLB scene without a renderer (the overlay's removed parts). */
export async function loadScene(url: string): Promise<THREE.Group> {
  return (await loadModel(url)).scene;
}

const ORBIT_STEP = Math.PI / 24;
const PAN_STEP = 0.05;
const ZOOM_STEP = 0.85;

/** Modifier keys OrbitControls reads to swap a drag's action: Shift, Ctrl or Cmd turns a pan into a turn and back. */
const SWAP_KEYS: ReadonlySet<PropertyKey> = new Set(["ctrlKey", "metaKey", "shiftKey"]);

/** Keep each button to its own action whatever key is held: the left drag always turns and the right always pans.
 * OrbitControls swaps them under Shift, Ctrl or Cmd; its mouse-down handler sees the press with those keys up. */
function holdButtons(controls: OrbitControls): void {
  const inner = controls as unknown as { _onMouseDown: (e: PointerEvent) => void };
  const own = inner._onMouseDown;
  inner._onMouseDown = (e) =>
    own(
      new Proxy(e, {
        get: (target, key) => {
          if (SWAP_KEYS.has(key)) return false;
          const value: unknown = Reflect.get(target, key);
          return typeof value === "function" ? value.bind(target) : value;
        },
      }),
    );
}

/** One or two views over one camera and one set of orbit controls. */
export class Stage {
  host: HTMLElement;
  readonly camera = new THREE.PerspectiveCamera(35, 1, 0.0005, 50);
  views: View[] = [];
  fitted = false;
  target = new THREE.Vector3();
  allControls: OrbitControls[] = [];

  constructor(host: HTMLElement) {
    this.host = host;
    const loop = () => {
      for (const c of this.allControls) c.update();
      for (const v of this.views) v.render();
      requestAnimationFrame(loop);
    };
    loop();
  }

  /** The control that steers the camera: the first view's. */
  private get controls(): OrbitControls {
    const c = this.allControls[0];
    if (!c) throw new Error("the stage has no view");
    return c;
  }

  setViews(labels: string[]): void {
    for (const v of this.views) v.dispose();
    for (const c of this.allControls) c.dispose();
    this.host.replaceChildren();
    this.views = labels.map((label) => {
      const cell = document.createElement("div");
      cell.className = "view";
      const tag = document.createElement("span");
      tag.className = "tag label";
      tag.textContent = label;
      cell.append(tag);
      this.host.append(cell);
      return new View(cell, this.camera, `3D view, ${label}`);
    });
    for (const v of this.views) v.renderer.domElement.addEventListener("keydown", (e) => this.key(e));
    // One orbit control per view, all on the shared camera and one shared target, so a drag in either view
    // turns both. A control made on pointerdown would miss that pointerdown and never start the drag.
    this.allControls = this.views.map((v) => {
      const c = new OrbitControls(this.camera, v.renderer.domElement);
      c.target = this.target;
      // The CAD viewer's buttons: the left drags orbit, the right drags pan, the wheel zooms. A click without a drag
      // picks (pick.ts); the right button opens no menu.
      c.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
      c.enableZoom = true;
      c.enablePan = true;
      holdButtons(c);
      return c;
    });
  }

  /** Frame the product's own parts once; a later load keeps the camera (the hot-swap rule). A pane taller than wide
   * moves the camera back by its aspect, so the model fits the pane's width too. `skip` names parts left out of the
   * frame: customer equipment around the product. */
  fit(force = false, skip: ReadonlySet<string> = new Set()): void {
    const view = this.views[0];
    if (!view?.root || (this.fitted && !force)) return;
    for (const v of this.views) v.resize();
    const box = new THREE.Box3();
    for (const [pn, meshes] of view.parts) {
      if (skip.has(pn)) continue;
      for (const m of meshes) box.expandByObject(m);
    }
    if (box.isEmpty()) box.setFromObject(view.root);
    const size = box.getSize(new THREE.Vector3()).length();
    const centre = box.getCenter(new THREE.Vector3());
    const pane = view.container;
    const aspect = pane.clientWidth && pane.clientHeight ? pane.clientWidth / pane.clientHeight : 1;
    const back = Math.max(1, 1.2 / aspect);
    this.camera.position.copy(centre).add(new THREE.Vector3(0.9, 0.6, 1.1).multiplyScalar(size * back));
    this.camera.near = size / 200;
    this.camera.far = size * 40 * back;
    this.camera.updateProjectionMatrix();
    this.target.copy(centre);
    this.fitted = true;
  }

  /** Aim at one part without moving the camera's distance. */
  focus(pn: string): void {
    const meshes = this.views[0]?.parts.get(pn);
    if (!meshes) return;
    const box = new THREE.Box3();
    for (const m of meshes) box.expandByObject(m);
    const centre = box.getCenter(new THREE.Vector3());
    this.camera.position.add(centre.clone().sub(this.controls.target));
    this.target.copy(centre);
  }

  /** Frame one part: aim at it from the direction the camera looks now, at the distance that fits it in the pane.
   * The shown version's view is asked first, then the compared one's (side by side), so an added or a removed part
   * frames too. False when no view has geometry of it. */
  frame(pn: string): boolean {
    const view = [...this.views].reverse().find((v) => v.parts.get(pn)?.length);
    const meshes = view?.parts.get(pn);
    if (!view || !meshes?.length) return false;
    const box = new THREE.Box3();
    for (const m of meshes) box.expandByObject(m);
    if (box.isEmpty()) return false;
    const size = Math.max(box.getSize(new THREE.Vector3()).length(), 1e-6);
    const centre = box.getCenter(new THREE.Vector3());
    const pane = view.container;
    const aspect = pane.clientWidth && pane.clientHeight ? pane.clientWidth / pane.clientHeight : 1;
    const distance =
      (size / 2 / Math.tan(THREE.MathUtils.degToRad(this.camera.fov / 2))) * Math.max(1, 1 / aspect) * 1.4;
    const dir = this.camera.position.clone().sub(this.controls.target).normalize();
    if (dir.lengthSq() === 0) dir.set(0.9, 0.6, 1.1).normalize();
    this.target.copy(centre);
    this.camera.position.copy(centre).add(dir.multiplyScalar(distance));
    this.camera.near = Math.min(this.camera.near, size / 200);
    this.camera.updateProjectionMatrix();
    return true;
  }

  /** Turn the camera round the target by whole steps: `left` and `up` are -1, 0 or 1. */
  orbit(left: number, up: number): void {
    const offset = this.camera.position.clone().sub(this.controls.target);
    const s = new THREE.Spherical().setFromVector3(offset);
    s.theta -= left * ORBIT_STEP;
    s.phi = THREE.MathUtils.clamp(s.phi - up * ORBIT_STEP, 0.05, Math.PI - 0.05);
    this.camera.position.copy(this.controls.target).add(offset.setFromSpherical(s));
  }

  /** Slide the camera and the target together by whole steps, each a fraction of their distance. */
  pan(right: number, up: number): void {
    const d = this.camera.position.distanceTo(this.controls.target) * PAN_STEP;
    const move = new THREE.Vector3()
      .setFromMatrixColumn(this.camera.matrix, 0)
      .multiplyScalar(right * d)
      .add(new THREE.Vector3().setFromMatrixColumn(this.camera.matrix, 1).multiplyScalar(up * d));
    this.camera.position.add(move);
    this.target.add(move);
  }

  /** Move the camera toward the target (`steps` above 0) or away from it. */
  zoom(steps: number): void {
    const offset = this.camera.position
      .clone()
      .sub(this.controls.target)
      .multiplyScalar(ZOOM_STEP ** steps);
    this.camera.position.copy(this.controls.target).add(offset);
  }

  /** The keyboard on a focused view: arrows orbit, Shift and arrows pan, + and - zoom, 0 resets. */
  key(e: KeyboardEvent): void {
    const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[e.key];
    if (dir && e.shiftKey) this.pan(dir[0] ?? 0, dir[1] ?? 0);
    else if (dir) this.orbit(dir[0] ?? 0, dir[1] ?? 0);
    else if (e.key === "+" || e.key === "=") this.zoom(1);
    else if (e.key === "-" || e.key === "_") this.zoom(-1);
    else if (e.key === "0" || e.key === "Home") this.fit(true, this.skip);
    else return;
    e.preventDefault();
  }

  /** Parts the 0 key leaves out of the frame. */
  skip: ReadonlySet<string> = new Set();
}
