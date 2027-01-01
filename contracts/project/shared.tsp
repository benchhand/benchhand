// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The definitions the project files share (design-v8.3 §2; bead bhn-yxm1r.3): ids, and the vector and rotation
// of a placement. A definitions-only contract, so the files that refer to it refer to no other file in a cycle.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}project/shared/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `project/shared.schema.json` 0.2.0 bounds `ProjectEntityId` to 64 characters (bead `bhn-lryp0`), the length `CadAppEntityId` and the export tree's node key (`KernelSlug`) hold, so an id that no build output can hold is refused where the record loads; and `ProjectMaterialId` to 128 characters (bead `bhn-6xr6s`), the length of a plate's material in the export plates request (`KernelExportPlate`). Migration note: an id longer than the bound was accepted by 0.1.0 and failed at build; it is now refused by the record check, so shorten it.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `project/shared.schema.json` (version `0.1.0`) is provisional and new, a definitions-only contract of what the project files share (bead `bhn-yxm1r.3`): `ProjectPartNumber`, `ProjectMaterialId`, `ProjectProcessId`, `ProjectEntityId`, `ProjectVec3` and `ProjectRotation` (`axis` and `deg`). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Shared;

/** Provisional: the definitions the project files share. A definitions-only contract */
@summary("ProjectShared")
@id("${ID_PREFIX}project/shared.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
union ProjectShared {
  unknown,
}

/** A part number, such as LMP-0001 */
@pattern("^[A-Z]{2,5}-[0-9]{4}$")
scalar ProjectPartNumber extends string;

/** A material id, such as petg */
@pattern("^[a-z0-9][a-z0-9_-]*$")
@maxLength(128)
scalar ProjectMaterialId extends string;

/** A process plugin id, such as fdm */
@pattern("^[a-z][a-z0-9_]*$")
scalar ProjectProcessId extends string;

/** The id of a subassembly, occurrence, joint or kit line: lower case, digits, _ and -, starting with a letter */
@pattern("^[a-z][a-z0-9_-]*$")
@maxLength(64)
scalar ProjectEntityId extends string;

/** A point or direction [x, y, z], in project units */
@minItems(3)
@maxItems(3)
model ProjectVec3 is float64[];

/** A rotation by deg degrees about axis */
model ProjectRotation {
  axis: ProjectVec3;
  deg: float64;
}

@@example(ProjectShared, "LMP-0001");
@@example(ProjectShared, #{ axis: #[1, 0, 0], deg: 90 });
