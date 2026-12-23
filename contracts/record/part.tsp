// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/cel.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/part/")
@extension(
  "x-history",
  #[
    #{
      version: "3.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/part.schema.json` moves from 2.1.0 to 3.0.0.
        """,
    },
    #{
      version: "2.1.0",
      note: """
        `record/part.schema.json` 2.1.0 adds the optional `parameter_rules`, the rules across the part's design parameters (spec 002, FR-044 and FR-049; lead decision 002-Q2; bead `bhn-fale`). It maps a rule's name, a `semantic_id` that `propertyNames` holds, to a `parameter_rule`: a `condition`, a `Common.Cel.CelExpression`, and a `message`, a `Common.text`. The flow's load checks each condition in the `part.design_parameters` scope and evaluates it: a false condition is an error finding `cel.parameters.rule_failed` with the rule's message, and a condition that compares, adds or subtracts two parameters of different dimensions is refused with `cel.parameters.dimension_mismatch`. The property is optional, so the minor version goes up. Migration note: none, because a 2.0.0 part holds no `parameter_rules`.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        `record/part.schema.json` 2.0.0 adds the optional `parameters`, the design parameters of the part's script (spec 005, FR-062, FR-063 and FR-066; decision bead `bhn-hdy4`; lead decision 005-Q4). It maps a parameter's name, a `semantic_id` that `propertyNames` holds, to a `parameter_spec`: a `description`, a `default`, `min` and `max`, an `integer` flag whose default is `false`, and a `role`, `editable` or `derived`. The three values are quantities that declare `x-dimension: any`, because the parameter names their dimension. Each refuses the interval form with a `not`, so it holds a single value; the generated models leave the `not` out and keep the one quantity shape. The record service checks that the three share a dimension and that the default lies in the range (FR-064, FR-065). A part without `parameters` validates as before.
        
        The same version adds an FDM operation's print settings, the cosmetic critical-surface role and the support trade-offs (spec 005, FR-069 to FR-072, FR-074 and FR-075; beads `bhn-mntz.1` and `bhn-mntz.2`). The changes are:
        
        - `operation.print_settings`, optional. It holds these fields:
          - `infill`: a `pattern` from `gyroid`, `cubic`, `grid`, `honeycomb`, `lines`, `triangles` and `concentric`, and a single-value `percentage` that declares `x-dimension: ratio`.
          - `walls` (at least 1), and `top_layers` and `bottom_layers` (at least 0).
          - `ironing`, optional: `enabled`, and `targets` when enabled.
          - `basis`: `recommended` or `override`, and `override` needs a `reason`.
          - `rationale`: at least one requirement or load id, and `text`.
          - `modifiers`, optional: each has an `id`, a `target`, a `reason` and at least one overriding setting.
        
          A new conditional of the operation's `allOf` refuses `print_settings` on an operation whose `kind` isn't `fdm`, a purchase among them.
        - `critical_surface.role` gains `cosmetic`, and a cosmetic surface states `marked_by`, `user` or `derived`, in a new conditional.
        - `supports.tradeoffs`, optional: each names a cosmetic `surface` by its id, the contact `region` it accepts, a `reason` and an optional `decision`.
        
        The schema can't refuse two modifiers with one `id`, or two trade-offs with one `surface` and one `region`: JSON Schema compares whole items only. The record service refuses both (`record/rules/print_settings.py`). A part with none of the new fields validates as before.
        
        Every change only widens what 1.6.0 accepted: 1.6.0 objects are closed, so no 1.6.0 part holds `parameters`, `print_settings`, `marked_by` or `tradeoffs`, and none has a `cosmetic` role, so no new conditional matches it. It is a minor change in fact, and the major version announces a false positive. Spec 005 FR-044 lists `record/part` as the third major-bump exception beside `record/decision` and `record/manufacturing-capabilities`, and FR-066 and FR-076 point at it: a minor bump would need a checker allowance, which is out of scope. The breaking-change check against `main` reports `/$defs/operation/allOf/0` as `schema-constrained`, because it can't prove that a new conditional widens the schema, and `/$defs/critical_surface` and `/$defs/supports` as `unproven-change`, because a `oneOf` with an open fact references both. As for `record/decision` 2.0.0 and `record/manufacturing-capabilities` 2.0.0, the major announces the reports instead of a checker allowance. Migration note: none. Validation reads the one bundled schema and compares no major version.
        """,
    },
    #{
      version: "1.6.0",
      note: """
        `record/part.schema.json` 1.6.0 adds the optional `setup.stock.coating`, a `text_fact`: the stock's coating or film, `none` for uncoated stock. `record/manufacturing-selection.schema.json` 1.2.0 adds the optional `stock` to a route step, with at least one of `thickness` (a `length`) and `coating` (a `text_fact`). Both follow the prototype's PR #346 (spec 013, IR-065, bead bhn-h0b4.speckit.implement.2). Selection reads a cutting approval against the stock's coating, and an absent coating stays unknown. Both changes are additive, so a minor bump each. Migration note: none.
        """,
    },
    #{
      version: "1.5.0",
      note: """
        `record/part.schema.json` 1.5.0 declares `x-dimension` on its 10 quantity properties (spec 005, FR-053; lead decision 005-Q3). An existing part's `dimensions` (spec 006, ledger 006-M4), a purchase's and a stock's `thickness`, a workholding's `allowable_deformation`, an access tool's `diameter` and `reach`, a support's `allowance` and a machining `allowance.amount` are a `length`, and the allowance amount may also be a `ratio`, for a shrinkage allowance given as a fraction of the dimension. A workholding's `clamping_force` is a `force`. The intent's `service.life` is a `time` or a `cycle_count`. This is the one exception of FR-060 to FR-046: the Python validator gives `record.unit_dimension_mismatch` for a listed unit of the wrong dimension, and the generated TypeScript validators accept it (FR-086). The validator keyword lands with bead `bhn-gi0j`. Migration note: none, apart from a quantity whose unit has the wrong dimension for its field.
        """,
    },
    #{
      version: "1.4.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "1.4.0",
      note: """
        `record/part.schema.json` 1.4.0 adds the optional `bought_geometry`, the facts of a bought part's geometry (spec 005, FR-011, FR-014, FR-015 and FR-082). The core derives a bought part's fidelity basis from these facts, so the record holds the facts and not a level (FR-016). The changes are:
        
        - `dimension_source` holds a `kind`, a `dimension_source_kind` of `datasheet`, `measurement` or `customer`, and a `reference`. It may hold a `url`, which needs `accessed`, and an `artifact`, which needs `sha256`. A datasheet needs a `url` or an `artifact`, and a measurement or a customer statement needs `by` and `date`.
        - `step`, a `bought_step`, holds an `origin`, a `step_origin` of `supplier` or `generated`, and the STEP file's `sha256`. It needs a `url`, which needs `accessed`, or an `artifact`. A generated STEP needs `verified`, a `Common.source`. A second conditional of `bought_step` holds the `url` of `verified`, when it names one, to `Common.public_url`. A `Common.source` url anywhere else keeps its rule. The conditional sits in a `then`, so the CEL scope still types `verified` as a `Common.source`. A STEP named by its sha256 and its url, with no artifact, validates, and its bytes are never checked (FR-015).
        - Each `url` the change adds is a `Common.public_url`, which refuses userinfo, and each `artifact` is a `Common.artifact_path`, so it is relative to `hw/` and holds no `..` segment.
        - A third conditional joins the root `allOf`. It allows `bought_geometry` only with `make_buy: buy`.
        
        The breaking-change check against `main` reports `/allOf/2` as `schema-constrained`. The change still widens the schema. The new `if` needs `bought_geometry`, and a 1.3.0 part is a closed object that doesn't hold it, so the `then` never applies to a 1.3.0 part. With no release tag reachable the check skips, so the widening is argued here and raises the minor version. Spec 005's `parameters` (bead `bhn-e3i7`) shares this bump. `bought_geometry` holds no quantity, so spec 005's `x-dimension` sweep (bead `bhn-o2v1`) has nothing to declare on it. The generated Python model keeps the `anyOf` of `url` or `artifact` as two models, `BoughtStep1` and `BoughtStep2`. It leaves out the `if` conditionals, the `dependentRequired` rules and the `not` of `public_url`. The record store checks each document against its schema before it builds the model. Migration note: none. A part record without `bought_geometry` keeps its bytes and validates.
        """,
    },
    #{
      version: "1.3.0",
      note: """
        `record/part.schema.json` 1.3.0 records pre-existing equipment and a bought part's class (spec 006, FR-004 and FR-037, prototype PR #333). The changes are:
        
        - `make_buy` gains `existing`, for equipment the product mounts onto that isn't part of the device.
        - The optional `existing` holds `dimensions` in #333's form. It is a `Common.quantity_fact` whose `status` is `known` and whose value has `lower` and `upper`, so a single value or an open fact is refused. Its `basis` is `measured`, `standard`, `user_declared` or `assumed`, and a `not` refuses the other four values of `Common.basis`. Its `sources` hold at least one source, as every known fact's do.
        - The optional `purchased_class` is `fasteners`, `inserts`, `bearings_and_shafts`, `retaining`, `springs`, `electrical` or `other`. An absent class reads as `other`.
        - A root `allOf` holds two conditionals. The first makes an existing part require `existing` and refuses its `supplier`, `procurement`, `manufacture` and `intent`, and its `else` refuses `existing` on any other part. The second allows `purchased_class` only with `make_buy: buy`.
        
        The breaking-change check against `main` reports `/allOf/0` and `/allOf/1` as `schema-constrained`. The change still widens the schema (spec 006, research R2):
        
        - the new `make_buy` value is an enum widening;
        - the first `if` matches only `make_buy: existing`, which 1.2.0 refused, so its `then` never applies to a 1.2.0 part;
        - its `else` refuses `existing`, and the second `if` needs `purchased_class`. A 1.2.0 part is a closed object that holds neither property.
        
        With no release tag reachable the check skips, so the widening is argued here and raises the minor version. Spec 005's `bought_geometry` and `parameters` (beads `bhn-2mse` and `bhn-e3i7`) take the next minor. Spec 005's `x-dimension` sweep (bead `bhn-o2v1`) lands after this change, so it declares `x-dimension` on `existing.dimensions` (ledger 006-M4). The generated Python model carries the `quantity_fact` shape only: the range's bounds, the basis refusal and both conditionals are in the published schema and the Ajv validator. The record store checks each document against its schema before it builds the model. A consumer that switches on `make_buy` must handle `existing`. Migration note: none.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `record/part.schema.json` 1.2.0 lets a purchase name a commodity designation (prototype PR #331). `purchase` gains the optional `designation` and `reference_catalogue`, and `identity` leaves `required`. An `anyOf` asks for `identity` or `designation` instead. The breaking-change check reports a new `anyOf` as `branches-reduced`. The change still widens the schema: every purchase that 1.1.0 accepted names an `identity`, so it meets the first branch. With no release tag reachable the check skips, so the widening is argued here and raises the minor version. The new `designation` definition is a `oneOf` whose two branches differ in their `kind` constant, so they are disjoint.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/part.schema.json` 1.1.0 added the optional `render`, `shown`, `ghost` or `hidden`, where an absent value means `shown` (prototype PR #332). The change is additive, so it raised the minor version.
        """,
    }
  ]
)
namespace Records.Part;

/** One part's record, design/parts/<PN>/part.yaml: identity and revision, material, process and finish, whether it is made or bought, its drawing, how it is manufactured, and its design intent. */
@summary("benchhand part record (design/parts/<PN>/part.yaml)")
@id("https://benchhand.dev/contracts/record/part.schema.json")
@extension("x-version", "3.0.0")
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{ make_buy: #{ `const`: "existing" } },
        required: #["make_buy"],
      },
      then: #{
        required: #["existing"],
        not: #{
          anyOf: #[
            #{ required: #["supplier"] },
            #{ required: #["procurement"] },
            #{ required: #["manufacture"] },
            #{ required: #["intent"] }
          ],
        },
      },
      `else`: #{ not: #{ required: #["existing"] } },
    },
    #{
      `if`: #{ required: #["purchased_class"] },
      then: #{ properties: #{ make_buy: #{ `const`: "buy" } } },
    },
    #{
      `if`: #{ required: #["bought_geometry"] },
      then: #{ properties: #{ make_buy: #{ `const`: "buy" } } },
    }
  ]
)
model Part {
  PN: Common.pn;
  rev: Common.revision;

  @minLength(1)
  title: string;

  /** A declaration of the part's material, kept for BOM and drawings; it is not a sourced grade or property. intent.material_profile names the qualified profile */
  @minLength(1)
  material: string;

  /** The scalar label of the primary process; intent.route is the authority for the operations */
  process: Common.primary_process;

  @minLength(1)
  finish: string;

  /** grams */
  @minValueExclusive(0)
  @maxValue(10000000)
  @extension("x-plausible", #{ max: 50000 })
  mass_target: float64 | null;

  /** Sourcing authority. existing marks equipment the product mounts onto or interfaces with that is not part of the device: it needs no SKU, no purchase and no manufacture, and is not built */
  make_buy: PartMakeBuy;

  @minLength(1)
  supplier?: string | null;

  @uniqueItems
  decisions?: Common.decision[];

  /** Frame of model.py's geometry: assembly_zero (default) is assembly coordinates at the zero joint pose, one identity-placed occurrence only; part_local is the definition's own origin and axes, placed by each occurrence */
  model_frame?: PartModelFrame;

  /** The part's form type for the form check; absent means solid, and only a solid part is judged block_like */
  form_class?: enum {
    solid,
    frame,
    plate,
    skeleton,
    shell,
  };

  transparency?: PartTransparency;
  render?: PartRender;
  procurement?: Drawing.procurement;
  drawing?: Drawing.part_drawing;

  /** How a custom-made part is manufactured relative to its installed definition. Absent: relationship same, compared to 1e-9 relative volume, default mesh. */
  @extension(
    "if",
    #{ properties: #{ relationship: #{ `const`: "different" } } }
  )
  @extension(
    "then",
    #{
      required: #["state", "reason", "decision"],
      anyOf: #[
        #{ required: #["volume_rel_tolerance"] },
        #{ required: #["volume_abs_tolerance_mm3"] }
      ],
    }
  )
  @extension(
    "else",
    #{
      not: #{
        anyOf: #[
          #{ required: #["state"] },
          #{ required: #["reason"] },
          #{ required: #["decision"] },
          #{ required: #["volume_rel_tolerance"] },
          #{ required: #["volume_abs_tolerance_mm3"] }
        ],
      },
    }
  )
  manufacture?: {
    /** same: made in its installed shape; different: model.py build_manufacture(params) defines the manufacturing state */
    relationship: "same" | "different";

    /** name of the manufacturing state, such as flat */
    @pattern("^[a-z][a-z0-9_]*$")
    state?: string;

    /** why the states differ, such as elastic_bending */
    @pattern("^[a-z][a-z0-9_]*$")
    reason?: string;

    /** the decision record approving the difference */
    decision?: Common.decision;

    /** allowed |V_manufactured - V_installed| / V_installed */
    @minValueExclusive(0)
    @maxValue(0.1)
    @extension("x-plausible", #{ max: 0.01 })
    volume_rel_tolerance?: float64;

    /** absolute floor of the allowed volume difference */
    @minValueExclusive(0)
    @maxValue(1000)
    @extension("x-plausible", #{ max: 10 })
    volume_abs_tolerance_mm3?: float64;

    /** FDM part.stl tessellation, overriding the layout default (0.05 mm, 0.1 rad) */
    @minProperties(1)
    mesh?: {
      @minValue(0.001)
      @maxValue(1)
      @extension("x-plausible", #{ min: 0.01, max: 0.2 })
      linear_deflection_mm?: float64 = 0.05;

      @minValueExclusive(0)
      @maxValue(3.141592653589793)
      @extension("x-plausible", #{ min: 0.05, max: 0.5 })
      angular_deflection_rad?: float64 = 0.1;
    };
  };

  intent?: intent;

  /** Pre-existing equipment (make_buy existing only): where its interface dimensions come from */
  existing?: existing;

  purchased_class?: purchased_class;
  bought_geometry?: bought_geometry;

  /** The design parameters of the part's script, by name (decision bhn-hdy4; spec 005, FR-062, FR-063). Absent means the part states none, which is valid (FR-066). Each name is a semantic_id */
  @extension(
    "propertyNames",
    #{ $ref: "common.schema.json#/$defs/semantic_id" }
  )
  parameters?: Record<parameter_spec>;

  /** The rules across the part's design parameters, by name (spec 002, FR-044; lead decision 002-Q2), such as a hole that must stay clear of a boss. The flow's load checks each condition in spec 002's design_parameters scope and evaluates it: a false condition is an error finding with the rule's message, and the load goes on. Each name is a semantic_id */
  @extension(
    "propertyNames",
    #{ $ref: "common.schema.json#/$defs/semantic_id" }
  )
  parameter_rules?: Record<parameter_rule>;
}

/** One rule across a part's design parameters: a condition that must hold, and the message a false condition reports. The condition sees the part's parameters with each default, min and max in its dimension's canonical unit, and may not compare, add or subtract two parameters of different dimensions (spec 002, FR-044). The message is design text: the host bounds it and escapes its control characters, and the finding names the parameters, never their values (FR-049) */
model parameter_rule {
  /** a bool expression over part.parameters, such as part.parameters.boss_diameter.default.value - part.parameters.hole_diameter.default.value >= 4.0 behind its has() guards */
  condition: global.Common.Cel.CelExpression;

  /** what a false condition reports */
  message: Common.text;
}

/** One design parameter of a part's script: what it sets, the value the part is built with, the range a user may set, whether it must be whole, and whether the user may change it (editable) or the script computes it (derived). default, min and max are single values, never intervals. The record holds the default (lead decision 005-Q4); the record service checks that the three share a dimension and that the default lies in the range (FR-064, FR-065) */
model parameter_spec {
  /** what the parameter sets */
  description: Common.text;

  /** the value the part is built with */
  @extension("not", single_value)
  @extension("x-dimension", "any")
  default: Common.quantity_alias;

  /** the smallest value a user may set */
  @extension("not", single_value)
  @extension("x-dimension", "any")
  min: Common.quantity_alias;

  /** the largest value a user may set */
  @extension("not", single_value)
  @extension("x-dimension", "any")
  max: Common.quantity_alias;

  /** whether the value must be whole in its stated unit */
  integer?: boolean = false;

  role: parameter_role;
}

/** A quantity's interval form, which a single-value quantity property refuses with `not`. The generated models leave `not` out, so they keep the one quantity shape */
const single_value = #{
  anyOf: #[#{ required: #["lower"] }, #{ required: #["upper"] }],
};

/** editable: the user may change the parameter; derived: the part's script computes it */
union parameter_role {
  "editable",
  "derived",
}

@extension("x-inline", true)
enum PartMakeBuy {
  make,
  buy,
  existing,
}

/** Pre-existing equipment (make_buy existing): where its interface dimensions come from. dimensions is a known range (lower and upper, never a single value) that is measured, from a standard, declared by the user, or assumed under a named assumption */
model existing {
  /** A known fact whose value is a range with lower and upper, and whose basis is measured, standard, user_declared or assumed */
  @extension(
    "properties",
    #{
      status: #{ `const`: "known" },
      value: #{ required: #["lower", "upper"] },
      basis: #{
        type: "string",
        not: #{
          `enum`: #["supplier_typical", "allowable", "estimate", "calculated"],
        },
      },
    }
  )
  @extension("x-dimension", "length")
  dimensions: Common.quantity_fact;
}

/** A bought part's product-tree subgroup under [Purchased] (make_buy buy only); an absent class reads as other */
union purchased_class {
  "fasteners",
  "inserts",
  "bearings_and_shafts",
  "retaining",
  "springs",
  "electrical",
  "other",
}

/** A bought part's geometry facts (make_buy buy only): where its dimensions come from, and the STEP that models it. No fidelity level is stored; the core derives the part's basis from these facts and the part folder's model.py */
model bought_geometry {
  dimension_source?: dimension_source;
  step?: bought_step;
}

/** Where a bought part's dimensions come from. A datasheet names its published url (with the date it was read) or a frozen artifact (with its sha256); a measurement or a customer statement names who made it and when */
@extension("dependentRequired", #{ artifact: #["sha256"], url: #["accessed"] })
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "datasheet" } } },
      then: #{
        anyOf: #[#{ required: #["url"] }, #{ required: #["artifact"] }],
      },
    },
    #{
      `if`: #{
        properties: #{ kind: #{ `enum`: #["measurement", "customer"] } },
      },
      then: #{ required: #["by", "date"] },
    }
  ]
)
model dimension_source {
  kind: dimension_source_kind;

  /** the document, the measurement or the statement the dimensions come from */
  reference: Common.text;

  /** where the datasheet is published */
  url?: Common.public_url;

  /** the date the url was read */
  accessed?: Common.date;

  /** a frozen copy of the document */
  artifact?: Common.artifact_path;

  sha256?: Common.sha256;

  /** who measured or stated the dimensions */
  by?: Common.text;

  /** when the dimensions were measured or stated */
  date?: Common.date;
}

union dimension_source_kind {
  "datasheet",
  "measurement",
  "customer",
}

/** The STEP that models a bought part, identified by its sha256: a supplier STEP, or a generated STEP that the maker verified. It names the url it was downloaded from (with the date) or a committed artifact. Naming an artifact freezes its bytes as required evidence; a STEP with no artifact is never checked for bytes */
@extension("dependentRequired", #{ url: #["accessed"] })
@extension("anyOf", #[#{ required: #["url"] }, #{ required: #["artifact"] }])
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ origin: #{ `const`: "generated" } } },
      then: #{ required: #["verified"] },
    },
    #{
      `if`: #{ required: #["verified"] },
      then: #{
        properties: #{
          verified: #{
            properties: #{
              url: #{ $ref: "common.schema.json#/$defs/public_url" },
            },
          },
        },
      },
    }
  ]
)
model bought_step {
  origin: step_origin;

  /** the sha256 of the STEP file's bytes, which identifies it with or without an artifact */
  sha256: Common.sha256;

  /** where the STEP was downloaded */
  url?: Common.public_url;

  /** the date the url was read */
  accessed?: Common.date;

  /** the committed STEP file, when the supplier's terms allow it */
  artifact?: Common.artifact_path;

  /** for a generated STEP: the maker's verification of it. The second conditional holds its url, when it names one, to Common.public_url, so it carries no userinfo; Common.source's url is left as it is */
  verified?: Common.source;
}

/** Where a STEP comes from: the supplier, or generated, which needs the maker's verification */
union step_origin {
  "supplier",
  "generated",
}

@extension("x-inline", true)
enum PartModelFrame {
  assembly_zero,
  part_local,
}

/** How much light the part passes; absent means opaque. Only a transparent part is see-through to the visibility check. An optical requirement is a hard selection constraint met by a purchased transparent part or identified transparent stock on a suitable route, never by an opaque process */
@extension("x-inline", true)
enum PartTransparency {
  opaque,
  translucent,
  transparent,
}

/** How a render or a motion render draws the part by default; absent means shown. ghost draws it translucent with visible edges and never as an occluder, hidden leaves it out of the picture. A reference body that blocks the view is ghost or hidden. A render's own show, ghost and hide choices override it. A visibility target cannot be hidden */
@extension("x-inline", true)
enum PartRender {
  shown,
  ghost,
  hidden,
}

/** Record version 2 manufacturing intent: what the part does, the qualified material profile, the service it sees, its critical surfaces and its complete ordered route. make_buy and procurement.mode stay the sourcing authority; manufacture stays the manufacturing-state authority. A sole solid is the implicit main component; a part with several solids lists components */
model intent {
  @oneOf
  functions: PartIntentFunctions0 | Common.fact_unknown;

  /** a profile id in manufacturing/materials.yaml */
  @oneOf
  material_profile: Common.profile_id | Common.fact_open;

  /** The part's print colour as an sRGB hex string #RRGGBB (for example #FF8000 for orange). 3MF export uses it as the part's display colour */
  @maxLength(7)
  @pattern("^#[0-9A-Fa-f]{6}$")
  color?: string;

  /** the selection.yaml candidate this intent implements */
  selection?: Common.semantic_id;

  @oneOf
  service: PartIntentService0 | Common.fact_open;

  @minItems(1)
  components?: component[];

  @oneOf
  critical_surfaces: PartIntentCriticalSurfaces0 | Common.fact_open;

  @oneOf
  route: PartIntentRoute0 | Common.fact_unknown;

  @minProperties(1)
  rationale?: {
    decision?: Common.decision;
    selection?: Common.semantic_id;
    alternatives?: Common.texts;
    tradeoffs?: Common.text;
  };
}

@extension("x-inline", true)
@minItems(1)
model PartIntentFunctions0 is Common.function_entry[];

@extension("x-inline", true)
@extension("minProperties", 1)
model PartIntentService0 {
  requirements?: Common.requirement_ids;

  /** product.yaml use_case.loads ids */
  loads?: Common.semantic_ids;

  environment?: Common.text;
  duty?: Common.text;

  @extension("x-dimension", #["time", "cycle_count"])
  life?: Common.quantity_fact;

  /** where this part's service differs from the product use case */
  differences?: Common.text;
}

@extension("x-inline", true)
@minItems(1)
model PartIntentCriticalSurfaces0 is critical_surface[];

@extension("x-inline", true)
@minItems(1)
model PartIntentRoute0 is operation[];

/** One disconnected solid of the part, bound by an interior witness point in the native manufacturing frame (mm) or a semantic locator; every solid binds exactly once. Equivalent members list their multiplicity */
@extension("oneOf", #[#{ required: #["witness"] }, #{ required: #["locator"] }])
@extension("x-keyword-order", #["oneOf", "properties"])
model component {
  id: Common.semantic_id;
  witness?: Common.vector;
  locator?: Common.target;

  @oneOf
  material_profile?: Common.profile_id | Common.fact_open;

  @minItems(1)
  functions?: Common.function_entry[];

  @minValue(1)
  multiplicity?: integer;

  note?: Common.text;
}

/** A surface of the part that matters to its function or, as role cosmetic, to how it looks in use. A cosmetic surface states whether the user marked it or a tool derived it (spec 005, FR-074) */
@extension(
  "if",
  #{ properties: #{ role: #{ `const`: "cosmetic" } }, required: #["role"] }
)
@extension("then", #{ required: #["marked_by"] })
model critical_surface {
  id: Common.semantic_id;
  feature: Common.semantic_id;
  region?: Common.semantic_id;
  component?: Common.semantic_id;

  /** cosmetic: the face is visible in use, so supports may not touch it without a trade-off (FR-074, FR-075) */
  role:
    | "datum"
    | "bore"
    | "seat"
    | "journal"
    | "running"
    | "sliding"
    | "flank"
    | "cam"
    | "seal"
    | "fastener"
    | "locating"
    | "optical"
    | "cosmetic"
    | "other";

  /** who marked a cosmetic surface: the user, or a tool that derived it */
  marked_by?: "user" | "derived";

  @minItems(1)
  @uniqueItems
  interfaces?: Common.interface_id[];

  requirements?: Common.requirement_ids;

  @minItems(1)
  criteria?: Common.criterion[];

  finish?: Common.text;

  /** the route inspection id that verifies it */
  inspection?: Common.semantic_id;

  dimension_state: Common.dimension_state;
}

/** One route operation, in route order: the previous operation is its predecessor unless depends_on names the true dependencies. A made operation names its capability profile or why it is unknown; a purchase names its identity or designation, specification and ratings */
@extension("if", #{ properties: #{ kind: #{ `const`: "purchased" } } })
@extension(
  "then",
  #{
    required: #["purchase"],
    not: #{
      anyOf: #[
        #{ required: #["capability"] },
        #{ required: #["supports"] },
        #{ required: #["orientation"] }
      ],
    },
  }
)
@extension(
  "else",
  #{ required: #["capability"], not: #{ required: #["purchase"] } }
)
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "fdm" } } },
      `else`: #{
        properties: #{ print_settings: #{ not: #{ type: "object" } } },
      },
    }
  ]
)
model operation {
  id: Common.semantic_id;
  kind: Common.route_kind;
  title?: Common.text;

  @oneOf
  capability?: Common.profile_id | Common.fact_unknown;

  provider?: "local" | "outsourced";
  supplier?: Common.text;
  components?: Common.semantic_ids;
  depends_on?: Common.semantic_ids;

  /** stock, or the output_state of an earlier operation */
  input_state?: Common.semantic_id;

  /** installed, part.yaml manufacture.state, or an intermediate state */
  output_state?: Common.semantic_id;

  material_state_in?: Common.text;
  material_state_out?: Common.text;

  @minItems(1)
  targets?: Common.target[];

  setup?: setup;

  @oneOf
  orientation?: orientation | Common.fact_open;

  @oneOf
  supports?: supports | Common.fact_open;

  @minItems(1)
  allowances?: allowance[];

  post_processing?: Common.texts;

  @minItems(1)
  inspection?: inspection[];

  requirements?: Common.requirement_ids;

  @minItems(1)
  criteria?: Common.criterion[];

  @minItems(1)
  @uniqueItems
  evidence?: Common.evidence_id[];

  purchase?: purchase;

  /** an FDM operation's print settings; any other kind, a purchase among them, carries none (spec 005, FR-069) */
  print_settings?: print_settings;
}

/** An FDM operation's print settings: infill, walls, top and bottom layers and ironing, whether they are the recommendation or the user's override, the requirements or loads they serve, and the modifier regions that override them (spec 005, FR-069 to FR-072). Each modifier id is unique in its list; the record service refuses a repeated id, which the schema can't. The settings are never written into a 3MF (FR-076) */
@extension("if", #{ properties: #{ basis: #{ `const`: "override" } } })
@extension("then", #{ required: #["reason"] })
model print_settings {
  infill: infill;
  walls: wall_count;
  top_layers: layer_count;
  bottom_layers: layer_count;
  ironing?: ironing;

  /** recommended: the settings the tools recommend; override: the user's own, with the reason */
  basis: "recommended" | "override";

  rationale: print_rationale;

  /** why the user overrode the recommendation */
  reason?: Common.text;

  @minItems(1)
  modifiers?: print_modifier[];
}

/** The infill: its pattern and how full it is. A new pattern is a minor bump */
model infill {
  pattern: infill_pattern;

  /** how full the infill is, a ratio such as 20 percent; the record service checks it lies in 0 to 100 percent (FR-073) */
  @extension("not", single_value)
  @extension("x-dimension", "ratio")
  percentage: Common.quantity_alias;
}

union infill_pattern {
  "gyroid",
  "cubic",
  "grid",
  "honeycomb",
  "lines",
  "triangles",
  "concentric",
}

/** the wall (perimeter) count */
@minValue(1)
scalar wall_count extends integer;

/** a solid layer count */
@minValue(0)
scalar layer_count extends integer;

/** Ironing: whether it is on and, when it is, the faces it smooths (FR-072) */
@extension("if", #{ properties: #{ enabled: #{ `const`: true } } })
@extension("then", #{ required: #["targets"] })
model ironing {
  enabled: boolean;

  @minItems(1)
  targets?: Common.target[];
}

/** Why the settings are what they are: at least one requirement or load they serve, and the reasoning (FR-070) */
@extension(
  "anyOf",
  #[#{ required: #["requirements"] }, #{ required: #["loads"] }]
)
model print_rationale {
  requirements?: Common.requirement_ids;

  /** product.yaml use_case.loads ids */
  loads?: Common.semantic_ids;

  text: Common.text;
}

/** A modifier region: a feature-tied part of the print that overrides at least one of the operation's settings (FR-071) */
@extension(
  "anyOf",
  #[
    #{ required: #["infill"] },
    #{ required: #["walls"] },
    #{ required: #["top_layers"] },
    #{ required: #["bottom_layers"] }
  ]
)
model print_modifier {
  id: Common.semantic_id;
  target: Common.target;
  reason: Common.text;
  infill?: infill;
  walls?: wall_count;
  top_layers?: layer_count;
  bottom_layers?: layer_count;
}

/** Traceable purchase criteria: the identity, specification and ratings that make a bought item the right one, never an unidentified description. A commodity item names a designation instead of, or beside, an identity */
@extension(
  "anyOf",
  #[#{ required: #["identity"] }, #{ required: #["designation"] }]
)
model purchase {
  /** manufacturer and part number (kind manufacturer_pn), or a free-text identification */
  identity?: Common.text_fact;

  designation?: designation;

  /** Non-binding example listings of a commodity item (vendor, part number, URL). They show where the item can be found and never restrict the supplier */
  @minItems(1)
  reference_catalogue?: {
    vendor: Common.text;
    part_number: Common.text;

    @pattern("^https?://")
    url?: string;
  }[];

  /** material grade, standard or datasheet the item conforms to */
  specification: Common.text_fact;

  /** load, speed, temperature or other ratings */
  ratings: Common.text_fact;

  /** optical grade and transmission, for a transparent item */
  optical?: Common.text_fact;

  @extension("x-dimension", "length")
  thickness?: Common.quantity_fact;

  /** a named supplier, or `commodity` (any supplier) for a standard or family designation */
  availability?: Common.text_fact;

  supplier_evidence?: Common.sources;
}

/** A commodity item identified by standard or family instead of a vendor part number. standard_designation names the standard (ISO 4762, ISO 7380, ISO 4032, ISO 7089, ISO 8734 ...), size, length, property class or material and finish; family_designation covers items no ISO standard defines, such as a heat-set insert (thread, length, outside diameter, recommended hole) */
@oneOf
union designation {
  PartDesignation0,
  PartDesignation1,
}

/** A part standard and its designation items: size; length in mm, or not_applicable for an item without a length (a nut, a washer); property_class, the strength class or material (8.8, A2-70, 300 HV); and an optional finish */
@extension("x-inline", true)
model PartDesignation0 {
  kind: "standard_designation";

  // The prototype's Python regex `\s\S.*$`, spelled out so ECMAScript and Python read it alike: Python's
  // whitespace set (it has \x1c-\x1f and \x85 but not \ufeff) and one optional trailing newline.
  @pattern("^(ISO|DIN|EN|ASME|ANSI|JIS)[\\t\\n\\v\\f\\r\\u001c-\\u001f \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000][^\\t\\n\\v\\f\\r\\u001c-\\u001f \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000][^\\n]*\\n?$")
  standard: string;

  @minLength(1)
  size: string;

  @oneOf
  length: PartDesignation0Length0 | "not_applicable";

  @minLength(1)
  property_class: string;

  @minLength(1)
  finish?: string;
}

@extension("x-inline", true)
@minValueExclusive(0)
scalar PartDesignation0Length0 extends float64;

/** A commodity family no ISO standard defines, such as heat_set_insert: its thread, and its length, outside diameter and recommended hole in mm */
@extension("x-inline", true)
model PartDesignation1 {
  kind: "family_designation";

  @minLength(1)
  family: string;

  @minLength(1)
  thread: string;

  @minValueExclusive(0)
  length: float64;

  @minValueExclusive(0)
  outside_diameter: float64;

  @minValueExclusive(0)
  recommended_hole: float64;

  @minLength(1)
  material?: string;

  @minLength(1)
  finish?: string;
}

/** Stock, datums, workholding and access of one operation. Nothing here is guessed from a bounding box */
@extension("minProperties", 1)
model setup {
  @minProperties(1)
  stock?: {
    @oneOf
    material_profile?: Common.profile_id | Common.fact_open;

    grade?: Common.text_fact;
    form?: Common.text_fact;
    dimensions?: Common.text_fact;

    @extension("x-dimension", "length")
    thickness?: Common.quantity_fact;

    /** the stock's coating or film, "none" for uncoated stock; a cutting approval must name the same */
    coating?: Common.text_fact;

    state?: Common.text;
    supplier?: Common.text;
  };

  datums?: Common.semantic_ids;
  workholding?: {
    method: Common.text_fact;

    @minItems(1)
    contact_regions?: Common.target[];

    fixture?: Common.text;

    @extension("x-dimension", "force")
    clamping_force?: Common.quantity_fact;

    @extension("x-dimension", "length")
    allowable_deformation?: Common.quantity_fact;
  };

  @minProperties(1)
  access?: {
    sides?: Common.texts;

    @minItems(1)
    tools?: {
      description: Common.text;
      capability?: Common.profile_id;

      @extension("x-dimension", "length")
      diameter?: Common.quantity_fact;

      @extension("x-dimension", "length")
      reach?: Common.quantity_fact;

      holder?: Common.text_fact;
    }[];
  };

  inspection_access?: Common.text_fact;
}

/** The fixed manufacturing orientation in the native manufacture frame: a proper rotation, as a unit quaternion [w, x, y, z] or an axis and angle. An approved orientation names its decision; an envelope auto-fit is never approved */
@extension("if", #{ properties: #{ status: #{ `const`: "approved" } } })
@extension("then", #{ required: #["decision"] })
model orientation {
  status: "proposed" | "approved";

  @oneOf
  rotation:
    | {
        @minItems(4)
        @maxItems(4)
        quaternion: float64[];
      }
    | {
        axis: Common.vector;
        angle_deg: float64;
      };

  decision?: Common.decision;
  selection?: Common.semantic_id;
  note?: Common.text;
}

/** Where supports start, touch and come off. reachable_noncritical keeps them on reachable non-critical surfaces; finished_critical names the finishing, allowance and inspection that restore a critical surface. Absent supports are unknown, never none */
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{ strategy: #{ `const`: "reachable_noncritical" } },
      },
      then: #{ required: #["contact_regions", "removal"] },
    },
    #{
      `if`: #{ properties: #{ strategy: #{ `const`: "finished_critical" } } },
      then: #{
        required: #[
          "contact_regions",
          "removal",
          "allowance",
          "finish",
          "inspection"
        ],
      },
    }
  ]
)
model supports {
  strategy: "none" | "reachable_noncritical" | "finished_critical";

  @minItems(1)
  start_regions?: Common.target[];

  @minItems(1)
  contact_regions?: Common.target[];

  material?: Common.text;
  removal?: {
    tools: Common.texts;
    access: Common.text;
    path?: Common.text;
  };

  @minItems(1)
  affected_surfaces?: Common.target[];

  @extension("x-dimension", "length")
  allowance?: Common.quantity_alias;

  finish?: Common.text;
  inspection?: Common.semantic_ids;

  /** The appearance trade-offs: each accepts supports on one contact region of a cosmetic surface, one entry per region (FR-075). The record service refuses two entries with one surface and one region, which the schema can't */
  @minItems(1)
  tradeoffs?: support_tradeoff[];
}

/** Why an approved pose keeps supports on one contact region of a cosmetic surface (FR-075) */
model support_tradeoff {
  /** the critical_surfaces id of the cosmetic surface */
  surface: Common.semantic_id;

  /** the contact region the trade-off accepts */
  region: Common.target;

  reason: Common.text;
  decision?: Common.decision;
}

model allowance {
  feature: Common.semantic_id;
  region?: Common.semantic_id;
  dimension?: Common.semantic_id;

  @extension("x-dimension", #["length", "ratio"])
  amount: Common.quantity_alias;

  purpose:
    | "stock"
    | "finish"
    | "coating"
    | "support_removal"
    | "shrinkage"
    | "other";
  limits?: Common.text;
  source: Common.source;
}

model inspection {
  id: Common.semantic_id;
  feature?: Common.semantic_id;
  region?: Common.semantic_id;
  requirement?: Common.requirement_id;
  criterion?: Common.criterion;
  method: Common.text;
  instrument?: Common.text;
  capability?: Common.profile_id;
  state: Common.dimension_state;

  /** true when a representative coupon or test piece is the inspected item */
  coupon?: boolean;

  @minItems(1)
  @uniqueItems
  evidence?: Common.evidence_id[];
}

@@example(
  Part,
  #{
    PN: "LMP-0011",
    rev: "X1",
    title: "Retaining ring DIN 471 - 5x0.6",
    material: "Spring steel C60S",
    process: "purchased",
    finish: "Phosphated and oiled",
    mass_target: 0.081,
    make_buy: PartMakeBuy.buy,
    purchased_class: "retaining",
    supplier: null,
    decisions: #["DR-004"],
    model_frame: PartModelFrame.part_local,
    procurement: #{
      mode: Drawing.DrawingProcurementMode.catalog,
      manufacturer: "Beneri",
      designation: "Retaining ring DIN 471 - 5x0.6, spring steel C60S, phosphated and oiled",
      standard: "DIN 471",
      specification: #{
        reference: "Beneri DIN 471 datasheet",
        revision: "undated, retrieved 2026-10-27",
        url: "https://www.beneri.com/files/schedetecniche/7f91c971879a15a58dd911afa79f2fba.pdf",
        sha256: "0fe9e28736fde2bd995a269da97c057a612a5ed72fa4c5bdcafd7cf95e0a6baf",
      },
    },
    intent: #{
      functions: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-022",
      },
      material_profile: #{
        status: "unknown",
        reason: "not recorded before record version 2; the legacy material Spring steel C60S is a declaration, not a sourced grade",
        question: "Q-022",
      },
      service: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-022",
      },
      critical_surfaces: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-022",
      },
      route: #[
        #{
          id: "buy",
          kind: "purchased",
          title: "Buy the DIN 471 - 5x0.6 retaining ring",
          output_state: "installed",
          purchase: #{
            identity: #{
              status: "known",
              value: "DIN 471 - 5x0.6",
              basis: "standard",
              sources: #[
                #{
                  kind: "datasheet",
                  reference: "Beneri DIN 471 datasheet",
                  revision: "undated, retrieved 2026-10-27",
                  url: "https://www.beneri.com/files/schedetecniche/7f91c971879a15a58dd911afa79f2fba.pdf",
                  accessed: "2026-10-27",
                }
              ],
            },
            specification: #{
              status: "known",
              value: "DIN 471 - 5x0.6, spring steel C60S, phosphated and oiled, per the Beneri datasheet",
              basis: "user_declared",
              sources: #[
                #{
                  kind: "datasheet",
                  reference: "Beneri DIN 471 datasheet",
                  revision: "undated, retrieved 2026-10-27",
                  url: "https://www.beneri.com/files/schedetecniche/7f91c971879a15a58dd911afa79f2fba.pdf",
                  accessed: "2026-10-27",
                }
              ],
            },
            ratings: #{
              status: "unknown",
              reason: "no load, speed or temperature rating is recorded for this item; DR-004 cites none",
              question: "Q-022",
            },
            availability: #{
              status: "unknown",
              reason: "no supplier is selected (DR-004 open items)",
              question: "Q-022",
            },
            supplier_evidence: #[
              #{
                kind: "datasheet",
                reference: "Beneri DIN 471 datasheet",
                revision: "undated, retrieved 2026-10-27",
                url: "https://www.beneri.com/files/schedetecniche/7f91c971879a15a58dd911afa79f2fba.pdf",
                accessed: "2026-10-27",
              }
            ],
          },
        }
      ],
    },
  }
);
@@example(
  Part,
  #{
    PN: "LMP-0001",
    rev: "X1",
    title: "Base plate and pivot boss",
    material: "PETG",
    process: "fdm",
    finish: "Deburr; no sharp edges",
    mass_target: 313,
    make_buy: PartMakeBuy.make,
    supplier: null,
    decisions: #["DR-002", "DR-004"],
    manufacture: #{
      relationship: "same",
      mesh: #{ linear_deflection_mm: 0.05, angular_deflection_rad: 0.1 },
    },
    drawing: #{
      type: Drawing.DrawingPartDrawingType.detail,
      tolerance_policy: "fdm_bureau",
      datum_features: #{
        A: #{
          feature: "bed_face",
          role: Drawing.DrawingPartDrawingDatumFeaturesValueRole.plane,
        },
        B: #{
          feature: "seat",
          role: Drawing.DrawingPartDrawingDatumFeaturesValueRole.axis,
        },
        C: #{
          feature: "mount_slots",
          role: Drawing.DrawingPartDrawingDatumFeaturesValueRole.clocking_feature,
        },
      },
      coordinate_frame: #{
        origin: #{ intersection: #["A", "B"] },
        z: #{ normal_to: "A", toward: "boss_top" },
        x: #{ toward: "C" },
      },
      views: #[
        #{
          id: "plan",
          kind: Drawing.DrawingViewKind.orthographic,
          normal_to: "top_face",
        },
        #{
          id: "section_profile",
          kind: Drawing.DrawingViewKind.section,
          through: "B",
        },
        #{
          id: "underside",
          kind: Drawing.DrawingViewKind.orthographic,
          opposite: "plan",
        }
      ],
      features: #{
        bed_face: #{ size: Drawing.DrawingFeatureIntentSize.general },
        seat: #{ size: Drawing.DrawingFeatureIntentSize.`interface` },
        seat_chamfer: #{ size: Drawing.DrawingFeatureIntentSize.general },
        boss_top: #{ size: Drawing.DrawingFeatureIntentSize.general },
        boss_chamfer: #{ size: Drawing.DrawingFeatureIntentSize.general },
        boss: #{ size: Drawing.DrawingFeatureIntentSize.general },
        boss_root_round: #{ size: Drawing.DrawingFeatureIntentSize.general },
        top_face: #{ size: Drawing.DrawingFeatureIntentSize.general },
        top_round: #{ size: Drawing.DrawingFeatureIntentSize.general },
        rim: #{ size: Drawing.DrawingFeatureIntentSize.general },
        bed_chamfer: #{ size: Drawing.DrawingFeatureIntentSize.general },
        cavity_outer_wall: #{ size: Drawing.DrawingFeatureIntentSize.general },
        cavity_flanks: #{ size: Drawing.DrawingFeatureIntentSize.general },
        cavity_roof: #{ size: Drawing.DrawingFeatureIntentSize.general },
        cavity_inner_wall: #{ size: Drawing.DrawingFeatureIntentSize.general },
        clip_pocket: #{ size: Drawing.DrawingFeatureIntentSize.general },
        mount_slots: #{ size: Drawing.DrawingFeatureIntentSize.general },
        mount_counterbores: #{ size: Drawing.DrawingFeatureIntentSize.general },
        foot_recesses: #{ size: Drawing.DrawingFeatureIntentSize.general },
        engraving: #{ size: Drawing.DrawingFeatureIntentSize.general },
      },
      dimensions: #[
        #{
          id: "cavity_wall_height",
          operation: Drawing.DrawingDimensionRequestOperation.length,
          features: #["cavity_outer_wall"],
        },
        #{
          id: "plate_thickness",
          operation: Drawing.DrawingDimensionRequestOperation.thickness,
          features: #["bed_face", "top_face"],
        },
        #{
          id: "cavity_roof_thickness",
          operation: Drawing.DrawingDimensionRequestOperation.thickness,
          features: #["top_face", "cavity_roof"],
        }
      ],
      geometric_tolerances: #[
        #{
          id: "seat_perpendicularity",
          characteristic: Drawing.DrawingGeometricToleranceCharacteristic.perpendicularity,
          features: #["seat"],
          zone_mm: 0.2,
          diameter_zone: true,
          datum_frame: #["A"],
        }
      ],
      edges: #{ external: #[-0.2, 0.0], internal: #[0.0, 0.2] },
      surface_texture: #{
        open: "no standard or vendor specification in the record gives an as-printed PETG roughness; the print bureau's surface specification is needed (DR-004)",
      },
      notes: #[
        #{
          kind: Drawing.DrawingPartDrawingNotesItemKind.process,
          text: "FDM, printed boss-up with datum face A on the build plate.",
        },
        #{
          kind: Drawing.DrawingPartDrawingNotesItemKind.finish,
          text: "As printed, burrs and stringing removed; the bushing seat is drilled or reamed to its limits after printing.",
        },
        #{
          kind: Drawing.DrawingPartDrawingNotesItemKind.general,
          text: "Engrave the text LMP in FreeCAD TechDraw Osifont Bold, centred on the stated position.",
          reference: "engraving",
        },
        #{
          kind: Drawing.DrawingPartDrawingNotesItemKind.inspection,
          text: "Heat-set the LMP-0008 bushing flush with the boss top after drilling (DR-004).",
        }
      ],
      manufacturing: #{
        build_direction: #{ normal_to: "A", toward: "boss_top" },
        interface_condition: Drawing.DrawingPartDrawingManufacturingInterfaceCondition.post_processed,
      },
      sheet: #{
        sizes: #[Drawing.sheet_size.A3, Drawing.sheet_size.A2],
        scale: "auto",
      },
    },
    intent: #{
      functions: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-012",
      },
      material_profile: "petg",
      service: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-012",
      },
      critical_surfaces: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-012",
      },
      route: #[
        #{
          id: "print",
          kind: "fdm",
          title: "Print the base plate and pivot boss in PETG, boss up",
          capability: "h2d",
          output_state: "printed",
          orientation: #{
            status: "proposed",
            rotation: #{ quaternion: #[1, 0, 0, 0] },
            note: "Drawing note: printed boss-up with datum face A on the build plate; the manufacture frame equals the model frame, so the pose is the identity. Not yet approved by a decision.",
          },
          supports: #{
            status: "unknown",
            reason: "no support strategy is recorded; the drawing names none",
            question: "Q-012",
          },
          post_processing: #["Remove burrs and stringing"],
        },
        #{
          id: "finish_holes",
          kind: "drilling",
          title: "Drill or ream the bushing seat to its limits after printing (the drawing does not say which)",
          capability: #{
            status: "unknown",
            reason: "no capability profile of the drilling or reaming operator is recorded in manufacturing/capabilities.yaml",
            question: "Q-010",
          },
          input_state: "printed",
          targets: #[#{ feature: "seat" }],
          setup: #{ datums: #["bed_face"] },
        }
      ],
    },
  }
);
@@example(
  Part,
  #{
    PN: "LMP-0012",
    rev: "X1",
    title: "Desk edge the base clamps onto",
    material: "Wood, as found",
    process: "other",
    finish: "As found",
    mass_target: null,
    make_buy: PartMakeBuy.existing,
    existing: #{
      dimensions: #{
        status: "known",
        value: #{ lower: 18, upper: 40, units: "mm" },
        basis: "user_declared",
        sources: #[
          #{
            kind: "user",
            reference: "Desk thickness range the lamp must clamp onto",
            origin: "product owner",
            date: "2026-11-28",
          }
        ],
      },
    },
  }
);
@@example(
  Part,
  #{
    PN: "LMP-0013",
    rev: "X1",
    title: "Deep groove ball bearing 625-2Z",
    material: "Bearing steel",
    process: "purchased",
    finish: "As supplied",
    mass_target: 5,
    make_buy: PartMakeBuy.buy,
    purchased_class: "bearings_and_shafts",
    bought_geometry: #{
      dimension_source: #{
        kind: "datasheet",
        reference: "SKF 625-2Z product page, dimensions table",
        url: "https://www.skf.com/group/products/rolling-bearings/ball-bearings/deep-groove-ball-bearings/productid-625-2Z",
        accessed: "2026-11-28",
      },
      step: #{
        origin: "supplier",
        sha256: "3b1f6c0e9a4d2b7c8e5f1a0d6c3b9e2f4a7d0c1b8e6f3a5d2c9b7e4f1a0d3c6b",
        url: "https://www.skf.com/group/products/rolling-bearings/ball-bearings/deep-groove-ball-bearings/productid-625-2Z",
        accessed: "2026-11-28",
      },
    },
  }
);
@@example(
  Part,
  #{
    PN: "LMP-0014",
    rev: "X1",
    title: "Customer-supplied lamp head",
    material: "Aluminium housing, as supplied",
    process: "purchased",
    finish: "As supplied",
    mass_target: 140,
    make_buy: PartMakeBuy.buy,
    purchased_class: "electrical",
    bought_geometry: #{
      dimension_source: #{
        kind: "measurement",
        reference: "Calliper measurement of the housing and its mounting holes",
        by: "product owner",
        date: "2026-11-28",
      },
      step: #{
        origin: "generated",
        sha256: "9e4d1a7c3f0b6e2d8a5c1f4b7e0d3a6c9f2b5e8d1a4c7f0b3e6d9a2c5f8b1e4d",
        artifact: "parts/LMP-0014/sources/lamp-head.step",
        verified: #{
          kind: "test",
          reference: "Overlay of the generated STEP on the calliper measurements",
          artifact: "parts/LMP-0014/sources/lamp-head-overlay.pdf",
          sha256: "c2a9f5e1b8d4a7c0f3e6b9d2a5c8f1e4b7d0a3c6f9e2b5d8a1c4f7e0b3d6a9c2",
        },
      },
    },
  }
);
@@example(
  Part,
  #{
    PN: "LMP-0015",
    rev: "X1",
    title: "Clamp knob",
    material: "PETG",
    process: "fdm",
    finish: "As printed",
    mass_target: 12,
    make_buy: PartMakeBuy.make,
    parameters: #{
      grip_diameter: #{
        description: "Outside diameter of the knob's grip",
        default: #{ value: 32, units: "mm" },
        min: #{ value: 24, units: "mm" },
        max: #{ value: 45, units: "mm" },
        role: "editable",
      },
      grip_ribs: #{
        description: "Number of ribs around the grip",
        default: #{ value: 12, units: "count" },
        min: #{ value: 6, units: "count" },
        max: #{ value: 24, units: "count" },
        integer: true,
        role: "editable",
      },
      rib_pitch_angle: #{
        description: "Angle between two neighbouring ribs, 360 deg over the rib count",
        default: #{ value: 30, units: "deg" },
        min: #{ value: 15, units: "deg" },
        max: #{ value: 60, units: "deg" },
        role: "derived",
      },
    },
    parameter_rules: #{
      ribs_fit_the_circle: #{
        condition: "has(part.parameters.rib_pitch_angle.default.value) && has(part.parameters.grip_ribs.default.value) && part.parameters.rib_pitch_angle.default.value * part.parameters.grip_ribs.default.value <= 360.0",
        message: "The ribs at their pitch go round the grip more than once: lower the rib count or the pitch",
      },
    },
  }
);
@@example(
  Part,
  #{
    PN: "LMP-0016",
    rev: "X1",
    title: "Lamp shade",
    material: "PETG",
    process: "fdm",
    finish: "As printed; outer face ironed",
    mass_target: 85,
    make_buy: PartMakeBuy.make,
    decisions: #["DR-012"],
    intent: #{
      functions: #{
        status: "unknown",
        reason: "not recorded in this example",
        question: "Q-030",
      },
      material_profile: "petg",
      service: #{
        status: "unknown",
        reason: "not recorded in this example",
        question: "Q-030",
      },
      critical_surfaces: #[
        #{
          id: "outer_face",
          feature: "shade_outer",
          role: "cosmetic",
          marked_by: "user",
          dimension_state: "as_manufactured",
        }
      ],
      route: #[
        #{
          id: "print",
          kind: "fdm",
          title: "Print the shade rim down",
          capability: "h2d",
          output_state: "installed",
          orientation: #{
            status: "approved",
            rotation: #{ quaternion: #[1, 0, 0, 0] },
            decision: "DR-012",
          },
          supports: #{
            strategy: "reachable_noncritical",
            contact_regions: #[
              #{ feature: "mount_ring" },
              #{ feature: "shade_outer", region: "lip" }
            ],
            removal: #{
              tools: #["flush cutters"],
              access: "from inside the shade",
            },
            tradeoffs: #[
              #{
                surface: "outer_face",
                region: #{ feature: "shade_outer", region: "lip" },
                reason: "the lip overhangs past 60 deg in the only pose that keeps the outer face off the bed; the marks sit under the lamp head",
                decision: "DR-012",
              }
            ],
          },
          requirements: #["REQ-004"],
          print_settings: #{
            infill: #{
              pattern: "gyroid",
              percentage: #{ value: 15, units: "percent" },
            },
            walls: 3,
            top_layers: 4,
            bottom_layers: 3,
            ironing: #{
              enabled: true,
              targets: #[#{ feature: "shade_outer" }],
            },
            basis: "override",
            rationale: #{
              requirements: #["REQ-004"],
              text: "a light shade needs little infill; three walls hold the mount ring's screw load",
            },
            reason: "the user wants the outer face ironed, which the recommendation leaves off",
            modifiers: #[
              #{
                id: "mount_ring_solid",
                target: #{ feature: "mount_ring" },
                reason: "the screws clamp the mount ring",
                infill: #{
                  pattern: "grid",
                  percentage: #{ value: 60, units: "percent" },
                },
                walls: 5,
              }
            ],
          },
        }
      ],
    },
  }
);
