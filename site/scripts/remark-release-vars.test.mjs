// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// remark-release-vars fills the release variables into text, code and links, and refuses an unknown one.
// site-url.mjs derives them from the release-please manifest.
import assert from "node:assert/strict";
import { test } from "node:test";

import { fromMarkdown } from "mdast-util-from-markdown";

import { releaseVars, releaseVersion } from "../site-url.mjs";
import remarkReleaseVars from "../src/remark-release-vars.mjs";

const vars = { version: "0.3.0-rc.9", version_pep440: "0.3.0rc9", tag: "rc/v0.3.0-rc.9", repo: "o/n", docs: "https://d.example/" };

function texts(markdown, v = vars) {
  const tree = fromMarkdown(markdown);
  remarkReleaseVars(v)(tree, { path: "page.md" });
  const out = [];
  const walk = (node) => {
    if (node.value !== undefined) out.push(node.value);
    if (node.url !== undefined) out.push(node.url);
    for (const child of node.children ?? []) walk(child);
  };
  walk(tree);
  return out;
}

test("text, inline code, code blocks and link addresses get the variables", () => {
  const out = texts("Run `benchhand@{{version}}`.\n\n```sh\nexport X=https://github.com/{{repo}}/releases/{{ tag }}\n```\n\n[a](https://x/{{tag}}/)");
  assert.deepEqual(out, [
    "Run ",
    "benchhand@0.3.0-rc.9",
    ".",
    "export X=https://github.com/o/n/releases/rc/v0.3.0-rc.9",
    "https://x/rc/v0.3.0-rc.9/",
    "a",
  ]);
});

test("a name that is no release variable fails, naming the page", () => {
  assert.throws(() => texts("{{nosuchvar}}"), /page\.md: \{\{nosuchvar\}\} is not a release variable/);
});

test("a candidate's version is PEP 440 as uv prints it, and its tag has the rc/ prefix; a stable one has neither", () => {
  assert.deepEqual(releaseVars("0.3.0-rc.10"), {
    version: "0.3.0-rc.10",
    version_pep440: "0.3.0rc10",
    tag: "rc/v0.3.0-rc.10",
    repo: releaseVars().repo,
    docs: releaseVars().docs,
  });
  assert.deepEqual({ ...releaseVars("0.3.0"), repo: "", docs: "" }, { version: "0.3.0", version_pep440: "0.3.0", tag: "v0.3.0", repo: "", docs: "" });
  assert.match(releaseVars().docs, /^https?:\/\/.+\/$/);
});

test("the site's version is the release-please manifest's", () => {
  assert.equal(releaseVars().version, releaseVersion);
  assert.match(releaseVersion, /^\d+\.\d+\.\d+(-rc\.\d+)?$/);
});
