// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The report of one build, report/report.json in its build tree (design-v8.7 §10 Reports, §14 M4.1; bead
// bhn-hdcaj.1). report/index.html embeds these bytes and report/report.pdf is set from them, and report/bom.csv
// holds the bom rows. It gives the product's identity, the BOM roll-up with each row's revision, order identity and
// sourcing status [C-30, C-10], every existing part as customer-furnished equipment with its authored ranges
// [Q3 (c)], each static analysis with its model label [C-31], and the statement that safety is not assessed [O28].
// Later beads add their sections: the sweep (M3.12), the requirement results and the assembly steps (M4.10).

import "@typespec/json-schema";
import "../project/part.tsp";
import "../project/shared.tsp";
import "../solver/analysis.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/report/report/")
namespace Report.Build;

/** Provisional: the report of one build of one version, benchhand.report/1. A product identity field it doesn't hold is unknown, and the report says so; it never holds a placeholder. analyses is empty when the build ran no static analysis, and the report then reads "not assessed". The object is closed (design-v8.7 §10) */
@summary("BuildReport")
@id("https://benchhand.dev/contracts/report/report.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model BuildReport {
  format: "benchhand.report/1";

  /** The version the build is of, without the tag prefix */
  version: Store.Manifest.ManifestSemver;

  identity: ReportIdentity;

  /** What v1 doesn't assess: it has no hazard record, and no release blocks on safety (design-v8.7 §10, O28) */
  safety: "safety not assessed";

  /** The BOM roll-up: one row per part number that ships, by part number */
  @maxItems(5000)
  bom: ReportBomRow[];

  /** Every existing part the assembly places, by part number: customer-furnished, never supplied, and its ranges authored and never checked (design-v8.7 §2, Q3 (c)) */
  @maxItems(5000)
  furnished: ReportFurnishedPart[];

  /** Each static analysis of the build, one per part and load case, by part and load case. Each carries its model's label, shown next to every value (C-31) */
  @maxItems(5000)
  analyses: Solver.Analysis.AnalysisReport[];
}

/** The product's identity from benchhand.toml [project]: a field it leaves out, or holds blank, is unknown and absent here (design-v8.7 §2, Product identity) */
model ReportIdentity {
  @minLength(1)
  title?: string;

  @minLength(1)
  maker?: string;

  @minLength(1)
  contact?: string;

  @minLength(1)
  licensor?: string;
}

/** One row of the BOM roll-up and of report/bom.csv (design-v8.7 §10, C-30) */
model ReportBomRow {
  pn: Project.Shared.ProjectPartNumber;

  /** The part's revision letter in the version's manifest */
  @pattern("^[A-Z]+$")
  revision: string;

  @minLength(1)
  title: string;

  /** The placed occurrences that ship plus the spare units of the kit lines */
  @minValue(1)
  quantity: integer;

  supply: ReportSupply;

  /** What a buyer orders: the manufacturer and its mpn, else an eligible designation. Absent for a made part, and for a bought part that is ordered to its drawing or isn't orderable */
  @minLength(1)
  order_identity?: string;

  sourcing: ReportSourcing;
}

/** The supply of a part that ships: an existing part never does */
union ReportSupply {
  "make",
  "buy",
}

/** made: the build makes it. orderable: a bought part with an order identity. to drawing: a bought part ordered against its own drawing. not orderable: a bought part that states unresolved sourcing, or has no order identity (design-v8.7 §2, C-10) */
union ReportSourcing {
  "made",
  "orderable",
  "to drawing",
  "not orderable",
}

/** One existing part as customer-furnished equipment, with the ranges its part.toml [furnished] states, if any */
model ReportFurnishedPart {
  pn: Project.Shared.ProjectPartNumber;

  @minLength(1)
  title: string;

  @minLength(1)
  description?: string;

  @maxItems(64)
  ranges: Project.Part.PartFurnishedRange[];
}

@@example(
  BuildReport,
  #{
    format: "benchhand.report/1",
    version: "0.1.0",
    identity: #{ title: "Lamp arm" },
    safety: "safety not assessed",
    bom: #[
      #{
        pn: "LMP-0008",
        revision: "A",
        title: "Compression limiter M4 x 8",
        quantity: 1,
        supply: "buy",
        order_identity: "SPIROL International Corporation CMPL 4 X 8 EK CL8000",
        sourcing: "orderable",
      },
      #{
        pn: "LMP-0010",
        revision: "A",
        title: "Heat-set insert M10x1 x 12.7 OD 12.6",
        quantity: 1,
        supply: "buy",
        sourcing: "not orderable",
      }
    ],
    furnished: #[
      #{
        pn: "LMP-0003",
        title: "Upper link",
        description: "The customer's upper link",
        ranges: #[
          #{
            dimension: "hole_pitch",
            min: 59.8,
            max: 60.2,
            unit: "mm",
            basis: "the customer's drawing",
          }
        ],
      }
    ],
    analyses: #[],
  }
);

@@example(ReportIdentity, #{ title: "Lamp arm", maker: "Benchhand" });

@@example(
  ReportBomRow,
  #{
    pn: "LMP-0001",
    revision: "A",
    title: "Base",
    quantity: 1,
    supply: "make",
    sourcing: "made",
  }
);

@@example(
  ReportFurnishedPart,
  #{ pn: "LMP-0003", title: "Upper link", ranges: #[] }
);
