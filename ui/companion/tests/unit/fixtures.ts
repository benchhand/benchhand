// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const base = path.join(path.dirname(fileURLToPath(import.meta.url)), "../../fixtures");

/** The fixture body of a route of the latch, or of the lamp, as JSON: a fresh copy each time, so a test may change
 * it. */
export function fixture(name: string, project: "latch" | "lamp" = "latch"): unknown {
  const folder = path.join(project === "lamp" ? path.join(base, "lamp") : base, "api");
  return JSON.parse(readFileSync(path.join(folder, `${name}.json`), "utf8"));
}
