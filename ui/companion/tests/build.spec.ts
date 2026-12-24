// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { createHash } from "node:crypto";
import { readdir, readFile, rm } from "node:fs/promises";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { buildInto, scratchDir } from "./site";

/** Every file under `dir`, by path relative to it, with the sha256 of its bytes. */
async function digests(dir: string): Promise<Record<string, string>> {
  const out: Record<string, string> = {};
  for (const entry of await readdir(dir, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const file = path.join(entry.parentPath, entry.name);
    out[path.relative(dir, file)] = createHash("sha256")
      .update(await readFile(file))
      .digest("hex");
  }
  return out;
}

test("two builds of the same sources hold the same files with the same bytes", async () => {
  const first = await scratchDir();
  const second = await scratchDir();
  try {
    await buildInto(first);
    await buildInto(second);
    const a = await digests(first);
    const b = await digests(second);
    expect(Object.keys(a)).toContain("app.js");
    expect(Object.keys(a)).toContain("index.html");
    expect(b).toEqual(a);
  } finally {
    await rm(first, { recursive: true, force: true });
    await rm(second, { recursive: true, force: true });
  }
});
