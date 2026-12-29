// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Where the page's `.validate.js` imports resolve. The page imports the generated Ajv validators of the serve contracts
// as `ui/shared/contracts/serve/<name>.validate.js`, which the type checker reads from the committed `.validate.d.ts`
// beside it. The JavaScript is not committed: `task contract-validators` generates it into ui/shared/.validators/, and
// this resolver sends the import there, for the build (esbuild) and for the unit tests (vite). The resolver is the one
// entry every build and test passes, so it checks that the set is current (the stamp of the inputs it was generated
// from, as `task contract-validators` does) before it hands one out, and fails when the set is stale. A missing validator
// is an error that names the task, never an empty module.

import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const shared = path.join(path.dirname(fileURLToPath(import.meta.url)), "../../shared");
const repo = path.join(shared, "../..");
/** Where the generated validators are. `BENCHHAND_VALIDATORS_DIR` points at another set, for the tests of this check. */
const validators = process.env.BENCHHAND_VALIDATORS_DIR ?? path.join(shared, ".validators");
const FILTER = /[\\/]shared[\\/]contracts[\\/].*\.validate\.js$/;

let checked = false;
/** Fail unless the validators are the ones of the contracts as they are now. The check is the generator's own
 * (`contracts_gen validators --check`), so the build and the Task wrappers read the same stamp. It runs once per process. */
function requireCurrent() {
  if (checked) return;
  try {
    execFileSync(
      "uv",
      ["run", "--all-packages", "python", "-m", "contracts_gen", "validators", "--check", "--dir", validators],
      {
        cwd: repo,
        env: { ...process.env, PYTHONPATH: path.join(repo, "tools/gen") },
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
  } catch (err) {
    const why = (err.stderr?.toString() || err.message).trim();
    throw new Error(`the generated Ajv validators are stale: run \`task contract-validators\`. ${why}`);
  }
  checked = true;
}

/** The generated validator an import of `file` (a path below ui/shared/contracts/) stands for. */
function generated(file) {
  requireCurrent();
  const rel = path.relative(path.join(shared, "contracts"), file);
  const target = path.join(validators, rel);
  if (!existsSync(target)) {
    throw new Error(
      `${target} does not exist: remove ${validators} and run \`task contract-validators\` to generate the Ajv validators`,
    );
  }
  return target;
}

const resolved = (importer, source) => generated(path.resolve(path.dirname(importer), source));

const RUNTIME = /^ajv\/dist\/runtime\/[a-z0-9]+\.js$/;
const SHIM = "ajv-runtime";

/** The esbuild plugin.
 *
 * The validators read each Ajv runtime helper as Node does: `import f from "ajv/dist/runtime/ucs2length.js"` is the
 * CommonJS module.exports, and the code calls `f.default`. esbuild reads a default import of a module that sets
 * `__esModule` as its `.default` already, so each helper gets a one-line module that wraps it back. */
export const validatorsEsbuild = {
  name: "contract-validators",
  setup(build) {
    build.onResolve({ filter: FILTER }, (args) => ({ path: resolved(args.importer, args.path) }));
    build.onResolve({ filter: RUNTIME }, async (args) => {
      if (args.pluginData === SHIM || !args.importer.startsWith(validators)) return null;
      const real = await build.resolve(args.path, {
        resolveDir: args.resolveDir,
        kind: args.kind,
        pluginData: SHIM,
      });
      if (real.errors.length) return { errors: real.errors };
      return { path: real.path, namespace: SHIM, pluginData: real.path };
    });
    build.onLoad({ filter: /.*/, namespace: SHIM }, (args) => ({
      contents: `import helper from ${JSON.stringify(args.pluginData)};\nexport default { default: helper };\n`,
      resolveDir: shared,
    }));
  },
};

/** The vite plugin, for vitest. */
export const validatorsVite = {
  name: "contract-validators",
  enforce: "pre",
  resolveId(source, importer) {
    if (!importer || !FILTER.test(source)) return null;
    return resolved(importer, source);
  },
};
