// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Opens a viewer page in Chrome with no network and reports what happened, as JSON on stdout: every request the
// page made, its errors, its parts, and the drawing after a part is switched off with a click and on again.
// packages/benchhand-core/tests/viewer drives it; Chrome comes from PUPPETEER_EXECUTABLE_PATH.
//
// Usage: node probe.mjs <file-url>

import { createHash } from "node:crypto";

import puppeteer from "puppeteer-core";

const url = process.argv[2];
const browser = await puppeteer.launch({
  executablePath: process.env.PUPPETEER_EXECUTABLE_PATH,
  headless: true,
  args: [
    "--no-sandbox",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
    "--ignore-gpu-blocklist",
    "--host-resolver-rules=MAP * ~NOTFOUND",
  ],
});
try {
  const page = await browser.newPage();
  await page.setViewport({ width: 900, height: 600 });
  const requests = [];
  const errors = [];
  page.on("request", (request) => requests.push(request.url().split(":")[0]));
  page.on("pageerror", (error) => errors.push(String(error)));
  page.on("console", (message) => message.type() === "error" && errors.push(message.text()));
  await page.goto(url, { waitUntil: "load" });
  await page.waitForFunction(() => window.benchhandViewer !== undefined, { timeout: 20000 });
  const state = () =>
    page.evaluate(() => ({
      parts: window.benchhandViewer.parts(),
      boxes: [...document.querySelectorAll("#parts input")].map((box) => box.checked),
      drawing: window.benchhandViewer.canvas(),
    }));
  const digest = (snapshot) => ({ ...snapshot, drawing: createHash("sha256").update(snapshot.drawing).digest("hex") });
  const first = digest(await state());
  await page.click("#parts li:first-child input");
  const hidden = digest(await state());
  await page.click("#parts li:first-child input");
  const shown = digest(await state());
  const status = await page.$eval("#status", (node) => node.textContent);
  console.log(JSON.stringify({ requests, errors, status, first, hidden, shown }));
} finally {
  await browser.close();
}
