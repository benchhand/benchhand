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

function stored(key: string): boolean {
  try {
    return localStorage.getItem(key) !== "off";
  } catch {
    return true;
  }
}
function store(key: string, on: boolean): void {
  try {
    localStorage.setItem(key, on ? "on" : "off");
  } catch {
    /* private mode: the choice lasts the session */
  }
}

export type Tab = "changes" | "checks" | "parts" | "files";
export type Mode = "single" | "overlay" | "side";
/** The live band's state: `open` only while the event stream is connected, so a page with no stream never says it
 * is live. */
export type Connection = "connecting" | "open" | "closed";

/** The hash holds the hidden parts: `#hide=GHA-0001,GHA-0002`, so a shared link opens the same view. */
export function readHidden(): string[] {
  const v = new URLSearchParams(location.hash.slice(1)).get("hide");
  return v ? v.split(",").filter(Boolean) : [];
}

export interface State {
  version: string; // label of the shown version
  base: string | null; // label of the version it is compared with; null with no comparison
  noCompare: boolean; // the owner chose No comparison: moving between versions keeps it off
  mode: Mode;
  tab: Tab;
  selected: string[]; // part numbers, in the order they were selected
  hidden: string[]; // part numbers left out of the model
  selectColour: boolean; // paint selected parts in the selection colour
  labels: boolean; // part labels on the model
  pending: { version: string } | null; // while the agent builds
  ready: string | null; // a released version the owner has not moved to yet
  follow: boolean; // move to each new version as it is released
  connection: Connection;
  degraded: boolean; // the server can't read the project's tags or refs: no live updates, no build shown as running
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
  selected: [],
  hidden: readHidden(),
  selectColour: stored(SELECT_KEY),
  labels: stored(LABELS_KEY),
  pending: null,
  ready: null,
  follow: true,
  connection: "connecting",
  degraded: false,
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

function writeCompare(): void {
  const url = new URL(location.href);
  if (state.noCompare) url.searchParams.set("compare", "none");
  else if (state.base) url.searchParams.set("compare", state.base);
  else url.searchParams.delete("compare");
  if (url.href !== location.href) history.replaceState(null, "", url);
}

export function set(patch: Patch): void {
  const { versions: _versions, ...values } = patch;
  Object.assign(state, values);
  if (patch.labels !== undefined) store(LABELS_KEY, patch.labels);
  if (patch.selectColour !== undefined) store(SELECT_KEY, patch.selectColour);
  if ("hidden" in patch) writeHash();
  if ("base" in patch || "noCompare" in patch) writeCompare();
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

/** `?compare=none` or `?compare=v33`: the compare the page opens with. */
export function readCompare(): { noCompare?: boolean; base?: string } {
  const v = new URLSearchParams(location.search).get("compare");
  if (v === "none") return { noCompare: true };
  return v ? { base: v } : {};
}
