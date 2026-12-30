// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// interfaces.toml (design-v8.3 §2; bead bhn-yxm1r.3): how two parts meet, keyed IF-nnn. That each end names a
// part or an occurrence, and the existing-part rule, are save checks (M2.7), not schema rules.

import "@typespec/json-schema";
import "./shared.tsp";
import "../record/common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/interfaces/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.1",
      note: """
        `project/interfaces.schema.json` 0.2.1 says that a side's `lower_mm` is at most its `upper_mm` (bead `bhn-5ecrd`). The schema can't order two fields, so the loader holds it: a side whose lower deviation exceeds its upper is refused with `interface.limits_unordered` at that side, and the finding says to swap or correct them. Migration note: a file whose limits run from a lower deviation past the upper no longer loads; swap the two deviations, or correct the one that is wrong.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `project/interfaces.schema.json` 0.2.0 gives `ProjectFitSide` the optional `source`, `ProjectLimitSource`: where the side's limits come from, as nonblank text of at most 1,000 characters such as a datasheet's URL and table, or `{ status = "unknown", reason }` for limits whose source isn't known (design-v8.7 §10 Part sheets, C-10; M4.15, bead `bhn-hdcaj.15`). A part sheet draws limits whose source is unknown or omitted with "unconfirmed" beside them, and their `drawing.limit_source` result is `unknown` with `drawing.limit_unconfirmed`. Migration note: none: a file that 0.1.0 accepted still validates, and its limits now read as unconfirmed on a sheet.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `project/interfaces.schema.json` (version `0.1.0`) is provisional and new. Its root, `InterfacesFile`, is `interfaces.toml`, interfaces keyed `IF-nnn` (design-v8.3 §2; bead `bhn-yxm1r.3`): `kind` (`fit`, `fastened` or `contact`), ends `a` and `b` (`occ`, an occurrence id or a part number, `feature`, and an optional `region` box), and optional `fit`, `clearance_mm` and `fasteners`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Interfaces;

/** Provisional: interfaces.toml, the interfaces by id. The object is closed (design-v8.3 §2) */
@summary("InterfacesFile")
@id("https://benchhand.dev/contracts/project/interfaces.schema.json")
@extension("x-version", "0.2.1")
@extension("x-status", "provisional")
@extension("propertyNames", ProjectInterfaceId)
model InterfacesFile is Record<ProjectInterface>;

/** An interface id, IF- and three digits */
@pattern("^IF-[0-9]{3}$")
scalar ProjectInterfaceId extends string;

/** One interface between ends a and b */
model ProjectInterface {
  kind: ProjectInterfaceKind;
  a: ProjectInterfaceEnd;
  b: ProjectInterfaceEnd;

  /** The declared fit of a fit interface */
  fit?: ProjectFit;

  /** The intended clearance, in millimetres */
  clearance_mm?: float64;

  /** The occurrence ids of the fasteners that join it */
  fasteners?: Project.Shared.ProjectEntityId[];
}

/** A declared fit: which end is the hole, an ISO 286 designation such as H7/g6, and the limits of each side. A fit is declared, never assessed by a save check (design-v8.7 §2, C-20) */
model ProjectFit {
  /** The end that is the hole: a or b */
  hole: ProjectFitEnd;

  @minLength(1)
  designation?: string;

  limits?: ProjectFitLimits;
}

/** An end of an interface */
union ProjectFitEnd {
  "a",
  "b",
}

/** The limits of each side of a fit */
model ProjectFitLimits {
  a?: ProjectFitSide;
  b?: ProjectFitSide;
}

/** One side's size and limit deviations, in millimetres, and where the limits come from (design-v8.7 §10, C-10). `lower_mm` is at most `upper_mm`: the loader refuses a side whose limits are no interval (`interface.limits_unordered`) */
model ProjectFitSide {
  size_mm: float64;
  lower_mm: float64;
  upper_mm: float64;

  /** Where the limits come from. Omitted, the source is unknown, and a sheet draws the limits as unconfirmed */
  source?: ProjectLimitSource;
}

/** A known source, such as a datasheet's URL and table, or a source stated unknown with the reason */
@oneOf
union ProjectLimitSource {
  ProjectLimitSourceText,
  ProjectUnknownLimitSource,
}

/** A known source of a fit's limits, such as a datasheet's URL and table */
@maxLength(1000)
scalar ProjectLimitSourceText extends Records.Common.nonblank_text;

/** Limits whose source isn't known, with the reason, such as values derived from another part's datasheet */
model ProjectUnknownLimitSource {
  status: "unknown";

  @maxLength(1000)
  reason: Records.Common.nonblank_text;
}

/** One end of an interface: an occurrence, or a part by its PN, the feature it meets at, and optionally the region of that occurrence's frame where an intended overlap lies */
model ProjectInterfaceEnd {
  /** An occurrence id, or a part number for every occurrence of the part */
  @minLength(1)
  occ: string;

  /** A feature the part's drawing_features emits */
  @minLength(1)
  feature: string;

  region?: ProjectRegion;
}

/** A box in the occurrence's frame, from min to max */
model ProjectRegion {
  min: Project.Shared.ProjectVec3;
  max: Project.Shared.ProjectVec3;
}

/** How the ends meet: fit, fastened or contact */
union ProjectInterfaceKind {
  "fit",
  "fastened",
  "contact",
}

@@example(
  InterfacesFile,
  #{
    `IF-001`: #{
      kind: "fit",
      a: #{
        occ: "base",
        feature: "bushing_bore",
        region: #{ min: #[-5, -5, 0], max: #[5, 5, 12] },
      },
      b: #{ occ: "LMP-0008", feature: "outer_diameter" },
      fit: #{ hole: "a", designation: "H7/p6" },
    },
  }
);
