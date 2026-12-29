// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { defineConfig } from "vitest/config";

// The unit tests of the page's logic that needs no browser: the adapter's checks, the status mapping, the record's
// derived facts and the origin rule. The browser tests (Playwright) are tests/*.spec.ts.
export default defineConfig({
  test: {
    include: ["tests/unit/**/*.test.ts"],
    environment: "node",
  },
});
