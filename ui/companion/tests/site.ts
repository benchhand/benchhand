// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A built copy of the page and a small stand-in for `benchhand serve`: what the browser tests open. The build goes to a
// scratch directory, made once per test process and removed when it exits; a copy of the packaged bundle is the
// site's own, removed by `site.close()`. The stand-in answers `/api/...` from fixtures/api/ (the
// bodies of contracts/serve/, each checked against its schema by the Python suite), `/api/model/<V>` with the
// fixture's GLB, `/api/files/<V>/<path>` with text, `/api/events` with a stream the test drives, and everything else
// from the build. It is a test double: the real host's routes are tested in packages/benchhand-core.

import { execFile } from "node:child_process";
import { rmSync } from "node:fs";
import { cp, mkdtemp, readFile, rm } from "node:fs/promises";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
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
  ".woff2": "font/woff2",
};

/** Build the page into `outdir` with the build script, in its own process. */
export async function buildInto(outdir: string, env: NodeJS.ProcessEnv = {}): Promise<void> {
  await run(process.execPath, [path.join(root, "scripts/build.mjs"), outdir], { env: { ...process.env, ...env } });
}

export async function scratchDir(): Promise<string> {
  return mkdtemp(path.join(process.env.TMPDIR ?? tmpdir(), "companion-"));
}

/** What a test makes a route answer instead of its fixture. */
export interface Answer {
  status?: number;
  headers?: Record<string, string>;
  body?: string | Buffer;
}

export interface Site {
  url: string;
  /** The path and query of every request the stand-in got, in order. */
  requests: string[];
  /** Answer `route` (below `/api/`, with its query when it has one) with `answer` from now on. */
  override: (route: string, answer: Answer) => void;
  /** Drop every override, so the next test starts from the stand-in's own answers. */
  reset: () => void;
  /** Hold the answers of `route` (below `/api/`, no query) until the returned function is called; the requests
   * made meanwhile, and until then, wait. */
  hold: (route: string) => () => void;
  /** Send one event to every open stream. */
  emit: (event: Record<string, unknown>) => void;
  /** How many event streams are open now. */
  streams: () => number;
  /** Refuse event streams with 503, as a server at its limit does. */
  refuseStreams: () => void;
  close: () => Promise<void>;
}

const NOT_FOUND = (message: string): Answer => ({
  status: 404,
  headers: { "content-type": "application/json" },
  body: JSON.stringify({
    status: 404,
    findings: [{ code: "serve.not_found", severity: "error", message }],
  }),
});

/** The project a stand-in answers for: the latch (every check status), the lamp (lamp-fdm's shape) or the knob
 * (turned parts in four materials, in the kernel's own GLB shape). */
export type Project = "latch" | "lamp" | "knob";
const folder = (project: Project): string => path.join(root, project === "latch" ? "fixtures" : `fixtures/${project}`);

/** The fixture body at `api/<name>.json`, as JSON. */
export async function fixture(name: string, project: Project = "latch"): Promise<unknown> {
  return JSON.parse(await readFile(path.join(folder(project), "api", `${name}.json`), "utf8"));
}

/** An 8 by 6 grey PNG: what a sketch's URL answers with. */
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAGCAIAAABxZ0isAAAAD0lEQVR4nGM4gQMwDKQEAPf2cIGK2E3cAAAAAElFTkSuQmCC",
  "base64",
);

async function answerOf(project: Project, route: string, query: URLSearchParams): Promise<Answer> {
  const [head, ...rest] = route.split("/");
  try {
    if (head === "model" && rest.length === 1) {
      const body = await readFile(path.join(folder(project), "data/glb", `${rest[0]}.glb`));
      return { headers: { "content-type": "model/gltf-binary" }, body };
    }
    if (head === "files" && rest.length > 1 && rest.at(-1)?.endsWith(".png")) {
      return { headers: { "content-type": "image/png" }, body: PNG };
    }
    if (head === "files" && rest.length > 1) {
      return { headers: { "content-type": "text/plain" }, body: `${rest.join("/")}\n` };
    }
    const version = query.get("version");
    const file = head === "parts" && rest.length === 1 && version ? `parts/${rest[0]}@${version}` : route;
    const body = await readFile(path.join(folder(project), "api", `${file}.json`));
    return { headers: { "content-type": "application/json" }, body };
  } catch {
    return NOT_FOUND(`no such route: ${route}`);
  }
}

/** The committed bundle `benchhand serve` ships, which `task companion-check` holds equal to a fresh build. */
const PACKAGED = path.join(root, "../../packages/benchhand-core/src/benchhand_core/companion");

/** The fresh build every site of this test process serves, made once (bhn-zg2l9): the bundle is never written to, and
 * each site keeps its own answers, overrides and streams. It is removed when the process exits. */
let build: Promise<string> | null = null;
function sharedBuild(): Promise<string> {
  build ??= (async () => {
    const dir = await scratchDir();
    process.once("exit", () => rmSync(dir, { recursive: true, force: true }));
    await buildInto(dir);
    return dir;
  })().catch((err: unknown) => {
    build = null;
    throw err;
  });
  return build;
}

/** Serve the page, with the stand-in's routes, on a free port of the loopback interface: the process's one fresh
 * build of the source, or, with `packaged`, a copy of the committed bundle that the server ships. */
export async function startSite(project: Project = "latch", packaged = false): Promise<Site> {
  const dir = packaged ? await scratchDir() : await sharedBuild();
  if (packaged) await cp(PACKAGED, dir, { recursive: true });
  const requests: string[] = [];
  const overrides = new Map<string, Answer>();
  const clients = new Set<ServerResponse>();
  const held = new Map<string, Promise<void>>();
  let refusing = false;
  let sent = 0;

  const events = (res: ServerResponse): void => {
    if (refusing) {
      res.writeHead(503, { "content-type": "application/json" }).end('{"status":503,"findings":[]}');
      return;
    }
    res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-store" });
    res.write(": benchhand serve events\n\n");
    clients.add(res);
    res.on("close", () => clients.delete(res));
  };

  const api = async (req: IncomingMessage, res: ServerResponse, url: URL): Promise<void> => {
    const route = decodeURIComponent(url.pathname.slice("/api/".length));
    if (route === "events") return events(res);
    await held.get(route);
    const key = url.search ? `${route}${url.search}` : route;
    const answer = overrides.get(key) ?? overrides.get(route) ?? (await answerOf(project, route, url.searchParams));
    res.writeHead(answer.status ?? 200, answer.headers ?? { "content-type": "application/json" });
    res.end(req.method === "HEAD" ? undefined : answer.body);
  };

  const server: Server = createServer((req, res) => {
    const url = new URL(req.url ?? "/", "http://localhost");
    requests.push(`${url.pathname}${url.search}`);
    if (url.pathname.startsWith("/api/")) {
      api(req, res, url).catch(() => res.writeHead(500).end());
      return;
    }
    const name = decodeURIComponent(url.pathname);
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
    requests,
    override: (route, answer) => void overrides.set(route, answer),
    reset: () => overrides.clear(),
    hold: (route) => {
      let release = (): void => undefined;
      held.set(
        route,
        new Promise<void>((resolve) => {
          release = resolve;
        }),
      );
      return release;
    },
    emit: (event) => {
      sent += 1;
      for (const c of clients) c.write(`id: ${sent}\nevent: ${String(event.type)}\ndata: ${JSON.stringify(event)}\n\n`);
    },
    streams: () => clients.size,
    refuseStreams: () => {
      refusing = true;
    },
    close: async () => {
      for (const c of clients) c.end();
      server.closeAllConnections();
      await new Promise<void>((resolve) => server.close(() => resolve()));
      if (packaged) await rm(dir, { recursive: true, force: true });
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
    res.writeHead(200, { "content-type": "text/plain", "access-control-allow-origin": "*" }).end("elsewhere\n");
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
