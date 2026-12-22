// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The entity documents, .benchhand/version/entities/<kind>.json in every version commit (design-v8.7 §§2, 3;
// bead bhn-gp6tx.5). A named save derives one document per entity kind from the project files, keyed by entity id.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/entities/")
namespace Store.Entities;

/** Provisional: one kind's entities, by id, each as its project file holds it. Its bytes are RFC 8785 canonical JSON. The kinds and their ids: requirements (REQ-nnn), decisions (DR-nnn, the front matter with body), parts (PN, the part.toml keys less the tables split out below), parameters (PN/name), inputs (PN/param, the input name it binds), hints (PN/process), drawings (PN/drawing), load_cases (PN/id), subassemblies, occurrences, joints and kit_lines (their ids), materials, machines, interfaces (IF-nnn), stages (their id, with order, the 1-based place of the stage in flow.toml), transitions (from→to) and flow (the other top-level tables of flow.toml, by name). A table that isn't a table, or an array whose items aren't tables with an id, stays whole in its parent entity. A value is kept as the file holds it, whether or not it meets its project contract: the save checks judge it (design-v8.7 §2, representable or not) */
@summary("EntityDocument")
@id("https://benchhand.dev/contracts/store/entities.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model EntityDocument is Record<unknown>;

@@example(
  EntityDocument,
  #{
    `LMP-0001/engraving`: "LMP",
    `LMP-0001/text_size`: 8,
    `LMP-0004/wall`: #{ value: 2.4, min: 1.6, max: 4 },
  }
);
