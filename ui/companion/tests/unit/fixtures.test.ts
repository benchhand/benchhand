// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(here, "../..");

/** Every file under `dir`, by relative path, with its bytes as hex. */
function files(dir: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const entry of readdirSync(dir, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const file = path.join(entry.parentPath, entry.name);
    out[path.relative(dir, file)] = readFileSync(file).toString("hex");
  }
  return out;
}

it("the committed fixtures are what the generator writes", () => {
  const scratch = mkdtempSync(path.join(process.env.TMPDIR ?? tmpdir(), "fixtures-"));
  try {
    execFileSync(process.execPath, [path.join(root, "scripts/make-fixtures.mjs"), scratch]);
    const fresh = files(scratch);
    const committed = files(path.join(root, "fixtures"));
    expect(Object.keys(committed).sort()).toEqual(Object.keys(fresh).sort());
    for (const [name, bytes] of Object.entries(fresh)) expect(committed[name] === bytes, name).toBe(true);
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});
