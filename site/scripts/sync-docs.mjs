// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Copy the repository's narrative and generated docs, and the published JSON Schemas, into the
// site before `astro build`. The copies are gitignored: docs/ and the schemas stay the source.
//
// For each Markdown file it
// - moves the first H1 into the front matter title, and points editUrl at the source file, or
//   turns the edit link off for a generated source (`generated` below);
// - rewrites each repo-relative link: to the site route when the target is a synced page, and to
//   the file on GitHub otherwise. A link to a file that doesn't exist fails the sync.
// Every rewrite is listed in .cache/link-rewrites.tsv.
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { fromMarkdown } from "mdast-util-from-markdown";
import { gfmFromMarkdown } from "mdast-util-gfm";
import { gfm } from "micromark-extension-gfm";
import { visit } from "unist-util-visit";

import { base, repoRoot, repoUrl, schemaIdPrefix, schemaSources, site } from "../site-url.mjs";
import { contractsIndexPage } from "./section-indexes.mjs";

const siteRoot = fileURLToPath(new URL("..", import.meta.url));
const docsOut = path.join(siteRoot, "src/content/docs");
const schemasSource = "packages/benchhand-contracts/src/benchhand_contracts/schemas";

// Source directory (repo-relative) → destination directory (under src/content/docs).
// Each source's README.md becomes the destination's index page. A `generated` source is written by
// `just contracts`, so its pages have no edit link.
const MARKDOWN_SOURCES = [
  { from: "docs/contract", to: "reference/contracts", recursive: false },
  { from: "docs/contract/generated", to: "reference/contracts", recursive: true, generated: true },
];

// Images copied next to the synced pages, so relative image links keep working.
const ASSET_EXTENSIONS = new Set([".svg", ".png"]);

// The gitignored outputs (site/.gitignore), cleared before each sync.
const OUTPUTS = ["src/content/docs/reference/contracts", "public/contracts"];

// Rewritten to GitHub when the target is not a synced page. A link to a file that doesn't exist
// fails the sync: fix the source doc.

const toPosix = (p) => p.split(path.sep).join("/");

function listFiles(dir, recursive) {
  const out = [];
  for (const entry of readdirSync(path.join(repoRoot, dir), { withFileTypes: true })) {
    const rel = `${dir}/${entry.name}`;
    if (entry.isDirectory()) {
      if (recursive) out.push(...listFiles(rel, true));
    } else {
      out.push(rel);
    }
  }
  return out;
}

// Map every synced source file (repo-relative) to its destination (relative to src/content/docs).
function planCopies() {
  const pages = new Map();
  const assets = new Map();
  for (const { from, to, recursive, generated = false } of MARKDOWN_SOURCES) {
    for (const file of listFiles(from, recursive)) {
      const rel = path.posix.relative(from, file);
      const ext = path.posix.extname(file);
      if (ext === ".md") {
        const dest = rel.replace(/(^|\/)README\.md$/, "$1index.md");
        addUnique(pages, file, `${to}/${dest}`);
        if (generated) generatedSources.add(file);
      } else if (ASSET_EXTENSIONS.has(ext)) {
        addUnique(assets, file, `${to}/${rel}`);
      }
    }
  }
  return { pages, assets, aliases: foldersFirst(pages) };
}

// A generated page `x.md` beside a directory `x/` with an index (docs/contract/generated/domain-model.md, a stub
// that points at domain-model/README.md) would claim the route of `x/index.md` a second time, and Astro warns
// of a duplicate slug. The directory's index wins: the stub is not written, and a link to it goes to the index.
// Returns source → destination of the index for each page removed from `pages`.
function foldersFirst(pages) {
  const destinations = new Set(pages.values());
  const aliases = new Map();
  for (const [source, dest] of pages) {
    const index = dest.replace(/\.md$/, "/index.md");
    if (generatedSources.has(source) && destinations.has(index)) aliases.set(source, index);
  }
  for (const source of aliases.keys()) pages.delete(source);
  return aliases;
}

const destinations = new Set();
const generatedSources = new Set();
function addUnique(map, source, dest) {
  if (destinations.has(dest)) throw new Error(`two sources sync to ${dest}; the second is ${source}`);
  destinations.add(dest);
  map.set(source, dest);
}

// The site route of a destination page: "reference/contracts/record/part.md" → "/reference/contracts/record/part/".
function routeOf(dest) {
  return `/${dest.replace(/\.md$/, "").replace(/(^|\/)index$/, "")}/`.replace(/\/+/g, "/");
}

const isExternal = (url) => /^[a-z][a-z0-9+.-]*:/i.test(url) || url.startsWith("//");

// Decide where a link from `source` (repo-relative) to `url` should go. Returns the new URL, or
// undefined to keep it.
function rewriteUrl(url, source, kind, plan) {
  if (!url || isExternal(url) || url.startsWith("#") || url.startsWith("/")) return undefined;
  const match = url.match(/^([^?#]*)([?#].*)?$/);
  const [, target, suffix = ""] = match;
  const resolved = path.posix.normalize(path.posix.join(path.posix.dirname(source), decodeURI(target)));
  if (resolved.startsWith("../")) throw new Error(`${source}: link ${url} leaves the repository`);

  if (plan.pages.has(resolved)) return { rule: "synced page → site route", url: routeOf(plan.pages.get(resolved)) + suffix };
  if (plan.aliases.has(resolved)) return { rule: "page folded into its folder's index → site route", url: routeOf(plan.aliases.get(resolved)) + suffix };
  if (kind === "image" && plan.assets.has(resolved)) return undefined;
  return githubTarget(resolved, suffix, kind, `${source}: link ${url}`);
}

// The GitHub URL of a repository file that the site doesn't serve.
function githubTarget(resolved, suffix, kind, context) {
  const absolute = path.join(repoRoot, resolved);
  const exists = existsSync(absolute);
  if (!exists) throw new Error(`${context} points to ${resolved}, which doesn't exist`);
  if (kind === "image") return { rule: "image outside the synced directories \u2192 GitHub raw", url: `${repoUrl}/raw/main/${resolved}${suffix}` };
  const isDir = statSync(absolute).isDirectory();
  const rule = "repo file \u2192 GitHub";
  return { rule, url: `${repoUrl}/${isDir ? "tree" : "blob"}/main/${resolved.replace(/\/$/, "")}${suffix}` };
}

// The [start, end) source offsets of a link node's destination.
function destinationRange(markdown, node) {
  const { start, end } = node.position;
  const text = markdown.slice(start.offset, end.offset);
  const opener = node.type === "definition" ? text.indexOf("]:") : text.lastIndexOf("](");
  let from = opener + 2;
  while (/\s/.test(text[from])) from++;
  if (text[from] === "<") from++;
  let to = from;
  while (to < text.length && !/[\s>)]/.test(text[to])) to++;
  if (opener < 0 || to === from) throw new Error(`can't find the destination of ${node.url} at line ${start.line}`);
  return [start.offset + from, start.offset + to];
}

function plainText(node) {
  if (node.type === "text" || node.type === "inlineCode" || node.type === "html") return node.value;
  return (node.children ?? []).map(plainText).join("");
}

// A contract field page names its file in its title, "benchhand part record (design/parts/<PN>/part.yaml)",
// and the sidebar shows that file name. A title without one keeps its title as the label.
const FILE_NAME = /[\w<>#*./-]+\.(?:yaml|csv|json|toml|md|celpolicy)\b/;
function fileNameLabel(title) {
  return title.match(/\(([^)]*)\)/)?.[1].match(FILE_NAME)?.[0];
}

function sidebarFrontMatter(source, dest, title) {
  if (dest.endsWith("index.md")) return ["sidebar:", "  label: Overview", "  order: 0"];
  const label = generatedSources.has(source) ? fileNameLabel(title) : undefined;
  return label ? ["sidebar:", `  label: ${JSON.stringify(label)}`] : [];
}

function convertPage(source, dest, plan, rewrites) {
  const markdown = readFileSync(path.join(repoRoot, source), "utf8");
  if (markdown.startsWith("---\n")) throw new Error(`${source} has front matter; the sync writes its own`);
  const tree = fromMarkdown(markdown, { extensions: [gfm()], mdastExtensions: [gfmFromMarkdown()] });

  const edits = [];
  visit(tree, ["link", "image", "definition"], (node) => {
    const rewrite = rewriteUrl(node.url, source, node.type, plan);
    if (!rewrite) return;
    edits.push({ range: destinationRange(markdown, node), url: rewrite.url });
    rewrites.push([source, rewrite.rule, node.url, rewrite.url]);
  });

  const h1 = tree.children.find((node) => node.type === "heading" && node.depth === 1);
  if (!h1) throw new Error(`${source} has no H1 to use as the title`);
  edits.push({ range: [h1.position.start.offset, h1.position.end.offset], url: "" });

  let body = markdown;
  for (const { range, url } of edits.sort((a, b) => b.range[0] - a.range[0])) {
    body = body.slice(0, range[0]) + url + body.slice(range[1]);
  }

  const frontMatter = [
    "---",
    `title: ${JSON.stringify(plainText(h1))}`,
    `editUrl: ${generatedSources.has(source) ? "false" : JSON.stringify(`${repoUrl}/edit/main/${source}`)}`,
    ...sidebarFrontMatter(source, dest, plainText(h1)),
    "---",
  ];
  return `${frontMatter.join("\n")}\n${body.replace(/^\s*\n/, "\n")}`;
}

function write(dest, content) {
  const file = path.join(docsOut, dest);
  mkdirSync(path.dirname(file), { recursive: true });
  writeFileSync(file, content);
}

// Serve every published schema under public/contracts/, at the path of its $id below schemaIdPrefix,
// so each is at /contracts/<name> below the site root. The schema-URL test checks the built site.
function syncSchemas() {
  // The site serves a schema at its `$id` only when the site root is the `$id` prefix's parent.
  const servedPrefix = new URL("contracts/", `${site}${base}`).href;
  const idNotice =
    servedPrefix === schemaIdPrefix
      ? []
      : [
          ":::caution[The `$id`s don't resolve to this site]",
          `The \`$id\`s name \`${schemaIdPrefix}\`, and this site serves its schemas at \`${servedPrefix}\`.`,
          "A `$id` is an identifier, not a link that works, until the site is published at the `$id` host, or the `$id` URLs redirect to the served URLs.",
          "Use the first column to fetch a schema.",
          ":::",
          "",
        ];
  const rows = [];
  const served = new Set();
  for (const file of schemaSources.flatMap((dir) => listFiles(dir, true)).filter((f) => f.endsWith(".schema.json"))) {
    const schema = JSON.parse(readFileSync(path.join(repoRoot, file), "utf8"));
    if (!schema.$id.startsWith(schemaIdPrefix)) throw new Error(`${file}: $id ${schema.$id} is outside ${schemaIdPrefix}`);
    const rel = schema.$id.slice(schemaIdPrefix.length);
    if (served.has(rel)) throw new Error(`${file}: another schema is already served at /contracts/${rel}`);
    served.add(rel);
    const outFile = path.join(siteRoot, "public/contracts", rel);
    mkdirSync(path.dirname(outFile), { recursive: true });
    cpSync(path.join(repoRoot, file), outFile);
    rows.push([rel, `| [\`${rel}\`](/contracts/${rel}) | \`${schema.$id}\` |`]);
  }
  rows.sort(([a], [b]) => (a < b ? -1 : 1));
  write(
    "reference/contracts/schemas.md",
    [
      "---",
      "title: JSON Schemas",
      "editUrl: false",
      "sidebar:",
      "  order: 1",
      "---",
      "",
      `The published JSON Schemas, copied from ${schemaSources.map((dir) => `[\`${dir}\`](${repoUrl}/tree/main/${dir})`).join(", ")}.`,
      `This site serves each one at \`/contracts/<name>\` below its root, which is the path of its \`$id\` below \`${schemaIdPrefix}\`.`,
      "",
      ...idNotice,
      "| Schema, served by this site | `$id` |",
      "|---|---|",
      ...rows.map(([, row]) => row),
      "",
    ].join("\n"),
  );
  return rows.length;
}

function main() {
  for (const output of OUTPUTS) rmSync(path.join(siteRoot, output), { recursive: true, force: true });
  const plan = planCopies();
  const rewrites = [];
  for (const [source, dest] of plan.pages) write(dest, convertPage(source, dest, plan, rewrites));
  for (const [source, dest] of plan.assets) {
    mkdirSync(path.dirname(path.join(docsOut, dest)), { recursive: true });
    cpSync(path.join(repoRoot, source), path.join(docsOut, dest));
  }
  const schemaCount = syncSchemas();
  // The contracts index is a table built from its sources, in place of the synced README.
  write("reference/contracts/index.md", contractsIndexPage(schemasSource));

  mkdirSync(path.join(siteRoot, ".cache"), { recursive: true });
  const tsv = ["source\trule\tfrom\tto", ...rewrites.map((row) => row.join("\t"))].join("\n");
  writeFileSync(path.join(siteRoot, ".cache/link-rewrites.tsv"), `${tsv}\n`);

  const byRule = Map.groupBy(rewrites, (row) => row[1]);
  console.log(`synced ${plan.pages.size} pages, ${plan.assets.size} images and ${schemaCount} schemas`);
  for (const [rule, rows] of byRule) console.log(`  ${rows.length} links: ${rule}`);
  console.log(`  every rewrite: ${toPosix(path.relative(process.cwd(), path.join(siteRoot, ".cache/link-rewrites.tsv")))}`);
}

main();
