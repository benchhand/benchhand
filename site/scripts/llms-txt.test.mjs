// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// /llms.txt and /llms-full.txt come from starlight-llms-txt, not by hand, and lead with the agent install page
// (astro.config.mjs). The agent install page's release variables are filled in everywhere it shows. Run after `pnpm build`.
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const dist = fileURLToPath(new URL("../dist", import.meta.url));
const read = (file) => readFileSync(path.join(dist, file), "utf8");

test("llms.txt and llms-full.txt exist, and llms.txt's description leads with the agent install page", () => {
  for (const file of ["llms.txt", "llms-full.txt"]) assert.ok(existsSync(path.join(dist, file)), `${file} is missing`);
  const lines = read("llms.txt").split("\n");
  assert.equal(lines[0], "# benchhand");
  assert.match(lines[2], /^> .*read the agent install prompt first: https?:\/\/\S+\/getting-started\/agent-install\//);
});

test("llms-full.txt starts with the agent install page, whole", () => {
  const full = read("llms-full.txt");
  assert.match(full.slice(0, 400), /# Install with an agent/);
  assert.match(full, /uv tool install benchhand@\d+\.\d+\.\d+(-rc\.\d+)?`/);
});

test("no built output of the agent install page holds an unfilled variable", () => {
  for (const file of ["getting-started/agent-install/index.html", "llms-full.txt", "llms-small.txt", "_llms-txt/agent-install-prompt.txt"]) {
    assert.doesNotMatch(read(file), /\{\{\s*[a-z0-9_]+\s*\}\}/, file);
  }
});
