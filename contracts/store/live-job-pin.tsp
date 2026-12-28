// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A live-job pin, <C>/pins/<job-ulid>.json in git's common dir (design-v8.7 §§1, 9 Ownership; M5.2, bead
// bhn-dvcjf.2) [C-07]. A job writes it to name the large files under <C>/large/ that it will point to, and removes
// it when it ends. benchhand gc keeps each file a pin names while the pin's owner process runs, from any worktree of
// the repository. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "./intent.tsp";
import "./job-owner.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/live-job-pin/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/live-job-pin.schema.json` (version `0.1.0`) is provisional and new. Its root, `LiveJobPin`, is `<C>/pins/<job-ulid>.json` in git's common dir (design-v8.7 §§1, 9 Ownership; M5.2, bead `bhn-dvcjf.2`) [C-07]. It holds `format` (`benchhand.live-job-pin/1`, the format dispatch key [C-40]), `job`, the ULID of the job that wrote it and the pin's file name, `owner`, the job's owner process as `store/job-owner` records it, and `large`, the sha256 of each file under `<C>/large/` that the job will point to, at most 10,000. benchhand gc keeps each of those files while the owner process runs, and removes the pin once it no longer does. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.LiveJobPin;

/** Provisional: the large files a live job will point to. While the process owner names runs, benchhand gc removes none of them, whatever their age; once it no longer runs, the pin is no one's. The object is closed (design-v8.7 §9) */
@summary("LiveJobPin")
@id("https://benchhand.dev/contracts/store/live-job-pin.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model LiveJobPin {
  format: "benchhand.live-job-pin/1";

  /** The job that wrote the pin, whose file is <job>.json */
  job: Store.Intent.Ulid;

  /** The job's owner process, judged by the rules of a job directory's owner.json */
  owner: Store.JobOwner.JobOwnerRecord;

  /** The sha256 of each file under <C>/large/ the job will point to, each once */
  @maxItems(10000)
  @uniqueItems
  large: Provider.Protocol.Sha256[];
}

@@example(
  LiveJobPin,
  #{
    format: "benchhand.live-job-pin/1",
    job: "01KD8Z3V6Q2M7W4N9R1T5Y8B0C",
    owner: #{
      format: "benchhand.job-owner/1",
      pid: 41210,
      start_time: "6f1c9e8a-2b7d-4c3e-9a41-0d5e7b2c8f13:1843302",
      host: "bench-01",
    },
    large: #[
      "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
    ],
  }
);
