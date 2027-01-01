// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The arguments and the payload of gc.collect, which `benchhand gc` runs (design-v8.7 §9 Ownership; §14 M3.10, M5.2;
// bead bhn-4u4ii) [C-07, RI-8]. An admin tool: no MCP tool sweeps the store, so an agent working through the server
// can't delete a large file, a pin or a cache entry.

import "@typespec/json-schema";
import "../tool/descriptor.tsp";
import "./recovered.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/gc/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/gc.schema.json` (version `0.1.0`) is provisional and new. It holds the admin tool `gc.collect`, which `benchhand gc` runs, and its result (design-v8.7 §9 Ownership; M5.2's `collect` ships as a command, bead `bhn-4u4ii`). `GcCollectInput` takes the project `folder`. On `ok` the payload is `GcCollected`, a count for each area the sweep cleared: gone worktrees, large files, stale pins, and the part cache's evicted entries, left-over folders and folders it couldn't remove; the envelope's findings name each cleared worktree as `worktree.gone_cleared`. A root that can't be read is `gc.root_unreadable` and a lock held past its wait `storage.busy`, each an error that deleted nothing, with no payload. A write that an ENOSPC, an EIO or a failed sync stopped is `GcStopped`: a sweep publishes nothing, so its `publication` is always `not_published`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Gc;

const gcCollectTool: Tool.Descriptor.ToolDescriptor = #{
  name: "gc.collect",
  title: "Collect the project's local store",
  description: "Clears the project's local store of what nothing names, under the project lock: the state of gone worktrees, each file under <C>/large/ that no reachable build tree and no live job's pin names and that was last written over 24 hours ago, the pins whose job's process is gone, and the part cache's entries past the newest 5 of each part number and its damaged ones. It reads every root before it deletes anything. A root that can't be read stops it with gc.root_unreadable and nothing is deleted. A live job's folder, .benchhand/recovered/ and a pending release are never touched. Each cleared worktree is a worktree.gone_cleared finding, and the payload counts what was removed in each area. A lock that another step holds past its wait is storage.busy, and nothing is deleted. A write that a full disk, an I/O error or a failed sync stopped is an error with publication not_published: the next gc goes on.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  cli_command: "benchhand gc",
  phase: 5,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: true,
    open_world: false,
  },
};

/** What gc.collect returns: GcCollected on ok, and GcStopped on the error of a write that stopped */
union GcCollectResult {
  GcCollected,
  GcStopped,
}

/** Provisional: the arguments of gc.collect, which benchhand gc runs: folder is the project folder, the working directory or --project DIR, resolved. The result is GcCollected on ok and GcStopped on the error of a write that stopped */
@summary("benchhand gc arguments, provisional")
@id("https://benchhand.dev/contracts/store/gc.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", gcCollectTool)
@extension("x-tool-payload", GcCollectResult)
model GcCollectInput {
  folder: Store.Recovered.ProjectFolder;
}

/** What a sweep removed, the payload of gc.collect on ok. worktrees_cleared counts the gone worktrees whose refs it deleted, which the findings name; large_removed the files under <C>/large/ and pins_removed the pins of jobs that are gone. cache_evicted counts the part-cache entries it evicted, cache_swept the folders a crashed store or eviction left that it removed, and cache_failed the folders it couldn't remove whole */
model GcCollected {
  @minValue(0)
  worktrees_cleared: integer;

  @minValue(0)
  large_removed: integer;

  @minValue(0)
  pins_removed: integer;

  @minValue(0)
  cache_evicted: integer;

  @minValue(0)
  cache_swept: integer;

  @minValue(0)
  cache_failed: integer;
}

/** A sweep that an ENOSPC, an EIO or a failed sync stopped, with the core's finding on the envelope */
model GcStopped {
  /** A sweep publishes no commit point, so a stopped one is never published; it removed no large file or pin, and the next gc clears the gone worktree state it left */
  publication: "not_published";
}

@@example(GcCollectInput, #{ folder: "/home/ada/hw/lamp" });
@@example(
  GcCollected,
  #{
    worktrees_cleared: 1,
    large_removed: 3,
    pins_removed: 0,
    cache_evicted: 2,
    cache_swept: 0,
    cache_failed: 0,
  }
);
@@example(
  GcCollected,
  #{
    worktrees_cleared: 0,
    large_removed: 0,
    pins_removed: 0,
    cache_evicted: 0,
    cache_swept: 0,
    cache_failed: 0,
  }
);
@@example(GcStopped, #{ publication: "not_published" });
