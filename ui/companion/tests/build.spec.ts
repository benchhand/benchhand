// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { createHash } from "node:crypto";
import { mkdir, readdir, readFile, realpath, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { buildInto, root, scratchDir } from "./site";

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

test("a build into a directory that holds files refuses and leaves them in place", async () => {
  const dir = await scratchDir();
  try {
    const mine = path.join(dir, "notes", "keep.txt");
    await mkdir(path.dirname(mine));
    await writeFile(mine, "the caller's file\n");

    await expect(buildInto(dir)).rejects.toThrow(/is not empty/);
    expect(await readFile(mine, "utf8")).toBe("the caller's file\n");
    expect(await readdir(dir)).toEqual(["notes"]);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("a build with validators that are not those of the current contracts fails, and writes no bundle", async () => {
  const out = await scratchDir();
  const stale = await scratchDir();
  try {
    // The set an older checkout left behind: its stamp is the digest of other inputs.
    await writeFile(path.join(stale, ".inputs.sha256"), "a digest of other inputs\n");
    await expect(buildInto(out, { BENCHHAND_VALIDATORS_DIR: stale })).rejects.toThrow(/validators are stale/);
    expect(await readdir(out)).not.toContain("app.js");
  } finally {
    await rm(out, { recursive: true, force: true });
    await rm(stale, { recursive: true, force: true });
  }
});

test("the bundle carries the full licence notices of three.js, fflate, Ajv and fast-deep-equal", async () => {
  const dir = await scratchDir();
  try {
    await buildInto(dir);
    const bundle = await readFile(path.join(dir, "app.js"), "utf8");
    const banner = bundle.slice(0, bundle.indexOf("*/"));
    // three.js is ui/viewer's copy, the one the repository carries. Ajv is ui/shared's: the generated validators
    // import its runtime helpers, and ajv/dist/runtime/equal.js pulls in fast-deep-equal, which sits beside Ajv.
    const ajv = path.join(root, "../shared/node_modules/ajv");
    const fastDeepEqual = path.dirname(
      createRequire(path.join(await realpath(ajv), "package.json")).resolve("fast-deep-equal/package.json"),
    );
    for (const folder of [
      path.join(root, "../viewer/node_modules/three"),
      path.join(root, "node_modules/fflate"),
      ajv,
      fastDeepEqual,
    ]) {
      const notice = (await readFile(path.join(folder, "LICENSE"), "utf8")).trim();
      expect(notice).toContain("Permission is hereby granted");
      expect(banner).toContain(notice);
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("the bundle is the one three.js of ui/viewer: the package declares none of its own", async () => {
  const manifest = JSON.parse(await readFile(path.join(root, "package.json"), "utf8")) as Record<string, unknown>;
  for (const field of ["dependencies", "devDependencies"]) {
    expect(Object.keys((manifest[field] ?? {}) as object)).not.toContain("three");
  }
});
