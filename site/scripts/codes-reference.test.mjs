// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The finding codes page (codes-reference.mjs): a code used but not registered fails the build, and the page
// lists each registered code with its meaning.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

import { assertRegistered, renderPage } from "./codes-reference.mjs";

const script = fileURLToPath(new URL("./codes-reference.mjs", import.meta.url));

// Run the generator on a folder of Python source and a page path in a folder of its own, and return the process
// and the page path.
function generate(source) {
  const folder = mkdtempSync(join(tmpdir(), "codes-reference-"));
  const sourceFolder = join(folder, "source");
  const page = join(folder, "codes.md");
  mkdirSync(sourceFolder);
  writeFileSync(join(sourceFolder, "emitter.py"), source);
  const env = { ...process.env, CODES_REFERENCE_SOURCE: sourceFolder, CODES_REFERENCE_PAGE: page };
  const run = spawnSync(process.execPath, [script], { env, encoding: "utf8", timeout: 120_000 });
  return { run, page, folder };
}

const registered = {
  codes: {
    "decision.duplicate": "two decision files have the same id",
    "migrate.cleanup_failed": "the migration is done, but a file | it replaced couldn't be removed",
    "decision.file_name": "a decision file isn't named DR-###-<slug>.md",
    "flow.load.not_yaml": "the file can't be read as YAML",
  },
  unregistered: [],
  computed: [],
};

test("a report with no unregistered code passes", () => {
  assert.doesNotThrow(() => assertRegistered(registered));
});

test("a code used but not registered fails the build, and the error names it", () => {
  const report = { ...registered, unregistered: ["decision.no_such_code", "migrate.undo_skipped"] };
  assert.throws(
    () => assertRegistered(report),
    (error) =>
      error.message.includes("  decision.no_such_code\n  migrate.undo_skipped\n") &&
      error.message.includes("packages/benchhand-core/src/benchhand_core/codes.py"),
  );
});

test("a computed code position fails the build, and the error names its file and line", () => {
  const report = { ...registered, computed: ["flow/files.py:55", "storage/seal.py:293"] };
  assert.throws(
    () => assertRegistered(report),
    (error) =>
      error.message.includes("  flow/files.py:55\n  storage/seal.py:293\n") &&
      error.message.includes("Write the code as a literal"),
  );
});

test("an unregistered code and a computed position are both named in one error", () => {
  const report = { ...registered, unregistered: ["migrate.undo_skipped"], computed: ["emitter.py:4"] };
  assert.throws(
    () => assertRegistered(report),
    (error) => error.message.includes("  migrate.undo_skipped\n") && error.message.includes("  emitter.py:4\n"),
  );
});

test("the generator exits non-zero for a code missing from the registry, and writes no page", () => {
  const { run, page, folder } = generate('def f(path):\n    return error("migrate.undo_skipped", path, "m")\n');
  try {
    assert.notEqual(run.status, 0);
    assert.ok(run.stderr.includes("migrate.undo_skipped"), run.stderr);
    assert.equal(existsSync(page), false);
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});

test("the generator exits non-zero for a computed code, and writes no page", () => {
  const { run, page, folder } = generate('def f(op, path):\n    return error(f"migrate.{op}_skipped", path, "m")\n');
  try {
    assert.notEqual(run.status, 0);
    assert.ok(run.stderr.includes("emitter.py:2"), run.stderr);
    assert.equal(existsSync(page), false);
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});

test("the generator writes the page when every emitted code is registered", () => {
  const { run, page, folder } = generate('def f(path):\n    return error("decision.duplicate", path, "m")\n');
  try {
    assert.equal(run.status, 0, run.stderr);
    assert.equal(existsSync(page), true);
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});

test("the page has a section for each family, and a row for each code with its meaning", () => {
  const page = renderPage(registered);
  assert.ok(page.startsWith("---\ntitle: Finding codes\n"));
  assert.ok(page.includes("editUrl: false"));
  assert.ok(page.includes("## `decision`\n\n| Code | Meaning |\n| --- | --- |\n| `decision.duplicate` | two decision files have the same id |\n"));
  assert.ok(page.includes("| `flow.load.not_yaml` | the file can't be read as YAML |"));
  assert.ok(page.indexOf("## `decision`") < page.indexOf("## `flow`") && page.indexOf("## `flow`") < page.indexOf("## `migrate`"));
});

test("a pipe in a meaning doesn't break its table row", () => {
  const page = renderPage(registered);
  assert.ok(page.includes("| `migrate.cleanup_failed` | the migration is done, but a file \\| it replaced couldn't be removed |"));
});

test("a name in angle brackets in a meaning is escaped, so it isn't read as an HTML tag", () => {
  const page = renderPage(registered);
  assert.ok(page.includes("| `decision.file_name` | a decision file isn't named DR-###-\\<slug>.md |"));
});
