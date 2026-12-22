// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Every folder URL of the built site must answer. A folder that holds pages (a subfolder with an index.html) but has no
// index.html of its own is a 404 at `/guides/`, though `/guides/migration/` works. Run after `pnpm build`; `pnpm test`
// runs it in the docs-site workflow. Folders with no page in them (the served schemas, `_astro`, `pagefind`) need no index.
import assert from "node:assert/strict";
import { existsSync, readdirSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const dist = fileURLToPath(new URL("../dist", import.meta.url));

/** Every folder of `dir` below it, with the entries it holds. */
function folders(dir) {
  const out = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const child = path.join(dir, entry.name);
    out.push(child, ...folders(child));
  }
  return out;
}

// A folder holds pages when one of its subfolders has an index.html, or it has an HTML file besides index.html.
function holdsPages(dir) {
  return readdirSync(dir, { withFileTypes: true }).some((entry) =>
    entry.isDirectory() ? existsSync(path.join(dir, entry.name, "index.html")) : entry.name.endsWith(".html") && entry.name !== "index.html",
  );
}

test("every folder of the built site that holds pages has an index.html", () => {
  assert.ok(existsSync(path.join(dist, "index.html")), "run `pnpm build` first: dist/ has no home page");
  const missing = folders(dist)
    .filter((dir) => holdsPages(dir) && !existsSync(path.join(dir, "index.html")))
    .map((dir) => `/${path.relative(dist, dir).split(path.sep).join("/")}/`);
  assert.deepEqual(missing, [], "these folder URLs are 404s: give each folder an index page");
});
