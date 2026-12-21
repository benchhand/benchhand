// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Each schema's $id must map to a file the built site serves, with the schema's own bytes: the public
// schemas, the public tool schemas and the internal tool registry's (spec 016, FR-060).
// The $ids stay at https://benchhand.github.io/benchhand/contracts/ (owner decision, 2026-11-27) and the
// site serves each schema at /contracts/<name> relative to its root, so the path below the $id prefix is
// the path below dist/contracts/. Run after `pnpm build`.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { base, repoRoot, schemaIdPrefix, schemaSources, site } from "../site-url.mjs";

const contractsPackage = path.join(repoRoot, "packages/benchhand-contracts/src");
const dist = fileURLToPath(new URL("../dist", import.meta.url));

const schemaFilesUnder = (dir) =>
  readdirSync(dir, { recursive: true })
    .filter((file) => file.endsWith(".schema.json"))
    .map((file) => path.join(dir, file));

const schemaFiles = schemaSources.flatMap((dir) => schemaFilesUnder(path.join(repoRoot, dir)));

test("there are schemas to check", () => {
  assert.ok(schemaFiles.length > 0, `no *.schema.json under ${schemaSources.join(", ")}`);
});

test("every schema file of the contracts package is in a served folder", () => {
  assert.deepEqual(schemaFilesUnder(contractsPackage).filter((file) => !schemaFiles.includes(file)), []);
});

test("the internal tool registry's schemas are among those checked", () => {
  const internal = schemaFiles.filter((file) => file.endsWith("kernel.build_assemble.input.schema.json"));
  assert.equal(internal.length, 1);
  assert.equal(
    JSON.parse(readFileSync(internal[0], "utf8")).$id,
    `${schemaIdPrefix}tools/kernel.build_assemble.input.schema.json`,
  );
});

// The path of a schema below the site root: the $id with its prefix removed, under contracts/.
export function servedPath($id) {
  assert.ok($id.startsWith(schemaIdPrefix), `$id ${$id} is outside ${schemaIdPrefix}`);
  return `contracts/${$id.slice(schemaIdPrefix.length)}`;
}

test("the $id mapping puts a schema at /contracts/ below the site root", () => {
  assert.equal(servedPath(`${schemaIdPrefix}record/part.schema.json`), "contracts/record/part.schema.json");
  assert.throws(() => servedPath("https://example.org/contracts/record/part.schema.json"), /outside/);
});

for (const file of schemaFiles) {
  const source = readFileSync(file);
  const { $id } = JSON.parse(source.toString("utf8"));

  test(`${$id} is served at ${site}${base}${servedPath($id)}`, () => {
    const served = path.join(dist, ...servedPath($id).split("/"));
    assert.deepEqual(readFileSync(served), source, `${served} differs from ${file}`);
  });
}
