// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page script of a build's viewer/index.html (design-v8.7 §10, M4.2). benchhand-core inlines this bundle and the
// product GLB into one file, so the page opens from file:// with no request: the GLB is read from the page itself,
// never fetched. Each occurrence in the GLB gets a checkbox that shows or hides it.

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

interface Part {
  readonly label: string;
  readonly object: Object3D;
}

/** What the page lets a reader (and a test) see of its state. */
interface ViewerHandle {
  readonly parts: () => ReadonlyArray<{ label: string; visible: boolean }>;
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

/** The occurrences of the product: nodes the kernel marked `occurrence`, shown unless it marked them hidden. */
function occurrences(root: Object3D): Part[] {
  const found: Part[] = [];
  root.traverse((object) => {
    const mark = object.userData?.benchhand as { kind?: string; hidden?: boolean } | undefined;
    if (mark?.kind !== "occurrence") return;
    object.visible = mark.hidden !== true;
    found.push({ label: (object.userData.name as string | undefined) ?? object.name, object });
  });
  return found;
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
      say(parts.length === 0 ? "This product has no parts to show." : `${parts.length} parts.`);
      frame(scene, camera, controls);
      draw();
      window.benchhandViewer = {
        parts: () => parts.map((part) => ({ label: part.label, visible: part.object.visible })),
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
