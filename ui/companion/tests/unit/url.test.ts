// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchRecord, isLocalUrl, RecordFetchError, recordUrl } from "../../src/url";

beforeEach(() => {
  vi.stubGlobal("location", new URL("http://127.0.0.1:4100/"));
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe("recordUrl", () => {
  it("resolves a relative URL and an absolute one on the page's own origin", () => {
    expect(recordUrl("api/versions")).toBe("http://127.0.0.1:4100/api/versions");
    expect(recordUrl("http://127.0.0.1:4100/api/flow")).toBe("http://127.0.0.1:4100/api/flow");
  });

  it.each([
    ["another host", "http://elsewhere.test/api/flow"],
    ["another port", "http://127.0.0.1:4101/api/flow"],
    ["another scheme", "https://127.0.0.1:4100/api/flow"],
    ["a protocol-relative URL", "//elsewhere.test/api/flow"],
    ["a file URL", "file:///etc/passwd"],
    ["a javascript URL", "javascript:alert(1)"],
    ["an empty string", ""],
  ])("refuses %s", (_name, raw) => {
    expect(recordUrl(raw)).toBeNull();
  });

  it("refuses what is not a string", () => {
    for (const raw of [undefined, null, 4, {}]) expect(recordUrl(raw)).toBeNull();
  });
});

describe("isLocalUrl", () => {
  it("holds for the bytes the page made itself and nothing else", () => {
    expect(isLocalUrl("blob:http://127.0.0.1:4100/1")).toBe(true);
    expect(isLocalUrl("data:image/png;base64,AA==")).toBe(true);
    expect(isLocalUrl("http://127.0.0.1:4100/x")).toBe(false);
  });
});

describe("fetchRecord", () => {
  it("refuses a URL off the origin without asking for it", async () => {
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    await expect(fetchRecord("http://elsewhere.test/x", 1024)).rejects.toBeInstanceOf(RecordFetchError);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("asks without following a redirect, and refuses a body over its cap", async () => {
    const fetcher = vi.fn(async () => new Response("0123456789", { status: 200 }));
    vi.stubGlobal("fetch", fetcher);
    await expect(fetchRecord("api/x", 4)).rejects.toThrow("over the 4 byte limit");
    expect(fetcher).toHaveBeenCalledWith("http://127.0.0.1:4100/api/x", {
      redirect: "error",
      credentials: "same-origin",
    });
  });

  it("names a refusal of the server", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("no", { status: 404 })),
    );
    await expect(fetchRecord("api/x", 1024)).rejects.toThrow("the record server returned 404");
  });
});
