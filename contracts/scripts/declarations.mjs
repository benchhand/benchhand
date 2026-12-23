// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Print the contracts' JSON Schema declarations, in source order, for tools/gen (ADR-0017).
//
// The emitted bundle lists declarations in the order the emitter reached them, so the normaliser takes
// the order of the published $defs from here instead. The TypeSpec compiler reads the source, so a
// backticked name, an @id, a template or a declaration in a nested namespace needs no parsing of our own.
//
// Usage: node scripts/declarations.mjs <main.tsp>. Prints {"declarations": [...], "namespaces": [...]}:
// - declarations: {"id", "name", "namespace", "file", "extensions"} of each declaration the emitter
//   writes, sorted by file and position. Files are in import order: depth first from main.tsp, a file before
//   the files it imports, each file's imports in the order it lists them, so a contract written over several
//   files (provider/protocol) has its $defs in the order its root file imports its parts. "name" is the
//   declaration's TypeSpec name, which names a contract root's generated
//   class. "extensions" lists the key of each @extension on it, once per decorator, for tests of what the
//   compiler reads rather than of how the source spells it. "namespace" is the full name of the @jsonSchema
//   namespace the declaration is in, the nearest enclosing one, so a namespace extension can be bound to the
//   namespace that declares a contract's root;
// - namespaces: {"name", "baseUri", "extensions"} of each @jsonSchema namespace: its full name, and the
//   @extension values on the namespace itself, which the emitter doesn't write. A namespace that carries one
//   key twice (a second `namespace X;` statement can add decorators) is refused, since one value would be lost.
import {
  compile,
  NodeHost,
  getNamespaceFullName,
  getSourceLocation,
  formatDiagnostic,
  resolveCompilerOptions,
} from "@typespec/compiler";
import { SyntaxKind } from "@typespec/compiler/ast";
import { findBaseUri, getExtensions, getId, getJsonSchemaTypes } from "@typespec/json-schema";
import { dirname, relative, resolve } from "node:path";

const main = resolve(process.argv[2] ?? "main.tsp");
// tspconfig.yaml's features, as `tsp compile` reads them.
const [options, configDiagnostics] = await resolveCompilerOptions(NodeHost, {
  entrypoint: main,
  cwd: process.cwd(),
  overrides: { noEmit: true, warningAsError: true },
});
const program = await compile(NodeHost, main, options);
const diagnostics = [...configDiagnostics, ...program.diagnostics];
if (diagnostics.length > 0) {
  for (const diagnostic of diagnostics) console.error(formatDiagnostic(diagnostic));
  process.exit(1);
}

const root = resolve(main, "..");

// Each source file's place in import order: depth first from main.tsp, a file before what it imports.
const rank = new Map();
const visit = (path) => {
  const script = program.sourceFiles.get(path);
  if (rank.has(path) || script === undefined) return;
  rank.set(path, rank.size);
  for (const statement of script.statements) {
    if (statement.kind !== SyntaxKind.ImportStatement || !statement.path.value.startsWith(".")) continue;
    visit(resolve(dirname(path), statement.path.value));
  }
};
visit(main);
const order = (path) => {
  if (!rank.has(path)) {
    console.error(`${relative(root, path)} is not imported from ${relative(root, main)}`);
    process.exit(1);
  }
  return rank.get(path);
};

const types = getJsonSchemaTypes(program);
const schemaNamespaces = new Set(types.filter((type) => type.kind === "Namespace"));
// The full name of the nearest @jsonSchema namespace that encloses a declaration, or null.
const owner = (type) => {
  for (let namespace = type.namespace; namespace; namespace = namespace.namespace) {
    if (schemaNamespaces.has(namespace)) return getNamespaceFullName(namespace);
  }
  return null;
};

const declarations = [];
const namespaces = [];
for (const type of types) {
  const baseUri = findBaseUri(program, type);
  const declared = getExtensions(program, type);
  const extensions = Object.fromEntries(declared.map(({ key, value }) => [key, value]));
  if (type.kind === "Namespace") {
    const name = getNamespaceFullName(type);
    const twice = declared.map(({ key }) => key).filter((key, index, keys) => keys.indexOf(key) !== index);
    if (twice.length > 0) {
      const keys = [...new Set(twice)].join(", ");
      console.error(`namespace ${name}: @extension ${keys} more than once; one value would be lost`);
      process.exit(1);
    }
    namespaces.push({ name, baseUri, extensions });
    continue;
  }
  // As the emitter does: an explicit @id is resolved against the namespace's @baseUri, so it may be relative.
  const explicit = getId(program, type);
  const resolved = explicit && (baseUri ? new URL(explicit, baseUri).href : explicit);
  const id = resolved ?? (baseUri && new URL(`${type.name}.json`, baseUri).href);
  if (!id) {
    console.error(`${type.name} has no @id and its namespace no @baseUri`);
    process.exit(1);
  }
  const location = getSourceLocation(type);
  declarations.push({
    id,
    name: type.name,
    namespace: owner(type),
    file: relative(root, location.file.path),
    rank: order(location.file.path),
    position: location.pos,
    extensions: declared.map(({ key }) => key),
  });
}
declarations.sort((a, b) => a.rank - b.rank || a.position - b.position);
const output = {
  declarations: declarations.map(({ id, name, namespace, file, extensions }) => ({
    id,
    name,
    namespace,
    file,
    extensions,
  })),
  namespaces,
};
process.stdout.write(`${JSON.stringify(output, null, 2)}\n`);
