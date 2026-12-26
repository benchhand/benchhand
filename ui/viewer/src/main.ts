// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page script of a build's viewer/index.html (design-v8.7 §10, M4.2). benchhand-core inlines this bundle and the
// product GLB into one file, so the page opens from file:// with no request: the GLB is read from the page itself,
// never fetched. Each occurrence in the GLB gets a checkbox that shows or hides it. When the build has assembly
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
import type { ReportStep } from "../../shared/contracts/report/report";

interface Part {
  readonly label: string;
  readonly occurrence: string;
  readonly hidden: boolean;
  readonly object: Object3D;
}

/** What the page lets a reader (and a test) see of its state. */
interface ViewerHandle {
  readonly parts: () => ReadonlyArray<{ label: string; occurrence: string; visible: boolean }>;
  readonly canvas: () => string;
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

/** The occurrences of the product: nodes the kernel marked `occurrence`, shown unless it marked them hidden. */
function occurrences(root: Object3D): Part[] {
  const found: Part[] = [];
  root.traverse((object) => {
    const mark = object.userData?.benchhand as { kind?: string; hidden?: boolean; occurrence?: string } | undefined;
    if (mark?.kind !== "occurrence") return;
    object.visible = mark.hidden !== true;
    const label = (object.userData.name as string | undefined) ?? object.name;
    found.push({ label, occurrence: mark.occurrence ?? label, hidden: mark.hidden === true, object });
  });
  return found;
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
function stepControl(steps: ReadonlyArray<ReportStep>, parts: Part[], draw: () => void): void {
  if (steps.length === 0) return;
  element("steps").hidden = false;
  const slider = element<HTMLInputElement>("step");
  const label = element("step-label");
  const boxes = [...document.querySelectorAll<HTMLInputElement>("#parts input")];
  slider.max = String(steps.length);
  slider.value = String(steps.length);
  const show = (): void => {
    const count = Number(slider.value);
    const state = inPlace(steps, count);
    parts.forEach((part, index) => {
      part.object.visible = !part.hidden && (state.get(part.occurrence) ?? true);
      boxes[index].checked = part.object.visible;
    });
    label.textContent = stepLabel(steps, count);
    draw();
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

function listParts(parts: Part[], draw: () => void): void {
  const list = element<HTMLUListElement>("parts");
  for (const part of parts) {
    const item = document.createElement("li");
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = part.object.visible;
    box.addEventListener("change", () => {
      part.object.visible = box.checked;
      draw();
    });
    label.append(box, ` ${part.label}`);
    item.append(label);
    list.append(item);
  }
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
      listParts(parts, draw);
      stepControl(stepsOf(), parts, draw);
      say(parts.length === 0 ? "This product has no parts to show." : `${parts.length} parts.`);
      frame(scene, camera, controls);
      draw();
      window.benchhandViewer = {
        parts: () =>
          parts.map((part) => ({ label: part.label, occurrence: part.occurrence, visible: part.object.visible })),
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
