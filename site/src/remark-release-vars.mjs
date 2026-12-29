// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Fill in the release variables of a page: {{version}}, {{version_pep440}}, {{tag}}, {{repo}} and {{docs}}, in text, code,
// inline code, raw HTML and link addresses (site-url.mjs, releaseVars). A page that must show the latest release
// writes the variable, so the version is never typed in two places. A {{name}} that isn't a variable fails the
// build, so a misspelt one can't reach a reader.
import { visit } from "unist-util-visit";

const TOKEN = /\{\{\s*([a-z0-9_]+)\s*\}\}/g;

/** @param {Record<string, string>} vars */
export default function remarkReleaseVars(vars) {
  const fill = (/** @type {string} */ text, /** @type {string} */ where) =>
    text.replace(TOKEN, (_all, name) => {
      if (!Object.hasOwn(vars, name)) throw new Error(`${where}: {{${name}}} is not a release variable (${Object.keys(vars).join(", ")})`);
      return vars[name];
    });
  return (/** @type {import("mdast").Root} */ tree, /** @type {{ path?: string }} */ file) => {
    const where = file.path ?? "a page";
    visit(tree, (node) => {
      const n = /** @type {{ value?: unknown, url?: unknown }} */ (node);
      if (typeof n.value === "string") n.value = fill(n.value, where);
      if (typeof n.url === "string") n.url = fill(n.url, where);
    });
  };
}
