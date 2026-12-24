// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version.diff tool (design-v8.7 §8; design-v4 §8, the entity level; bead bhn-gp6tx.12, M2.11): the entity diff
// of two saved versions, and the fields of their machine snapshots that differ, each change with its old and new
// values and its bump reasons.

import "@typespec/json-schema";
import "../store/intent.tsp";
import "../store/manifest.tsp";
import "../store/machine-snapshot.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/version/diff/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `version/diff.schema.json` moves from 0.1.0 to 0.2.0, a widening announced by the minor version while the contract is 0.x (bead `bhn-gp6tx.20`, M2.11b): `from` and `to` now take `@working`, the live project folder, as well as the name of a saved version, as design-v8.7 §8 has it in M2. `DiffRef` is the new type of both, a saved version's semver or `@working`. `DiffSide` is now one of two shapes: `SavedDiffSide`, a saved version's semver with its required `version_commit`, as in 0.1.0, or `WorkingDiffSide`, `version` `@working` and nothing else, so a saved side with no commit and a working side with one are both refused. The `@working` side is what a save of the folder would write now: its entity documents and the machine snapshots of the processes its parts need, read without a lock and with no git write, from temporary trees only. A machine of the working project that doesn't resolve is left out of `machines`, with the warning `version.machine_not_compared`. `@working` against itself is read once, so its diff is empty. The tool's title and description say so. Drafts, the geometry and text levels, and paging still come later. Migration note: every 0.1.0 instance is valid, and a consumer that reads a side tells the two shapes apart by `version`.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `version/diff.schema.json` (version `0.1.0`) is provisional and new. Its root, `VersionDiffInput`, is the arguments of `version.diff` (design-v8.7 §8; bead `bhn-gp6tx.12`, M2.11): the required `from` and `to`, each the name of a saved version of the open project. The root carries the read tool `versionDiffTool`: `sync`, stage-gate class `none`, phase 3, `v8_layout`, no flag, and read-only annotations. Its `$defs` hold the payload, `VersionDiffPayload`: `from` and `to`, each a `DiffSide` with its `version` and `version_commit`; `changes`, each an `EntityDiffChange` with its entity `kind` and `key`, the `field` and the vector `index` it is about, absent for the entity whole or the field whole, its `op`, `added`, `removed` or `changed`, the JSON value `before` and `after`, absent on the side that holds none, and its bump `reasons`; `machines`, each a `MachineDiffChange` with its `process`, the snapshot `field` that differs, `op`, `before`, `after` and `reasons`; and `reasons` and `bump`, the entity side's reasons and `machine.changed` for each process whose snapshot differs, and the largest of them, or null when neither changed. The rows of files that hold no entity, such as a part's `model.py`, are the manifest's and not the diff's. Only saved versions are compared: `@working` and drafts, the geometry and text levels, and paging come later (design-v8.7 §8). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Version.Diff;

const versionDiffTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.diff",
  title: "Compare two versions",
  description: "Compares two sides of the open project, from and to, each a saved version or `@working`, the project's files as they are now, unsaved edits included, at the entity level: each entity added or removed, each field of an entity both hold that changed, and each element of a field that is a vector of numbers on both sides, with the value each side holds and the bump reasons the version table gives the change. Also lists each field of a machine snapshot that differs, with the reason machine.changed. Reads the saved versions' trees and, for `@working`, the project's files and the machine library, and makes no git write: the working side's loaders read from temporary trees only. A diff of two saved versions takes no lock; one with `@working` holds the project's store lock for the live read alone, so a restore or a save never starts or finishes during it, and a lock held past its wait is storage.busy. `@working` against itself is read once, so its diff is empty. While an interrupted write plan is unfinished, a diff of `@working` is write.interrupted. A machine of the working project that doesn't resolve is left out of the machine changes, with the warning version.machine_not_compared. A working project that a save would refuse, such as a file that isn't valid TOML, gives that finding and nothing is compared. A version this project hasn't saved is version.unknown, and a side whose entity documents or snapshots aren't what a save writes is version.entities_damaged or version.snapshot_damaged, with nothing compared.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of version.diff (design-v8.7 §8; bead bhn-gp6tx.12). The root carries the versionDiffTool descriptor, and the payload is VersionDiffPayload */
@summary("benchhand version.diff arguments, provisional")
@id("https://benchhand.dev/contracts/version/diff.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", versionDiffTool)
@extension("x-tool-payload", VersionDiffPayload)
model VersionDiffInput {
  /** The side the diff starts from: a saved version, such as 0.1.0, or `@working` */
  @maxLength(256)
  from: DiffRef;

  /** The side the diff goes to: a saved version, such as 0.1.1, or `@working` */
  @maxLength(256)
  to: DiffRef;
}

/** A side of a diff, named: the semver of a saved version of the open project, or `@working`, the live project folder as a save of it would write it now */
union DiffRef {
  Store.Manifest.ManifestSemver,
  "@working",
}

/** What version.diff returns: the two versions compared, the entity changes sorted by kind, key and field, the entity whole first, the machine snapshot changes sorted by process and field, and the diff's bump reasons, the entity side's and machine.changed for each process whose snapshot differs, with the largest of them, or null when neither changed */
model VersionDiffPayload {
  from: DiffSide;
  to: DiffSide;
  changes: EntityDiffChange[];
  machines: MachineDiffChange[];
  reasons: Store.Manifest.ManifestBumpReason[];
  bump: Store.Manifest.ManifestBumpLevel | null;
}

/** One side of a diff: a saved version with its version commit, or `@working`, which is no commit */
union DiffSide {
  SavedDiffSide,
  WorkingDiffSide,
}

/** A saved version as a side of a diff: its semver and its version commit */
model SavedDiffSide {
  version: Store.Manifest.ManifestSemver;
  version_commit: Store.Intent.ObjectId;
}

/** The live project folder as a side of a diff: `@working`, which is no commit, so it holds no version_commit */
model WorkingDiffSide {
  version: "@working";
}

/** What happened to an entity, a field or an element: added, removed or changed */
union DiffOp {
  "added",
  "removed",
  "changed",
}

/** One change of the entity diff: the entity kind and key, the one field of an entity both sides hold that changed, absent for the entity whole, and the element index of a field that is a vector of numbers on both sides, absent for the field whole. before is absent for something added and after for something removed; otherwise each is the JSON value that side holds, the whole entity document for the entity whole. reasons are its bump reasons */
model EntityDiffChange {
  @minLength(1)
  kind: string;

  @minLength(1)
  key: string;

  @minLength(1)
  field?: string;

  @minValue(0)
  index?: int32;

  `op`: DiffOp;
  before?: unknown;
  after?: unknown;
  reasons: Store.Manifest.ManifestBumpReason[];
}

/** One field of a machine snapshot that differs between the versions: the process, the field of the snapshot's machine, or id or provenance, its op, the value each side holds, absent on the side that holds none, and its reasons, machine.changed */
model MachineDiffChange {
  process: Store.MachineSnapshot.MachineProcess;

  @minLength(1)
  field: string;

  `op`: DiffOp;
  before?: unknown;
  after?: unknown;
  reasons: Store.Manifest.ManifestBumpReason[];
}

@@example(VersionDiffInput, #{ from: "0.1.0", to: "0.1.1" });
@@example(VersionDiffInput, #{ from: "0.1.1", to: "@working" });
@@example(
  VersionDiffPayload,
  #{
    from: #{
      version: "0.1.0",
      version_commit: "2222222222222222222222222222222222222222",
    },
    to: #{
      version: "0.1.1",
      version_commit: "4444444444444444444444444444444444444444",
    },
    changes: #[
      #{
        kind: "parameter",
        key: "LMP-0011/width",
        field: "value",
        `op`: "changed",
        before: 6,
        after: 6.5,
        reasons: #[
          #{
            code: "semver.parameter_changed",
            bump: "patch",
            subject: "LMP-0011/width",
          }
        ],
      }
    ],
    machines: #[
      #{
        process: "fdm",
        field: "hotend_max_c",
        `op`: "changed",
        before: 350,
        after: 300,
        reasons: #[
          #{
            code: "machine.changed",
            bump: "patch",
            subject: "fdm",
            ambiguous: true,
          }
        ],
      }
    ],
    reasons: #[
      #{
        code: "semver.parameter_changed",
        bump: "patch",
        subject: "LMP-0011/width",
      }
    ],
    bump: "patch",
  }
);
@@example(
  VersionDiffPayload,
  #{
    from: #{
      version: "0.1.1",
      version_commit: "4444444444444444444444444444444444444444",
    },
    to: #{ version: "@working" },
    changes: #[
      #{
        kind: "parameter",
        key: "LMP-0011/width",
        field: "value",
        `op`: "changed",
        before: 6.5,
        after: 7,
        reasons: #[
          #{
            code: "semver.parameter_changed",
            bump: "patch",
            subject: "LMP-0011/width",
          }
        ],
      }
    ],
    machines: #[],
    reasons: #[
      #{
        code: "semver.parameter_changed",
        bump: "patch",
        subject: "LMP-0011/width",
      }
    ],
    bump: "patch",
  }
);
