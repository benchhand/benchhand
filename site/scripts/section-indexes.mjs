// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The contracts index, written by sync-docs.mjs in place of the synced README. It is a table built
// from its sources, so it can't drift from them: it reads each published schema's title and
// x-version, and links the contract's reference page, its domain-model page and the served schema.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { repoRoot, repoUrl } from "../site-url.mjs";

const CONTRACT_PAGES = "docs/contract/generated";

// Markdown table cells can't hold a pipe or a line break. A schema title's `<` is escaped, so a placeholder
// such as the `<PN>` of `design/parts/<PN>/part.yaml` is not read as an HTML tag (tools/gen markdown_prose).
const cell = (text) =>
  text
    .replace(/\|/g, "\\|")
    .replace(/<(?=[A-Za-z/!?])/g, "\\<")
    .replace(/\s+/g, " ")
    .trim();

// The areas of the contracts, in reading order. A schema directory missing here fails the sync.
const AREAS = [
  { dir: "record", title: "Record documents", intro: "The files of a project's `design/` record, and the definitions they share." },
  { dir: "envelope", title: "Tool result envelope", intro: "The result that every benchhand MCP tool call returns." },
  { dir: "tool", title: "Tool", intro: "What each benchhand tool declares about itself, and the registry of built tools generated from those declarations." },
  { dir: "flow", title: "Flow", intro: "The flow definition, `flow.yaml`, and the rule-list files it references. Every condition in them is a CEL expression." },
  { dir: "policy", title: "Policy", intro: "What a policy provider contributes to the flow: rule lists and gate requirements." },
  { dir: "cel", title: "CEL", intro: "The CEL rules pipeline: the rule-scope file, each scope's environment profile manifest, each rule list's compiled bundle, and the `cel` settings table." },
  { dir: "provider", title: "Provider", intro: "The provider manifest and the JSON-RPC protocol between benchhand and a provider." },
  { dir: "drawing", title: "Drawing", intro: "A part sheet as the kernel's `draw_sheet` gives it: the painted list of lines, polygons, circles, rectangles and texts, and the annotation model it was laid out from." },
  { dir: "jobs", title: "Jobs", intro: "A unit of work that benchhand runs on a provider." },
  { dir: "config", title: "Config", intro: "The configuration file, `benchhand.toml`: the user's and the project's, and the settings tables other areas define." },
  { dir: "env", title: "Environment", intro: "The arguments and results of `benchhand doctor` and `benchhand setup`: the machine's prerequisites, and the plan that installs what is missing." },
  { dir: "harness", title: "Harness", intro: "The arguments and result of `benchhand install`, which writes an agent host's registration of `benchhand mcp`." },
  { dir: "rules", title: "Rules", intro: "The arguments and result of `benchhand rules compile`, which compiles rule lists into their bundles." },
  { dir: "selection", title: "Selection", intro: "The arguments and payload of `selection.assess`, the read-only assessment of a project's manufacturing selection." },
  { dir: "solver", title: "Solver", intro: "The report of one static analysis: the values per mesh level, the exclusion zone, the load checks and the measured values of a converged solve." },
  { dir: "recheck", title: "Recheck", intro: "Historical: the shapes of `recheck.stamp` and `recheck.verify`, which no surface serves since M5.7b: the stamp that bound a gate decision to its evidence, and the verdict that checked it against the tree." },
  { dir: "validation", title: "Validation", intro: "The arguments and payload of `record.validate`, the record's validation, and the historical shapes of `evidence.assess` and `evidence.digest`, which no surface serves since M5.7b." },
  { dir: "process", title: "Process", intro: "What the process plugins contribute: one check's result on one subject, and the FDM process's machine, material and part hints." },
  { dir: "project", title: "Project", intro: "The arguments and payloads of `project.questions`, `project.record_profile` and `project.check_profile`: the project-start questions, the recorded profile and its check." },
  { dir: "store", title: "Store", intro: "The records benchhand keeps in the git repository beside the project: the worktree's location of its project." },
  { dir: "server", title: "Server", intro: "The arguments and payloads of `project.open` and `contracts.describe`: the session's project, and a published schema or the accepted values of one of its fields." },
  { dir: "release", title: "Release", intro: "The arguments and payloads of `release.prepare`, `release.approve`, `release.compose` and `release.withdraw`: the gate view and its digest, the stored approval, the issued zip and release tag, and a withdrawn pending release." },
  { dir: "version", title: "Version", intro: "The arguments and payloads of `version.parts`, `version.verify` and `version.delete`: a sealed version's parts, the check that re-hashes its bundles, and a deleted version's tombstone; and the historical shapes of `version.seal`, which no surface serves since M5.7b." },
  { dir: "kernel", title: "Kernel", intro: "The `kernel` settings table of `benchhand.toml`: the limits of the build kernel interface." },
  { dir: "model", title: "Model", intro: "The payload of `model.diff`, the version diff result: one row per part in either version, with its shared, A-only and B-only volumes, the budget in force and whether the diff is complete." },
  { dir: "sdk", title: "SDK", intro: "The payload of `sdk.describe`: what the build kernel's SDK offers, for an agent writing a part script." },
  { dir: "serve", title: "Serve", intro: "The read API of `benchhand serve`: the JSON bodies of its `/api/` routes, its live events and its error body, which the companion page reads, and the arguments and payloads of `serve.start`, `serve.status` and `serve.stop`." },
  { dir: "analysis", title: "Analysis", intro: "The arguments and payloads of the analysis tools: `analysis.topopt`, the topology optimisation of a saved version's part, run as a job." },
  { dir: "viewer", title: "Viewer", intro: "The marks on the nodes of a product or scene GLB that the viewer shows, hides and isolates occurrences by." },
  { dir: "report", title: "Report", intro: "The build report, `report.json`: the outcome of every expected check, the bill of materials and the customer-furnished parts, which the HTML page and the PDF render." },
  { dir: "common", title: "Common", intro: "Shapes that every area uses, including the CEL expression types." },
];

/**
 * The contracts index page, grouped by area. Each row links the contract's reference page, its
 * domain-model page and its served schema, with the schema's x-version.
 * @param {string} schemasSource repo-relative directory of the published schemas
 */
export function contractsIndexPage(schemasSource) {
  const schemaFiles = readdirSync(path.join(repoRoot, schemasSource), { recursive: true })
    .map((file) => file.split(path.sep).join("/"))
    .filter((file) => file.endsWith(".schema.json"))
    .sort();
  const known = new Set(AREAS.map((area) => area.dir));
  for (const file of schemaFiles) {
    if (!known.has(path.posix.dirname(file))) throw new Error(`${schemasSource}/${file}: its area has no entry in AREAS (section-indexes.mjs)`);
  }

  const sections = AREAS.flatMap(({ dir, title, intro }) => {
    const files = schemaFiles.filter((file) => path.posix.dirname(file) === dir);
    if (files.length === 0) return [];
    const rows = files.map((file) => contractRow(schemasSource, file));
    return [`## ${title}`, "", intro, "", "| Contract | Version | Domain model | Schema |", "|---|---|---|---|", ...rows, ""];
  });

  return [
    "---",
    'title: "Contracts"',
    "description: Every benchhand contract, grouped by area, with its version, domain-model page and JSON Schema.",
    "editUrl: false",
    "sidebar:",
    "  label: Overview",
    "  order: 0",
    "---",
    "",
    `The contracts define every record, job, finding and provider-protocol shape once, in TypeSpec under [\`contracts/\`](${repoUrl}/tree/main/contracts) (ADR-0017). \`task contracts\` generates the JSON Schemas, the Python models, the TypeScript types and these pages from them.`,
    "",
    "Each row links the contract's field reference, its page in the [domain model](/reference/contracts/domain-model/), and the JSON Schema that this site serves. [JSON Schemas](/reference/contracts/schemas/) lists every schema with its `$id`, and [versioning](/reference/contracts/versioning/) says when a version changes.",
    "",
    ...sections,
  ].join("\n");
}

/**
 * The index of a synced folder that has no README of its own, such as `reference/contracts/record/`: the folder's pages,
 * linked by title, and its subfolders. Without it the folder's URL is a 404 (scripts/folder-indexes.test.mjs).
 * @param {string} dir folder below src/content/docs, such as "reference/contracts/domain-model/cel"
 * @param {{ route: string, title: string }[]} items the folder's pages and subfolder indexes, in reading order
 */
export function folderIndexPage(dir, items) {
  const segments = dir.split("/");
  const name = segments.at(-1);
  const area = AREAS.find((a) => a.dir === name);
  const areaTitle = area?.title ?? name.charAt(0).toUpperCase() + name.slice(1);
  const inModel = segments.at(-2) === "domain-model";
  const title = inModel ? `${areaTitle} domain model` : areaTitle;
  const description = inModel
    ? `The domain model of the ${areaTitle} contracts: a diagram and the fields of each.`
    : (area?.intro ?? `The ${areaTitle} pages of the reference.`);
  return [
    "---",
    `title: ${JSON.stringify(title)}`,
    `description: ${JSON.stringify(description)}`,
    "editUrl: false",
    "sidebar:",
    "  label: Overview",
    "  order: 0",
    "---",
    "",
    ...items.map(({ route, title: label }) => `- [${cell(label)}](${route})`),
    "",
  ].join("\n");
}

function contractRow(schemasSource, file) {
  const schema = JSON.parse(readFileSync(path.join(repoRoot, schemasSource, file), "utf8"));
  const name = file.replace(/\.schema\.json$/, "");
  const page = `${CONTRACT_PAGES}/${name}.md`;
  if (!existsSync(path.join(repoRoot, page))) throw new Error(`${schemasSource}/${file} has no reference page ${page}`);
  const modelPage = `${CONTRACT_PAGES}/domain-model/${name}.md`;
  const model = existsSync(path.join(repoRoot, modelPage)) ? `[diagram and fields](/reference/contracts/domain-model/${name}/)` : "—";
  const version = schema["x-version"] ? `\`${schema["x-version"]}\`` : "—";
  return `| [${cell(schema.title ?? name)}](/reference/contracts/${name}/) | ${version} | ${model} | [\`${path.posix.basename(file)}\`](/contracts/${file}) |`;
}
