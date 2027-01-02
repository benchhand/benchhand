// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// One store for the page. Every view reads it and asks for changes through `set`; subscribers get the patch.
// View choices that outlive the page: part labels and the selection colour (localStorage), the compare
// (the query) and the hidden parts (the hash, so a shared link opens the same view).
//
// A part has three separate states: selected (drives the panel, painted in the selection colour when that is
// on), hidden (left out of the model and its labels, whatever the selection), and its change tint.

const LABELS_KEY = "bh.labels";
const SELECT_KEY = "bh.selectColour";
const XRAY_KEY = "bh.xray";
const PREVIEW_KEY = "bh.preview";
const SHADE_KEY = "bh.shade";

function stored(key: string): boolean {
  try {
    return localStorage.getItem(key) !== "off";
  } catch {
    return true;
  }
}
/** A choice that is off until the owner turns it on. */
function storedOn(key: string): boolean {
  try {
    return localStorage.getItem(key) === "on";
  } catch {
    return false;
  }
}
function store(key: string, on: boolean): void {
  try {
    localStorage.setItem(key, on ? "on" : "off");
  } catch {
    /* private mode: the choice lasts the session */
  }
}

/** A choice that lasts the browser session (sessionStorage): on, or off when none is made. */
function sessionChoice(key: string): boolean {
  try {
    return sessionStorage.getItem(key) === "on";
  } catch {
    return false;
  }
}
function storeSession(key: string, on: boolean): void {
  try {
    if (on) sessionStorage.setItem(key, "on");
    else sessionStorage.removeItem(key);
  } catch {
    /* storage refused: the choice lasts the page */
  }
}

/** What the model's surfaces are shaded by: their own materials (`off`), their check status, their change against the
 * compared version, or their kind (made, bought, stand-in). */
export const SHADES = ["off", "status", "change", "kind"] as const;
export type Shade = (typeof SHADES)[number];
function sessionShade(): Shade {
  try {
    const v = sessionStorage.getItem(SHADE_KEY);
    return SHADES.find((s) => s === v) ?? "off";
  } catch {
    return "off";
  }
}
function storeShade(shade: Shade): void {
  try {
    if (shade === "off") sessionStorage.removeItem(SHADE_KEY);
    else sessionStorage.setItem(SHADE_KEY, shade);
  } catch {
    /* storage refused: the choice lasts the page */
  }
}

export type Tab = "changes" | "checks" | "parts" | "files";
export type Mode = "single" | "overlay" | "side";
/** A page that replaces the workbench under the band: a phase's page. */
export type Page = "brief" | "design" | "develop";
/** The live band's state: `open` only while the event stream is connected, so a page with no stream never says it
 * is live. */
export type Connection = "connecting" | "open" | "closed";

/** The hash holds the hidden parts: `#hide=GHA-0001,GHA-0002`, so a shared link opens the same view. */
export function readHidden(): string[] {
  const v = new URLSearchParams(location.hash.slice(1)).get("hide");
  return v ? [...new Set(v.split(",").filter(Boolean))] : [];
}

export interface State {
  version: string; // label of the shown version
  base: string | null; // label of the version it is compared with; null with no comparison
  noCompare: boolean; // the owner chose No comparison: moving between versions keeps it off
  mode: Mode;
  tab: Tab;
  page: Page | null; // the page shown in place of the workbench, or null for the workbench
  selected: string[]; // part numbers, in the order they were selected
  hidden: string[]; // part numbers left out of the model
  selectColour: boolean; // paint selected parts in the selection colour
  labels: boolean; // part labels on the model
  xray: boolean; // every part see-through, so hidden and inner parts and their fits show
  preview: boolean; // draw the fast preview instead of the detailed render, for this browser session
  shade: Shade; // what the surfaces are shaded by, for this browser session
  pending: { version: string } | null; // while the agent builds
  ready: string | null; // a released version the owner has not moved to yet
  follow: boolean; // move to each new version as it is released
  connection: Connection;
  degraded: boolean; // the server can't read the project's tags or refs: no live updates, no build shown as running
  stale: string | null; // why the last read of the record failed: what the page holds is no longer current
  pageError: string | null; // why the open page's last read failed, or null: the band says no Live while it did
}

/** A change to the state. `versions` announces that the record gained a version. */
export type Patch = Partial<State> & { versions?: boolean };
type Listener = (state: State, patch: Patch) => void;
const listeners = new Set<Listener>();

export const state: State = {
  version: "",
  base: null,
  noCompare: false,
  mode: "single",
  tab: "changes",
  page: null,
  selected: [],
  hidden: readHidden(),
  selectColour: stored(SELECT_KEY),
  labels: stored(LABELS_KEY),
  xray: storedOn(XRAY_KEY),
  preview: sessionChoice(PREVIEW_KEY),
  shade: sessionShade(),
  pending: null,
  ready: null,
  follow: true,
  connection: "connecting",
  degraded: false,
  stale: null,
  pageError: null,
};

/** Write the hash from the state. */
function writeHash(): void {
  const params = new URLSearchParams(location.hash.slice(1));
  if (state.hidden.length) params.set("hide", state.hidden.join(","));
  else params.delete("hide");
  const hash = params.toString().replaceAll("%2C", ",");
  const url = `${location.pathname}${location.search}${hash ? `#${hash}` : ""}`;
  if (url !== `${location.pathname}${location.search}${location.hash}`) history.replaceState(null, "", url);
}

/** The query holds the view: `?version=0.2.0&compare=0.1.0&mode=overlay&tab=checks`. A value that is the page's
 * default is left out, so a link to the newest version has no query of its own. */
function writeQuery(): void {
  const url = new URL(location.href);
  const q = url.searchParams;
  q.set("version", state.version);
  if (state.noCompare) q.set("compare", "none");
  else if (state.base) q.set("compare", state.base);
  else q.delete("compare");
  if (state.mode !== "single" && state.base) q.set("mode", state.mode);
  else q.delete("mode");
  if (state.tab !== "changes") q.set("tab", state.tab);
  else q.delete("tab");
  if (state.page) q.set("page", state.page);
  else q.delete("page");
  if (url.href !== location.href) history.replaceState(null, "", url);
}

export function set(patch: Patch): void {
  const { versions: _versions, ...values } = patch;
  Object.assign(state, values);
  if (patch.labels !== undefined) store(LABELS_KEY, patch.labels);
  if (patch.selectColour !== undefined) store(SELECT_KEY, patch.selectColour);
  if (patch.xray !== undefined) store(XRAY_KEY, patch.xray);
  if (patch.preview !== undefined) storeSession(PREVIEW_KEY, patch.preview);
  if (patch.shade !== undefined) storeShade(patch.shade);
  if ("hidden" in patch) writeHash();
  if (["version", "base", "noCompare", "mode", "tab", "page"].some((k) => k in patch)) writeQuery();
  for (const fn of listeners) fn(state, patch);
}
export function subscribe(fn: Listener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export const isSelected = (pn: string): boolean => state.selected.includes(pn);
export const isHidden = (pn: string): boolean => state.hidden.includes(pn);

/**
 * The selection after picking `pn`. A plain pick selects that part alone, or clears it when it was the only one
 * selected; an added pick (Shift, Cmd or Ctrl) adds the part or takes it out.
 */
export function picked(pn: string, add: boolean): string[] {
  if (add) return isSelected(pn) ? state.selected.filter((x) => x !== pn) : [...state.selected, pn];
  return state.selected.length === 1 && state.selected[0] === pn ? [] : [pn];
}

/** The hidden list with `pns` shown (`show` true) or hidden. */
export function withVisibility(pns: string[], show: boolean): string[] {
  const next = new Set(state.hidden);
  for (const pn of pns) {
    if (show) next.delete(pn);
    else next.add(pn);
  }
  return [...next];
}

/** The view the query asks for: `?version=`, `?compare=none` or `?compare=0.1.0`, `?mode=`, `?tab=` and `?page=`. A value that
 * isn't one of the page's is left out, never guessed. */
export interface AskedView {
  version?: string;
  noCompare?: boolean;
  base?: string;
  mode?: Mode;
  tab?: Tab;
  page?: Page;
}
const MODES: readonly Mode[] = ["single", "overlay", "side"];
const TAB_NAMES: readonly Tab[] = ["changes", "checks", "parts", "files"];
const PAGES: readonly Page[] = ["brief", "design", "develop"];
export function readCompare(search: string = location.search): AskedView {
  const q = new URLSearchParams(search);
  const out: AskedView = {};
  const version = q.get("version");
  if (version) out.version = version;
  const compare = q.get("compare");
  if (compare === "none") out.noCompare = true;
  else if (compare) out.base = compare;
  const mode = MODES.find((m) => m === q.get("mode"));
  if (mode) out.mode = mode;
  const tab = TAB_NAMES.find((t) => t === q.get("tab"));
  if (tab) out.tab = tab;
  const page = PAGES.find((x) => x === q.get("page"));
  if (page) out.page = page;
  return out;
}
