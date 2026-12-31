// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page script of a build's viewer/index.html (design-v8.7 §10, M4.2). benchhand-core inlines this bundle and the
// scene GLB into one file, so the page opens from file:// with no request: the GLB is read from the page itself,
// never fetched. Each occurrence in the GLB gets a checkbox that shows or hides it, and each role it holds (Make,
// Buy, Existing, Context, ...) a switch and an "Only" button (src/roles.ts, M6.3a). A part selector, or `#part=<PN>`,
// shows one part number alone in the scene, every occurrence of it where the scene places it, beside its check rows,
// which the page holds as report.json's analyses. It shows the scene's geometry of the part, not the part's own built
// files. Every action a reader takes goes through one transition, which keeps the URL, the selector, the check panel,
// the switches and the canvas in step, so no control says what the canvas doesn't show. When the build has assembly
// steps (M4.10), the page holds them too, as report.json's steps, and a step control shows the scene at step n: the
// occurrences steps 1 to n have put in place, on top of those no step moves. Each revolute or prismatic joint the
// scene GLB holds a frame of gets a slider over its range (src/joints.ts, M6.3b), which poses the child's occurrences,
// and those that ride on them, at its value: kinematics only, which no check reads. A fixed joint has none.

import {
  AmbientLight,
  Box3,
  Color,
  DirectionalLight,
  DoubleSide,
  LineBasicMaterial,
  type Matrix4,
  type Mesh,
  MeshStandardMaterial,
  type Object3D,
  PerspectiveCamera,
  Scene,
  Vector3,
  WebGLRenderer,
} from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import type { ReportAnalysisCase, ReportStep } from "../../shared/contracts/report/report";
import type { GlbJointMark } from "../../shared/contracts/viewer/glb-extras";
import { JointsError, pointIn, type Rig, rig, unitOf } from "./joints";
import { sceneMarks } from "./marks";
import {
  choosePart,
  type Entry,
  isolate,
  partNumbers,
  partOfHash,
  ROLES,
  reset,
  roleLabel,
  roleOn,
  rolesPresent,
  setOwn,
  setRole,
  shows,
  startState,
  type ViewState,
} from "./roles";

interface Part extends Entry {
  readonly label: string;
  readonly object: Object3D;
}

/** What the page lets a reader (and a test) see of its state. */
interface ViewerHandle {
  readonly parts: () => ReadonlyArray<{
    label: string;
    occurrence: string;
    pn: string;
    role: string;
    visible: boolean;
  }>;
  readonly canvas: () => string;
  /** Each joint with a slider: its id, type, range and the value it is at. */
  readonly joints: () => ReadonlyArray<{ joint: string; type: string; range: number[]; value: number }>;
  /** Where the point `point`, in mm of the occurrence's own frame, is in the glTF world as the scene is posed. */
  readonly locate: (occurrence: string, point: number[]) => number[];
}

/** The check rows of a part, as report.json holds them: one load case's strength and stiffness results. */
type CheckRows = Pick<ReportAnalysisCase, "part" | "load_case" | "strength" | "stiffness">;

/** What the page shows: the parts, what a reader chose, which parts the assembly step has put in place, and the
 * check rows of each part. */
interface View {
  readonly parts: Part[];
  readonly state: ViewState;
  readonly placed: boolean[];
  readonly rows: ReadonlyArray<CheckRows>;
  readonly draw: () => void;
}

declare global {
  interface Window {
    benchhandViewer?: ViewerHandle;
  }
}

const FACE = new MeshStandardMaterial({
  color: 0xb8c4d0,
  metalness: 0.1,
  roughness: 0.65,
  flatShading: true,
  side: DoubleSide,
});
const EDGE = new LineBasicMaterial({ color: 0x20272e });

function element<T extends HTMLElement>(id: string): T {
  const found = document.getElementById(id);
  if (found === null) throw new Error(`the page has no #${id}`);
  return found as T;
}

function glbBytes(): ArrayBuffer {
  const text = element("product-glb").textContent ?? "";
  const binary = atob(text.trim());
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

/** The build's assembly steps, in sequence: none when the page holds none. */
function stepsOf(): ReportStep[] {
  const text = (element("product-steps").textContent ?? "").trim();
  return text === "" ? [] : (JSON.parse(text) as ReportStep[]);
}

/** The check rows the page holds, one for each load case of the report: none when the page holds none. */
function checksOf(): CheckRows[] {
  const text = (element("product-checks").textContent ?? "").trim();
  return text === "" ? [] : (JSON.parse(text) as CheckRows[]);
}

/** Put each part's object where `posed` places it in the glTF world, by its instance path. */
function place(parts: ReadonlyArray<Part>, posed: ReadonlyMap<string, Matrix4>): void {
  for (const part of parts) {
    const world = posed.get(part.occurrence);
    const parent = part.object.parent;
    if (world === undefined || parent === null) continue;
    const local = parent.matrixWorld.clone().invert().multiply(world);
    local.decompose(part.object.position, part.object.quaternion, part.object.scale);
    part.object.updateMatrixWorld(true);
  }
}

function jointLabel(joint: GlbJointMark): string {
  return `${joint.joint} (${joint.type}, ${joint.range[0]} to ${joint.range[1]} ${unitOf(joint)})`;
}

/**
 * The joint sliders: one for each revolute or prismatic joint of `posing`, over its range, starting at nominal. A
 * value is clamped to the range before the scene is posed at it. A scene whose joints can't be posed gets no slider,
 * and says why.
 */
function jointControls(view: View, posing: Rig | JointsError, values: Map<string, number>): void {
  const status = element("joints-status");
  if (posing instanceof JointsError) {
    element("joints").hidden = false;
    status.textContent = `The joints can't be moved: ${posing.message}.`;
    return;
  }
  if (posing.moving.length === 0) return;
  element("joints").hidden = false;
  const list = element<HTMLUListElement>("joint-list");
  for (const joint of posing.moving) {
    const item = document.createElement("li");
    const label = document.createElement("label");
    const slider = document.createElement("input");
    const shown = document.createElement("output");
    slider.type = "range";
    slider.min = String(joint.range[0]);
    slider.max = String(joint.range[1]);
    slider.step = "any";
    slider.value = String(joint.nominal);
    slider.dataset.joint = joint.joint;
    shown.textContent = `${joint.nominal} ${unitOf(joint)}`;
    slider.addEventListener("input", () => {
      const value = posing.clamp(joint.joint, Number(slider.value));
      values.set(joint.joint, value);
      shown.textContent = `${value} ${unitOf(joint)}`;
      place(view.parts, posing.pose(values));
      view.draw();
    });
    label.append(` ${jointLabel(joint)}`, slider);
    item.append(label, shown);
    list.append(item);
  }
  status.textContent = "Kinematics only: no check reads these poses.";
}

/** The rig of the scene's joints over each part's world matrix as the GLB places it, or why there is none. */
function rigOf(parts: ReadonlyArray<Part>, joints: ReadonlyArray<GlbJointMark>): Rig | JointsError {
  const frames = new Map(parts.map((part) => [part.occurrence, part.object.matrixWorld.clone()]));
  try {
    return rig(joints, frames);
  } catch (error) {
    if (error instanceof JointsError) return error;
    throw error;
  }
}

/** Put each part's object, and its switch in the list, as the view says. */
function refresh(view: View): void {
  const boxes = document.querySelectorAll<HTMLInputElement>("#parts input");
  view.parts.forEach((part, index) => {
    const alone = view.state.part !== undefined;
    part.object.visible = shows(view.state, index) && (alone || view.placed[index]);
    boxes[index].checked = part.object.visible;
  });
  for (const box of document.querySelectorAll<HTMLInputElement>("#roles input")) {
    const role = ROLES.find((found) => found === box.dataset.role);
    box.checked = role !== undefined && roleOn(view.state, role);
  }
  view.draw();
}

/** `#part=<PN>` in the URL while a part is open, and no fragment otherwise. */
function syncHash(pn: string | undefined): void {
  const want = pn === undefined ? "" : `#part=${encodeURIComponent(pn)}`;
  if (location.hash === want) return;
  history.replaceState(null, "", want === "" ? location.pathname + location.search : want);
}

/**
 * Every change a reader makes: `change` updates the state, then the URL, the part selector, the part's check panel,
 * the switches and the canvas are each put in step with it, in one place.
 */
function transition(view: View, change: (state: ViewState) => void): void {
  change(view.state);
  const pn = view.state.part;
  syncHash(pn);
  const chooser = element<HTMLSelectElement>("part-select");
  if (pn !== undefined && ![...chooser.options].some((option) => option.value === pn)) {
    chooser.append(new Option(`${pn} (not in this scene)`, pn));
  }
  chooser.value = pn ?? "";
  showChecks(view, pn);
  refresh(view);
}

/**
 * Whether each occurrence a step moves is in place after the first `count` steps. One whose first step takes it
 * out is in place before any step; one whose first step puts it in place isn't. An occurrence no step moves is
 * absent: it is always in place.
 */
function inPlace(steps: ReadonlyArray<ReportStep>, count: number): Map<string, boolean> {
  const state = new Map<string, boolean>();
  for (const step of steps) {
    for (const path of step.installs) if (!state.has(path)) state.set(path, false);
    for (const path of step.removes) if (!state.has(path)) state.set(path, true);
  }
  for (const step of steps.slice(0, count)) {
    for (const path of step.installs) state.set(path, true);
    for (const path of step.removes) state.set(path, false);
  }
  return state;
}

function stepLabel(steps: ReadonlyArray<ReportStep>, count: number): string {
  if (count === 0) return `Before the first of ${steps.length} steps.`;
  const step = steps[count - 1];
  return `Step ${count} of ${steps.length}: ${step.id} (${step.kind}).`;
}

/** The step control: a slider over 0 to the last step, which starts at the last, so the product shows whole. */
function stepControl(steps: ReadonlyArray<ReportStep>, view: View): void {
  if (steps.length === 0) return;
  element("steps").hidden = false;
  const slider = element<HTMLInputElement>("step");
  const label = element("step-label");
  slider.max = String(steps.length);
  slider.value = String(steps.length);
  const show = (): void => {
    const count = Number(slider.value);
    const state = inPlace(steps, count);
    view.parts.forEach((part, index) => {
      view.placed[index] = state.get(part.occurrence) ?? true;
    });
    label.textContent = stepLabel(steps, count);
    refresh(view);
  };
  slider.addEventListener("input", show);
  show();
}

function restyle(root: Object3D): void {
  root.traverse((object) => {
    const drawn = object as Mesh;
    if ((object as { isLineSegments?: boolean }).isLineSegments === true) drawn.material = EDGE;
    else if (drawn.isMesh) drawn.material = FACE;
  });
}

function frame(scene: Scene, camera: PerspectiveCamera, controls: OrbitControls): void {
  const box = new Box3().setFromObject(scene);
  if (box.isEmpty()) return;
  const centre = box.getCenter(new Vector3());
  const radius = Math.max(box.getSize(new Vector3()).length() / 2, 1e-6);
  camera.near = radius / 100;
  camera.far = radius * 100;
  camera.position.copy(centre).add(new Vector3(1, 0.8, 1.2).normalize().multiplyScalar(radius * 2.4));
  camera.updateProjectionMatrix();
  controls.target.copy(centre);
  controls.update();
}

function listParts(view: View): void {
  const list = element<HTMLUListElement>("parts");
  view.parts.forEach((part, index) => {
    const item = document.createElement("li");
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.addEventListener("change", () => transition(view, (state) => setOwn(state, index, box.checked)));
    label.append(box, ` ${part.label}`);
    item.append(label);
    list.append(item);
  });
}

function button(text: string, onClick: () => void): HTMLButtonElement {
  const found = document.createElement("button");
  found.type = "button";
  found.textContent = text;
  found.addEventListener("click", onClick);
  return found;
}

/** The role filter: for each role the scene holds, a switch that shows or hides it and a button that isolates it. */
function roleControls(view: View): void {
  const list = element<HTMLUListElement>("roles");
  for (const { role, count } of rolesPresent(view.parts)) {
    const item = document.createElement("li");
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.dataset.role = role;
    box.addEventListener("change", () => transition(view, (state) => setRole(state, role, box.checked)));
    label.append(box, ` ${roleLabel(role)}`);
    const only = button("Only", () => transition(view, (state) => isolate(state, role)));
    only.dataset.isolate = role;
    only.setAttribute("aria-label", `Show only ${roleLabel(role)}`);
    const total = document.createElement("span");
    total.className = "count";
    total.textContent = `(${count})`;
    item.append(label, total, only);
    list.append(item);
  }
  list.append(button("Show all", () => transition(view, reset)));
}

/**
 * The part view's panel: where the scene places `pn`, and its check rows in the table. The panel is hidden when no
 * part is open.
 */
function showChecks(view: View, pn: string | undefined): void {
  const panel = element("part-checks");
  panel.hidden = pn === undefined;
  const body = element("part-checks-table").querySelector("tbody");
  if (body === null || pn === undefined) return;
  body.replaceChildren();
  const placed = view.parts.filter((part) => part.pn === pn).length;
  element("part-where").textContent =
    placed === 0
      ? `${pn} isn't in this scene, so nothing is shown.`
      : `${pn} in the scene: ${placed} ${placed === 1 ? "occurrence" : "occurrences"}, each where the assembly places it.`;
  const mine = view.rows.filter((row) => row.part === pn);
  for (const row of mine) {
    for (const result of [row.strength, row.stiffness]) {
      const line = document.createElement("tr");
      for (const text of [row.load_case, result.check, result.status, result.message]) {
        const cell = document.createElement("td");
        cell.textContent = text;
        line.append(cell);
      }
      body.append(line);
    }
  }
  element("part-checks-status").textContent =
    mine.length === 0 ? `The report holds no check rows for ${pn}.` : `Check rows of ${pn}.`;
}

/**
 * The part selector, over the part numbers the scene places, and `#part=<PN>`: one part number alone in the scene,
 * with its check rows beside it. A part number the scene doesn't hold shows nothing and says so, so a mistyped link
 * never shows the whole product as if it were that part.
 */
function partControl(view: View): void {
  const chooser = element<HTMLSelectElement>("part-select");
  for (const pn of partNumbers(view.parts)) chooser.append(new Option(pn, pn));
  chooser.addEventListener("change", () =>
    transition(view, (state) => choosePart(state, chooser.value === "" ? undefined : chooser.value)),
  );
  window.addEventListener("hashchange", () =>
    transition(view, (state) => choosePart(state, partOfHash(location.hash))),
  );
  transition(view, (state) => choosePart(state, partOfHash(location.hash)));
}

function say(text: string): void {
  element("status").textContent = text;
}

function start(): void {
  let renderer: WebGLRenderer;
  try {
    renderer = new WebGLRenderer({
      canvas: element<HTMLCanvasElement>("view"),
      antialias: true,
      preserveDrawingBuffer: true,
    });
  } catch {
    say("This browser can't draw 3D graphics, so the model isn't shown.");
    return;
  }
  const scene = new Scene();
  scene.background = new Color(0xf4f6f8);
  scene.add(new AmbientLight(0xffffff, 1.4));
  const sun = new DirectionalLight(0xffffff, 2.2);
  sun.position.set(1, 2, 1.5);
  scene.add(sun);
  const camera = new PerspectiveCamera(40, 1, 0.01, 100);
  const controls = new OrbitControls(camera, renderer.domElement);
  const draw = (): void => {
    const canvas = renderer.domElement;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (canvas.width !== width || canvas.height !== height) renderer.setSize(width, height, false);
    camera.aspect = width / Math.max(height, 1);
    camera.updateProjectionMatrix();
    renderer.render(scene, camera);
  };
  controls.addEventListener("change", draw);
  window.addEventListener("resize", draw);
  new GLTFLoader().parse(
    glbBytes(),
    "",
    (gltf) => {
      restyle(gltf.scene);
      scene.add(gltf.scene);
      scene.updateMatrixWorld(true);
      const marks = sceneMarks(gltf.scene, gltf.parser);
      const parts: Part[] = marks.occurrences.map((mark) => ({ ...mark, label: mark.object.name }));
      const view: View = { parts, state: startState(parts), placed: parts.map(() => true), rows: checksOf(), draw };
      listParts(view);
      roleControls(view);
      stepControl(stepsOf(), view);
      partControl(view);
      const posing = rigOf(parts, marks.joints);
      const values = new Map<string, number>();
      jointControls(view, posing, values);
      say(parts.length === 0 ? "This product has no parts to show." : `${parts.length} parts.`);
      frame(scene, camera, controls);
      draw();
      window.benchhandViewer = {
        parts: () =>
          parts.map((part) => ({
            label: part.label,
            occurrence: part.occurrence,
            pn: part.pn,
            role: part.role,
            visible: part.object.visible,
          })),
        canvas: () => {
          draw();
          return renderer.domElement.toDataURL();
        },
        joints: () =>
          posing instanceof JointsError
            ? []
            : posing.moving.map((joint) => ({
                joint: joint.joint,
                type: joint.type,
                range: [...joint.range],
                value: values.get(joint.joint) ?? joint.nominal,
              })),
        locate: (occurrence, point) => {
          const part = parts.find((found) => found.occurrence === occurrence);
          if (part === undefined) throw new Error(`the scene has no occurrence ${occurrence}`);
          return pointIn(part.object.matrixWorld, point).toArray();
        },
      };
    },
    (error) => say(`The model can't be read: ${error instanceof Error ? error.message : String(error)}`),
  );
}

start();
