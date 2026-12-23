// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/product/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/product.schema.json` moves from 1.4.0 to 2.0.0.
        """,
    },
    #{
      version: "1.4.0",
      note: """
        `record/product.schema.json` 1.4.0 adds the optional `identity.legal_owner`, a `Common.line`: the organisation that legally owns the product, the legal owner an ISO 7200 title block states (bead `bhn-aq7de`). `identity.licensor` names only who grants the license terms, so the drawing layer of [ADR-0029](../../../../adr/0029-own-drawing-layer.md) had no field to read and refused an APPROVED sheet with `title.legal_owner`. The owner sets the value for each project. An absent field means unknown, as for the other identity fields. The change is additive, so a minor bump. Migration note: none. `record_version` stays 3, so no `record/migrate` step is involved, and a record without the field still validates.
        
        `record/product.schema.json` 1.4.0, still unreleased, also gives `storage.sealed_binaries` the annotation `default: ignored`, the value an absent choice already meant (spec 003, FR-028). The project-start storage question reads its default from it, never from a copy (spec 005, FR-001 and FR-087; research R12). No instance is accepted or refused that wasn't before, so the version is edited in place. The generated model's field defaults to `ignored` instead of `None`; every reader already took an absent choice as `ignored`. Migration note: none.
        
        `record/product` names the overhang answer's union, `ProductFdmProfileOverhangDeg`, so the profile answer can refer to it. It is written in place, so the published `record/product` schema doesn't change. The wiring binds each body (bead `bhn-6bia`). Spec 005 owns the contract. Migration note: none, because no message of these shapes existed before.
        """,
    },
    #{
      version: "1.3.0",
      note: """
        `record/product.schema.json` 1.3.0 declares `x-dimension` on a use case's six quantity properties (spec 005, FR-053; lead decision 005-Q3). The environment's `temperature` is a `temperature`. The motion's `speed` is a `speed` or a `frequency`, for a rotation rate. Its `range` is a `length` or a `plane_angle`, and its `service_life` a `time` or a `cycle_count`. The logistics' `quantity` is a `count` and its `lead_time` a `time`. The use case's `loads` list takes `any` on its items, because each load's quantities declare their own dimension (`record/common`). This is the one exception of FR-060 to FR-046: the Python validator gives `record.unit_dimension_mismatch` for a listed unit of the wrong dimension, and the generated TypeScript validators accept it (FR-086). The validator keyword lands with bead `bhn-gi0j`. Migration note: none, apart from a quantity whose unit has the wrong dimension for its field.
        
        The same version adds the optional `identity` group (spec 005, FR-023 to FR-026): optional `title`, `maker`, `contact` and `licensor`, each a `Common.line`, separate from `id` and `license`, and closed to other keys. An absent field or group means unknown. `flow.profile.storage_results_in_git` leaves `required` and loses its default `false` (FR-087; ledger 003-M4): spec 003's `storage.sealed_binaries` replaces it, and recording writes neither it nor `storage.results_in_git`. Both booleans keep their shape, so every record that validated still validates. They leave the contract only in a `2.0.0` `record/product`, outside spec 005. A reader that took the default must now read an absent boolean as not recorded. Migration note: none; the future rule is documented in [record migration](../../../record-migration.md#documented-not-applied).
        """,
    },
    #{
      version: "1.2.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `record/product.schema.json` 1.2.0 adds the record side of spec 001's hybrid profile (FR-066, FR-068, FR-069, FR-073 and FR-075; [the flow contract delta](../../../flow-hybrid-delta.md)). Every new field is optional:
        
        - `flow.definition`, the flow profile the record runs under: an `id`, such as `hybrid`, and a `revision`, an integer of at least 1. An absent `definition` means the pinned legacy profile.
        - `flow.commitments`, the owner's commitments, at least one when present. A `commitment` holds:
          - `kind`, a `commitment_kind` of `record/decision`: `brief`, `approach`, `freeze` or `issue`;
          - `version`, the version it was made on, and `decision`, the decision that records it;
          - `basis`, at least one `{item, sha256}`. An item is a named item of a brief or approach, such as `requirement:REQ-001`, `verification:REQ-001`, `variant:chosen`, `scores:<candidate id>` or `interface:IF-002`, or a sealed file of a freeze or issue, by its `.benchhand/sealed/` or `hw/` path;
          - the optional `migrated_from`, the legacy approval a migration took it from;
          - the optional `invalidations`, append-only, each with `observed_on`, a version, and `changed`, the items that changed.
        - `flow.make_and_test`, the opt-in for the fifth phase. Absent means off.
        - `flow.release_purpose`, with `revision`, a `Common.revision`, and `claims_trial_evidence`, a boolean. Both are required.
        - `owner`, the project owner, a `Common.nonblank_text`.
        
        The record holds no stale flag. The engine derives the stale state on every read from the basis and the invalidations. Two rules need the whole record, so the schema leaves them to validation. Each basis item appears once, and the latest freeze commitment and `flow.frozen` name the same version and decision. The breaking-change check against `main` reports nothing, because every new property is optional. The change is additive, so it raises the minor version. Migration note: none. A product record without the new fields keeps its bytes and validates.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/product.schema.json` 1.1.0 added two optional fields to `storage` (spec 003). `sealed_binaries` is `ignored`, `lfs` or `git`, and an absent value means `ignored` (FR-028). `main_line` names the git branch that a seal must run on, and the storage setup writes it (FR-023). Its pattern follows `git check-ref-format --branch`. The setup refuses the two names that a pattern without look-ahead can't: a part ending in `.lock`, and `HEAD`. `results_in_git` stays until spec 005 retires it. The change is additive, so it raised the minor version. A product record without the new fields keeps its bytes and validates.
        """,
    }
  ]
)
namespace Records.Product;

/** The product record, design/product.yaml: the product's identity, units, regime and general tolerance, its use case, the flow settings, and its design, manufacturing, storage and drawing defaults. */
@summary("benchhand product record (design/product.yaml)")
@id("https://benchhand.dev/contracts/record/product.schema.json")
@extension("x-version", "2.0.0")
model Product {
  record_version: Common.record_version;

  @minLength(1)
  @pattern("^[a-z0-9][a-z0-9-]*$")
  id: string;

  units: "mm";
  regime: ProductRegime;

  /** The general tolerance a drawing states for dimensions without their own: a linear value in mm or a standard label such as ISO 2768-m. A tunable, so it defaults to ISO 2768-m and the user changes it. Unknown, with the open question that would settle it, is also valid; validation refuses a drawing while it is unknown */
  @oneOf
  general_tolerance:
    |
        /** a linear value in mm */
        @minValueExclusive(0)
        @maxValue(5)
        @extension("x-plausible", #{ min: 0.01, max: 0.5 })
        scalar extends float64
    | ProductGeneralTolerance1
    | Common.fact_unknown = ProductGeneralTolerance1("ISO 2768-m");

  /** Explicit SPDX license expressions approved for the product's hardware and documentation, such as CERN-OHL-S-2.0 or (MIT OR Apache-2.0); omitted means not recorded. The expression's shape is meant to be checked (identifiers, LicenseRef-, +, WITH, AND, OR, parentheses) but bundles no SPDX license list, so an unlisted identifier such as CERN-OHL-S passes */
  @minProperties(1)
  license?: {
    @minLength(1)
    hardware?: string;

    @minLength(1)
    documentation?: string;
  };

  /** Who makes the product and how to reach them, each field one line of text (Common.line). Separate from id, the record's name, and from license, the terms: licensor is who grants those terms, and legal_owner is who owns the product. An absent field, or an absent identity, means unknown; a reader never writes a placeholder (spec 005, FR-023 to FR-026) */
  identity?: {
    /** The product's title */
    title?: Common.line;

    /** The manufacturer or author, in one field */
    maker?: Common.line;

    /** How to reach the maker */
    contact?: Common.line;

    /** Who grants the license terms */
    licensor?: Common.line;

    /** The organisation that legally owns the product, the legal owner of an ISO 7200 title block. The owner sets it for each project; it may differ from the maker and the licensor */
    legal_owner?: Common.line;
  };

  @extension("dependentRequired", #{ change: #["frozen"] })
  flow: {
    stage: Common.stage;
    recheck_from: Common.stage;
    frozen?: frozen;
    change?: change;
    profile?: product_profile;

    /** The flow profile the record runs under. Absent means the pinned legacy profile (spec 001, FR-075) */
    definition?: flow_definition;

    /** The owner's commitments, in the order they were made; a later one of a kind supersedes an earlier one. Validation checks that the latest freeze commitment and frozen name the same version and decision, which the schema can't */
    @minItems(1)
    commitments?: commitment[];

    /** The project's opt-in for the fifth phase, Make and test; absent means off (spec 001, FR-066) */
    make_and_test?: boolean;

    release_purpose?: release_purpose;
  };

  /** A printer envelope for the legacy build-volume diagnostic. The sizes are facts about the machine, not tunables, so they have no default: they come from the active capability profile's envelope. Margin is a tunable. Fitting it is not printability; a capability profile's envelope and an approved orientation govern manufacturability */
  build_volume?: {
    @minValueExclusive(0)
    @maxValue(2000)
    @extension("x-plausible", #{ min: 20, max: 500 })
    x_mm: float64;

    @minValueExclusive(0)
    @maxValue(2000)
    @extension("x-plausible", #{ min: 20, max: 500 })
    y_mm: float64;

    @minValueExclusive(0)
    @maxValue(2000)
    @extension("x-plausible", #{ min: 20, max: 500 })
    z_mm: float64;

    @minItems(1)
    @uniqueItems
    orientations?: ProductBuildVolumeOrientationsItem[];

    /** Unusable rim on each side, in mm; at most half the smallest side, which the config loader checks */
    @minValue(0)
    @maxValue(1000)
    @extension("x-plausible", #{ max: 20 })
    margin_mm?: float64 = 0;
  };

  /** Product-wide design rules */
  design?: {
    /** Margin above each clearance requirement's minimum (default 0.1); a distance at or above the minimum but below minimum + margin is a margin warning, never a failure. A clearance interface's margin_mm overrides it */
    @minValue(0)
    @maxValue(1)
    @extension("x-plausible", #{ max: 0.5 })
    clearance_margin_mm?: float64 = 0.1;
  };

  /** Product-wide manufacturing plan and rules */
  manufacturing?: {
    /** The processes planned at INTENT, before any part record exists */
    @minItems(1)
    @uniqueItems
    processes?: Common.primary_process[];

    /** Minimum wall per made-part process, overriding the form check's built-in defaults. A diagnostic heuristic, never a calibrated capability */
    @minProperties(1)
    min_wall_mm?: {
      @minValue(0.2)
      @maxValue(25)
      @extension("x-plausible", #{ min: 0.4, max: 3 })
      fdm?: float64 = 1.2;

      /** A fact of the shop, not a tunable, so it has no default: it comes from the CNC capability profile and stays UNKNOWN until one exists */
      @minValue(0.2)
      @maxValue(25)
      @extension("x-plausible", #{ min: 0.4, max: 3 })
      cnc?: float64;
    };
  };

  /** Repository storage choices the user made */
  storage?: {
    /** Whether generated results (STEP, GLB, renders, check bundles) are tracked in git; absent means the user has not been asked. Superseded by sealed_binaries, spec 003's storage choice: recording no longer writes it, and the field stays only so a record that holds it still validates (spec 005, FR-087) */
    results_in_git?: boolean;

    sealed_binaries?: ProductSealedBinaries = ProductSealedBinaries.ignored;

    /** The git branch that versions are sealed on, written by the storage setup; a seal elsewhere, on a detached HEAD, or in git with no recorded branch is refused. The pattern follows `git check-ref-format --branch`: slash-separated parts, none empty or starting with a dot; no space, control character, `..`, `@{`, backslash or any of `~^:?*[`; no part ending in `.lock`; not starting with `-`, not ending with a dot and not exactly `HEAD`. The generated models need a pattern without look-ahead, so it branches on the first character that differs from `lock` or `HEAD`. A separate `not` refuses any control character, because Python's `re.search` lets `$` match before a final newline */
    @pattern("^(?:(?:(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@H-]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)|H(?:(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@E]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)|E(?:(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@A]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)|A(?:(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@D]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)|D(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+))?)?)?)|(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@-]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)(?:(?:\\.lock)*\\.(?:(?:(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@l]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)|l(?:(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@o]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)|o(?:(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@c]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)|c(?:(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@k]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+)|k(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+))?)?)?)|/(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+))|/(?:(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])(?:[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@]|@+[^\\u0000-\\u0020\\u007f~^:?*\\[\\\\/.@{])*@*|@+))+)$")
    @extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
    main_line?: string;
  };

  drawing?: Drawing.product_drawing;
  use_case: use_case;

  /** The project owner, the one person whose approval in chat a commitment decision needs: its approval's by must name them (spec 001, FR-069) */
  owner?: Common.nonblank_text;
}

@extension("x-inline", true)
enum ProductRegime {
  iso,
  asme,
}

/** Where the sealed generated binaries are kept; absent means ignored. ignored leaves them out of git, so a clone expects them absent; lfs tracks them in git LFS; git tracks them in plain git. The sealed text and each version's record snapshot are tracked whatever the choice */
@extension("x-inline", true)
enum ProductSealedBinaries {
  ignored,
  lfs,
  git,
}

@extension("x-inline", true)
@minLength(1)
scalar ProductGeneralTolerance1 extends string;

@extension("x-inline", true)
enum ProductBuildVolumeOrientationsItem {
  xyz,
  xzy,
  yxz,
  yzx,
  zxy,
  zyx,
}

/** The ISO/ASTM 52900 additive process category of a flow.profile process, null for a subtractive or forming process */
union iso_52900_category {
  "mex",
  "pbf",
  "vpp",
  "bjt",
  "ded",
  "mjt",
  "shl",
  null,
}

@id("https://benchhand.dev/contracts/record/product/limit.json")
@oneOf
union product_limit {
  ProductProductLimit0,
  ProductProductLimit1,
}

@extension("x-inline", true)
@minValueExclusive(0)
scalar ProductProductLimit0 extends float64;

@extension("x-inline", true)
enum ProductProductLimit1 {
  calibrated,
  off,
}

@oneOf
union clearance {
  ProductClearance0,
  ProductClearance1,
}

@extension("x-inline", true)
@minValueExclusive(0)
scalar ProductClearance0 extends float64;

@extension("x-inline", true)
enum ProductClearance1 {
  calibrated,
}

/** Whether and how FEA runs, the shape agreed with package A. mode is required when enabled. fast escalates a case to accurate when the fast result lies within fast_band_pct of its criterion limit, |limit - result| / limit x 100 <= fast_band_pct; without fast_band_pct, the analysis uses its measured default band, twice the worst-case bias. */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ enabled: #{ `const`: true } } },
      then: #{ required: #["mode"] },
      `else`: #{
        not: #{
          anyOf: #[#{ required: #["mode"] }, #{ required: #["fast_band_pct"] }],
        },
      },
    },
    #{
      `if`: #{ required: #["fast_band_pct"] },
      then: #{
        required: #["mode"],
        properties: #{ mode: #{ `const`: "fast" } },
      },
    }
  ]
)
model fea {
  enabled: boolean = true;
  mode?: ProductFeaMode = ProductFeaMode.accurate;

  @minValueExclusive(0)
  @maxValue(50)
  fast_band_pct?: float64;
}

@extension("x-inline", true)
enum ProductFeaMode {
  fast,
  accurate,
}

/** The user's answers to the project-start questions , recorded at INTENT with the decision that holds them. Each question has a default the user is shown; asked records, per question, whether the user answered (user) or accepted the default (asked-accepted-default). A number is the user's design limit; calibrated stays unknown until a calibration exists; off means not assessed. A two-state answer is a boolean; a word answer is a string, written quoted, since YAML reads a bare on, off, yes or no as a boolean */
@id("https://benchhand.dev/contracts/record/product/profile.json")
model product_profile {
  decision?: Common.decision;
  fea: fea;

  /** auto turns on when SPECIFY names a critical interface or a stack case */
  stack_up: ProductProductProfileStackUp = ProductProductProfileStackUp.auto;

  /** light: both reviewers at the L2 light-review scope, rerun on the analysed version */
  critique: ProductProductProfileCritique = ProductProductProfileCritique.full;

  /** auto: on once a joint moves; stated to the user, never asked */
  motion: ProductProductProfileMotion = ProductProductProfileMotion.auto;

  /** Whether generated results are tracked in git, the prototype's two-state storage answer. Superseded by storage.sealed_binaries, spec 003's storage choice: recording no longer writes it, so it has no default, and the field stays only so a record that holds it still validates (spec 005, FR-087) */
  storage_results_in_git?: boolean;

  /** How each project-start question was settled, keyed by its field path below flow.profile (fea, stack_up, processes/fdm/orientation, processes/fdm/pip_clearance_mm/xy, ...) */
  asked?: Record<"user" | "asked-accepted-default">;

  processes: {
    fdm?: fdm_profile;
  };
}

@extension("x-inline", true)
enum ProductProductProfileStackUp {
  auto,
  on,
  off,
}

@extension("x-inline", true)
enum ProductProductProfileCritique {
  full,
  light,
  off,
}

@extension("x-inline", true)
enum ProductProductProfileMotion {
  auto,
}

model fdm_profile {
  orientation: ProductFdmProfileOrientation = ProductFdmProfileOrientation.user;
  supports: ProductFdmProfileSupports = ProductFdmProfileSupports.allowed;
  overhang_deg: ProductFdmProfileOverhangDeg = ProductFdmProfileOverhangDeg1.calibrated;
  bridge_mm: product_limit = ProductProductLimit1.calibrated;
  min_wall_mm: product_limit = ProductProductLimit1.calibrated;
  min_feature_mm: product_limit = ProductProductLimit1.calibrated;
  warp: ProductFdmProfileWarp = ProductFdmProfileWarp.calibrated;

  /** true adds the critical-surface role cosmetic, which supports may not touch */
  cosmetic_faces: boolean = false;

  /** true: offer to print hinges and joints already assembled where that fits; false: assemble them */
  print_in_place: boolean = false;

  /** The smallest print-in-place gap that separates, across the layers (xy) and between layers (z) */
  pip_clearance_mm: {
    xy: clearance = ProductClearance1.calibrated;
    z: clearance = ProductClearance1.calibrated;
  };
}

@extension("x-inline", true)
enum ProductFdmProfileOrientation {
  user,
  propose,
}

@extension("x-inline", true)
enum ProductFdmProfileSupports {
  allowed,
  free,
  off,
}

// The overhang answer, named so project/profile's answer can take it (spec 005, FR-077); written in place.
@extension("x-inline", true)
@oneOf
union ProductFdmProfileOverhangDeg {
  ProductFdmProfileOverhangDeg0,
  ProductFdmProfileOverhangDeg1,
}

@extension("x-inline", true)
@minValueExclusive(0)
@maxValueExclusive(90)
scalar ProductFdmProfileOverhangDeg0 extends float64;

@extension("x-inline", true)
enum ProductFdmProfileOverhangDeg1 {
  calibrated,
  off,
}

@extension("x-inline", true)
enum ProductFdmProfileWarp {
  calibrated,
  off,
}

/** The frozen configuration: the built version the design_freeze gate approved, its manifest sha256 and the approving decision. Once set, layout findings stay blocking at every stage. A freeze also anchors evidence_sha256, the canonical digest of its acceptance inventory (verification, evidence and finding dispositions, relied-on bundle manifests and source bytes); a freeze without it is refused by a release until a new freeze records one. */
model frozen {
  version: Common.version;
  manifest_sha256: Common.sha256;
  decision: Common.decision;
  evidence_sha256?: Common.sha256;
}

/** An approved engineering change against the frozen baseline, while it is open */
model change {
  decision: Common.decision;
  baseline_version: Common.version;

  @minItems(1)
  @uniqueItems
  affected_parts: Common.pn[];
}

/** A flow profile: its id, such as hybrid, and its revision */
model flow_definition {
  id: flow_profile_id;

  @minValue(1)
  revision: integer;
}

@pattern("^[a-z][a-z0-9_]*$")
scalar flow_profile_id extends string;

/** One owner commitment (spec 001, FR-068 and FR-069): its kind, the version it was made on, the decision that records it, and the sha256 of each named item of its basis, each item once. A brief or approach binds named items and is judged on every version since it was made, so a change on any of its items makes it stale; a new item is no change. A freeze or issue binds the sealed files of its version and of the evidence it judged, and the engine appends an invalidation when it sees one change. The record holds no stale flag: the engine derives the state on every read. Once stale, a commitment stays stale until the owner re-confirms it in chat, which records a new commitment, also when the bytes are restored. A commitment counts only under its decision's commits scope, which names the same kind, version and the sha256 of this basis */
model commitment {
  kind: Decision.commitment_kind;
  version: Common.version;
  decision: Common.decision;

  @minItems(1)
  basis: basis_item[];

  /** The legacy approval a migration took the commitment from. A migrated commitment is unconfirmed, and blocks freeze and issue until the owner confirms it */
  migrated_from?: Common.decision;

  /** Append-only. A later restore of the bytes adds nothing and removes nothing */
  @minItems(1)
  invalidations?: invalidation[];
}

/** One named item of a commitment's basis, with its sha256 when the commitment was made */
model basis_item {
  item: basis_item_name;
  sha256: Common.sha256;
}

/** A basis item's name: a named item of a brief or approach, or a sealed file of a freeze or issue, by its project-relative path */
union basis_item_name {
  named_basis_item,
  BundleManifest.sealed_bundle_path,
  Common.project_path,
}

/** A named item of a brief or approach, as ADR-0019 binds approved items: requirement:<REQ id> and verification:<REQ id>, a requirement and its verification plan; variant:chosen, the chosen candidate and its decision, read from the version's concept selection; scores:<candidate id>, a candidate's preference scores there; interface:<IF id>, an interface */
@pattern("^(?:(?:requirement|verification):REQ-[0-9]{3}|variant:chosen|scores:[a-z][a-z0-9_]*|interface:IF-[0-9]{3})$")
scalar named_basis_item extends string;

/** The items of a freeze or issue the engine saw change, and the version it observed the change on */
model invalidation {
  observed_on: Common.version;

  @minItems(1)
  @uniqueItems
  changed: basis_item_name[];
}

/** What the release claims (spec 001, FR-073): the revision it issues, which every trial due before issue must name, and whether it claims trial evidence, which then needs a passing trial of that revision on the version */
model release_purpose {
  revision: Common.revision;
  claims_trial_evidence: boolean;
}

/** What the product must actually do, recorded before any process or material is chosen. Every field is a fact: known with its sources, unknown with the open question that would answer it, or not applicable. confirmed needs the approving decision; a service class never replaces governing safety or regulatory policy */
@extension("if", #{ properties: #{ status: #{ `const`: "confirmed" } } })
@extension("then", #{ required: #["decision"] })
model use_case {
  status: "unknown" | "draft" | "confirmed";
  decision?: Common.decision;

  @extension(
    "oneOf",
    #[
      #{
        allOf: #[
          #{ $ref: "common.schema.json#/$defs/fact_known" },
          #{
            properties: #{
              value: #{ $ref: "common.schema.json#/$defs/service_class" },
            },
          }
        ],
      },
      #{ $ref: "common.schema.json#/$defs/fact_unknown" }
    ]
  )
  service_class: unknown;

  purpose: Common.text_fact;
  users: Common.text_fact;
  environment: {
    /** the operating temperature range, deg_C */
    @extension("x-dimension", "temperature")
    temperature: Common.quantity_fact;

    heat_sources: Common.text_fact;
    moisture: Common.text_fact;
    chemicals: Common.text_fact;
    uv: Common.text_fact;
    corrosion: Common.text_fact;
  };

  @oneOf
  loads: ProductUseCaseLoads0 | Common.fact_open;

  motion: {
    @extension("x-dimension", #["speed", "frequency"])
    speed: Common.quantity_fact;

    @extension("x-dimension", #["length", "plane_angle"])
    range: Common.quantity_fact;

    duty_cycle: Common.text_fact;
    friction: Common.text_fact;
    wear: Common.text_fact;

    @extension("x-dimension", #["time", "cycle_count"])
    service_life: Common.quantity_fact;
  };

  /** Required accuracy: these are requirements, never manufacturing capability */
  accuracy: {
    tolerance: Common.text_fact;
    repeatability: Common.text_fact;
    surface_finish: Common.text_fact;
    dimensional_stability: Common.text_fact;
  };

  consequences: {
    failure: Common.text_fact;

    @extension(
      "oneOf",
      #[
        #{
          allOf: #[
            #{ $ref: "common.schema.json#/$defs/fact_known" },
            #{
              properties: #{
                value: #{
                  $ref: "common.schema.json#/$defs/consequence_severity",
                },
              },
            }
          ],
        },
        #{ $ref: "common.schema.json#/$defs/fact_unknown" }
      ]
    )
    severity: unknown;

    forbidden_outcomes: Common.texts_fact;
    standards: Common.texts_fact;
    supervision: Common.text_fact;
    approval_authority: Common.text_fact;
  };
  logistics: {
    /** how many, in count */
    @extension("x-dimension", "count")
    quantity: Common.quantity_fact;

    budget: Common.money_fact;

    @extension("x-dimension", "time")
    lead_time: Common.quantity_fact;

    maintenance: Common.text_fact;
    repair: Common.text_fact;
  };

  /** What is available to make it. Availability is not a requirement */
  capability: {
    @oneOf
    equipment: ProductUseCaseCapabilityEquipment0 | Common.fact_open;

    operator: Common.text_fact;
    outsourcing: Common.text_fact;
  };

  release_scope: {
    purpose: Common.text_fact;
    operating_limits: Common.texts_fact;
    exclusions: Common.texts_fact;
  };

  @oneOf
  evidence_policy:
    | Common.fact_unknown
    | {
        @minItems(1)
        obligations: ProductUseCaseEvidencePolicy1ObligationsItem[];

        decision: Common.decision;
      };
}

// A use-case load holds several quantities, each declaring its own dimension, so the item takes any.
@extension("x-inline", true)
@extension("x-dimension", "any")
union ProductUseCaseLoadsItem {
  Common.load,
}

@extension("x-inline", true)
@minItems(1)
model ProductUseCaseLoads0 is ProductUseCaseLoadsItem[];

@extension("x-inline", true)
@minItems(1)
@uniqueItems
model ProductUseCaseCapabilityEquipment0 is Common.profile_id[];

@extension("x-inline", true)
@extension(
  "anyOf",
  #[#{ required: #["requirement"] }, #{ required: #["subject"] }]
)
@extension("x-keyword-order", #["anyOf", "properties"])
model ProductUseCaseEvidencePolicy1ObligationsItem {
  requirement?: Common.requirement_id;
  subject?: Common.subject;
  level: Common.evidence_level;
  note?: Common.text;
}

const exampleProduct = #{
  record_version: 3,
  id: "example-product",
  units: "mm",
  regime: ProductRegime.iso,
  general_tolerance: #{
    status: "unknown",
    reason: "not recorded yet",
    question: "Q-013",
  },
  flow: #{ stage: Common.stage.ground, recheck_from: Common.stage.ground },
  use_case: #{
    status: "unknown",
    service_class: #{
      status: "unknown",
      reason: "not recorded yet",
      question: "Q-001",
    },
    purpose: #{
      status: "unknown",
      reason: "not recorded yet",
      question: "Q-002",
    },
    users: #{
      status: "unknown",
      reason: "not recorded yet",
      question: "Q-002",
    },
    environment: #{
      temperature: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-003",
      },
      heat_sources: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-003",
      },
      moisture: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-004",
      },
      chemicals: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-004",
      },
      uv: #{ status: "unknown", reason: "not recorded yet", question: "Q-004" },
      corrosion: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-004",
      },
    },
    loads: #{
      status: "unknown",
      reason: "not recorded yet",
      question: "Q-005",
    },
    motion: #{
      speed: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-006",
      },
      range: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-006",
      },
      duty_cycle: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-006",
      },
      friction: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-006",
      },
      wear: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-006",
      },
      service_life: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-006",
      },
    },
    accuracy: #{
      tolerance: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-007",
      },
      repeatability: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-007",
      },
      surface_finish: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-007",
      },
      dimensional_stability: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-007",
      },
    },
    consequences: #{
      failure: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-008",
      },
      severity: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-008",
      },
      forbidden_outcomes: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-008",
      },
      standards: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-008",
      },
      supervision: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-008",
      },
      approval_authority: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-008",
      },
    },
    logistics: #{
      quantity: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-009",
      },
      budget: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-009",
      },
      lead_time: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-009",
      },
      maintenance: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-009",
      },
      repair: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-009",
      },
    },
    capability: #{
      equipment: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-010",
      },
      operator: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-010",
      },
      outsourcing: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-010",
      },
    },
    release_scope: #{
      purpose: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-011",
      },
      operating_limits: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-011",
      },
      exclusions: #{
        status: "unknown",
        reason: "not recorded yet",
        question: "Q-011",
      },
    },
    evidence_policy: #{
      status: "unknown",
      reason: "not recorded yet",
      question: "Q-011",
    },
  },
};
@@example(Product, exampleProduct);

// The legacy storage answer: a product recorded before spec 003's storage.sealed_binaries, holding both booleans
// (spec 005, FR-087). It still validates, and recording no longer writes either.
@@example(
  Product,
  #{
    ...exampleProduct,
    id: "legacy-storage-booleans",
    flow: #{
      stage: Common.stage.intent,
      recheck_from: Common.stage.intent,
      profile: #{
        fea: #{ enabled: false },
        stack_up: ProductProductProfileStackUp.auto,
        critique: ProductProductProfileCritique.full,
        motion: ProductProductProfileMotion.auto,
        storage_results_in_git: true,
        asked: #{ storage_results_in_git: "user" },
        processes: #{},
      },
    },
    storage: #{ results_in_git: true },
  }
);
@@example(
  Product,
  #{
    id: "lamp-arm",
    identity: #{
      title: "Desk lamp arm",
      maker: "Example Workshop",
      contact: "workshop@example.invalid",
      licensor: "Example Workshop",
      legal_owner: "Example Workshop B.V.",
    },
    units: "mm",
    regime: ProductRegime.iso,
    general_tolerance: "ISO 2768-m",
    build_volume: #{
      x_mm: 256,
      y_mm: 256,
      z_mm: 256,
      margin_mm: 5,
      orientations: #[
        ProductBuildVolumeOrientationsItem.xyz,
        ProductBuildVolumeOrientationsItem.xzy,
        ProductBuildVolumeOrientationsItem.yxz,
        ProductBuildVolumeOrientationsItem.yzx,
        ProductBuildVolumeOrientationsItem.zxy,
        ProductBuildVolumeOrientationsItem.zyx
      ],
    },
    flow: #{
      stage: Common.stage.layout,
      recheck_from: Common.stage.layout,
      definition: #{ id: "hybrid", revision: 1 },
      commitments: #[
        #{
          kind: "brief",
          version: "v1",
          decision: "DR-006",
          basis: #[
            #{
              item: "requirement:REQ-001",
              sha256: "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae",
            },
            #{
              item: "verification:REQ-001",
              sha256: "fcde2b2edba56bf408601fb721fe9b5c338d10ee429ea04fae5511b68fbf8fb9",
            }
          ],
        }
      ],
      make_and_test: false,
      release_purpose: #{ revision: "A", claims_trial_evidence: false },
      profile: #{
        decision: "DR-010",
        fea: #{ enabled: false },
        stack_up: ProductProductProfileStackUp.auto,
        critique: ProductProductProfileCritique.light,
        motion: ProductProductProfileMotion.auto,
        processes: #{
          fdm: #{
            orientation: ProductFdmProfileOrientation.propose,
            supports: ProductFdmProfileSupports.allowed,
            overhang_deg: ProductFdmProfileOverhangDeg1.calibrated,
            bridge_mm: ProductProductLimit1.calibrated,
            min_wall_mm: ProductProductLimit1.calibrated,
            min_feature_mm: ProductProductLimit1.calibrated,
            warp: ProductFdmProfileWarp.calibrated,
            cosmetic_faces: false,
            print_in_place: false,
            pip_clearance_mm: #{
              xy: ProductClearance1.calibrated,
              z: ProductClearance1.calibrated,
            },
          },
        },
        asked: #{
          fea: "user",
          stack_up: "user",
          critique: "user",
          `processes/fdm/orientation`: "user",
          `processes/fdm/supports`: "user",
          `processes/fdm/overhang_deg`: "user",
          `processes/fdm/bridge_mm`: "user",
          `processes/fdm/min_wall_mm`: "user",
          `processes/fdm/min_feature_mm`: "user",
          `processes/fdm/warp`: "user",
          `processes/fdm/cosmetic_faces`: "user",
          `processes/fdm/print_in_place`: "user",
          `processes/fdm/pip_clearance_mm/xy`: "asked-accepted-default",
          `processes/fdm/pip_clearance_mm/z`: "asked-accepted-default",
        },
      },
    },
    storage: #{
      sealed_binaries: ProductSealedBinaries.ignored,
      main_line: "main",
    },
    drawing: #{
      definition: "model_and_drawing",
      `projection`: Drawing.DrawingProductDrawingProjection.first_angle,
      standards: #{
        dimensioning: "ISO 129-1:2018",
        geometrical_tolerancing: "ISO 1101:2017",
        datums: "ISO 5459:2024",
        gps_fundamentals: "ISO 8015:2011",
        general_tolerances: "ISO 2768-1:1989",
        fits: "ISO 286-1:2010",
        edges: "ISO 13715:2017",
        surface_texture: "ISO 21920-1:2021",
        threads: "ISO 6410-1:1993",
        sheets: "ISO 5457:1999",
      },
      default_sheet: #{
        sizes: #["A4", "A3", "A2"],
        orientation: "landscape",
        scale: "auto",
      },
      tolerance_policies: #{
        machining: #{
          kind: "standard",
          standard: "ISO 2768-1:1989",
          class: Drawing.DrawingTolerancePolicy0Class.m,
          applies_to: #["cnc"],
        },
        fdm_bureau: #{
          kind: "limits",
          linear_mm: 0.2,
          angular_deg: 1,
          applies_to: #["fdm"],
          reference: "FDM bureau capability +/-0.2 mm, +/-1 deg (DR-004)",
        },
      },
      general_tolerance_policy: "machining",
    },
    record_version: 3,
    use_case: #{
      status: "unknown",
      service_class: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-001",
      },
      purpose: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-002",
      },
      users: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-002",
      },
      environment: #{
        temperature: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-003",
        },
        heat_sources: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-003",
        },
        moisture: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-004",
        },
        chemicals: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-004",
        },
        uv: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-004",
        },
        corrosion: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-004",
        },
      },
      loads: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-005",
      },
      motion: #{
        speed: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-006",
        },
        range: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-006",
        },
        duty_cycle: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-006",
        },
        friction: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-006",
        },
        wear: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-006",
        },
        service_life: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-006",
        },
      },
      accuracy: #{
        tolerance: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-007",
        },
        repeatability: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-007",
        },
        surface_finish: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-007",
        },
        dimensional_stability: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-007",
        },
      },
      consequences: #{
        failure: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-008",
        },
        severity: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-008",
        },
        forbidden_outcomes: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-008",
        },
        standards: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-008",
        },
        supervision: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-008",
        },
        approval_authority: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-008",
        },
      },
      logistics: #{
        quantity: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-009",
        },
        budget: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-009",
        },
        lead_time: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-009",
        },
        maintenance: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-009",
        },
        repair: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-009",
        },
      },
      capability: #{
        equipment: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-010",
        },
        operator: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-010",
        },
        outsourcing: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-010",
        },
      },
      release_scope: #{
        purpose: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-011",
        },
        operating_limits: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-011",
        },
        exclusions: #{
          status: "unknown",
          reason: "not recorded before record version 2",
          question: "Q-011",
        },
      },
      evidence_policy: #{
        status: "unknown",
        reason: "not recorded before record version 2",
        question: "Q-011",
      },
    },
    owner: "A. Owner",
  }
);
