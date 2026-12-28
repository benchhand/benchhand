// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page script of a build's viewer/index.html (design-v8.7 §10, M4.2). benchhand-core inlines this bundle and the
// scene GLB into one file, so the page opens from file:// with no request: the GLB is read from the page itself,
// never fetched. Each occurrence in the GLB gets a checkbox that shows or hides it, and each role it holds (Make,
// Buy, Existing, Context, ...) a switch and an "Only" button (src/roles.ts, M6.3a). A part selector, or `#part=<PN>`,
// shows one part alone beside its check rows, which the page holds as report.json's analyses. When the build has assembly
// steps (M4.10), the page holds them too, as report.json's steps, and a step control shows the scene at step n: the
// occurrences steps 1 to n have put in place, on top of those no step moves.

import {
  AmbientLight,
  Box3,
  Color,
  DirectionalLight,
  DoubleSide,
  LineBasicMaterial,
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
import {
  type Entry,
  isolate,
  occurrenceMark,
  partNumbers,
  partOfHash,
  reset,
  roleLabel,
  rolesPresent,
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
}

/** The check rows of a part, as report.json holds them: one load case's strength and stiffness results. */
type CheckRows = Pick<ReportAnalysisCase, "part" | "load_case" | "strength" | "stiffness">;

/** What the page shows: the parts, what a reader chose, and which parts the assembly step has put in place. */
interface View {
  readonly parts: Part[];
  readonly state: ViewState;
  readonly placed: boolean[];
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

/** The occurrences of the scene: nodes the kernel marked `occurrence`, each with the role and the `hidden` flag of its mark. */
function occurrences(root: Object3D): Part[] {
  const found: Part[] = [];
  root.traverse((object) => {
    const mark = occurrenceMark(object.userData.benchhand);
    if (mark === undefined) return;
    found.push({ ...mark, label: object.name, object });
  });
  return found;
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
    box.checked = [...view.state.roles].some((role) => role === box.dataset.role);
  }
  view.draw();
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
    box.addEventListener("change", () => {
      view.state.own[index] = box.checked;
      refresh(view);
    });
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
    box.addEventListener("change", () => {
      setRole(view.state, role, box.checked);
      refresh(view);
    });
    label.append(box, ` ${roleLabel(role)}`);
    const only = button("Only", () => {
      isolate(view.state, role);
      refresh(view);
    });
    only.dataset.isolate = role;
    only.setAttribute("aria-label", `Show only ${roleLabel(role)}`);
    const total = document.createElement("span");
    total.className = "count";
    total.textContent = `(${count})`;
    item.append(label, total, only);
    list.append(item);
  }
  list.append(
    button("Show all", () => {
      reset(view.state);
      select(view);
      refresh(view);
    }),
  );
}

/** The check rows of `pn`, in the table of the part view; the panel is hidden when no part is open. */
function showChecks(rows: ReadonlyArray<CheckRows>, pn: string | undefined): void {
  const panel = element("part-checks");
  panel.hidden = pn === undefined;
  const body = element("part-checks-table").querySelector("tbody");
  if (body === null || pn === undefined) return;
  body.replaceChildren();
  const mine = rows.filter((row) => row.part === pn);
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

/** The part selector's options: every part number the scene holds, and the one chosen. */
function select(view: View): void {
  element<HTMLSelectElement>("part-select").value = view.state.part ?? "";
}

/**
 * The part selector and `#part=<PN>`: one part alone, with its check rows beside it. A part number the scene
 * doesn't hold shows nothing and says so, so a mistyped link never shows the whole product as if it were that part.
 */
function partControl(view: View, rows: ReadonlyArray<CheckRows>): void {
  const chooser = element<HTMLSelectElement>("part-select");
  const known = partNumbers(view.parts);
  for (const pn of known) chooser.append(new Option(pn, pn));
  const apply = (pn: string | undefined): void => {
    view.state.part = pn;
    if (pn !== undefined && !known.includes(pn)) chooser.append(new Option(`${pn} (not in this model)`, pn));
    select(view);
    showChecks(rows, pn);
    refresh(view);
  };
  chooser.addEventListener("change", () => {
    const pn = chooser.value === "" ? undefined : chooser.value;
    history.replaceState(null, "", pn === undefined ? location.pathname + location.search : `#part=${pn}`);
    apply(pn);
  });
  window.addEventListener("hashchange", () => apply(partOfHash(location.hash)));
  apply(partOfHash(location.hash));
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
      const parts = occurrences(gltf.scene);
      const view: View = { parts, state: startState(parts), placed: parts.map(() => true), draw };
      listParts(view);
      roleControls(view);
      stepControl(stepsOf(), view);
      partControl(view, checksOf());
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
      };
    },
    (error) => say(`The model can't be read: ${error instanceof Error ? error.message : String(error)}`),
  );
}

start();
