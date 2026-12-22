// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/common/check/")
namespace Common.Check;

/** The check shapes every benchhand contract shares. Flow.Activation.CheckId is a bare reference to check_id, and record/bundle-manifest's check refers to it */
@summary("benchhand check shapes")
@id("https://benchhand.dev/contracts/common/check.schema.json")
@extension("x-version", "2.0.0")
union Check {
  unknown,
}

/** A check id of the checks_by_iteration list, such as sweep.full or evidence.check */
@pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$")
scalar check_id extends string;

@@example(Check, "sweep.full");
@@example(check_id, "fea.stale_cases");
