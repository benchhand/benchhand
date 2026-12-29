// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const folder = path.join(path.dirname(fileURLToPath(import.meta.url)), "../../fixtures/api");

/** The fixture body of a route, as JSON: a fresh copy each time, so a test may change it. */
export function fixture(name: string): unknown {
  return JSON.parse(readFileSync(path.join(folder, `${name}.json`), "utf8"));
}
