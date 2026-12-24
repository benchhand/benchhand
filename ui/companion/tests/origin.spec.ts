// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Record URLs stay on the page's origin (src/url.ts and the page's CSP): a file link, a concept image, a model and
// the Download all fetches never reach another origin, a non-HTTP(S) file URL gets no link, and a same-origin file
// that redirects elsewhere fails the zip instead of being followed.

import { expect, type Page, test } from "@playwright/test";
import { ELSEWHERE, fixture, type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite();
});
test.afterAll(async () => {
  await site.close();
});

/** Every request and navigation the page makes to another origin. The other origin answers, so an unguarded page
 * would get its bytes; the assertion is that none is asked for. */
async function watchForeign(page: Page): Promise<string[]> {
  const foreign: string[] = [];
  const own = new URL(site.url).origin;
  page.on("request", (r) => {
    if (new URL(r.url()).origin !== own && !r.url().startsWith("data:") && !r.url().startsWith("blob:")) {
      foreign.push(`request ${r.url()}`);
    }
  });
  page.on("framenavigated", (f) => {
    if (new URL(f.url()).origin !== own) foreign.push(`navigation ${f.url()}`);
  });
  page.context().on("page", (p) => foreign.push(`popup ${p.url()}`));
  await page.route(`${ELSEWHERE}/**`, (r) =>
    r.fulfill({ status: 200, headers: { "access-control-allow-origin": "*" }, body: "elsewhere" }),
  );
  return foreign;
}

/** Serve `body` at `api/<name>.json` in place of the fixture. */
async function serveBody(page: Page, name: string, body: unknown): Promise<void> {
  await page.route(`${site.url}api/${name}.json`, (r) => r.fulfill({ json: body }));
}

const CAD_RESULT = {
  id: "v6/cad-result.json",
  name: "cad-result.json",
  kind: "report",
  format: "JSON",
  size: 61,
  url: "data/files/cad-result.json",
};

test("a file on another origin or with no HTTP(S) URL gets no row and no link", async ({ page }) => {
  const foreign = await watchForeign(page);
  await serveBody(page, "files/v6", {
    version: "v6",
    files: [
      { id: "v6/far.stl", name: "far.stl", kind: "model", format: "STL", size: 10, url: `${ELSEWHERE}/far.stl` },
      { id: "v6/script.json", name: "script.json", kind: "report", format: "JSON", size: 10, url: "javascript:1" },
      { id: "v6/inline.md", name: "inline.md", kind: "guide", format: "MD", size: 10, url: "data:text/plain,hi" },
      CAD_RESULT,
    ],
  });

  await page.goto(site.url);
  await page.getByRole("tab", { name: "Files" }).click();
  await expect(page.locator("#panel-body li.file .file-name")).toHaveText(["cad-result.json"]);
  const hrefs = await page
    .locator("#panel-body a[href]")
    .evaluateAll((links) => links.map((a) => new URL(a.getAttribute("href") ?? "", location.href).origin));
  expect(hrefs).toEqual([new URL(site.url).origin]);

  // Download all packs the one served file; nothing else is asked for.
  await page.getByRole("button", { name: "Download all" }).click();
  await expect(page.locator("#pack-status")).toContainText("saved");
  expect(foreign).toEqual([]);
});

test("a same-origin file that redirects to another origin fails the zip, and the redirect is not followed", async ({
  page,
}) => {
  const foreign = await watchForeign(page);
  await serveBody(page, "files/v6", {
    version: "v6",
    files: [
      { id: "v6/moved.stl", name: "moved.stl", kind: "model", format: "STL", size: 10, url: "data/files/moved.stl" },
      CAD_RESULT,
    ],
  });
  await page.route(`${site.url}data/files/moved.stl`, (r) =>
    r.fulfill({ status: 302, headers: { location: `${ELSEWHERE}/moved.stl` } }),
  );

  await page.goto(site.url);
  await page.getByRole("tab", { name: "Files" }).click();
  await page.getByRole("button", { name: "Download all" }).click();
  await expect(page.locator("#pack-status")).toContainText("moved.stl didn't download");
  expect(foreign).toEqual([]);
});

test("concept images on another origin are not drawn and never fetched", async ({ page }) => {
  const foreign = await watchForeign(page);
  const concepts = (await fixture("concepts")) as { images: string[] };
  await serveBody(page, "concepts", {
    ...concepts,
    images: concepts.images.map((im) => `${ELSEWHERE}/${im.split("/").at(-1)}`),
  });

  await page.goto(`${site.url}#/design`);
  await expect(page.locator("#page .designs")).toBeVisible();
  await expect(page.locator("#page img")).toHaveCount(0);
  expect(foreign).toEqual([]);
});

test("a model on another origin fails to load without a request to it", async ({ page }) => {
  const foreign = await watchForeign(page);
  const versions = (await fixture("versions")) as { versions: { label: string; glb: string | null }[] };
  await serveBody(page, "versions", {
    ...versions,
    versions: versions.versions.map((v) => (v.label === "v6" ? { ...v, glb: `${ELSEWHERE}/v6.glb` } : v)),
  });

  await page.goto(site.url);
  await expect(page.locator("#views .state-error")).toContainText("The v6 model didn't load");
  expect(foreign).toEqual([]);
});

test("the page's CSP refuses a fetch to another origin whatever code makes it", async ({ page }) => {
  const foreign = await watchForeign(page);
  await page.goto(site.url);
  await expect(page.locator(".project")).toHaveText("demo-latch");

  const outcome = await page.evaluate(
    (url) =>
      fetch(url).then(
        () => "fetched",
        () => "refused",
      ),
    `${ELSEWHERE}/probe`,
  );
  expect(outcome).toBe("refused");
  expect(foreign).toEqual([]);
});
