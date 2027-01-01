// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The `$id` prefix of every published schema, and the one hand-written copy of it (ADR-0017, amendment of
// 2026-12-21; bead bhn-bimk1). The contracts' @id and @baseUri, and the prefix in a pattern or an example, are
// string templates over it. tools/gen/contracts_gen/id_prefix.py, site/site-url.mjs and tools/equiv/replay.mjs read
// the ID_PREFIX line, so keep it one line of the form `const ID_PREFIX = "<https URL ending in />";`. The generator
// writes the prefix into the packaged Python (benchhand_contracts.models._id_prefix) and Go (contracts.SchemaBase),
// which the shipped consumers read; none of them spells it.
const ID_PREFIX = "https://benchhand.dev/contracts/";

// The same prefix as a regular expression, for the three patterns that name the prefix (cel/scope,
// server/contracts-describe, tool/registry). TypeSpec can't escape a string, so it is written out, as an ECMAScript
// pattern (a `.` is `\\.`, and a `-` is written as it is, since Ajv's Unicode-mode patterns refuse `\-`); generation
// fails when it isn't the ID_PREFIX above, escaped (id_prefix.ecma_pattern).
const ID_PREFIX_PATTERN = "https://benchhand\\.dev/contracts/";
