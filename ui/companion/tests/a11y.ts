// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// What the responsive and accessibility tests measure on a page, run in the page: the width of the document and of
// what is cut off at its right edge, the size of every control, axe's serious and critical violations, the contrast of
// what is not text, and a walk of the keyboard through the tab stops. Each returns plain data, so a test asserts on the
// structure and a failure names the elements.

import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import type { Page } from "@playwright/test";

/** Every control a person can point at or tab to. */
const CONTROLS =
  'a[href], button, input:not([type="hidden"]), select, textarea, summary, [role="tab"], [role="radio"], [role="button"], [role="separator"][tabindex], [tabindex]:not([tabindex="-1"])';

/** The page (a view of the workbench, or one of the pages) finished drawing: nothing is loading, and the event stream is
 * open, so the band, which draws again when it opens, holds still. */
export async function settled(page: Page): Promise<void> {
  await page.waitForFunction(
    () =>
      document.querySelector(".step") !== null &&
      document.querySelector(".live-open") !== null &&
      document.querySelector('[aria-busy="true"], .skeleton') === null &&
      (document.querySelector("#page:not([hidden])") !== null || document.querySelector(".view canvas") !== null),
  );
}

export interface Culprit {
  /** `tag#id.class` and the start of the text, enough to find the element. */
  element: string;
  [key: string]: unknown;
}

/** The document is wider than the window, a frame that is not meant to scroll sideways (the page, the record column)
 * does, or something outside the scrollers made for it (the timeline's steps, the model's stage) reaches past the
 * right edge. The frame clips the document, so a cut-off control is as bad as a scroll. */
export async function sideways(page: Page): Promise<Culprit[]> {
  return page.evaluate(() => {
    const describe = (el: Element): string =>
      `${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ""}${[...el.classList].map((c) => `.${c}`).join("")} ${(el.textContent ?? "").trim().slice(0, 24)}`;
    const width = document.documentElement.clientWidth;
    const out: Culprit[] = [];
    for (const el of [
      document.documentElement,
      document.body,
      ...document.querySelectorAll<HTMLElement>("#page, #panel-body"),
    ]) {
      if (el.clientWidth && el.scrollWidth > el.clientWidth)
        out.push({ element: describe(el), scrollWidth: el.scrollWidth, clientWidth: el.clientWidth });
    }
    for (const el of document.body.querySelectorAll("*")) {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height || r.right <= width + 1 || !el.checkVisibility({ visibilityProperty: true })) continue;
      if (el.closest(".steps, .stage")) continue;
      out.push({ element: describe(el), right: Math.round(r.right), width });
    }
    return out;
  });
}

/** Every visible control narrower or shorter than `min` px. */
export async function smallTargets(page: Page, min = 24): Promise<Culprit[]> {
  return page.evaluate(
    ([selector, limit]) =>
      [...document.querySelectorAll<HTMLElement>(selector as string)].flatMap((el) => {
        if ((el as HTMLButtonElement).disabled || el.closest("[hidden]")) return [];
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height || !el.checkVisibility({ visibilityProperty: true })) return [];
        if (r.width >= (limit as number) && r.height >= (limit as number)) return [];
        return [
          {
            element: `${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ""}${[...el.classList].map((c) => `.${c}`).join("")} ${(el.textContent ?? "").trim().slice(0, 24)}`,
            width: Math.round(r.width * 10) / 10,
            height: Math.round(r.height * 10) / 10,
          },
        ];
      }),
    [CONTROLS, min] as const,
  );
}

interface AxeResult {
  violations: { id: string; impact: string | null; nodes: { target: unknown[] }[] }[];
}

/** The serious and critical violations axe finds in the page, by rule and the elements it names. */
export async function axeViolations(page: Page): Promise<{ rule: string; impact: string; targets: string[] }[]> {
  const source = await readFile(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
  // Evaluated by the browser's debugger, so the page's own script-src stays as it ships.
  await page.evaluate(source);
  const result = (await page.evaluate(() =>
    (window as unknown as { axe: { run: (c: Document, o: object) => Promise<unknown> } }).axe.run(document, {
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] },
    }),
  )) as AxeResult;
  return result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => ({ rule: v.id, impact: v.impact ?? "", targets: v.nodes.map((n) => String(n.target)) }));
}

/** The tab stops of the page in document order, and the ones the walk reached. */
export interface Walk {
  stops: string[];
  reached: string[];
  /** The ones with no visible focus ring when focused. */
  noRing: string[];
}

/** Marks every tab stop with its place in document order and returns their names. Runs in the page. */
function markStops(selector: string): string[] {
  const name = (el: Element): string =>
    `${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ""}${[...el.classList].map((c) => `.${c}`).join("")} ${(el.getAttribute("aria-label") ?? el.textContent ?? "").trim().slice(0, 24)}`;
  const tabbable = [...document.querySelectorAll<HTMLElement>(selector)].filter((el) => {
    const r = el.getBoundingClientRect();
    return (
      el.tabIndex >= 0 &&
      !(el as HTMLButtonElement).disabled &&
      !el.closest("[hidden], [inert]") &&
      el.checkVisibility({ visibilityProperty: true }) &&
      (r.width > 0 || r.height > 0)
    );
  });
  tabbable.forEach((el, i) => {
    el.dataset.walk = String(i);
  });
  // The walk starts where a first Tab from the top of the page does: on the first stop.
  tabbable[0]?.focus();
  return tabbable.map(name);
}

/** Which stop has focus, and whether it draws a focus ring: an outline of at least 2 px, in a colour of at least 3:1
 * against what it sits on, on the element or on the part of it the style puts the ring on. The outline colour is
 * composited as drawn, its alpha and the opacity of the part and its ancestors included, over the backgrounds behind
 * it, and a part that is not rendered (hidden, no box, transparent) carries no ring. Runs in the page. */
function focusProbe(): { index: number | null; ring: boolean } {
  const parse = (c: string): number[] => (c.match(/[\d.]+/g) ?? []).map(Number);
  const luminance = ([r = 0, g = 0, b = 0]: number[]): number => {
    const f = (v: number): number => {
      const s = v / 255;
      return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const ratio = (a: number[], b: number[]): number => {
    const [hi = 0, lo = 0] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };
  /** `top` (r, g, b and an optional alpha) laid over the opaque `under`. */
  const over = (top: number[], under: number[], extra = 1): number[] => {
    const a = (top.length === 4 ? (top[3] ?? 1) : 1) * extra;
    return [0, 1, 2].map((i) => (top[i] ?? 0) * a + (under[i] ?? 0) * (1 - a));
  };
  /** What is behind `from`: its backgrounds from the nearest opaque one up, laid over each other, over white. */
  const background = (from: Element | null): number[] => {
    const layers: number[][] = [];
    for (let p = from; p; p = p.parentElement) {
      const c = parse(getComputedStyle(p).backgroundColor);
      if (c.length === 4 && (c[3] ?? 0) === 0) continue;
      layers.push(c);
      if (c.length === 3 || (c[3] ?? 0) > 0.99) break;
    }
    return layers.reduceRight((under, layer) => over(layer, under), [255, 255, 255]);
  };
  const opacity = (el: Element): number => {
    let o = 1;
    for (let p: Element | null = el; p; p = p.parentElement) o *= Number(getComputedStyle(p).opacity);
    return o;
  };
  const rendered = (el: Element): boolean => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && el.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  };
  const el = document.activeElement as HTMLElement | null;
  if (!el || el === document.body || el.dataset.walk === undefined) return { index: null, ring: false };
  const ring = [el, ...el.querySelectorAll("*")].some((part) => {
    const s = getComputedStyle(part);
    if (s.outlineStyle === "none" || s.outlineStyle === "hidden" || Number.parseFloat(s.outlineWidth) < 2) return false;
    if (!rendered(part)) return false;
    const under = background(part.parentElement ?? part);
    return ratio(over(parse(s.outlineColor), under, opacity(part)), under) >= 3;
  });
  return { index: Number(el.dataset.walk), ring };
}

/** Start on the first tab stop and press Tab through the rest, recording each stop reached and whether its focus ring
 * shows. The stops reached in order and the ring on each are the walk's result. */
export async function tabWalk(page: Page): Promise<Walk> {
  const stops = await page.evaluate(markStops, CONTROLS);
  const reached: string[] = [];
  const noRing: string[] = [];
  for (let i = 0; i < stops.length; i += 1) {
    if (i > 0) await page.keyboard.press("Tab");
    const at = await page.evaluate(focusProbe);
    const name = at.index === null ? "none" : (stops[at.index] ?? "unknown");
    reached.push(name);
    if (!at.ring) noRing.push(name);
  }
  return { stops, reached, noRing };
}

/** What is drawn that is not text and a person must see (WCAG 1.4.11): the border of a control, the glyph of an icon,
 * a status bar or dot, the colour stops of a gradient. Each is measured as drawn, its own opacity and its ancestors' included, against what sits
 * behind it. A mark under 3:1 is returned with its ratio. */
export async function lowContrastMarks(page: Page, min = 3): Promise<Culprit[]> {
  return page.evaluate(
    ([selector, limit]) => {
      const parse = (c: string): number[] => (c.match(/[\d.]+/g) ?? []).map(Number);
      const luminance = ([r = 0, g = 0, b = 0]: number[]): number => {
        const f = (v: number): number => {
          const s = v / 255;
          return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
        };
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
      };
      const ratio = (a: number[], b: number[]): number => {
        const [hi = 0, lo = 0] = [luminance(a), luminance(b)].sort((x, y) => y - x);
        return (hi + 0.05) / (lo + 0.05);
      };
      const opacity = (el: Element): number => {
        let o = 1;
        for (let p: Element | null = el; p; p = p.parentElement) o *= Number(getComputedStyle(p).opacity);
        return o;
      };
      /** What is behind `from`: the nearest opaque background up the tree, the ground when there is none. */
      const behind = (from: Element | null): number[] => {
        for (let p = from; p; p = p.parentElement) {
          const c = parse(getComputedStyle(p).backgroundColor);
          if (c.length === 3 || (c.length === 4 && (c[3] ?? 0) > 0.99)) return c;
        }
        return parse(getComputedStyle(document.documentElement).backgroundColor);
      };
      const drawn = (color: string, el: Element, under: number[]): number[] => {
        const c = parse(color);
        const a = (c.length === 4 ? (c[3] ?? 1) : 1) * opacity(el);
        return [0, 1, 2].map((i) => (c[i] ?? 0) * a + (under[i] ?? 0) * (1 - a));
      };
      const name = (el: Element): string =>
        `${el.tagName.toLowerCase()}${[...el.classList].map((c) => `.${c}`).join("")} ${(el.getAttribute("aria-label") ?? el.textContent ?? "").trim().slice(0, 24)}`;
      const out: { element: string; ratio: number; mark: string }[] = [];
      const check = (el: Element, mark: string, color: string, under: number[]): void => {
        // A border or fill that is not drawn (transparent) is no mark.
        if (parse(color).length === 4 && parse(color)[3] === 0) return;
        const r = ratio(drawn(color, el, under), under);
        if (r < (limit as number)) out.push({ element: name(el), ratio: Math.round(r * 100) / 100, mark });
      };
      for (const el of document.querySelectorAll<HTMLElement>(selector as string)) {
        if (!el.checkVisibility({ visibilityProperty: true }) || (el as HTMLButtonElement).disabled) continue;
        const s = getComputedStyle(el);
        const under = behind(el.parentElement);
        if (s.borderTopStyle !== "none" && Number.parseFloat(s.borderTopWidth) >= 1)
          check(el, "border", s.borderTopColor, under);
        else if (
          s.borderBottomStyle !== "none" &&
          Number.parseFloat(s.borderBottomWidth) >= 1 &&
          el.matches('[role="tab"]')
        )
          check(el, "border", s.borderBottomColor, under);
      }
      const marks = ".icon, .step-result, .live-dot, .chip, .change-mark, .step-n";
      for (const el of document.querySelectorAll(marks)) {
        if (!el.checkVisibility({ visibilityProperty: true })) continue;
        const s = getComputedStyle(el);
        if (el.matches(".step-n")) check(el, "ring", s.borderTopColor, behind(el.parentElement));
        else if (s.backgroundColor !== "rgba(0, 0, 0, 0)")
          check(el, "glyph", s.backgroundColor, behind(el.parentElement));
        // A gradient paints its colour stops: each one that is drawn (not transparent) is a mark of its own.
        for (const stop of new Set(s.backgroundImage.match(/rgba?\([^)]*\)/g) ?? []))
          check(el, "gradient stop", stop, behind(el.parentElement));
      }
      return out;
    },
    [CONTROLS, min] as const,
  );
}

/** Records every animation and transition of some length the page starts, pseudo-elements included, from the first script on, so a
 * transition shorter than a round trip to the page is still seen. Call before the page is opened. */
export async function watchMotion(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const started: string[] = [];
    (window as unknown as { __motion: string[] }).__motion = started;
    for (const type of ["animationstart", "transitionrun"] as const) {
      document.addEventListener(
        type,
        (e) => {
          const ev = e as AnimationEvent & TransitionEvent;
          const t = e.target as Element;
          // An animation of no length starts and ends at once, and moves nothing.
          if (type === "animationstart") {
            const live = document.getAnimations().find((a) => {
              const effect = a.effect as KeyframeEffect | null;
              return (
                a instanceof CSSAnimation &&
                a.animationName === ev.animationName &&
                effect?.target === t &&
                (effect.pseudoElement ?? "") === ev.pseudoElement
              );
            });
            if (!live || Number(live.effect?.getComputedTiming().duration) <= 0) return;
          }
          const name = `${t.tagName.toLowerCase()}${t.id ? `#${t.id}` : ""}${[...t.classList].map((c) => `.${c}`).join("")}`;
          started.push(`${name}${ev.pseudoElement} ${type} ${ev.animationName ?? ev.propertyName}`);
        },
        true,
      );
    }
  });
}

/** The animations the page runs now, by what they move, pseudo-elements included: `document.getAnimations()` lists
 * CSS animations and transitions that are running or about to. Runs in the page. */
function running(): string[] {
  const name = (el: Element | null | undefined): string =>
    el
      ? `${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ""}${[...el.classList].map((c) => `.${c}`).join("")}`
      : "?";
  return document
    .getAnimations()
    .filter((a) => a.playState === "running" || a.pending)
    .map((a) => {
      const effect = a.effect as KeyframeEffect | null;
      const kind =
        a instanceof CSSAnimation
          ? `animation ${a.animationName}`
          : `transition ${(a as CSSTransition).transitionProperty}`;
      return `${name(effect?.target)}${effect?.pseudoElement ?? ""} ${kind}`;
    });
}

/** What moves in the page, with reduced motion asked for. It looks at rest, then after every interaction a person
 * makes with the page: the pointer over each control, the keyboard on each tab stop, and (on a phone) the sheet
 * toggle pressed and pressed again. At each it reads the running animations and transitions (pseudo-elements
 * included), and at the end what `watchMotion` saw start and the transition durations the styles declare, on the
 * elements and on their `::before` and `::after`. JavaScript easing (a camera tween, a scroll) is not measured here. */
export async function moving(page: Page): Promise<Culprit[]> {
  const seen = new Set<string>();
  const sample = async (when: string): Promise<void> => {
    for (const m of await page.evaluate(running)) seen.add(`${m} (${when})`);
  };
  await sample("at rest");
  const centres = await page.evaluate((selector) => {
    const out: { x: number; y: number; name: string }[] = [];
    for (const el of document.querySelectorAll<HTMLElement>(selector)) {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height || !el.checkVisibility({ visibilityProperty: true })) continue;
      out.push({
        x: r.left + r.width / 2,
        y: r.top + r.height / 2,
        name: `${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ""}`,
      });
    }
    return out;
  }, CONTROLS);
  for (const c of centres) {
    await page.mouse.move(c.x, c.y);
    await sample(`pointer over ${c.name}`);
  }
  await page.mouse.move(0, 0);
  const stops = await page.evaluate(markStops, CONTROLS);
  for (let i = 0; i < stops.length; i += 1) {
    if (i > 0) await page.keyboard.press("Tab");
    await sample(`focus on ${stops[i]}`);
  }
  const toggle = page.locator("#sheet-toggle");
  if (await toggle.isVisible()) {
    for (const press of ["raise", "lower"]) {
      await toggle.press("Enter");
      await sample(`sheet toggle, ${press}`);
    }
  }
  const declared = await page.evaluate(() =>
    [...document.body.querySelectorAll("*")].flatMap((el) =>
      [null, "::before", "::after"].flatMap((pseudo) => {
        const s = getComputedStyle(el, pseudo);
        const animated =
          s.animationName !== "none" && s.animationDuration.split(",").some((d) => Number.parseFloat(d) > 0);
        const eased = s.transitionDuration.split(",").some((d) => Number.parseFloat(d) > 0);
        if (!animated && !eased) return [];
        if (pseudo && s.content === "none") return [];
        return [
          `${el.tagName.toLowerCase()}${[...el.classList].map((c) => `.${c}`).join("")}${pseudo ?? ""} declares ${s.animationName} ${s.transitionDuration}`,
        ];
      }),
    ),
  );
  const started = await page.evaluate(() => (window as unknown as { __motion?: string[] }).__motion ?? []);
  return [...seen, ...declared.map((d) => `${d}`), ...started].map((element) => ({ element }));
}
