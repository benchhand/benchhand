// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Where the page's `.validate.js` imports resolve. The page imports the generated Ajv validators of the serve contracts
// as `ui/shared/contracts/serve/<name>.validate.js`, which the type checker reads from the committed `.validate.d.ts`
// beside it. The JavaScript is not committed: `task contract-validators` generates it into ui/shared/.validators/, and
// this resolver sends the import there, for the build (esbuild) and for the unit tests (vite). A missing validator is an
// error that names the task, never an empty module.

import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const shared = path.join(path.dirname(fileURLToPath(import.meta.url)), "../../shared");
const FILTER = /[\\/]shared[\\/]contracts[\\/].*\.validate\.js$/;

/** The generated validator an import of `file` (a path below ui/shared/contracts/) stands for. */
function generated(file) {
  const rel = path.relative(path.join(shared, "contracts"), file);
  const target = path.join(shared, ".validators", rel);
  if (!existsSync(target)) {
    throw new Error(`${target} does not exist: run \`task contract-validators\` to generate the Ajv validators`);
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
      if (args.pluginData === SHIM || !args.importer.startsWith(path.join(shared, ".validators"))) return null;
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
