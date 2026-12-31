// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { defineConfig } from "@playwright/test";

// One headless Chromium at the desktop width the page is designed at (design-v8.8 §M6.2). The tests build the page
// themselves and serve it from a scratch directory with a stand-in for `serve` (tests/site.ts), so there is no web
// server to start here.
export default defineConfig({
  testDir: "tests",
  testMatch: "**/*.spec.ts",
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    browserName: "chromium",
    viewport: { width: 1440, height: 900 },
    launchOptions: { args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] },
  },
});
