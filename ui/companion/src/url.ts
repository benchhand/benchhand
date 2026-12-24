// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The one rule for a URL the record supplies (a file, a concept image, a model, a record body): HTTP or HTTPS on the
// page's own origin, where the record server serves it. Every sink that takes such a URL goes through `recordUrl`, and
// every fetch of one through `fetchRecord` or `fetchFile`, which also refuse redirects and cap the bytes they read. A
// file the owner opens or downloads is fetched that way too and handed over as a local blob, never as a link the
// browser follows itself. The page's CSP (index.html) holds the same line for anything a sink misses.

/** The URL, resolved against the page, when it is HTTP(S) on the page's own origin; otherwise null. */
export function recordUrl(raw: unknown): string | null {
  if (typeof raw !== "string" || !raw) return null;
  let url: URL;
  try {
    url = new URL(raw, location.href);
  } catch {
    return null;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return null;
  return url.origin === location.origin ? url.href : null;
}

/** A URL the page made itself from bytes it holds (a GLB's embedded image): no request leaves the page. */
export const isLocalUrl = (raw: string): boolean => raw.startsWith("blob:") || raw.startsWith("data:");

/** A record fetch the policy refused, or one that answered with an error or too many bytes. `url` names it. */
export class RecordFetchError extends Error {
  readonly url: string;
  /** What went wrong, in words the page can show. */
  readonly why: string;
  constructor(url: string, why: string) {
    super(`${url}: ${why}`);
    this.url = url;
    this.why = why;
  }
}

/** Read at most `max` bytes of a response body; more is an error, so a runaway body never fills memory. */
async function readCapped(res: Response, url: string, max: number): Promise<Uint8Array<ArrayBuffer>> {
  const declared = Number(res.headers.get("content-length") ?? Number.NaN);
  if (declared > max) throw new RecordFetchError(url, `${declared} bytes, over the ${max} byte limit`);
  const reader = res.body?.getReader();
  if (!reader) return new Uint8Array(0);
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > max) {
      await reader.cancel();
      throw new RecordFetchError(url, `over the ${max} byte limit`);
    }
    chunks.push(value);
  }
  const out = new Uint8Array(total);
  let at = 0;
  for (const c of chunks) {
    out.set(c, at);
    at += c.byteLength;
  }
  return out;
}

/** The byte limits of a record fetch: a JSON body, and a file or a model. */
export const LIMITS = { json: 16 * 1024 * 1024, file: 512 * 1024 * 1024 } as const;

/** GET a record URL: same origin only, no redirect followed. Resolves with the response, once it answered 2xx. */
async function getRecord(raw: string): Promise<Response> {
  const url = recordUrl(raw);
  if (!url) throw new RecordFetchError(raw, "it is not on the record server's origin");
  const res = await fetch(url, { redirect: "error", credentials: "same-origin" }).catch(() => null);
  if (!res) throw new RecordFetchError(raw, "the record server didn't answer, or sent it elsewhere");
  if (!res.ok) throw new RecordFetchError(raw, `the record server returned ${res.status}`);
  return res;
}

/** GET a record URL: same origin only, no redirect followed, at most `max` bytes. Resolves with the body's bytes,
 * in a buffer of exactly their length. */
export async function fetchRecord(raw: string, max: number): Promise<Uint8Array<ArrayBuffer>> {
  return readCapped(await getRecord(raw), raw, max);
}

/** The media type of a response, without its parameters, in lower case. */
const mediaType = (res: Response): string =>
  (res.headers.get("content-type") ?? "").split(";")[0]?.trim().toLowerCase() ?? "";

/** GET a file the owner opens or downloads, as `fetchRecord` does, and resolve with a local Blob of it. With `accept`,
 * the server must give exactly that media type and the Blob carries it; without, the Blob is plain bytes
 * (`application/octet-stream`), which a browser only saves. */
export async function fetchFile(raw: string, accept: string | null): Promise<Blob> {
  const res = await getRecord(raw);
  const type = mediaType(res);
  if (accept && type !== accept) {
    await res.body?.cancel();
    throw new RecordFetchError(raw, `the record server gave it as ${type || "no media type"}, not ${accept}`);
  }
  const bytes = await readCapped(res, raw, LIMITS.file);
  return new Blob([bytes], { type: accept ?? "application/octet-stream" });
}
