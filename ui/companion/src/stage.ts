// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The 3D view: three.js over a version's GLB. Meshes carry the instance name `<PN> <title>` that the record's
// part map records, so picking resolves a mesh to a part number. One or two views share one camera and one set of
// orbit controls.

import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { type GLTF, GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import {
  appearanceOf,
  bordersOf,
  EDGE_COLOUR,
  edgeMaterial,
  faceMaterial,
  groundPlane,
  hullOf,
  type MadeOf,
  OUTLINE_PX,
  outlineMaterial,
  placeGround,
  roomLight,
  smooth,
  SELECT_GLOW,
} from "./look";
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
/** A GLB node's occurrence mark (contracts/viewer/glb-extras): its instance path and its part number, or null. */
export function occurrenceOf(o: THREE.Object3D): { occurrence: string; pn: string } | null {
  const mark = (o.userData as { benchhand?: { kind?: unknown; pn?: unknown; occurrence?: unknown } }).benchhand;
  return mark?.kind === "occurrence" && typeof mark.pn === "string" && typeof mark.occurrence === "string"
    ? { occurrence: mark.occurrence, pn: mark.pn }
    : null;
}

export const STAND_IN_ROLES: ReadonlySet<string> = new Set(["buy", "existing", "context", "tooling"]);

/** How one part is drawn: a colour and an opacity, or hidden; `dim` fades the part's own colour toward it. `tint` is a
 * status colour (a check's mark, a change): it never repaints the part's material, but outlines the part in it (look.ts),
 * and the fast preview paints it. `select` is the selection colour, a cue of its own that never replaces the status:
 * a glow over the part. `shade` is the surface colour Shade by gives the part (viewer.ts), over its own material. */
export interface PaintSpec {
  color?: string;
  opacity?: number;
  visible?: boolean;
  tint?: string;
  dim?: string;
  select?: string;
  shade?: string;
}
/** What a view drew for one part: the status colour its outline or edges show (`tint`, on `hull` or `edges`), and
 * whether its selection glow shows. Nothing for a hidden part. */
export interface Drawn {
  tint?: string;
  on?: "hull" | "edges" | "paint";
  /** The Shade by colour its surface shows. */
  shade?: string;
  selected: boolean;
}
export type Look = (pn: string) => PaintSpec | null | undefined;
/** What the record says each part is made of, by part number: the look of its own material. */
export type MadeOfPart = (pn: string) => MadeOf | undefined;

/** A mesh with the material the GLB gave it, kept so a part can return to its own paint. */
export type PartMesh = THREE.Mesh<THREE.BufferGeometry, THREE.Material | THREE.Material[]>;
const baseOf = (mesh: PartMesh): THREE.Material => {
  const base = mesh.userData.base as THREE.Material | undefined;
  if (!base) throw new Error("a part mesh lost its own material");
  return base;
};

/** Give a part's face mesh its look: smooth normals at its own tessellation and the material of what it is made of,
 * kept as its own paint. */
export function dress(mesh: PartMesh, pn: string, madeOf: MadeOfPart): void {
  smooth(mesh.geometry);
  mesh.userData.pn = pn;
  mesh.userData.base = faceMaterial(appearanceOf(madeOf(pn)));
  mesh.material = mesh.userData.base as THREE.Material;
  mesh.castShadow = true;
  mesh.receiveShadow = true;
}

const outlines = new Map<string, THREE.ShaderMaterial>();
const bufferSize = new THREE.Vector2();
/** The outline material of a status colour, or the plain silhouette's. */
function outlineFor(tint: string | undefined): THREE.ShaderMaterial {
  const key = tint ?? "";
  let m = outlines.get(key);
  if (!m) {
    m = outlineMaterial(tint ?? EDGE_COLOUR, tint ? OUTLINE_PX.status : OUTLINE_PX.plain);
    outlines.set(key, m);
  }
  return m;
}

/** A hull that draws one occurrence's outline, beside its face meshes and in their frame. It is never picked and
 * casts no shadow. */
function outlineOf(faces: PartMesh[]): THREE.Mesh | null {
  const first = faces[0];
  const geometry = hullOf(faces);
  if (!first?.parent || !geometry) return null;
  const hull = new THREE.Mesh(geometry, outlineFor(undefined));
  hull.name = "outline";
  hull.position.copy(first.position);
  hull.quaternion.copy(first.quaternion);
  hull.scale.copy(first.scale);
  hull.raycast = () => {};
  hull.onBeforeRender = (renderer, _scene, _camera, _geometry, material) => {
    const m = material as THREE.ShaderMaterial;
    renderer.getDrawingBufferSize(bufferSize);
    m.uniforms.resolution?.value.copy(bufferSize);
    if (m.uniforms.scale) m.uniforms.scale.value = renderer.getPixelRatio();
    m.uniformsNeedUpdate = true;
  };
  first.parent.add(hull);
  return hull;
}

/** What a view's scene says it holds (`View` puts it on its canvas): each shown part's own material colour
 * (`materials`, `PN:#rrggbb`), the parts drawn with a curved face shaded smooth (`smooth`), with a silhouette outline
 * (`outlined`) and with dark edge lines (`edged`), the parts that cast a shadow on the ground (`casters`), and the
 * parts drawn in their own material now, with no paint over it (`own`). Each is a sorted, space-separated list. */
export interface SceneFacts {
  materials: string;
  smooth: string;
  own: string;
  outlined: string;
  edged: string;
  casters: string;
}

/** One view's scene without a renderer: a version's model, each part dressed in its look with its outline and
 * edges, the lights and the ground, and the paint over them. `View` draws it; a test reads it in Node. */
export class Model {
  readonly scene = new THREE.Scene();
  root: THREE.Object3D | null = null;
  parts = new Map<string, PartMesh[]>();
  /** Each part's edge lines, which show and hide with its faces. */
  edges = new Map<string, THREE.Object3D[]>();
  /** Each part's role, from its occurrence mark. */
  roles = new Map<string, string>();
  /** Each occurrence's instance path -> its part, from its occurrence mark: a pair result names its two paths. */
  occurrences = new Map<string, string>();
  /** Each part's outline hulls, one per occurrence, which show with its faces while they are opaque. */
  outlines = new Map<string, THREE.Mesh[]>();
  /** The key light, and in the detailed render the ground its shadow falls on. */
  readonly key = new THREE.DirectionalLight(0xffffff, 1.6);
  readonly ground = groundPlane();
  /** The fast preview's fill light; the detailed render is lit by the room instead. */
  readonly fill = new THREE.HemisphereLight(0xffffff, 0x8a8a80, 2.2);
  /** Which look the view draws: the detailed render, or the fast preview (the GLB's own paint, flat, unlit by the
   * room, no outline and no shadow). */
  readonly detail: boolean;
  /** The paint materials this view made, by spec and own material: dropped with the view. */
  protected readonly paints = new Map<string, THREE.MeshStandardMaterial>();

  constructor(detail = false) {
    this.detail = detail;
    this.key.name = "key";
    this.scene.add(this.key, this.key.target);
    if (detail) {
      // The key light casts the model's shadow on the ground.
      this.key.castShadow = true;
      this.key.shadow.mapSize.set(2048, 2048);
      this.key.shadow.radius = 4;
      this.scene.add(this.ground);
    } else {
      this.key.position.set(1, 2, 1.5);
      this.scene.add(this.fill);
    }
  }

  /** Take a parsed GLB's scene, replacing the last. The detailed render dresses each part in the look of what `madeOf`
   * says it is made of, and outlines it. */
  take(root: THREE.Object3D, madeOf: MadeOfPart = () => undefined): THREE.Object3D {
    if (this.root) this.scene.remove(this.root);
    this.root = root;
    this.parts = new Map();
    this.edges = new Map();
    this.roles = new Map();
    this.occurrences = new Map();
    this.outlines = new Map();
    const faces = new Map<THREE.Object3D, { pn: string; meshes: PartMesh[] }>();
    this.root.traverse((o) => this.collect(o, faces, madeOf));
    this.scene.add(this.root);
    if (!this.detail) return this.root;
    this.addOutlines(faces.values());
    this.root.updateMatrixWorld(true);
    const box = new THREE.Box3();
    for (const meshes of this.parts.values()) for (const m of meshes) box.expandByObject(m);
    placeGround(this.ground, this.key, box);
    return this.root;
  }
  /** Take one node of a loaded GLB: its occurrence mark, its edge lines, or a part's face mesh, which is dressed and
   * kept with the other faces of its occurrence in `faces`. */
  private collect(
    o: THREE.Object3D,
    faces: Map<THREE.Object3D, { pn: string; meshes: PartMesh[] }>,
    madeOf: MadeOfPart,
  ): void {
    const mark = occurrenceOf(o);
    if (mark) this.occurrences.set(mark.occurrence, mark.pn);
    const pn = partOf(o);
    if (o instanceof THREE.Line || o instanceof THREE.Points) {
      if (pn) this.edges.set(pn, [...(this.edges.get(pn) ?? []), o]);
      if (this.detail) o.material = edgeMaterial();
      return;
    }
    if (!(o instanceof THREE.Mesh)) return;
    const mesh = o as PartMesh;
    mesh.userData.pn = pn;
    mesh.userData.base = mesh.material;
    if (!pn) return;
    if (this.detail) dress(mesh, pn, madeOf);
    this.parts.set(pn, [...(this.parts.get(pn) ?? []), mesh]);
    const at = mesh.parent ?? mesh;
    const group = faces.get(at) ?? { pn, meshes: [] };
    group.meshes.push(mesh);
    faces.set(at, group);
    const role = roleOf(mesh);
    if (role) this.roles.set(pn, role);
  }

  /** One outline hull for each occurrence's faces. */
  private addOutlines(groups: Iterable<{ pn: string; meshes: PartMesh[] }>): void {
    for (const { pn, meshes } of groups) {
      const hull = outlineOf(meshes);
      if (hull) this.outlines.set(pn, [...(this.outlines.get(pn) ?? []), hull]);
    }
  }

  /** Paint every mesh: `look(pn)` returns a paint spec, or null for the part's own material. A see-through part casts
   * no shadow. Returns what was drawn for each part shown, so a caller reports the cue on screen, not the one asked. */
  paint(look: Look): Map<string, Drawn> {
    const drawn = new Map<string, Drawn>();
    for (const [pn, meshes] of this.parts) {
      const d = this.paintPart(pn, meshes, look(pn));
      if (d) drawn.set(pn, d);
    }
    return drawn;
  }

  /** What the scene holds, so a test reads the look without reading pixels (`SceneFacts`). */
  facts(): SceneFacts {
    const shown = [...this.parts].filter(([, meshes]) => meshes.some((m) => m.visible));
    const list = (test: (pn: string, meshes: PartMesh[]) => boolean) =>
      shown
        .filter(([pn, meshes]) => test(pn, meshes))
        .map(([pn]) => pn)
        .sort()
        .join(" ");
    const materials = shown
      .map(([pn, meshes]) => {
        const base = meshes[0]?.userData.base as THREE.Material | undefined;
        return base instanceof THREE.MeshStandardMaterial
          ? `${pn}:#${base.color.getHexString(THREE.SRGBColorSpace)}`
          : "";
      })
      .filter(Boolean)
      .sort()
      .join(" ");
    const shadows = this.detail && this.key.castShadow && this.ground.parent === this.scene;
    return {
      materials,
      smooth: list((_, meshes) => meshes.some((m) => curvedSmooth(m.geometry))),
      own: list((_, meshes) => meshes.every((m) => m.material === baseOf(m))),
      outlined: list((pn) => (this.outlines.get(pn) ?? []).some((h) => h.visible)),
      edged: list((pn) => (this.edges.get(pn) ?? []).some((l) => l.visible)),
      casters: shadows ? list((_, meshes) => meshes.some((m) => m.visible && m.castShadow)) : "",
    };
  }

  private paintPart(pn: string, meshes: PartMesh[], spec: PaintSpec | null | undefined): Drawn | null {
    const visible = spec?.visible ?? true;
    const opaque = (spec?.opacity ?? 1) >= 1;
    for (const mesh of meshes) {
      mesh.visible = visible;
      mesh.castShadow = opaque;
      mesh.material = ownPaint(spec) ? baseOf(mesh) : this.material(spec ?? {}, baseOf(mesh));
    }
    const tint = visible ? spec?.tint : undefined;
    const on = this.detail
      ? this.outline(pn, meshes, visible, opaque, tint)
      : this.previewCue(pn, meshes, visible, spec);
    if (!visible) return null;
    return {
      ...(tint && on ? { tint, on } : {}),
      ...(spec?.shade ? { shade: spec.shade } : {}),
      selected: !!spec?.select,
    };
  }

  /** A part's status in the detailed render: its hull outline in the status colour while the part is opaque. A
   * see-through part draws no hull, which would show through it, so its status draws its faces' borders instead, as does
   * a part with no hull. Where the status shows, or undefined. */
  private outline(
    pn: string,
    meshes: PartMesh[],
    visible: boolean,
    opaque: boolean,
    tint: string | undefined,
  ): Drawn["on"] {
    const hulls = this.outlines.get(pn) ?? [];
    for (const hull of hulls) {
      hull.visible = visible && opaque;
      hull.material = outlineFor(tint);
    }
    for (const line of this.edges.get(pn) ?? []) line.visible = visible;
    const onHull = opaque && hulls.length > 0;
    const edged = statusBorders(meshes, onHull ? undefined : tint);
    return tint ? (onHull ? "hull" : edged ? "edges" : undefined) : undefined;
  }

  /** A part's status in the fast preview: its paint, and its faces' borders in the status colour too where the paint
   * can't carry it: a see-through part, a selected one, which is painted in the selection colour, and a shaded one. */
  private previewCue(
    pn: string,
    meshes: PartMesh[],
    visible: boolean,
    spec: PaintSpec | null | undefined,
  ): Drawn["on"] {
    for (const line of this.edges.get(pn) ?? []) line.visible = visible;
    const tint = visible ? spec?.tint : undefined;
    const borders = (spec?.opacity ?? 1) < 1 || !!spec?.select || !!spec?.shade;
    const edged = statusBorders(meshes, borders ? tint : undefined);
    return tint ? (edged ? "edges" : borders ? undefined : "paint") : undefined;
  }

  /** The material of one paint spec over a part's own material, made once per pair in this view and dropped with it. */
  private material(spec: PaintSpec, base: THREE.Material): THREE.MeshStandardMaterial {
    const key = `${base.uuid}|${spec.color ?? ""}|${spec.dim ?? ""}|${spec.tint ?? ""}|${spec.select ?? ""}|${spec.shade ?? ""}|${spec.opacity ?? 1}`;
    let m = this.paints.get(key);
    if (!m) {
      m = (this.detail ? materialFor : previewMaterial)(spec, base);
      this.paints.set(key, m);
    }
    return m;
  }
}

/** A model drawn in a pane: its canvas, the WebGL renderer and the camera the panes share. */
export class View extends Model {
  readonly container: HTMLElement;
  readonly renderer: THREE.WebGLRenderer;
  readonly camera: THREE.PerspectiveCamera;

  constructor(container: HTMLElement, camera: THREE.PerspectiveCamera, label: string, detail = false) {
    super(detail);
    this.container = container;
    this.camera = camera;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    const el = this.renderer.domElement;
    el.tabIndex = 0;
    el.setAttribute("role", "application");
    el.setAttribute("aria-roledescription", "3D view");
    // Which look the view draws, so a test can read it without reading pixels.
    el.dataset.look = detail ? "detail" : "preview";
    el.setAttribute(
      "aria-label",
      `${label}. Arrow keys orbit, Shift with the arrows pans, plus and minus zoom, 0 resets.`,
    );
    container.append(el);
    if (detail) this.light();
    new ResizeObserver(() => this.resize()).observe(container);
  }

  /** The detailed render's light: soft light from the room on every side, and the shadow the key light casts. */
  private light(): void {
    this.renderer.toneMapping = THREE.NeutralToneMapping;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    // The model stands still while the camera moves: its shadow map is drawn again only when a load or a paint asks.
    this.renderer.shadowMap.autoUpdate = false;
    this.scene.environment = roomLight(this.renderer);
  }

  resize(): void {
    const { clientWidth: w, clientHeight: h } = this.container;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  /** Load a GLB into this view, replacing the last one. The detailed render dresses each part in the look of what
   * `madeOf` says it is made of, and outlines it. The camera is shared and left where it is. */
  async load(url: string, madeOf: MadeOfPart = () => undefined): Promise<THREE.Object3D> {
    const root = this.take((await loadModel(url)).scene, madeOf);
    this.renderer.shadowMap.needsUpdate = true;
    return root;
  }

  /** Paint every mesh (`Model.paint`), draw the shadow map again once, and say on the canvas what the scene holds. */
  override paint(look: Look): Map<string, Drawn> {
    const drawn = super.paint(look);
    // Visibility and shadow casting may have changed: the shadow map is drawn again once, not every frame.
    this.renderer.shadowMap.needsUpdate = true;
    Object.assign(this.renderer.domElement.dataset, this.facts());
    return drawn;
  }

  render(): void {
    this.renderer.render(this.scene, this.camera);
  }
  dispose(): void {
    for (const m of this.paints.values()) m.dispose();
    this.paints.clear();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
  }
}

/** Whether a face is shaded smooth over a curve: it has vertex normals, and they point more than a degree apart. A flat
 * face's normals are all one; a face drawn flat has none of its own. */
function curvedSmooth(geometry: THREE.BufferGeometry): boolean {
  const normals = geometry.getAttribute("normal");
  if (!normals || normals.count < 2) return false;
  const first = new THREE.Vector3().fromBufferAttribute(normals, 0);
  const n = new THREE.Vector3();
  for (let i = 1; i < normals.count; i += 1)
    if (n.fromBufferAttribute(normals, i).dot(first) < Math.cos(Math.PI / 180)) return true;
  return false;
}

/** Show each face's borders in `tint`, or hide them with no tint. True when any border line is drawn. The lines are
 * made the first time a part needs them, as children of its faces, so they move and hide with them. */
function statusBorders(meshes: PartMesh[], tint: string | undefined): boolean {
  let drawn = false;
  for (const mesh of meshes) {
    let lines = mesh.userData.borders as THREE.LineSegments | undefined;
    if (!tint) {
      if (lines) lines.visible = false;
      continue;
    }
    if (!lines) {
      lines = new THREE.LineSegments(bordersOf(mesh.geometry), edgeMaterial(tint));
      lines.name = "status-edges";
      lines.raycast = () => {};
      mesh.add(lines);
      mesh.userData.borders = lines;
    }
    lines.material = edgeMaterial(tint);
    lines.visible = true;
    drawn ||= (lines.geometry.getAttribute("position")?.count ?? 0) > 0;
  }
  return drawn;
}

/** Whether a spec leaves a part in its own material: no spec, or one that only shows or hides it. */
const ownPaint = (spec: PaintSpec | null | undefined): boolean =>
  !spec || (!spec.color && !spec.dim && !spec.tint && !spec.select && !spec.shade && spec.opacity === undefined);
/** A material for one paint spec over a part's own material. `color` replaces the colour, `shade` replaces that, `dim`
 * fades it toward its colour, `select` turns it most of the way to the selection colour and makes it glow, and `opacity` below 1 makes it
 * see-through. A status (`tint`) never touches the surface: the outline carries it. The own material's metal and
 * roughness stay. */
function materialFor(spec: PaintSpec, base: THREE.Material): THREE.MeshStandardMaterial {
  const m =
    base instanceof THREE.MeshStandardMaterial
      ? base.clone()
      : new THREE.MeshStandardMaterial({ color: 0x999999, metalness: 0.1, roughness: 0.7 });
  if (spec.color) m.color.set(spec.color);
  if (spec.shade) m.color.set(spec.shade);
  if (spec.dim) m.color.lerp(new THREE.Color(spec.dim), 0.4);
  const opacity = spec.opacity ?? 1;
  m.transparent = opacity < 1;
  m.opacity = opacity;
  m.depthWrite = opacity >= 1;
  // The selection takes over most of the surface and glows: it reads at a glance, and the status stays on the outline.
  // Over a shade it only glows, so the surface keeps the shade the legend counts it under.
  if (spec.select && !spec.shade) m.color.lerp(new THREE.Color(spec.select), SELECT_GLOW.blend);
  m.emissive = new THREE.Color(spec.select ?? 0);
  m.emissiveIntensity = spec.select ? SELECT_GLOW.detail : 0;
  return m;
}

/** The fast preview's material for one paint spec: the shade, else the selection colour, else the status colour, else
 * the fade, painted over the part's own, and the selection's glow over that. A shade stays on the surface under the
 * selection, so the legend's count of it holds. */
function previewMaterial(spec: PaintSpec, base: THREE.Material): THREE.MeshStandardMaterial {
  const color = base instanceof THREE.MeshStandardMaterial ? base.color.clone() : new THREE.Color(0x999999);
  const paint = spec.shade ?? spec.select ?? spec.tint ?? spec.color;
  if (paint) color.set(paint);
  if (spec.dim) color.lerp(new THREE.Color(spec.dim), 0.4);
  const opacity = spec.opacity ?? 1;
  return new THREE.MeshStandardMaterial({
    color,
    transparent: opacity < 1,
    opacity,
    depthWrite: opacity >= 1,
    metalness: 0.1,
    roughness: 0.7,
    emissive: new THREE.Color(spec.select ?? 0),
    emissiveIntensity: spec.select ? SELECT_GLOW.preview : 0,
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
  // SAFETY: OrbitControls keeps its mouse-down handler as `_onMouseDown`; the override only wraps it.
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
  /** Whether the views `setViews` makes draw the detailed render, or the fast preview. */
  detail = false;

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
      return new View(cell, this.camera, `3D view, ${label}`, this.detail);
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
