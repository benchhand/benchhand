// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Opens a viewer page in Chrome with no network and reports what happened, as JSON on stdout: every request the
// page made, its errors, its parts, and the drawing after a part is switched off with a click and on again. A page
// with assembly steps is then stepped from 0 to its last step through its slider, and each step's visible
// occurrences and label are reported.
// packages/benchhand-core/tests/viewer drives it; Chrome comes from PUPPETEER_EXECUTABLE_PATH.
//
// With --guide it opens a build guide, report/assembly.html, instead: a static page with no script, reported as every
// request, its errors, and each step section's id, heading, fields and instructions as the browser lays them out.
//
// Usage: node probe.mjs <file-url> [--guide]

import { createHash } from "node:crypto";

import puppeteer from "puppeteer-core";

const url = process.argv[2];
const guide = process.argv[3] === "--guide";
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
/** The guide's step sections as the browser lays them out. */
async function readGuide(page, requests, errors) {
  const sections = await page.$$eval("section", (nodes) =>
    nodes.map((node) => ({
      id: node.id,
      heading: node.querySelector("h2")?.textContent,
      fields: [...node.querySelectorAll("dt")].map((term) => [term.textContent, term.nextElementSibling?.textContent]),
      instructions: [...node.querySelectorAll("li")].map((item) => item.textContent),
    })),
  );
  return { requests, errors, title: await page.title(), sections };
}

/** Each step of the step control, 0 to the last, set through its slider as a reader drags it. */
async function readSteps(page) {
  const steps = [];
  const last = await page.$eval("#step", (node) => (node.closest("[hidden]") === null ? Number(node.max) : -1));
  for (let count = 0; count <= last; count += 1) {
    await page.$eval(
      "#step",
      (node, value) => {
        node.value = String(value);
        node.dispatchEvent(new Event("input", { bubbles: true }));
      },
      count,
    );
    steps.push(
      await page.evaluate(() => ({
        label: document.getElementById("step-label").textContent,
        visible: window.benchhandViewer
          .parts()
          .filter((part) => part.visible)
          .map((part) => part.occurrence),
        boxes: [...document.querySelectorAll("#parts input")].map((box) => box.checked),
      })),
    );
  }
  return steps;
}

async function readViewer(page, requests, errors) {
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
  const steps = await readSteps(page);
  return { requests, errors, status, first, hidden, shown, steps };
}

try {
  const page = await browser.newPage();
  await page.setViewport({ width: 900, height: 600 });
  const requests = [];
  const errors = [];
  page.on("request", (request) => requests.push(request.url().split(":")[0]));
  page.on("pageerror", (error) => errors.push(String(error)));
  page.on("console", (message) => message.type() === "error" && errors.push(message.text()));
  await page.goto(url, { waitUntil: "load" });
  const read = guide ? readGuide : readViewer;
  console.log(JSON.stringify(await read(page, requests, errors)));
} finally {
  await browser.close();
}
