// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The report of one build, report/report.json in its build tree (design-v8.7 §10 Reports, §14 M4.1; bead
// bhn-hdcaj.1). report/index.html embeds these bytes and report/report.pdf is set from them, and report/bom.csv
// holds the bom rows. It gives the product's identity, the BOM roll-up with each row's revision, its authored
// purchasing fields, order identity and sourcing status [C-30, C-10], every existing part of the version as
// customer-furnished equipment with its authored ranges [Q3 (c)], each expected load case with its solve and the
// matched result of each FEA check, each value with its model label [C-31], and the statement that safety is not
// assessed [O28].
// The sweep section (M3.12) holds the matched result of joint_sweep on each side of each joint. The mount section
// (M4.22) holds the matched result of mount on each fixed joint that declares one. The steps section (M4.10) holds
// each assembly operation in sequence, which report/assembly.html, the build guide, sets out. Later beads add the
// requirement results.

import "@typespec/json-schema";
import "../project/assembly.tsp";
import "../project/part.tsp";
import "../project/shared.tsp";
import "../process/check-result.tsp";
import "../process/fdm.tsp";
import "../provider/protocol.tsp";
import "../solver/analysis.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}report/report/")
@extension(
  "x-history",
  #[
    #{
      version: "0.9.2",
      note: """
        `report/report.schema.json` 0.9.2 changes one description only (bead `bhn-yxku6`): a `ReportStep.tool_reach` that is `unknown` may now give `reach.timeout`, when the host stopped the build's `tool_reach` request at its hook deadline; its message names the operation, the deadline and the `[providers.timeouts]` key in `benchhand.toml` that raises it. No key, type or bound changes.
        Migration note: none.
        """,
    },
    #{
      version: "0.9.1",
      note: """
        `report/report.schema.json` 0.9.1 changes one example's text only (bead `bhn-b8h6v`): the two `check.not_built` results in the `analyses` example are worded for a person. No key, type or bound changes.
        Migration note: none.
        """,
    },
    #{
      version: "0.9.0",
      note: """
        `report/report.schema.json` (version `0.9.0`) is provisional. It adds the required `sheet`: one `ReportSheetPart` per made part of the `sheet` process, in part-number order (design-v8.7 §§6 Sheet metal, 10; M4.16, bead `bhn-hdcaj.16`). Each holds the part's matched `sheet.*` results in the plugin's check order, each with `release`: `no waiver needed` for `pass` or `not_applicable`, `waiver required` for `warn` or `unknown`, and `no waiver clears it` for `fail`. The report shows that a pair needs a waiver, never a waiver or its reason: only `manifest.json` holds those [C-53]. A part whose `sheet.unfold` passed adds its `flat` (the thickness, the flat size and area, and the bend table of `cut/<PN>.bends.json`, one `provider/protocol` `CadAppUnfoldBend` per bend). A part whose `sheet.k_factor` judged a K adds its `k`: the K, the bend-table row it came from or why none matched, its convention and its source. A part with a bend order flatmat proposes adds its `order`: the bends in order, the steps, the bends flatmat left unchecked, the search's nodes and what flatmat's model leaves out. `report/index.html` and `report/report.pdf` show the section, the bend table among it. It is empty when no made part is sheet.
        Migration note: none, because nothing reads a stored report back: each build writes its own.
        """,
    },
    #{
      version: "0.8.0",
      note: """
        `report/report.schema.json` (version `0.8.0`) is provisional. It adds the optional `document` of a `BuildReport` (M4.21, bead `bhn-hdcaj.21`): the build's `process/check-result` of `cad.document`, which says in its message that FreeCAD both writes and reads the document, so its readback checks the document's structure, not its solids against the STEP files, and that the document holds no TechDraw page. `report/index.html` and `report/report.pdf` show it. It is absent for a build that asked nothing of a document, such as one of some parts.
        Migration note: none: a report that 0.7.0 accepted still validates.
        """,
    },
    #{
      version: "0.7.0",
      note: """
        `report/report.schema.json` (version `0.7.0`) is provisional. It adds the optional `tool_reach` of a `ReportStep` (design-v8.8 §14 M6.7b, bead `bhn-bn3w.9.21`): the build's matched `process/check-result` of `assembly.tool_reach` on the step. It is `pass`, `fail` with `reach.collision` or `unknown` with `reach.clearance_unbounded`, `reach.envelope_missing`, `reach.unplaced`, `reach.not_run` or `reach.reply_inconsistent`, or the matched `unknown` with `check.excluded` of a flow that doesn't list the check, and it holds no `measured`. `report/index.html`, `report/report.pdf` and `report/assembly.html` show it beside the step. It is absent for a step with no `tool_access`.
        Migration note: none: a report that 0.6.0 accepted still validates.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `report/report.schema.json` (version `0.6.0`) is provisional. It adds the required `steps`: one `ReportStep` per assembly operation (M4.10, design-v8.7 §§2, 10, O13), in the assembly sequence, each `assembly/<sub>.toml` in name order and then `assembly.toml`. Each holds the operation's `id`, `kind`, `part`, and its `into`, `interface`, `direction`, `sub_build`, `instructions` and hold fields (`duration`, `fixture`, `orientation`, `cure`) as the record states them, with `installs` and `removes`: the instance paths of the scene's part occurrences the step puts in place and takes out. It is empty when the project has no operations, and then the build plans no `report/assembly.html`.
        Migration note: none, because nothing reads a stored report back: each build writes its own.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `report/report.schema.json` (version `0.5.0`) is provisional. It adds the optional `image` of a `ReportAnalysisCase`, a `ReportFieldImage` (design-v8.8 §M6.8; M6.8b, bead `bhn-bn3w.9.23`): the build-tree path of the von Mises picture of the case, `analysis/<PN>/<case>.png`, its sha256 and the lines the picture says (the mesh level, `converged` or `not converged`, the displacement scale factor and the model's label). `report/index.html` shows the picture, and `report/report.pdf` names its path and says the same lines, with no picture in it, so the PDF's bytes stay the same across renders. The picture is for a person: no check reads it and it earns no credit.
        Migration note: none: a report that 0.4.0 accepted still validates, and the field is absent when the build drew no picture of the case.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `report/report.schema.json` (version `0.4.0`) is provisional. It adds the required `infill`: one `ReportInfill` per FDM part with a converged load case that a requirement's limit judges (M6.5c, design-v8.8), in part-number order, each holding its `part` and the `process/fdm` `FdmInfillSuggestion`, which is labelled "suggestion; unvalidated scaling". It is empty when no part has one. It is never a check result.\n
        Migration note: none, because nothing reads a stored report back: each build writes its own.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `report/report.schema.json` (version `0.3.0`) is provisional. It adds the required `mounts`: one `ReportMount` per matched `mount` result (M4.22, design-v8.7 §2 Assembly operations, O28), in the record's joint order, one for each fixed joint that declares a `mount`. Each holds its `joint` and the `process/check-result`, whose `message` is the report line and whose `report` holds the point, the tolerance and both distances. It is empty when no joint declares a mount.\n
        Migration note: none, because nothing reads a stored report back: each build writes its own.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `report/report.schema.json` (version `0.2.0`) is provisional. It adds the required `sweeps`: one `ReportSweep` per matched `joint_sweep` result (M3.12, design-v8.7 §§2, 6), in the record's joint order. There is one per side of a revolute or prismatic joint, with its `joint` and `side`, and one per fixed joint, with its `joint`. Each holds the `process/check-result`, whose `measured` is the travel the sweep certified. It is empty when the record has no joint to sweep.\n
        Migration note: none, because nothing reads a stored report back: each build writes its own.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `report/report.schema.json` (version `0.1.0`) is provisional and new. Its root, `BuildReport`, is `report/report.json` of one build (design-v8.7 §10 Reports; M4.1, bead `bhn-hdcaj.1`). It holds:\n
        - `format`: `benchhand.report/1`.
        - `version`.
        - `identity`: the product's `title`, `maker`, `contact` and `licensor`, each absent while unknown.
        - `safety`: the fixed "safety not assessed" (O28).
        - `bom`: the BOM roll-up (C-30, C-10). Each row has `pn`, `revision`, `title`, `quantity` and `supply`. The authored `designation`, `manufacturer`, `mpn` and `supplier` are each optional and kept apart. The derived optional `order_identity` and the derived `sourcing` follow, where `sourcing` is one of `made`, `orderable`, `to drawing` and `not orderable`.
        - `furnished`: every existing part of the version, placed or not, with all its authored `[furnished]` ranges, uncapped as the part contract leaves them (Q3 (c)).
        - `analyses`: one `ReportAnalysisCase` per load case of a made part, by part and load case. Each has its optional `solve`, the `solver/analysis` report, which carries its model label (C-31) and is absent when no report exists. It also has the matched `process/check-result` of `fea.strength` and `fea.stiffness` on it.\n
        Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Report.Build;

/** Provisional: the report of one build of one version, benchhand.report/1. A product identity field it doesn't hold is unknown, and the report says so; it never holds a placeholder. analyses holds every load case the build expects, whether or not a solver report exists for it; it is empty when no made part has a load case, and the report then reads "not assessed". The object is closed (design-v8.7 §10) */
@summary("BuildReport")
@id("${ID_PREFIX}report/report.schema.json")
@extension("x-version", "0.9.2")
@extension("x-status", "provisional")
model BuildReport {
  format: "benchhand.report/1";

  /** The version the build is of, without the tag prefix */
  version: Store.Manifest.ManifestSemver;

  identity: ReportIdentity;

  /** What v1 doesn't assess: it has no hazard record, and no release blocks on safety (design-v8.7 §10, O28) */
  safety: "safety not assessed";

  /** The BOM roll-up: one row per part number that ships, by part number */
  bom: ReportBomRow[];

  /** Every existing part of the version, placed or not, by part number: customer-furnished, never supplied, and its ranges authored and never checked (design-v8.7 §2, Q3 (c)). The record caps neither the parts nor their ranges, so neither does the report */
  furnished: ReportFurnishedPart[];

  /** Each load case the build expects, one per made part and load case, by part and load case: the solve and the matched result of each FEA check (design-v8.7 §§2, 6) */
  analyses: ReportAnalysisCase[];

  /** The motion sweep of each joint the build expects, one entry per side of a revolute or prismatic joint and one per fixed joint, in the record's joint order: the matched result of joint_sweep on it (design-v8.7 §§2, 6). It is empty when the record has no joint to sweep */
  sweeps: ReportSweep[];

  /** The mount of each fixed joint that declares one, in the record's joint order: the matched result of mount on it (design-v8.7 §2 Assembly operations, O28). It is empty when no joint declares a mount */
  mounts: ReportMount[];

  /** The infill suggestion of each FDM part with a converged load case that a requirement's limit judges, in part-number order (design-v8.8 M6.5c). It is labelled a suggestion with unvalidated scaling, is never a check result or credit, and is empty when no part has one */
  infill: ReportInfill[];

  /** Each assembly operation in the assembly sequence, each assembly/<sub>.toml in name order and then assembly.toml (design-v8.7 §§2, 10, O13): what the build guide, report/assembly.html, sets out and the viewer steps through. It is empty when the project has no operations */
  steps: ReportStep[];

  /** The build's `cad.document` result on the project (M4.21): `pass` for a FreeCAD document that reads back as the tree of its scene, `fail` with `fcstd.tree_mismatch` or a Label collision, else `unknown` with the code that left the build with none. Its message says that FreeCAD both writes and reads the document, so the readback checks its structure, not its solids against the STEP files, and that the document holds no TechDraw page. It measures no quantity. Absent for a build that asked nothing of a document, such as one of some parts */
  document?: Process.CheckResult.CheckResult;

  /** The sheet section (design-v8.7 §§6 Sheet metal, 10; M4.16): one entry per made part of the sheet process, in part-number order. It is empty when no made part is sheet */
  sheet: ReportSheetPart[];
}

/** One sheet part: its matched sheet results, what a release needs of each, and, as far as its checks judged them, its flat pattern, its K and flatmat's proposed bend order */
model ReportSheetPart {
  part: Project.Shared.ProjectPartNumber;

  /** Each matched sheet.* result of the part, in the plugin's check order: sheet.unfold, sheet.k_factor, sheet.min_flange, sheet.hole_to_bend, sheet.bend_relief, sheet.bend_sequence, sheet.other_rules */
  checks: ReportSheetCheck[];

  /** The flat pattern of a sheet.unfold pass, as cut/<PN>.dxf and cut/<PN>.bends.json hold it; absent when the unfold isn't a pass */
  flat?: ReportSheetFlat;

  /** The K the bends were developed with; absent when sheet.k_factor judged none, as for a part with no bends or an unfold that isn't a pass */
  k?: ReportSheetK;

  /** The bend order flatmat proposes, which is never a pass of sheet.bend_sequence; absent when it proposes none */
  order?: ReportSheetOrder;
}

/** One matched sheet result and what a release needs of it (design-v8.7 §§5 Release, 10; O11, C-53). The report says only that a waiver is required: the waiver and its reason are in the release's manifest.json alone, so the report is the same whatever the approval */
model ReportSheetCheck {
  result: Process.CheckResult.CheckResult;
  release: ReportReleaseNeed;
}

/** no waiver needed: pass or not_applicable. waiver required: warn or unknown, which a release waives by its check and subject. no waiver clears it: fail */
union ReportReleaseNeed {
  "no waiver needed",
  "waiver required",
  "no waiver clears it",
}

/** A verified flat pattern: what flatmat measured and the bend table it was unfolded with, as cut/<PN>.bends.json holds it */
model ReportSheetFlat {
  /** The sheet thickness flatmat measured, in mm */
  @minValueExclusive(0)
  thickness: float64;

  /** The flat pattern's bounding box, in mm: the outline of cut/<PN>.dxf */
  flat_size: Provider.Protocol.CadAppUnfoldFlatSize;

  /** The flat pattern's area with its holes taken out, in mm² */
  @minValueExclusive(0)
  flat_area: float64;

  /** The bend table, one row per bend in flatmat's order */
  bends: Provider.Protocol.CadAppUnfoldBend[];
}

/** The K a part's bends were developed with, as sheet.k_factor judged it */
model ReportSheetK {
  /** The K: one figure, a range, or DIN 6935 */
  @minLength(1)
  k: string;

  /** The press brake's bend-table row the K came from, or why no row matched */
  @minLength(1)
  row: string;

  /** ansi or din for a row, din6935 for DIN 6935 */
  convention: "ansi" | "din" | "din6935";

  /** Where the K came from: the row's source kind, reference and date, or DIN 6935 */
  @minLength(1)
  source: string;
}

/** The bend order flatmat found: a proposal, never a pass, because its model leaves things out (design-v8.7 §6 Bend sequence) */
model ReportSheetOrder {
  /** The bends by id, in the order proposed */
  order: int32[];

  steps: Provider.Protocol.CadAppUnfoldBendStep[];

  /** The bends flatmat set aside, such as hems and joggles, which the order doesn't cover */
  unchecked: int32[];

  /** The nodes the search took */
  @minValue(0)
  nodes: int32;

  /** What flatmat's model of the press brake leaves out */
  @minItems(1)
  leaves_out: Records.Common.nonblank_text[];
}

/** The infill suggestion of one FDM part: the lowest infill that meets the limits of its converged load cases, or none */
model ReportInfill {
  part: Project.Shared.ProjectPartNumber;
  suggestion: Process.Fdm.FdmInfillSuggestion;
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

  /** The part's authored designation, as part.toml states it, whether or not it is an order identity */
  @minLength(1)
  designation?: string;

  /** The part's authored manufacturer */
  @minLength(1)
  manufacturer?: string;

  /** The part's authored manufacturer part number */
  @minLength(1)
  mpn?: string;

  /** The part's authored supplier */
  @minLength(1)
  supplier?: string;

  /** Derived: what a buyer orders, the manufacturer and its mpn, else an eligible designation. Absent for a made part, and for a bought part that is ordered to its drawing or isn't orderable */
  @minLength(1)
  order_identity?: string;

  /** Derived from the authored fields and sourcing (design-v8.7 §2, C-10) */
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

  ranges: Project.Part.PartFurnishedRange[];
}

/** One load case the build expects of a made part: how its solve went, apart from the matched result of each FEA check on it. solve is absent when no solver report exists for the case, such as when the material or the solver is missing, and the solve then reads "not assessed" */
model ReportAnalysisCase {
  part: Project.Shared.ProjectPartNumber;
  load_case: Project.Part.LoadCaseId;

  /** The solver's report of the case, which carries its model's label (C-31); absent when none exists */
  solve?: Solver.Analysis.AnalysisReport;

  /** The picture of the case the build drew, which is for a person and is read by no check; absent when the build drew none, such as with no solver */
  image?: ReportFieldImage;

  /** The matched result of fea.strength on the case (design-v8.7 §2 Matching) */
  strength: Process.CheckResult.CheckResult;

  /** The matched result of fea.stiffness on the case */
  stiffness: Process.CheckResult.CheckResult;
}

/** The von Mises picture of one load case at its finest mesh level (design-v8.8 §M6.8): where it is in the build tree, the sha256 of its bytes, and the lines it says. It is never evidence of a check */
model ReportFieldImage {
  /** The picture's role in the build tree, analysis/<PN>/<case>.png */
  @pattern("^analysis/[A-Za-z0-9][A-Za-z0-9._-]*/[a-z][a-z0-9_-]*\\.png$")
  @maxLength(200)
  path: string;

  /** The sha256 of the picture's bytes */
  @pattern("^[0-9a-f]{64}$")
  sha256: string;

  /** The lines the picture says, top to bottom: the mesh level, converged or not converged, the displacement scale factor and the model's label */
  @minItems(1)
  @maxItems(8)
  caption: ReportImageLine[];
}

/** One line a picture says */
@minLength(1)
@maxLength(200)
scalar ReportImageLine extends string;

/** The matched joint_sweep result of one side of a joint, or of a fixed joint, or of the project when a flow list names joint_sweep and the record has no joint. The result's measured is the travel the sweep certified, in the joint's unit, and it is absent when none was; a requirement's verdict on it is not here */
model ReportSweep {
  /** The joint's id; absent for the project's one pair */
  @pattern("^[a-z][a-z0-9_-]*$")
  joint?: string;

  /** The side of nominal: low toward the range's minimum, high toward its maximum; absent for a fixed joint and for the project's one pair */
  side?: ReportSweepSide;

  result: Process.CheckResult.CheckResult;
}

/** The matched mount result of a fixed joint, or of the project when a flow list names mount and no joint declares one. The result's message is the report line: whether the mount point lies on both parts, within the tolerance, and what it misses otherwise; it measures no quantity */
model ReportMount {
  /** The joint's id; absent for the project's one pair */
  @pattern("^[a-z][a-z0-9_-]*$")
  joint?: string;

  result: Process.CheckResult.CheckResult;
}

/** One assembly operation as the build guide sets it out: the record's fields a reader assembles by, as the assembly states them, and the part occurrences the step puts in place and takes out of the scene */
model ReportStep {
  id: Project.Shared.ProjectEntityId;
  kind: Project.Assembly.ProjectOperationKind;

  /** The part the step moves or works on, or the sub-build's unit it installs, as the record names it */
  part:
    | Project.Assembly.ProjectPartRef
    | Project.Shared.ProjectEntityId
    | Project.Assembly.ProjectUnitPlacementRef;

  /** The part that receives `part`, as the record names it */
  into?: Project.Assembly.ProjectPartRef;

  /** The interface the step makes */
  `interface`?: Project.Interfaces.ProjectInterfaceId;

  /** The direction `part` travels to its installed pose, in the receiving part's model frame */
  direction?: Project.Shared.ProjectVec3;

  /** The sub-build unit the step belongs to: the id of the subassembly the unit builds; absent for the main build */
  sub_build?: Project.Shared.ProjectEntityId;

  /** The record's written guidance for the step, in order; absent when it gives none */
  @minItems(1)
  instructions?: Records.Common.nonblank_text[];

  /** hold: how long the part stays in its fixture, a time */
  @extension("x-dimension", "time")
  duration?: Records.Common.quantity_fact;

  /** hold or bench: what holds the part */
  fixture?: Records.Common.text;

  /** hold or bench: the part's up direction while it is held, in its own model frame */
  orientation?: Project.Shared.ProjectVec3;

  /** hold: the cure time and temperature of the adhesive or potting */
  cure?: Project.Assembly.ProjectCure;

  /** The instance path of each part occurrence of the scene the step puts in place, as the product GLB names its occurrences: the step's part, or every part of the unit it installs, for a joining, close, place or bench step; empty for any other kind. Sorted, each once */
  @uniqueItems
  installs: ReportInstancePath[];

  /** The instance path of each part occurrence of the scene the step takes out: its part, for a disassemble step; empty for any other kind. Sorted, each once */
  @uniqueItems
  removes: ReportInstancePath[];

  /** The build's matched `assembly.tool_reach` result of the step, one for each step with `tool_access` (design-v8.8 §14 M6.7b): `pass` when every tool's envelope backs out clear, `fail` with `reach.collision` naming the obstacle and the distance along the approach, or `unknown` with `reach.clearance_unbounded`, `reach.envelope_missing`, `reach.unplaced`, `reach.not_run`, `reach.timeout` or `reach.reply_inconsistent`. A step the build's flow doesn't list the check for holds the matched `unknown` result with `check.excluded`, and a step whose id is given twice the matched `unknown` with `check.subject_ambiguous`. It measures no quantity. Absent for a step with no `tool_access` */
  tool_reach?: Process.CheckResult.CheckResult;
}

/** A part occurrence's instance path in the scene: the ids of the occurrences that place it, outermost first, joined by / */
@pattern("^[a-z][a-z0-9_-]*(/[a-z][a-z0-9_-]*)*$")
scalar ReportInstancePath extends string;

/** The side of a joint's nominal that a sweep covers */
union ReportSweepSide {
  "low",
  "high",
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
        designation: "Compression limiter CL8000, M4 x 8, brass (E), plain (K)",
        manufacturer: "SPIROL International Corporation",
        mpn: "CMPL 4 X 8 EK CL8000",
        order_identity: "SPIROL International Corporation CMPL 4 X 8 EK CL8000",
        sourcing: "orderable",
      },
      #{
        pn: "LMP-0010",
        revision: "A",
        title: "Heat-set insert M10x1 x 12.7 OD 12.6",
        quantity: 1,
        supply: "buy",
        designation: "Heat-set insert, brass, thread M10x1-6H, L 12.7, OD 12.6 (no catalogue part identified)",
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
    sweeps: #[
      #{
        joint: "j-001",
        side: "high",
        result: #{
          milestone: "build",
          check: "joint_sweep",
          subject: "j-001/high",
          status: "pass",
          measured: #{ quantity: "travel", value: 90, unit: "deg" },
          message: "j-001/high swept 90 deg from nominal with no unintended overlap",
        },
      }
    ],
    infill: #[],
    sheet: #[],
    steps: #[
      #{
        id: "heat_set_base_bushing",
        kind: "heat_set",
        part: "LMP-0008",
        into: "LMP-0001",
        `interface`: "IF-001",
        direction: #[0, 0, -1],
        instructions: #[
          "Press the bushing in with the iron at the insert's temperature until it sits flush"
        ],
        installs: #["base-bushing"],
        removes: #[],
      }
    ],
    mounts: #[
      #{
        joint: "j-007",
        result: #{
          milestone: "build",
          check: "mount",
          subject: "j-007",
          status: "pass",
          message: "j-007: the mount point lies on LMP-0001 (0 mm) and LMP-0008 (0 mm), within 0.01 mm.",
        },
      }
    ],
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
  ReportAnalysisCase,
  #{
    part: "BEAM-0001",
    load_case: "tip",
    strength: #{
      milestone: "build",
      check: "fea.strength",
      subject: "project",
      status: "unknown",
      reason: "check.not_built",
      message: "fea.strength isn't available in this version of benchhand, so it didn't run on project",
    },
    stiffness: #{
      milestone: "build",
      check: "fea.stiffness",
      subject: "project",
      status: "unknown",
      reason: "check.not_built",
      message: "fea.stiffness isn't available in this version of benchhand, so it didn't run on project",
    },
  }
);

@@example(
  ReportFurnishedPart,
  #{ pn: "LMP-0003", title: "Upper link", ranges: #[] }
);

@@example(
  ReportSheetPart,
  #{
    part: "BRK-0001",
    checks: #[
      #{
        result: #{
          milestone: "build",
          check: "sheet.bend_sequence",
          subject: "BRK-0001",
          status: "unknown",
          reason: "bend.sequence_unproven",
          message: "flatmat proposes the bend order 1, 2 (2 nodes); a proposal proves nothing",
        },
        release: "waiver required",
      }
    ],
    k: #{
      k: "K 0.42",
      row: "the row for dc01, 2 mm, straight-88 and v12: coupon three 90° coupons, 2026-12-20",
      convention: "din",
      source: "coupon: three 90° coupons, 2026-12-20",
    },
    order: #{
      order: #[1, 2],
      steps: #[
        #{ bend: 1, flip: false, turned: false },
        #{ bend: 2, flip: false, turned: false }
      ],
      unchecked: #[],
      nodes: 2,
      leaves_out: #["springback"],
    },
  }
);
