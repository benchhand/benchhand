// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { defineConfig } from "vitest/config";
import { validatorsVite } from "./scripts/validators.mjs";

// The unit tests of the page's logic that needs no browser: the adapter's checks (against the generated validators),
// the status mapping, the record's derived facts and the origin rule. The browser tests (Playwright) are tests/*.spec.ts.
export default defineConfig({
  plugins: [validatorsVite],
  test: {
    include: ["tests/unit/**/*.test.ts"],
    environment: "node",
    // The generated validators read Ajv's runtime helpers as Node does: `import f from "ajv/dist/runtime/ucs2length.js"`
    // is the CommonJS module.exports, whose `.default` is the function. Vitest's default unwraps `.default` itself.
    deps: { interopDefault: false },
  },
});
