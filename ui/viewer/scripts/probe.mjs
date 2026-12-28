// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Opens a viewer page in Chrome with no network and reports what happened, as JSON on stdout: every request the
// page made, its errors, its parts, and the drawing after a part is switched off with a click and on again. The
// part view (the part selector, `#part=<PN>` in the url and the part's check rows) is read as the page opens, then
// each role is isolated with its "Only" button, and "Show all" puts the page back. A page opened with a part in its
// url is then put back in that part's view before each of these, in turn, and read after it: the first occurrence's
// switch, each role's "Only" button, and "Show all". A page
// with assembly steps is then stepped from 0 to its last step through its slider, and each step's visible
// occurrences and label are reported. Last, the joint sliders are listed, and with --pose each pose of the plan is
// set through them, as a reader drags them, and the value each joint takes and where each point named lands in the
// glTF world are reported.
// packages/benchhand-core/tests/viewer drives it; Chrome comes from PUPPETEER_EXECUTABLE_PATH.
//
// With --guide it opens a build guide, report/assembly.html, instead: a static page with no script, reported as every
// request, its errors, and each step section's id, heading, fields and instructions as the browser lays them out.
//
// Usage: node probe.mjs <file-url> [--guide | --pose <plan-json>], where the plan is
// [{"values": {"<joint>": <value>}, "points": [["<occurrence>", [x, y, z]]]}], each point in mm of its occurrence.

import { createHash } from "node:crypto";

import puppeteer from "puppeteer-core";

const url = process.argv[2];
const guide = process.argv[3] === "--guide";
const plan = process.argv[3] === "--pose" ? JSON.parse(process.argv[4]) : [];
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

/** The joint sliders, and each pose of `plan` set through them: the values the joints take and where the points land. */
async function readJoints(page) {
  const sliders = await page.$$eval("#joint-list input[data-joint]", (nodes) =>
    nodes.map((node) => [node.dataset.joint, Number(node.min), Number(node.max), Number(node.value)]),
  );
  const posed = [];
  for (const { values, points } of plan) {
    for (const [joint, value] of Object.entries(values)) {
      await page.$eval(
        `#joint-list input[data-joint="${joint}"]`,
        (node, to) => {
          node.value = String(to);
          node.dispatchEvent(new Event("input", { bubbles: true }));
        },
        value,
      );
    }
    posed.push(
      await page.evaluate(
        (asked) => ({
          joints: window.benchhandViewer.joints(),
          points: asked.map(([occurrence, point]) => window.benchhandViewer.locate(occurrence, point)),
        }),
        points,
      ),
    );
  }
  const status = await page.$eval("#joints-status", (node) => node.textContent);
  return { sliders, posed, status };
}

/** The part view as the page opens: the selector, the part it holds alone and the rows of its check table. */
async function readPartView(page) {
  return page.evaluate(() => ({
    selected: document.getElementById("part-select").value,
    options: [...document.getElementById("part-select").options].map((option) => option.value),
    panelHidden: document.getElementById("part-checks").hidden,
    status: document.getElementById("part-checks-status").textContent,
    where: document.getElementById("part-where")?.textContent ?? null,
    rows: [...document.querySelectorAll("#part-checks-table tbody tr")].map((row) =>
      [...row.children].map((cell) => cell.textContent),
    ),
  }));
}

/** The part numbers of what shows, and the role switches, after each role's "Only" button is clicked in turn. */
async function readRoles(page) {
  const roles = await page.$$eval("#roles [data-isolate]", (nodes) => nodes.map((node) => node.dataset.isolate));
  const isolated = {};
  for (const role of roles) {
    await page.click(`#roles [data-isolate="${role}"]`);
    isolated[role] = await page.evaluate(() => ({
      shown: window.benchhandViewer
        .parts()
        .filter((part) => part.visible)
        .map((part) => part.pn),
      switches: [...document.querySelectorAll("#roles input")].map((box) => [box.dataset.role, box.checked]),
    }));
  }
  await page.click("#roles button:not([data-isolate])");
  return { roles, isolated };
}

/** What the page says and shows: the url's fragment, the selector, the check panel, what shows and the switches. */
function readShown(page) {
  return page.evaluate(() => ({
    hash: location.hash,
    selected: document.getElementById("part-select").value,
    panelHidden: document.getElementById("part-checks").hidden,
    shown: window.benchhandViewer
      .parts()
      .filter((part) => part.visible)
      .map((part) => part.pn),
    switches: [...document.querySelectorAll("#roles input")].map((box) => [box.dataset.role, box.checked]),
  }));
}

/** Each control a reader uses from the part view of `pn`, the page put back in that view through its url first. */
async function readFromPart(page, pn) {
  const open = () =>
    page.evaluate(
      (hash) =>
        new Promise((resolve) => {
          // A fragment the page kept is cleared first, so setting it again is a change the page hears.
          const go = () => {
            window.addEventListener("hashchange", () => resolve(), { once: true });
            location.hash = hash;
          };
          if (location.hash !== hash) go();
          else {
            window.addEventListener("hashchange", go, { once: true });
            location.hash = "";
          }
        }),
      `#part=${pn}`,
    );
  const after = async (selector) => {
    await open();
    await page.click(selector);
    return readShown(page);
  };
  const own = await after("#parts li:first-child input");
  const roles = await page.$$eval("#roles [data-isolate]", (nodes) => nodes.map((node) => node.dataset.isolate));
  const only = {};
  for (const role of roles) only[role] = await after(`#roles [data-isolate="${role}"]`);
  await open();
  const opened = await readShown(page);
  await page.click("#roles button:not([data-isolate])");
  return { opened, only, own, showAll: await readShown(page) };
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
  const partView = await readPartView(page);
  const first = digest(await state());
  await page.click("#parts li:first-child input");
  const hidden = digest(await state());
  await page.click("#parts li:first-child input");
  const shown = digest(await state());
  const status = await page.$eval("#status", (node) => node.textContent);
  const steps = await readSteps(page);
  const roles = await readRoles(page);
  const fromPart = partView.selected === "" ? null : await readFromPart(page, partView.selected);
  const joints = await readJoints(page);
  return { requests, errors, status, partView, first, hidden, shown, steps, roles, fromPart, joints };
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
