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

export type PageName = "brief" | "design" | "develop";
export type Tab = "changes" | "checks" | "parts" | "files";
export type Mode = "single" | "overlay" | "side";
/** The live band's state. `open` and `busy` are a live stream's alone; a replay of recorded events is `replay`, and
 * `replaying` while it plays them, so a page with no stream never says it is live. */
export type Connection = "connecting" | "open" | "busy" | "closed" | "replay" | "replaying";

/**
 * The hash holds the page and the hidden parts: `#/design?hide=GHA-0001,GHA-0002`. The page part is `/brief` or
 * `/design`, or nothing for the workbench; `hide` lists the parts the view leaves out.
 */
export const PAGES: readonly PageName[] = ["brief", "design", "develop"];
function hashParts(): { page: PageName | null; query: string } {
  const raw = location.hash.slice(1);
  const m = raw.match(/^\/([a-z]+)\??(.*)$/);
  if (!m) return { page: null, query: raw };
  const name = PAGES.find((p) => p === m[1]);
  return { page: name ?? null, query: m[2] ?? "" };
}
export const readPage = (): PageName | null => hashParts().page;
export function readHidden(): string[] {
  const v = new URLSearchParams(hashParts().query).get("hide");
  return v ? v.split(",").filter(Boolean) : [];
}

export interface State {
  version: string; // label of the shown version
  base: string | null; // label of the version it is compared with; null with no comparison
  noCompare: boolean; // the owner chose No comparison: moving between versions keeps it off
  mode: Mode;
  tab: Tab;
  page: PageName | null; // null for the workbench, or a phase's own page
  selected: string[]; // part numbers, in the order they were selected
  hidden: string[]; // part numbers left out of the model
  selectColour: boolean; // paint selected parts in the selection colour
  labels: boolean; // part labels on the model
  pending: { version: string; percent: number; step?: string } | null; // while the agent builds
  ready: string | null; // a released version the owner has not moved to yet
  follow: boolean; // move to each new version as it is released
  connection: Connection;
}

/** A change to the state. `versions` announces that the record gained a version; `fromHistory` and `push` steer the history entry. */
export type Patch = Partial<State> & { fromHistory?: boolean; push?: boolean; versions?: boolean };
type Listener = (state: State, patch: Patch) => void;
const listeners = new Set<Listener>();

export const state: State = {
  version: "",
  base: null,
  noCompare: false,
  mode: "single",
  tab: "changes",
  page: readPage(),
  selected: [],
  hidden: readHidden(),
  selectColour: stored(SELECT_KEY),
  labels: stored(LABELS_KEY),
  pending: null,
  ready: null,
  follow: true,
  connection: "connecting",
};

/** Write the hash from the state. Opening or leaving a page adds a history entry, so Back returns. */
function writeHash(push: boolean): void {
  const params = new URLSearchParams(hashParts().query);
  if (state.hidden.length) params.set("hide", state.hidden.join(","));
  else params.delete("hide");
  const query = params.toString().replaceAll("%2C", ",");
  const hash = state.page ? `/${state.page}${query ? `?${query}` : ""}` : query;
  const url = `${location.pathname}${location.search}${hash ? `#${hash}` : ""}`;
  if (url === `${location.pathname}${location.search}${location.hash}`) return;
  if (push) history.pushState(null, "", url);
  else history.replaceState(null, "", url);
}

function writeCompare(): void {
  const url = new URL(location.href);
  if (state.noCompare) url.searchParams.set("compare", "none");
  else if (state.base) url.searchParams.set("compare", state.base);
  else url.searchParams.delete("compare");
  if (url.href !== location.href) history.replaceState(null, "", url);
}

export function set(patch: Patch): void {
  const { fromHistory, push, versions: _versions, ...values } = patch;
  const wasPage = state.page;
  Object.assign(state, values);
  if (patch.labels !== undefined) store(LABELS_KEY, patch.labels);
  if (patch.selectColour !== undefined) store(SELECT_KEY, patch.selectColour);
  // Leaving the workbench for a page adds a history entry; moving between pages or back replaces it. Leaving a page
  // to open something in the workbench (`push`) adds one too, so Back returns to the page.
  if ("page" in patch && !fromHistory) writeHash(!!push || (!wasPage && !!values.page));
  else if ("hidden" in patch) writeHash(false);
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
