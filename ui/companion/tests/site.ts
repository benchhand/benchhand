// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A built copy of the page and a static server for it: what the tests open. The build goes to a scratch directory
// the caller removes with `site.close()`.

import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const run = promisify(execFile);
/** The package directory, ui/companion. */
export const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");

const TYPES: Record<string, string> = {
  ".html": "text/html",
  ".js": "text/javascript",
  ".css": "text/css",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".glb": "model/gltf-binary",
  ".woff2": "font/woff2",
  ".stl": "model/stl",
  ".md": "text/markdown",
  ".pdf": "application/pdf",
};

/** Build the page into `outdir` with the build script, in its own process. */
export async function buildInto(outdir: string): Promise<void> {
  await run(process.execPath, [path.join(root, "scripts/build.mjs"), outdir]);
}

export async function scratchDir(): Promise<string> {
  return mkdtemp(path.join(process.env.TMPDIR ?? tmpdir(), "companion-"));
}

export interface Site {
  url: string;
  close: () => Promise<void>;
}

/** Build the page and serve it on a free port of the loopback interface. */
export async function startSite(): Promise<Site> {
  const dir = await scratchDir();
  await buildInto(dir);
  const server: Server = createServer((req, res) => {
    const name = decodeURIComponent(new URL(req.url ?? "/", "http://localhost").pathname);
    const file = path.join(dir, name.endsWith("/") ? `${name}index.html` : name);
    if (!file.startsWith(`${dir}${path.sep}`)) {
      res.writeHead(403).end();
      return;
    }
    readFile(file).then(
      (body) =>
        res.writeHead(200, { "content-type": TYPES[path.extname(file)] ?? "application/octet-stream" }).end(body),
      () => res.writeHead(404).end(),
    );
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://127.0.0.1:${port}/`,
    close: async () => {
      await new Promise<void>((resolve) => server.close(() => resolve()));
      await rm(dir, { recursive: true, force: true });
    },
  };
}

/** A second loopback origin that answers every request and records the path of each: the requests a page must never
 * make. */
export interface Witness {
  url: string;
  hits: string[];
  close: () => Promise<void>;
}

export async function startWitness(): Promise<Witness> {
  const hits: string[] = [];
  const server: Server = createServer((req, res) => {
    hits.push(req.url ?? "/");
    res
      .writeHead(200, { "content-type": "application/pdf", "access-control-allow-origin": "*" })
      .end("%PDF-1.4\n%%EOF\n");
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  return {
    // The site's interface on another port: another origin.
    url: `http://127.0.0.1:${port}/`,
    hits,
    close: () => new Promise<void>((resolve) => server.close(() => resolve())),
  };
}

/** A second origin the tests point record URLs at. Nothing serves it: any request to it is the failure. */
export const ELSEWHERE = "http://elsewhere.test";

/** The fixture body at `api/<name>.json` of a built site, as JSON. */
export async function fixture(name: string): Promise<unknown> {
  return JSON.parse(await readFile(path.join(root, "fixtures/api", `${name}.json`), "utf8"));
}
