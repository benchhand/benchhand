// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A slot's check record, .benchhand/recovered/<plan-ulid>/<attempt-ulid>.check.json (design-v8.7 §5, Write plans
// step 3; bead bhn-gp6tx.3) [FI-1, FI-2]. A write writes it once it has hashed the displaced file and, on a
// mismatch, linked it back to its path.

import "@typespec/json-schema";
import "./one-path-plan.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/slot-check/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/slot-check.schema.json` 0.2.0 lets `sha256` be `oversize`: the displaced file was past the bound of the write that checked it, its plan's `limit`, so it was read no further and not hashed (design-v8.7 §5, One-path writes; bead `bhn-gp6tx.17`). Such a file is never equal to start, so `equals_start` is false and the file was put back as for any other mismatch. The value set grows, so every 0.1.0 record stays valid, and at 0.x the minor version goes up. Migration note: a reader of `sha256` takes `oversize` as a file that differs from start.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/slot-check.schema.json` (version `0.1.0`) is provisional and new. Its root, `SlotCheck`, is the check record `<attempt-ulid>.check.json` beside a slot: the displaced file's sha256, whether it equals start, and whether it was linked back to its path, under the format `benchhand.slot-check/1` (design-v8.7 §5, Write plans step 3; bead `bhn-gp6tx.3`). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.SlotCheck;

/** Provisional: what the check of a displaced file found. sha256 is the hash of the file in the slot when it was checked, or oversize for a file past the bound of the write that checked it, which was read no further; equals_start is whether it equals the start its slot record names; put_back is linked when the file was linked back to its path and the path and the slot name one file, path_taken when the path already held another file, and none when nothing was put back. A slot with a record but no check record is settled by the next replay before its path is classified [FI-2]. A reader goes by format first, and refuses any other with store.format_unknown [C-40]. The object is closed (design-v8.7 §5, Write plans) */
@summary("SlotCheck")
@id("https://benchhand.dev/contracts/store/slot-check.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model SlotCheck {
  format: "benchhand.slot-check/1";
  sha256: Store.OnePathPlan.FileSha256 | "oversize";
  equals_start: boolean;
  put_back: "linked" | "path_taken" | "none";
}

@@example(
  SlotCheck,
  #{
    format: "benchhand.slot-check/1",
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    equals_start: true,
    put_back: "none",
  }
);
@@example(
  SlotCheck,
  #{
    format: "benchhand.slot-check/1",
    sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    equals_start: false,
    put_back: "linked",
  }
);
