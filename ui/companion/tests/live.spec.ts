// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The live stream (`GET /api/events`): the band says Live only while it is open, a build in progress shows as a step,
// a build the server attaches moves the view when Follow latest is on and is offered when it is off, and a message the
// page can't read makes it read the record again.

import { readFile } from "node:fs/promises";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { fixture, root, type Site, startSite } from "./site";

let site: Site;
test.beforeEach(async () => {
  site = await startSite();
});
test.afterEach(async () => {
  await site.close();
});

/** Make the record hold a seventh version with a kept build, as the server's routes would give it. */
async function addVersion(): Promise<void> {
  const versions = (await fixture("versions")) as { versions: Record<string, unknown>[]; previous: string };
  const last = versions.versions.at(-1) ?? {};
  const seventh = {
    ...last,
    version: "0.7.0",
    tag: "v0.7.0",
    previous: "0.6.0",
    message: "Version 0.7.0 of the latch",
    summary: "Version 0.7.0 of the latch",
  };
  site.override("versions", { body: JSON.stringify({ versions: [...versions.versions, seventh], previous: "0.7.0" }) });
  site.override("model/0.7.0", {
    headers: { "content-type": "model/gltf-binary" },
    body: await readFile(path.join(root, "fixtures/data/glb/0.6.0.glb")),
  });
  const checks = (await fixture("checks/0.6.0")) as Record<string, unknown>;
  site.override("checks/0.7.0", { body: JSON.stringify({ ...checks, version: "0.7.0" }) });
  const parts = (await fixture("parts/index@0.6.0")) as Record<string, unknown>;
  site.override("parts/index?version=0.7.0", { body: JSON.stringify({ ...parts, version: "0.7.0" }) });
  const compare = (await fixture("diff/0.4.0-0.6.0")) as { a: unknown; b: Record<string, unknown> };
  site.override("diff/0.6.0-0.7.0", {
    body: JSON.stringify({ ...compare, a: compare.b, b: { ...compare.b, version: "0.7.0" }, parts: [] }),
  });
}

test("the band says Live while the stream is open and shows a build in progress", async ({ page }) => {
  await page.goto(site.url);
  await expect(page.locator(".live")).toContainText("Live");
  await expect.poll(() => site.streams()).toBe(1);

  site.emit({ type: "build.started", version: "0.7.0", job: "job-1" });
  await expect(page.locator(".live-build")).toHaveText("Building 0.7.0");
  await expect(page.locator(".step.is-pending")).toHaveCount(1);

  site.emit({ type: "build.failed", version: "0.7.0", job: "job-1", reason: "build.kernel_stopped" });
  await expect(page.locator(".live-build")).toHaveCount(0);
  await expect(page.locator("#announce")).toHaveText("The build of 0.7.0 failed: build.kernel_stopped");
});

test("a build the server attaches moves the view when Follow latest is on", async ({ page }) => {
  await page.goto(site.url);
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "0.6.0");
  await expect.poll(() => site.streams()).toBe(1);
  await addVersion();
  site.emit({ type: "build.attached", version: "0.7.0", build_commit: "7".repeat(40) });
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "0.7.0");
  await expect(page.locator("#viewer-title .v")).toHaveText("0.7.0");
});

test("with Follow latest off, an attached build is offered and the view stays", async ({ page }) => {
  await page.goto(site.url);
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "0.6.0");
  await expect.poll(() => site.streams()).toBe(1);
  await page.locator('[data-key="follow"]').click();
  await addVersion();
  site.emit({ type: "build.attached", version: "0.7.0", build_commit: "7".repeat(40) });
  const ready = page.locator('[data-key="ready"]');
  await expect(ready).toHaveText("0.7.0 ready");
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "0.6.0");
  await ready.click();
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "0.7.0");
});

test("a resync that shows an offered build is gone withdraws the offer and its model marker", async ({ page }) => {
  await page.goto(site.url);
  await expect.poll(() => site.streams()).toBe(1);
  await page.locator('[data-key="follow"]').click();
  await addVersion();
  site.emit({ type: "build.attached", version: "0.7.0", build_commit: "7".repeat(40) });
  await expect(page.locator('[data-key="ready"]')).toHaveText("0.7.0 ready");
  await expect(page.locator('.step[data-v="0.7.0"]')).toHaveClass(/has-model\b/);
  // The server now says 0.7.0 has no kept build.
  const versions = (await fixture("versions")) as { versions: Record<string, unknown>[] };
  const last = versions.versions.at(-1) ?? {};
  site.override("versions", {
    body: JSON.stringify({
      versions: [...versions.versions, { ...last, version: "0.7.0", previous: "0.6.0", build: null }],
      previous: "0.7.0",
    }),
  });
  site.emit({ type: "resync" });
  await expect(page.locator('[data-key="ready"]')).toHaveCount(0);
  await expect(page.locator('.step[data-v="0.7.0"]')).not.toHaveClass(/has-model\b/);
  await expect(page.locator('.step[aria-checked="true"]')).toHaveAttribute("data-v", "0.6.0");
});

test("a refresh whose body breaks its contract says it didn't load, drops the old tally and reads again on the next event", async ({
  page,
}) => {
  // 0.6.0 starts with a build whose checks all passed.
  const fixed = (await fixture("versions")) as { versions: Record<string, unknown>[] };
  const withBuild = (counts: Record<string, number>, keepTagObject: boolean): string =>
    JSON.stringify({
      ...fixed,
      versions: fixed.versions.map((v) => {
        if (v.version !== "0.6.0") return v;
        const { tag_object, ...rest } = v;
        return { ...(keepTagObject ? { ...rest, tag_object } : rest), build: { build_commit: "6".repeat(40), counts } };
      }),
    });
  const pass = { pass: 3, fail: 0, warn: 0, unknown: 0, not_applicable: 0 };
  const fail = { pass: 0, fail: 1, warn: 0, unknown: 0, not_applicable: 0 };
  site.override("versions", { body: withBuild(pass, true) });
  await page.goto(site.url);
  await expect.poll(() => site.streams()).toBe(1);
  const step = page.locator('.step[data-v="0.6.0"]');
  await expect(step).toHaveClass(/result-pass\b/);
  await expect(page.locator(".live")).toContainText("Live");

  // The server now answers with a failed build on 0.6.0 whose row lacks `tag_object`, which the contract requires.
  site.override("versions", { body: withBuild(fail, false) });
  site.emit({ type: "resync" });
  await expect(page.locator(".state-error")).toContainText("The record didn't load");
  await expect(step).not.toHaveClass(/result-pass\b/);
  await expect(step).not.toHaveAttribute("aria-label", /passed/);
  await expect(page.locator(".live")).not.toContainText(/\bLive\b/);

  // The next event reads again, and the page shows the failed build.
  site.override("versions", { body: withBuild(fail, true) });
  site.emit({ type: "resync" });
  await expect(page.locator(".state-error")).toHaveCount(0);
  await expect(step).toHaveClass(/result-fail\b/);
  await expect(page.locator(".live")).toContainText("Live");
});

test("a message the page can't read makes it read the record again", async ({ page }) => {
  await page.goto(site.url);
  await expect.poll(() => site.streams()).toBe(1);
  const reads = () => site.requests.filter((r) => r === "/api/versions").length;
  const before = reads();
  site.emit({ type: "build.started" });
  await expect.poll(reads).toBeGreaterThan(before);
});

test("a stream the server refuses says Not connected, and the page still shows the record", async ({ page }) => {
  site.refuseStreams();
  await page.goto(site.url);
  await expect(page.locator(".live")).toContainText("Not connected");
  await expect(page.locator(".step")).toHaveCount(6);
});
