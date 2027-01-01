// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The public URL of the site and the repository it documents, read by astro.config.mjs,
// the sync script and the schema-URL test.
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const repoRoot = fileURLToPath(new URL("..", import.meta.url));

// release.toml is the one place that names the repository (ADR-0015).
const releaseToml = readFileSync(new URL("../release.toml", import.meta.url), "utf8");
const repoMatch = releaseToml.match(/^repo\s*=\s*"([^"]+)"/m);
if (!repoMatch) throw new Error('release.toml has no repo = "owner/name" line');

export const repo = repoMatch[1];
export const repoUrl = `https://github.com/${repo}`;

// The latest release is the one place that names the version the install pages show: release-please's manifest,
// which each release candidate's PR updates. A page writes {{version}}, {{version_pep440}}, {{tag}}, {{repo}} and {{docs}}
// and src/remark-release-vars.mjs fills them in, so no page types a version by hand.
const manifest = JSON.parse(readFileSync(new URL("../.release-please-manifest.json", import.meta.url), "utf8"));
export const releaseVersion = String(manifest["."] ?? "");
if (!/^\d+\.\d+\.\d+(-rc\.\d+)?$/.test(releaseVersion)) {
  throw new Error(`.release-please-manifest.json "." is ${JSON.stringify(releaseVersion)}, not X.Y.Z or X.Y.Z-rc.N`);
}

/** The release's variables for the pages: the version as written in the manifest, as PEP 440 prints it (uv shows
 * 0.3.0rc9 for 0.3.0-rc.9), the GitHub release tag (rc/vX.Y.Z-rc.N for a candidate, vX.Y.Z for a stable release;
 * docs/release/candidates.md), the repository and the site's address. */
export function releaseVars(version = releaseVersion) {
  return {
    version,
    version_pep440: version.replace(/-rc\.(\d+)$/, "rc$1"),
    tag: /-rc\./.test(version) ? `rc/v${version}` : `v${version}`,
    repo,
    docs: docsHref,
  };
}

// The one config value for where the site is published: DOCS_URL, the full URL of the site root.
// It defaults to the repository's GitHub Pages site, https://<owner>.github.io/<name>/.
// A custom domain is DOCS_URL=https://docs.example.org/, and a local copy is DOCS_URL=http://localhost:4321/.
const [owner, name] = repo.split("/");
const docsUrl = new URL(process.env.DOCS_URL || `https://${owner}.github.io/${name}/`);

// The site's own address with its trailing slash, for pages read away from the site, such as an agent's prompt.
const docsHref = docsUrl.href.endsWith("/") ? docsUrl.href : `${docsUrl.href}/`;

// Astro's `site` is the origin and its `base` the path below it, with a leading and a trailing slash.
export const site = docsUrl.origin;
export const base = `/${docsUrl.pathname.replace(/^\/+|\/+$/g, "")}/`.replace(/^\/\/$/, "/");

// The `$id` prefix of every published schema, on a domain the project owns (owner decision,
// 2026-12-21; ADR-0017). The site serves each schema at `contracts/<name>` below its root, so the
// site published at DOCS_URL=https://benchhand.dev/ resolves them. contracts/id-prefix.tsp is the one hand-written
// copy of it (bead bhn-bimk1); tools/gen/contracts_gen/id_prefix.py reads it the same way.
const idPrefixMatch = readFileSync(new URL("../contracts/id-prefix.tsp", import.meta.url), "utf8").match(
  /^const ID_PREFIX = "(https:\/\/[^"\s]+\/)";$/m,
);
if (!idPrefixMatch) throw new Error('contracts/id-prefix.tsp has no const ID_PREFIX = "https://.../"; line');
export const schemaIdPrefix = idPrefixMatch[1];

// The repo-relative folders whose *.schema.json files the site serves. Each file is served at the path
// of its `$id` below `schemaIdPrefix`, so the folders need not mirror that path: the public tool
// schemas and the internal registry's (spec 016, FR-060) both have `$id`s under `tools/`. An internal
// tool's schemas are internal because no surface lists its descriptor, not because they are secret.
export const schemaSources = [
  "packages/benchhand-contracts/src/benchhand_contracts/schemas",
  "packages/benchhand-contracts/src/benchhand_contracts/tools",
  "packages/benchhand-contracts/src/benchhand_contracts/internal_tools",
];

// The path below the site's contracts/ folder at which a schema is served: its `$id` below
// `schemaIdPrefix`. A path that isn't canonical (an empty, `.` or `..` segment, a backslash or a leading
// `/`) could resolve outside contracts/, so it fails. `served` maps each destination already taken to
// the file that took it, and a second schema for the same destination fails.
export function schemaServedPath(file, $id, served, destRoot = "/contracts") {
  if (typeof $id !== "string" || !$id.startsWith(schemaIdPrefix)) {
    throw new Error(`${file}: $id ${$id} is outside ${schemaIdPrefix}`);
  }
  const rel = $id.slice(schemaIdPrefix.length);
  if (rel.startsWith("/") || rel.includes("\\") || rel.split("/").some((s) => s === "" || s === "." || s === "..")) {
    throw new Error(`${file}: $id ${$id} has a path that isn't canonical`);
  }
  const dest = path.posix.resolve(destRoot, rel);
  if (!dest.startsWith(`${destRoot}/`)) throw new Error(`${file}: $id ${$id} resolves outside ${destRoot}`);
  if (served.has(dest)) throw new Error(`${file}: $id ${$id} is already served at ${dest} by ${served.get(dest)}`);
  served.set(dest, file);
  return rel;
}
