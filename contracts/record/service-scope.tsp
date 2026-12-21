// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/service-scope/")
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
