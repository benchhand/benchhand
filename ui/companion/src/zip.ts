// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Download all: every file of the shown version that the record serves, fetched and packed client-side into one
// zip with fflate (MIT). `save` and `openBlob` hand the browser a blob the page fetched itself, for Download all and
// for one file's Open or Download alike. Progress counts the files fetched; a failed fetch names the file and stops, so the owner
// never gets a zip with a file silently missing.

import { type AsyncZippable, zip } from "fflate";
import { fetchRecord, LIMITS } from "./url";

export interface PackFile {
  name: string;
  path: string;
  url: string;
}

/** A fetch of one file failed: `file` names it. */
export class PackError extends Error {
  readonly file: string;
  constructor(file: string) {
    super(file);
    this.file = file;
  }
}

/** Fetch `files` and pack them. `onProgress(done, total)` after each fetch; resolves with a Blob. Each fetch keeps to
 * the page's origin and follows no redirect (url.ts), so a record URL can't send the zip's bytes elsewhere. */
export async function packAll(files: PackFile[], onProgress: (done: number, total: number) => void): Promise<Blob> {
  const entries: AsyncZippable = {};
  let done = 0;
  for (const f of files) {
    const body = await fetchRecord(f.url, LIMITS.file).catch(() => null);
    if (!body) throw new PackError(f.name);
    // Files already compressed (3MF, GLB) gain nothing from deflate: store them as they are.
    const level = /\.(3mf|glb|png|zip)$/i.test(f.name) ? 0 : 6;
    entries[f.path] = [body, { level }];
    done += 1;
    onProgress(done, files.length);
  }
  const bytes = await new Promise<Uint8Array>((resolve, reject) => {
    zip(entries, (err, out) => (err ? reject(err) : resolve(out)));
  });
  return new Blob([bytes as BlobPart], { type: "application/zip" });
}

/** Hand a Blob to the browser as a download named `name`. */
export function save(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** How long an opened document's blob URL lives: long enough for its tab to read it. */
const OPEN_URL_MS = 60_000;

/** Open a Blob the page holds (a PDF it fetched itself) in a new tab. The tab loads the page's own copy, so nothing it
 * opens reaches the network; it gets no handle back on the page. A browser that blocks the tab gets the file as a
 * download named `name` instead. */
export function openBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const tab = window.open(url, "_blank");
  if (!tab) {
    URL.revokeObjectURL(url);
    save(blob, name);
    return;
  }
  tab.opener = null;
  setTimeout(() => URL.revokeObjectURL(url), OPEN_URL_MS);
}
