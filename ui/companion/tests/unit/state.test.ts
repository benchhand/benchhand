// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { describe, expect, it, vi } from "vitest";

// state.ts reads the hash and the stored choices as it loads.
vi.stubGlobal("location", new URL("http://127.0.0.1:4100/"));
vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined });

const { readCompare } = await import("../../src/state");

describe("readCompare: the view the query asks for", () => {
  it("reads the version, the compare, the mode and the tab", () => {
    expect(readCompare("?version=0.2.0&compare=0.1.0&mode=overlay&tab=checks")).toEqual({
      version: "0.2.0",
      base: "0.1.0",
      mode: "overlay",
      tab: "checks",
    });
  });

  it("reads compare=none as no comparison", () => {
    expect(readCompare("?compare=none")).toEqual({ noCompare: true });
  });

  it("leaves out a mode or a tab the page doesn't have, and an empty value, rather than guess", () => {
    expect(readCompare("?mode=sideways&tab=nowhere&version=&compare=")).toEqual({});
    expect(readCompare("")).toEqual({});
  });

  it("takes the first of a repeated name, as the browser does", () => {
    expect(readCompare("?mode=side&mode=overlay")).toEqual({ mode: "side" });
  });
});
