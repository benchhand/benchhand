// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The image lightbox. Any image on the page opens in a modal dialog with its caption from the record. Arrow keys
// step through the other images of its group, Z or the zoom button switches between fit and 1:1, and Escape
// closes it and returns focus to the image that opened it. The modal dialog keeps focus inside itself.

import { copy } from "./copy";
import { type Attrs, fill, h, icon } from "./dom";
import { recordUrl } from "./url";

export interface LightboxItem {
  src: string;
  caption: string;
}

/** An image of the record: an <img> only when its URL is on the page's origin (url.ts), else nothing. */
function picture(src: string, attrs: Attrs) {
  const href = recordUrl(src);
  return href ? h("img", { ...attrs, src: href }) : null;
}

let dialog: HTMLDialogElement | null = null;
let group: LightboxItem[] = [];
let at = 0;
let opener: HTMLElement | null = null;

function ensure(): HTMLDialogElement {
  if (dialog) return dialog;
  const el = h("dialog.lightbox#lightbox", {
    "aria-labelledby": "lightbox-caption",
    onClose: () => {
      opener?.focus();
      opener = null;
    },
    onKeydown: (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        step(e.key === "ArrowRight" ? 1 : -1);
      } else if (e.key.toLowerCase() === "z" && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        zoom();
      }
    },
    // A click on the backdrop, outside the frame, closes it.
    onClick: (e) => {
      if (e.target === el) (el as HTMLDialogElement).close();
    },
  }) as HTMLDialogElement;
  document.body.append(el);
  dialog = el;
  return el;
}

function zoom(): void {
  const box = ensure();
  const frame = box.querySelector(".lightbox-frame");
  const b = box.querySelector<HTMLElement>('[data-key="lb-zoom"]');
  if (!frame || !b) return;
  const one = frame.classList.toggle("is-actual");
  b.setAttribute("aria-pressed", String(one));
  b.title = one ? copy.lightbox.fit : copy.lightbox.actual;
  fill(b, icon(one ? "zoom-out" : "zoom-in"), h("span", {}, one ? copy.lightbox.fitShort : copy.lightbox.actualShort));
}

function step(d: number): void {
  if (group.length < 2) return;
  at = (at + d + group.length) % group.length;
  draw();
}

function draw(): void {
  const box = ensure();
  const item = group[at];
  if (!item) return;
  const btn = (key: string, name: string, label: string, onClick: () => void, attrs: Attrs = {}) =>
    h(
      "button.btn.btn-icon",
      { type: "button", "data-key": key, "aria-label": label, title: label, onClick, ...attrs },
      icon(name),
    );
  fill(
    box,
    h(
      "div.lightbox-bar",
      {},
      h(
        "p.lightbox-caption#lightbox-caption",
        {},
        item.caption,
        group.length > 1 ? h("span.muted", {}, ` · ${copy.lightbox.position(at + 1, group.length)}`) : null,
      ),
      group.length > 1
        ? [
            btn("lb-prev", "chevron-left", copy.lightbox.prev, () => step(-1)),
            btn("lb-next", "chevron-right", copy.lightbox.next, () => step(1)),
          ]
        : null,
      h(
        "button.btn",
        {
          type: "button",
          "data-key": "lb-zoom",
          "aria-pressed": "false",
          "aria-keyshortcuts": "Z",
          title: copy.lightbox.actual,
          onClick: zoom,
        },
        icon("zoom-in"),
        h("span", {}, copy.lightbox.actualShort),
      ),
      btn("lb-close", "x", copy.lightbox.close, () => box.close(), { "aria-keyshortcuts": "Escape" }),
    ),
    h("div.lightbox-frame", {}, picture(item.src, { alt: item.caption })),
  );
}

/** Open the lightbox on image `index` of `items`; `from` gets focus back on close. */
export function openLightbox(items: LightboxItem[], index: number, from: HTMLElement): void {
  const box = ensure();
  group = items;
  at = index;
  opener = from;
  draw();
  if (!box.open) box.showModal();
  box.querySelector<HTMLElement>('[data-key="lb-close"]')?.focus();
}

/** An image that opens the lightbox: a button around the picture, labelled by its caption. */
export function lightboxImage(items: LightboxItem[], index: number, attrs: Attrs = {}): HTMLElement {
  const item = items[index];
  if (!item) throw new Error(`no lightbox image ${index}`);
  return h(
    "button.lightbox-open",
    {
      type: "button",
      "aria-label": copy.lightbox.open(item.caption),
      title: copy.lightbox.open(item.caption),
      "aria-haspopup": "dialog",
      "data-key": `img:${index}`,
      onClick: (e) => openLightbox(items, index, e.currentTarget),
    },
    picture(item.src, { alt: "", loading: "lazy", ...attrs }),
  );
}
