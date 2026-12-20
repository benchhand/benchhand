// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// What counts as public in the Python API pages (publicNames in python-api.mjs).
import assert from "node:assert/strict";
import path from "node:path";
import { test } from "node:test";

import { repoRoot } from "../site-url.mjs";

import { publicNames, renderAttribute } from "./python-api.mjs";

test("a module with __all__ is public by __all__, including names imported from elsewhere", () => {
  const module = {
    exports: ["validate", "Finding"],
    members: { validate: { kind: "function" }, Finding: { kind: "alias" }, helper: { kind: "function" } },
  };
  assert.deepEqual(publicNames(module), ["validate", "Finding"]);
});

test("a module without __all__ is public by name: a function or class, no leading underscore, defined here", () => {
  const module = {
    exports: null,
    members: {
      run: { kind: "function" },
      Runner: { kind: "class" },
      LIMIT: { kind: "attribute" },
      _private: { kind: "function" },
      __version__: { kind: "attribute" },
      imported: { kind: "alias" },
      submodule: { kind: "module" },
    },
  };
  assert.deepEqual(publicNames(module), ["run", "Runner"]);
});

test("an empty module has no public names", () => {
  assert.deepEqual(publicNames({ exports: null }), []);
});

test("a public constant renders as its assignment, with its docstring and source", () => {
  const module = { filepath: path.join(repoRoot, "pkg/src/pkg/provider.py") };
  const node = { kind: "attribute", value: "1.0", docstring: { value: "How long the exit waits." }, lineno: 72, endlineno: 72 };
  const lines = renderAttribute("AT_EXIT_SECONDS", node, module);
  assert.deepEqual(lines.slice(0, 5), ["## `AT_EXIT_SECONDS`", "", "```python", "AT_EXIT_SECONDS = 1.0", "```"]);
  assert.ok(lines.includes("How long the exit waits."));
  assert.match(lines.at(-2), /pkg\/src\/pkg\/provider\.py#L72-L72\)$/);
});
