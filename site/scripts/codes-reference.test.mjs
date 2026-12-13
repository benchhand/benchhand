// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The finding codes page (codes-reference.mjs): a code used but not registered fails the build, and the page
// lists each registered code with its meaning.
import assert from "node:assert/strict";
import { test } from "node:test";

import { assertRegistered, renderPage } from "./codes-reference.mjs";

const registered = {
  codes: {
    "decision.duplicate": "two decision files have the same id",
    "migrate.cleanup_failed": "the migration is done, but a file | it replaced couldn't be removed",
    "decision.file_name": "a decision file isn't named DR-###-<slug>.md",
    "flow.load.not_yaml": "the file can't be read as YAML",
  },
  unregistered: [],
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
