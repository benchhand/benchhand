// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/bom-row/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/bom-row.schema.json` moves from 1.0.1 to 2.0.0.
        """,
    },
    #{
      version: "1.0.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    }
  ]
)
namespace Records.BomRow;

/** One design/bom.csv row. The column order is the property order: the required columns, then optionally all seven procurement columns together. An empty cell is null, so a text value is never empty */
@summary("benchhand EBOM row (design/bom.csv)")
@id("https://benchhand.dev/contracts/record/bom-row.schema.json")
@extension("x-version", "2.0.0")
@extension(
  "dependentRequired",
  #{
    unit: #[
      "designation",
      "manufacturer",
      "manufacturer_part_number",
      "supplier_part_number",
      "specification_reference",
      "specification_revision"
    ],
    designation: #[
      "unit",
      "manufacturer",
      "manufacturer_part_number",
      "supplier_part_number",
      "specification_reference",
      "specification_revision"
    ],
    manufacturer: #[
      "unit",
      "designation",
      "manufacturer_part_number",
      "supplier_part_number",
      "specification_reference",
      "specification_revision"
    ],
    manufacturer_part_number: #[
      "unit",
      "designation",
      "manufacturer",
      "supplier_part_number",
      "specification_reference",
      "specification_revision"
    ],
    supplier_part_number: #[
      "unit",
      "designation",
      "manufacturer",
      "manufacturer_part_number",
      "specification_reference",
      "specification_revision"
    ],
    specification_reference: #[
      "unit",
      "designation",
      "manufacturer",
      "manufacturer_part_number",
      "supplier_part_number",
      "specification_revision"
    ],
    specification_revision: #[
      "unit",
      "designation",
      "manufacturer",
      "manufacturer_part_number",
      "supplier_part_number",
      "specification_reference"
    ],
  }
)
model BomRow {
  @minValue(0)
  level: integer;

  PN: Common.pn;

  @pattern("^(X[1-9][0-9]*|[A-HJ-NPRTUVWY])$")
  rev: string | null;

  @minValue(1)
  qty: integer;

  @minLength(1)
  title: string | null;

  @minLength(1)
  material: string | null;

  process: Common.primary_process | null;

  @extension("type", #["string", "null"])
  make_buy: "make" | "buy" | null;

  @minLength(1)
  supplier: string | null;

  /** grams, copied from the part mass_target */
  @minValueExclusive(0)
  @maxValue(10000000)
  @extension("x-plausible", #{ max: 50000 })
  mass: float64 | null;

  /** what qty counts; the BOM counts STEP instances */
  unit?: BomRowUnit;

  @minLength(1)
  designation?: string | null;

  @minLength(1)
  manufacturer?: string | null;

  @minLength(1)
  manufacturer_part_number?: string | null;

  @minLength(1)
  supplier_part_number?: string | null;

  @minLength(1)
  specification_reference?: string | null;

  @minLength(1)
  specification_revision?: string | null;
}

@extension("x-inline", true)
union BomRowUnit {
  "pcs",
}

@@example(
  BomRow,
  #{
    level: 1,
    PN: "LMP-0001",
    rev: "X1",
    qty: 1,
    title: "Base plate and pivot boss",
    material: "PETG",
    process: "fdm",
    make_buy: "make",
    supplier: null,
    mass: 313,
    unit: "pcs",
    designation: null,
    manufacturer: null,
    manufacturer_part_number: null,
    supplier_part_number: null,
    specification_reference: null,
    specification_revision: null,
  }
);
@@example(
  BomRow,
  #{
    level: 1,
    PN: "LMP-0002",
    rev: "X1",
    qty: 1,
    title: "Lower link",
    material: "Aluminum 6061-T6",
    process: "cnc",
    make_buy: "make",
    supplier: null,
    mass: 153,
    unit: "pcs",
    designation: null,
    manufacturer: null,
    manufacturer_part_number: null,
    supplier_part_number: null,
    specification_reference: null,
    specification_revision: null,
  }
);
@@example(
  BomRow,
  #{
    level: 1,
    PN: "LMP-0001",
    rev: "X1",
    qty: 1,
    title: "Base plate and pivot boss",
    material: "PETG",
    process: "fdm",
    make_buy: "make",
    supplier: null,
    mass: 313,
  }
);
