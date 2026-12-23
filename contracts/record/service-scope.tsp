// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/service-scope/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `record/service-scope.schema.json` (version `0.2.0`) is provisional. It is the service-class table, which ships once as package data, `benchhand_core/record/evidence/data/service-scope.yaml` (spec 007, FR-032, research R2). It requires `always_in_scope`, a list of obligation family prefixes, and `classes`, which maps each service class to a `ServiceClassPolicy`. A policy requires five fields and refuses any other key:
        
        - `families`, a list of family prefixes, or `all`
        - `levels` and `claims`, each a non-empty set of `record/common`'s `evidence_level`
        - `trial` and `waivers`, each a boolean
        
        A class key must be a `record/common` `service_class`, and a `not` refuses `unknown`. That the keys are every other class is a loader rule, not a schema rule. The generated Python model drops the `not` and `uniqueItems`, so a reader checks the file with `benchhand_contracts.violations`. It is provisional because the prototype's PR #347 changes the service-class scope, and a port of that PR is expected to change the table. Spec 007 owns it. Migration note: none, because no record holds the table.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/service-scope.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Records.ServiceScope;

/** Provisional: the service-class table, which gives each service class the obligation families a release of that class must resolve, the evidence levels at which they count and may be claimed, and whether the class permits an unvalidated trial or a waiver (IR-049). The one instance ships as package data, benchhand_core/record/evidence/data/service-scope.yaml, and every consumer takes its class list and dispositions from it. A table's class keys are exactly the record's service classes other than unknown; the loader checks that the set is complete, because the schema only refuses a key that is not one */
@summary("benchhand service-class table (service-scope.yaml), provisional")
@id("https://benchhand.dev/contracts/record/service-scope.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model ServiceScopeTable {
  /** The obligation family prefixes that every class must resolve, whatever its families */
  always_in_scope: family_prefix[];

  /** One policy per service class, keyed by the class. unknown is never a key: an unknown or absent class puts every obligation in scope */
  @extension(
    "propertyNames",
    #{
      $ref: "common.schema.json#/$defs/service_class",
      not: #{ `const`: "unknown" },
    }
  )
  classes: Record<ServiceClassPolicy>;
}

/** What a release of one service class must resolve and may claim */
model ServiceClassPolicy {
  /** The obligation family prefixes a release of the class must resolve, or all for every obligation */
  families: family_prefix[] | "all";

  /** The evidence levels at which the families count */
  levels: evidence_levels;

  /** The evidence levels a release of the class may claim */
  claims: evidence_levels;

  /** Whether the class permits an unvalidated trial, a waived physical obligation */
  trial: boolean;

  /** Whether the class accepts a waiver at all */
  waivers: boolean;
}

/** An obligation family prefix: an obligation is covered when its family starts with it, so intent. covers intent.capture and optical.route covers optical.route itself */
@pattern("^[a-z][a-z0-9_]*(\\.[a-z0-9][a-z0-9_]*)*\\.?$")
scalar family_prefix extends string;

/** A non-empty set of evidence levels */
@minItems(1)
@uniqueItems
model evidence_levels is Common.evidence_level[];

@@example(
  ServiceClassPolicy,
  #{
    families: #["intent.", "cad.", "optical.route"],
    levels: #["cad_valid", "geometrically_manufacturable"],
    claims: #["cad_valid"],
    trial: false,
    waivers: true,
  }
);

@@example(
  ServiceScopeTable,
  #{
    always_in_scope: #["requirement.", "policy."],
    classes: #{
      appearance_concept: #{
        families: #["intent.", "cad.", "optical.route"],
        levels: #["cad_valid", "geometrically_manufacturable"],
        claims: #["cad_valid", "geometrically_manufacturable"],
        trial: false,
        waivers: true,
      },
      safety_critical: #{
        families: "all",
        levels: #["cad_valid", "physically_validated"],
        claims: #["cad_valid", "physically_validated"],
        trial: false,
        waivers: false,
      },
    },
  }
);
