// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A small element builder. `h("button.btn", {onClick}, child...)`: the tag may carry classes after dots and
// an id after a hash. A null, false or undefined attribute or child is skipped.

import { copy } from "./copy";

/** The event a handler gets: the fields of the pointer, key and focus events the page reads, with its element types. */
export type UiEvent = MouseEvent &
  KeyboardEvent &
  FocusEvent &
  PointerEvent & { target: HTMLElement; currentTarget: HTMLElement };

export type Handler = (e: UiEvent) => void;
export type AttrValue = string | number | boolean | null | undefined | Handler | Record<string, string>;
export type Attrs = Record<string, AttrValue> | null;
export type Child = Node | string | number | false | null | undefined | Child[];

/** Record text without its input hashes. A digest is for the agents that check the record; the page can't verify
 * it, so it never shows one. The data keeps it, and the downloaded report or JSON carries it in full. */
const DIGEST = /\s*\b(?:input_)?(?:sha-?256|sha1|md5|digest|hash)\b[\s:=]*\b[0-9a-f]{12,}\b/gi;
const HEX = /\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{12,}\b/gi;
export function withoutDigests(text: string): string {
  if (!/[0-9a-f]{12}/i.test(text)) return text;
  return text
    .replace(DIGEST, "")
    .replace(HEX, "")
    .replace(/,\s*([,)])/g, "$1")
    .replace(/\(\s*\)/g, "")
    .replace(/ {2,}/g, " ")
    .replace(/ ([,.)])/g, "$1");
}

function setAttr(el: HTMLElement, key: string, value: AttrValue): void {
  if (value === null || value === undefined || value === false) return;
  if (key.startsWith("on") && typeof value === "function") {
    // SAFETY: a handler is registered under its own event name, so the browser passes it that event. `UiEvent` is
    // the union of the fields the page reads from the pointer, key and focus events, and the handler reads only those
    // its event has.
    el.addEventListener(key.slice(2).toLowerCase(), (e) => value(e as UiEvent));
  } else if (key === "dataset" && typeof value === "object") {
    Object.assign(el.dataset, value);
  } else if (key === "style" && typeof value === "object") {
    for (const [p, v] of Object.entries(value)) el.style.setProperty(p, v);
  } else {
    el.setAttribute(key, value === true ? "" : String(value));
  }
}

export function h(spec: string, attrs: Attrs = {}, ...children: Child[]): HTMLElement {
  const match = spec.match(/^([a-z0-9-]*)(.*)$/i);
  const el = document.createElement(match?.[1] || "div");
  for (const part of match?.[2]?.match(/[.#][^.#]+/g) ?? []) {
    if (part.startsWith(".")) el.classList.add(part.slice(1));
    else el.id = part.slice(1);
  }
  for (const [key, value] of Object.entries(attrs ?? {})) setAttr(el, key, value);
  append(el, children);
  return el;
}

function append(el: Element, children: Child[]): void {
  for (const child of children) {
    if (child === null || child === undefined || child === false || child === "") continue;
    if (Array.isArray(child)) append(el, child);
    else el.append(child instanceof Node ? child : document.createTextNode(withoutDigests(String(child))));
  }
}

/** Replace an element's children, skipping empty ones. */
export function fill(el: Element, ...children: Child[]): Element {
  el.replaceChildren();
  append(el, children);
  return el;
}

/** A table whose rows the style sheet lays out as cards on a phone: `display` other than `table` drops a table's
 * semantics, so each part says its role. */
export function reflowing(table: HTMLElement): HTMLElement {
  const roles: [string, string][] = [
    ["table", "table"],
    ["thead, tbody", "rowgroup"],
    ["tr", "row"],
    ['th[scope="col"]', "columnheader"],
    ['th[scope="row"]', "rowheader"],
    ["td", "cell"],
  ];
  table.setAttribute("role", "table");
  for (const [selector, role] of roles)
    for (const el of table.querySelectorAll(selector)) el.setAttribute("role", role);
  return table;
}

/** The element with `id`, which the page's one HTML file holds. A missing one is a broken page, so it throws. */
export function byId(id: string): HTMLElement {
  const el = document.getElementById(id);
  if (!el) throw new Error(`#${id} is missing from the page`);
  return el;
}

/** A vendored Lucide icon, drawn as a CSS mask so it takes the text colour. Decorative: the label carries meaning. */
export const icon = (name: string) => h(`span.icon.icon-${name}`, { "aria-hidden": "true" });

/** An icon button whose accessible name and tooltip are the same words. */
export const iconButton = (name: string, label: string, attrs: Attrs = {}) =>
  h("button.btn.btn-icon", { type: "button", "aria-label": label, title: label, ...attrs }, icon(name));

export type StatusKind = "fail" | "caution" | "warn" | "pass" | "nodata" | "na" | "waived";
const STATUS_ICON: Record<StatusKind, string> = {
  fail: "circle-x",
  caution: "triangle-alert",
  warn: "circle-help",
  pass: "circle-check",
  nodata: "circle-minus",
  na: "circle-dot",
  waived: "circle-minus",
};
const STATUS_WORDS: Record<string, string> = copy.status;

/** A status: shape, word and colour from one value, so none of them stands alone (WCAG 1.4.1). */
export const status = (kind: StatusKind, words: string = STATUS_WORDS[kind] ?? kind) =>
  h(`span.status.status-${kind}`, {}, icon(STATUS_ICON[kind]), h("span", {}, words));

let tipCount = 0;

/** A short term with its definition on hover, focus and tap. `attrs` go on the term's button, so a control (a
 * disclosure, say) can carry its own definition. The definition stays while the pointer is on it,
 * closes on Escape, and is moved back inside the viewport when it would leave it (WCAG 1.4.13). */
export function term(
  text: Node | string,
  definition: string | null | undefined,
  key: string | null = null,
  { className = "", ...attrs }: { className?: string } & Record<string, AttrValue> = {},
): Node | string {
  if (!definition) return text;
  tipCount += 1;
  const id = `tip-${tipCount}`;
  const tip = h("span.tip", { role: "tooltip", id }, definition);
  const button = h(
    "button.term-text",
    {
      type: "button",
      "aria-describedby": id,
      "data-key": key ?? (typeof text === "string" ? `term:${text}` : null),
      ...attrs,
    },
    text,
  );
  if (className) button.classList.add(...className.split(" "));
  const wrap = h("span.term", {}, button, tip);
  const open = () => {
    wrap.classList.add("open");
    tip.style.removeProperty("--tip-shift");
    const r = tip.getBoundingClientRect();
    const over = r.right - (document.documentElement.clientWidth - 8);
    const under = 8 - r.left;
    if (over > 0) tip.style.setProperty("--tip-shift", `${-over}px`);
    else if (under > 0) tip.style.setProperty("--tip-shift", `${under}px`);
    tip.style.removeProperty("--tip-lift");
    wrap.classList.remove("tip-side");
    // A disclosure's definition opens beside it, at the inline end, so it covers neither the card's own text above
    // nor what the disclosure opens below. Without room there, it opens above.
    const disclosure = button.hasAttribute("aria-expanded");
    if (disclosure) {
      wrap.classList.add("tip-side");
      if (tip.getBoundingClientRect().right <= document.documentElement.clientWidth - 8) return;
      wrap.classList.remove("tip-side");
    }
    const roomAbove = r.top - r.height - wrap.offsetHeight > 8;
    if (disclosure ? roomAbove : r.bottom > innerHeight - 8 && roomAbove) {
      // No room below: open above the term.
      tip.style.setProperty("--tip-lift", `${-(r.height + wrap.offsetHeight)}px`);
    }
  };
  const close = () => wrap.classList.remove("open");
  wrap.addEventListener("pointerenter", open);
  wrap.addEventListener("pointerleave", () => {
    if (!wrap.contains(document.activeElement)) close();
  });
  wrap.addEventListener("focusin", open);
  wrap.addEventListener("focusout", close);
  wrap.addEventListener("click", () => {
    if (button.getAttribute("aria-expanded") === "true") close();
    else open();
  });
  wrap.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && wrap.classList.contains("open")) {
      e.stopPropagation();
      close();
    }
  });
  return wrap;
}

/** Escape closes every open definition and nothing larger on the same press. Called once by the boot. */
export function bindTermEscape(): void {
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const open = document.querySelectorAll(".term.open");
    for (const t of open) t.classList.remove("open");
    if (open.length) e.preventDefault();
  });
}

/** Redraw a region and put focus back on the control that had it, found by its `data-key` or id. A control that the
 * redraw left disabled can't take focus, and focus would fall to the body: `next` names the control that gets it
 * instead (WCAG 2.4.3), given the disabled one. */
export function keepFocus(
  region: Element,
  draw: () => void,
  next?: (disabled: HTMLElement) => HTMLElement | null,
): void {
  const active = document.activeElement;
  const key =
    active instanceof HTMLElement && region.contains(active) ? (active.dataset.key ?? (active.id || null)) : null;
  draw();
  if (!key) return;
  const again = region.querySelector<HTMLElement>(`[data-key="${key}"]`) ?? document.getElementById(key);
  if (again?.matches(":disabled")) next?.(again)?.focus();
  else again?.focus();
}

/** A loading row that holds the shape of what it waits for. */
export const skeleton = (lines = 3) =>
  h(
    "div.skeleton",
    { "aria-hidden": "true" },
    Array.from({ length: lines }, () => h("span")),
  );

/** An error with the thing that failed and one way to recover. */
export const errorState = (what: string, detail: string | null, retry?: () => void) =>
  h(
    "div.state.state-error",
    { role: "alert" },
    status("fail", copy.load.error(what)),
    detail ? h("p.muted", {}, detail) : null,
    retry ? h("button.btn", { type: "button", onClick: retry }, copy.load.retry) : null,
  );

/** An empty or no-data state: what is missing, and the next step when there is one. */
export const emptyState = (title: string, hint?: string | null, action?: Child) =>
  h("div.state", {}, h("p.state-title", {}, title), hint ? h("p.muted", {}, hint) : null, action ?? null);

export function bytes(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "";
  return n >= 1e6 ? copy.units.mb((n / 1e6).toFixed(1)) : copy.units.kb(Math.max(1, Math.round(n / 1e3)));
}

/** Speak a sentence through the page's polite live region. */
export function announce(text: string): void {
  const region = document.getElementById("announce");
  if (!region) return;
  region.textContent = "";
  requestAnimationFrame(() => {
    region.textContent = text;
  });
}
