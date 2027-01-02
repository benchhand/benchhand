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
@baseUri("${ID_PREFIX}store/gc/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/gc.schema.json` 0.2.0 adds the result cache to `gc.collect` (result cache design §3; slice 3, bead `bhn-amdbz`). `GcCollected` gains the required `results_evicted`, the result-cache entries it evicted, damaged ones and those past the newest 5 of each sweep side, interference pair and load case or past 256 MiB over the whole cache, oldest first, `results_swept`, the folders a crashed store or eviction left that it removed, and `results_failed`, the folders it couldn't remove whole; a result-cache folder it couldn't remove whole stops it as a part-cache one does. Migration note: a reader of 0.1.0's payload finds three more counts; nothing else changed.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/gc.schema.json` (version `0.1.0`) is provisional and new. It holds the admin tool `gc.collect`, which `benchhand gc` runs, and its result (design-v8.7 §9 Ownership; M5.2's `collect` ships as a command, bead `bhn-4u4ii`). `GcCollectInput` takes the project `folder`. On `ok` the payload is `GcCollected`, a count for each area: gone worktrees cleared; large files moved to the quarantine, deleted from it a day later, and put back from it; stale pins; and the part cache's evicted entries, left-over folders and folders it couldn't remove. The envelope's findings name each cleared worktree as `worktree.gone_cleared`. A root that can't be read is `gc.root_unreadable` and a lock held past its wait `storage.busy`, each an error that deleted nothing, with no payload. A removal or a sync that failed after the sweep began to delete is `GcStopped`: its `publication` is always `not_published`, since a sweep publishes nothing, and `done` counts what it had removed by then. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Gc;

const gcCollectTool: Tool.Descriptor.ToolDescriptor = #{
  name: "gc.collect",
  title: "Collect the project's local store",
  description: "Clears the project's local store of what nothing names, under the project lock, which it holds from its first read to its last removal: the state of gone worktrees; each file under <C>/large/ that no reachable build tree and no live job's pin names and that was last written over 24 hours ago, which it moves to <C>/large/.gc-trash/, where a reader still finds it, and deletes a day later unless a root names it again, when it puts it back; the pins whose job's process is gone; the part cache's entries past the newest 5 of each part number and its damaged ones; and the result cache's entries past the newest 5 of each sweep side, interference pair and load case, past 256 MiB over the whole cache, oldest first, and its damaged ones. It reads every root before it deletes anything. A root that can't be read stops it with gc.root_unreadable and nothing is deleted. A live job's folder, .benchhand/recovered/, a pending release and a kept build's folder are never touched. Each cleared worktree is a worktree.gone_cleared finding, and the payload counts what was done in each area. A lock that another step holds past its wait is storage.busy, and nothing is deleted. A removal or a sync that fails stops it with an error whose publication is not_published and whose done counts what it removed before. A file whose last root a run removed, such as a gone worktree's ref, goes on the next run, so a second run can remove more.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  cli_command: "benchhand gc",
  phase: 5,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: false,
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
@id("${ID_PREFIX}store/gc.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", gcCollectTool)
@extension("x-tool-payload", GcCollectResult)
model GcCollectInput {
  folder: Store.Recovered.ProjectFolder;
}

/** What a sweep did, the payload of gc.collect on ok and the done of GcStopped. worktrees_cleared counts the gone worktrees whose refs it deleted, which the findings name. large_quarantined counts the files under <C>/large/ it moved to <C>/large/.gc-trash/, large_deleted the files it deleted, from there after a day or an attach's old temporary file, and large_restored the files it put back from there because a root names them again. pins_removed counts the pins of jobs that are gone. cache_evicted counts the part-cache entries it evicted, cache_swept the folders a crashed store or eviction left that it removed, and cache_failed the folders it couldn't remove whole. results_evicted, results_swept and results_failed count the same for the result cache. A file or folder that was already gone is in no count */
model GcCollected {
  @minValue(0)
  worktrees_cleared: integer;

  @minValue(0)
  large_quarantined: integer;

  @minValue(0)
  large_deleted: integer;

  @minValue(0)
  large_restored: integer;

  @minValue(0)
  pins_removed: integer;

  @minValue(0)
  cache_evicted: integer;

  @minValue(0)
  cache_swept: integer;

  @minValue(0)
  cache_failed: integer;

  @minValue(0)
  results_evicted: integer;

  @minValue(0)
  results_swept: integer;

  @minValue(0)
  results_failed: integer;
}

/** A sweep that a failed removal or sync stopped after it began to delete, or whose eviction left part-cache or result-cache folders it couldn't remove, with the core's finding on the envelope */
model GcStopped {
  /** A sweep publishes no commit point, so a stopped one is never published */
  publication: "not_published";

  /** What the sweep had done when it stopped: the next gc goes on from there */
  done: GcCollected;
}

@@example(GcCollectInput, #{ folder: "/home/ada/hw/lamp" });
@@example(
  GcCollected,
  #{
    worktrees_cleared: 1,
    large_quarantined: 3,
    large_deleted: 1,
    large_restored: 0,
    pins_removed: 0,
    cache_evicted: 2,
    cache_swept: 0,
    cache_failed: 0,
    results_evicted: 0,
    results_swept: 0,
    results_failed: 0,
  }
);
@@example(
  GcCollected,
  #{
    worktrees_cleared: 0,
    large_quarantined: 0,
    large_deleted: 0,
    large_restored: 0,
    pins_removed: 0,
    cache_evicted: 0,
    cache_swept: 0,
    cache_failed: 0,
    results_evicted: 0,
    results_swept: 0,
    results_failed: 0,
  }
);
@@example(
  GcStopped,
  #{
    publication: "not_published",
    done: #{
      worktrees_cleared: 1,
      large_quarantined: 1,
      large_deleted: 0,
      large_restored: 0,
      pins_removed: 0,
      cache_evicted: 0,
      cache_swept: 0,
      cache_failed: 0,
      results_evicted: 0,
      results_swept: 0,
      results_failed: 0,
    },
  }
);
