// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Download all: every file of the shown version that the record serves, fetched and packed client-side into one
// zip with fflate (MIT). Progress counts the files fetched; a failed fetch names the file and stops, so the owner
// never gets a zip with a file silently missing.

import { type AsyncZippable, zip } from "fflate";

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

/** The record's files come from the page's own origin; a URL that leaves it is not one the record server serves. */
function ownOriginUrl(url: string): URL | null {
  const resolved = new URL(url, location.href);
  return resolved.origin === location.origin ? resolved : null;
}

/** Fetch `files` and pack them. `onProgress(done, total)` after each fetch; resolves with a Blob. */
export async function packAll(files: PackFile[], onProgress: (done: number, total: number) => void): Promise<Blob> {
  const entries: AsyncZippable = {};
  let done = 0;
  for (const f of files) {
    const allowed = ownOriginUrl(f.url);
    const res = allowed ? await fetch(allowed).catch(() => null) : null;
    if (!res?.ok) throw new PackError(f.name);
    // Files already compressed (3MF, GLB) gain nothing from deflate: store them as they are.
    const level = /\.(3mf|glb|png|zip)$/i.test(f.name) ? 0 : 6;
    entries[f.path] = [new Uint8Array(await res.arrayBuffer()), { level }];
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
