// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A write plan's check record, .benchhand/recovered/<plan-ulid>/<attempt-ulid>.check.json, written and synced
// once the displaced file is hashed and, on a mismatch, put back (design-v8.7 §5 Write plans, step 3; bead
// bhn-gp6tx.2) [FI-1, FI-2]. A slot record with no check record is settled by the next replay before it
// classifies the path. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/slot-check/")
namespace Store.SlotCheck;

/** Provisional: the check of one slot. sha256 is the digest of the bytes the slot held when they were hashed, and equals_start whether they were the slot record's start. put_back says what a mismatch did: linked, the slot's file was linked back to the path and the slot keeps its name; path_taken, something was at the path, so both files stay; none, the bytes equalled start and nothing was linked. The object is closed */
@summary("SlotCheckRecord")
@id("https://benchhand.dev/contracts/store/slot-check.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model SlotCheckRecord {
  format: "benchhand.slot-check/1";

  @pattern("^[0-9a-f]{64}$")
  sha256: string;

  equals_start: boolean;
  put_back: "linked" | "path_taken" | "none";
}

@@example(
  SlotCheckRecord,
  #{
    format: "benchhand.slot-check/1",
    sha256: "8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4",
    equals_start: true,
    put_back: "none",
  }
);
