// SPDX-FileCopyrightText: 2027 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A result-cache key document (result cache design, beads bhn-kagsv and bhn-f01qs; contracts slice bhn-2nzqh). The
// sha256 of the RFC 8785 bytes of its typed form, as store/part-key computes it, names the entry
// <C>/result-cache/<kind>/<key>/. It holds every input the kernel or the solver reads for one sweep side, one
// interference pair or one load case, projected from the request the build would send, and never a version name, a
// path below a job, a time or a check setting: the caches hold raw output, and the checks judge it again.

import "@typespec/json-schema";
import "../project/materials.tsp";
import "../project/part.tsp";
import "../project/shared.tsp";
import "../provider/manifest.tsp";
import "../provider/protocol.tsp";
import "./part-key.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/result-key/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/result-key.schema.json` 0.2.0 adds the required `walk` to `SweepSideKeyDocument`: the sampling rule of the kernel walk that produced the side, `adaptive/1` for the top-down walk with conservative advancement of ADR-0035 (beads `bhn-5tni5`, `bhn-zqruu`). That walk takes other samples, halvings and envelopes than the grid walk of design-v8.7 §6 did, so a side the grid walk stored is keyed apart and misses. Migration note: a stored sweep entry without `walk` fails the entry schema and is a miss, a rerun of that side; no entry is rewritten.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/result-key.schema.json` (version `0.1.0`) is provisional and new (bead `bhn-2nzqh`; result cache design, beads `bhn-kagsv` and `bhn-f01qs`). Its root, `ResultKeyDocument`, is one of three closed key documents, told apart by `schema` and `kind`. A `SweepSideKeyDocument` (`benchhand.sweep-side-key/1`, kind `sweep`) keys one side of one joint's sweep: the joint's whole row and `side`, the `parent_frame`, the world placement of the joint's parent occurrence that takes its axis and origin into the world, the `topology` digest of every joint's type, parent and child, the `chain` of each joint at or below it without its range, the `moving` occurrences, the `fits` with an end among them, the `fit_ends`, each static occurrence those fits name, whose placement decides which fits the joint turns in and whose part a fit region cuts, the digest of each features entry their surfaces use, and the `near` static occurrences. The parent frame and the fit ends are keyed whether or not they are near. A `PairKeyDocument` (`benchhand.pair-key/1`, kind `pair`) keys one interference pair: each occurrence with its placement, STEP and the chain of joints on its path to the world, the pair's press fits as sent and their features digests. A `FeaCaseKeyDocument` (`benchhand.fea-case-key/1`, kind `fea`) keys one load case: the part, the case table, the part's STEP and features digests, the bounds diagonal that sets the mesh sizes, the material's `mechanical` table, the solver's tools key, the probe's digest of its mesher and solver, which is required because a solver that reports none can't be keyed, and whether a picture is drawn, which the same solver provider and launch render. Each names the `provider` that runs it, with its environment key and launch digest, and the `benchhand_version`. The key is the sha256 of the RFC 8785 bytes of the document's typed form, as `store/part-key` defines it, with a sweep side's `near` left out: an entry is found by the rest, and then reused only when `near` matches and no other static occurrence meets the side's envelope. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.ResultKey;

/** Provisional: everything the kernel or the solver reads for one cached result, a sweep side, an interference pair or a load case, told apart by schema and kind. Its key is the sha256 of the RFC 8785 bytes of its typed form, as store/part-key defines the typed form, a sweep side's near left out. It never holds a version name, a commit, a job path, a time or a check setting: the result cache holds raw output, which the checks judge again */
@summary("ResultKeyDocument")
@id("${ID_PREFIX}store/result-key.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@oneOf
union ResultKeyDocument {
  SweepSideKeyDocument,
  PairKeyDocument,
  FeaCaseKeyDocument,
}

/** One side of one joint's sweep. The key hashes every field but near; a lookup reuses the entry only when near holds the same occurrences, each with the same pn, placement and STEP, and no other static occurrence's box, at its current placement, meets the entry's envelope grown by the margin. The object is closed */
model SweepSideKeyDocument {
  schema: "benchhand.sweep-side-key/1";
  kind: "sweep";

  /** The swept joint's whole row, its range included */
  joint: Provider.Protocol.KernelSweepJoint;

  side: Provider.Protocol.KernelSweepSide;

  /** The sampling rule of the kernel walk that produced the side (ADR-0035): the top-down walk with conservative advancement. A side another walk stored is keyed apart and misses */
  walk: "adaptive/1";

  /** The nominal world placement of the joint's parent occurrence, a 4×4 row-major matrix in mm: the kernel takes the joint's axis and origin into the world through it. Keyed whether or not the parent is near, so a parent that moves outside the envelope still changes the key */
  @minItems(16)
  @maxItems(16)
  parent_frame: float64[];

  /** The sha256 of the RFC 8785 bytes of the typed list of every joint's id, type, parent and child, in the request's joint order: a joint added, removed or re-parented changes it */
  topology: Provider.Protocol.Sha256;

  /** Each joint at or below the swept one, the swept one first, then in the request's joint order, without its range */
  @minItems(1)
  @maxItems(5000)
  chain: ResultKeyChainJoint[];

  /** Each occurrence that rides on the joint or on a joint below it, in the request's occurrence order */
  @minItems(1)
  @maxItems(5000)
  moving: ResultKeyOccurrence[];

  /** Each fit or contact interface with an end in moving, as the request sends it, in its order */
  @maxItems(10000)
  fits: Provider.Protocol.KernelSweepFit[];

  /** Each static occurrence that a fit of fits names, once, in the request's occurrence order. Its placement decides whether the fit's regions hold the joint's origin, so whether the fit qualifies and what left_out holds, and its part is what the fit's region cuts: keyed whether or not it is near */
  @maxItems(5000)
  fit_ends: ResultKeyOccurrence[];

  /** The sha256 of the RFC 8785 bytes of the typed form of each part's features entry that a fit's surfaces name, by part number */
  @maxProperties(5000)
  features: Record<Provider.Protocol.Sha256>;

  /** Each static occurrence whose box meets the side's envelope grown by the margin, in the request's occurrence order. Not hashed into the key: a lookup compares it */
  @maxItems(5000)
  near: ResultKeyOccurrence[];

  provider: ResultKeyProvider;
  benchhand_version: Store.PartKey.PluginVersion;
}

/** One interference pair, a before b by instance path. The object is closed */
model PairKeyDocument {
  schema: "benchhand.pair-key/1";
  kind: "pair";

  /** The pair's occurrence whose instance path sorts first */
  a: ResultKeyPairSide;

  /** The other occurrence */
  b: ResultKeyPairSide;

  /** The pair's press fits, as the request sends them, in its order */
  @maxItems(64)
  fits: Provider.Protocol.KernelInterferenceFit[];

  /** The sha256 of the RFC 8785 bytes of the typed form of each part's features entry that a fit names, by part number */
  @maxProperties(2)
  features: Record<Provider.Protocol.Sha256>;

  provider: ResultKeyProvider;
  benchhand_version: Store.PartKey.PluginVersion;
}

/** One occurrence of a pair: its placement and STEP, and each joint on its path to the world frame without its range, nearest the world first, so anything that moves it is keyed. The object is closed */
model ResultKeyPairSide {
  ...ResultKeyOccurrence;

  @maxItems(5000)
  chain: ResultKeyChainJoint[];
}

/** One load case of one part. No print hint, machine, exporter or lib/ file is keyed: the solver reads none of them. The object is closed */
model FeaCaseKeyDocument {
  schema: "benchhand.fea-case-key/1";
  kind: "fea";
  pn: Project.Shared.ProjectPartNumber;

  /** The load case's whole table, as part.toml has it */
  load_case: Project.Part.LoadCase;

  /** The sha256 of the part's verified STEP, the file the solver meshes */
  step_sha256: Provider.Protocol.Sha256;

  /** The sha256 of the part's features.json, which resolves the case's fixed and loaded features */
  features_sha256: Provider.Protocol.Sha256;

  /** The diagonal of the part's bounds in mm, which sets the mesh sizes of the ladder */
  @minValueExclusive(0)
  diagonal_mm: float64;

  /** The material's mechanical table, its elastic data and its strength */
  mechanical: Project.Materials.MaterialMechanical;

  provider: ResultKeyProvider;

  /** The sha256 of the mesher and solver binaries the solver provider's probe reports, gmsh and ccx. A solver whose probe reports none can't be keyed, and its cases are never cached */
  tools_key: Provider.Protocol.Sha256;

  /** Whether the build asks for the case's picture, which the render hook draws with the same solver provider and launch. An entry of a case that asks for one holds its picture */
  images: boolean;

  benchhand_version: Store.PartKey.PluginVersion;
}

/** One placed occurrence as a key holds it: its instance path, part number, world placement at every joint's nominal and the sha256 of the STEP the request sends for its part. The object is closed */
model ResultKeyOccurrence {
  occurrence: Provider.Protocol.KernelInstancePath;
  pn: Provider.Protocol.KernelPartNumber;

  /** A 4×4 row-major matrix, in mm */
  @minItems(16)
  @maxItems(16)
  placement: float64[];

  step_sha256: Provider.Protocol.Sha256;
}

/** One joint of a chain: its row without its range. The object is closed */
model ResultKeyChainJoint {
  joint: Provider.Protocol.KernelSlug;
  type: Provider.Protocol.KernelSweepJointType;
  parent: Provider.Protocol.KernelInstancePath;
  child: Provider.Protocol.KernelInstancePath;

  @minItems(3)
  @maxItems(3)
  axis: float64[];

  @minItems(3)
  @maxItems(3)
  origin: float64[];

  nominal: float64;
}

/** The provider that runs the result: its name, its environment key, which covers its code and constants, and its launch digest, as store/part-key's launches holds one. The object is closed */
model ResultKeyProvider {
  name: Provider.Manifest.ProviderName;
  runtime_key: Provider.Protocol.Sha256;
  launch: Provider.Protocol.Sha256;
}

@@example(
  ResultKeyDocument,
  #{
    schema: "benchhand.sweep-side-key/1",
    kind: "sweep",
    joint: #{
      joint: "j-head",
      type: "revolute",
      parent: "arm-upper",
      child: "head",
      axis: #[0.0, 1.0, 0.0],
      origin: #[0.0, 0.0, 180.0],
      nominal: 0.0,
      range: #[-60.0, 60.0],
    },
    side: "low",
    walk: "adaptive/1",
    parent_frame: #[
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
    topology: "1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d",
    chain: #[
      #{
        joint: "j-head",
        type: "revolute",
        parent: "arm-upper",
        child: "head",
        axis: #[0.0, 1.0, 0.0],
        origin: #[0.0, 0.0, 180.0],
        nominal: 0.0,
      }
    ],
    moving: #[
      #{
        occurrence: "head",
        pn: "SCL-0004",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          180.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
        step_sha256: "2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e",
      }
    ],
    fits: #[],
    fit_ends: #[],
    features: #{},
    near: #[
      #{
        occurrence: "arm-upper",
        pn: "SCL-0003",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
        step_sha256: "4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a",
      }
    ],
    provider: #{
      name: "kernel-build123d",
      runtime_key: "00000000000000000000000000000000000000000000000000000000000000b2",
      launch: "00000000000000000000000000000000000000000000000000000000000000c2",
    },
    benchhand_version: "0.10.0",
  }
);

@@example(
  ResultKeyDocument,
  #{
    schema: "benchhand.pair-key/1",
    kind: "pair",
    a: #{
      occurrence: "arm-upper",
      pn: "SCL-0003",
      placement: #[
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0
      ],
      step_sha256: "4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a",
      chain: #[
        #{
          joint: "j-arm",
          type: "revolute",
          parent: "clamp",
          child: "arm-upper",
          axis: #[0.0, 1.0, 0.0],
          origin: #[0.0, 0.0, 40.0],
          nominal: 0.0,
        }
      ],
    },
    b: #{
      occurrence: "shelf",
      pn: "SCL-0202",
      placement: #[
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        -20.0,
        0.0,
        0.0,
        0.0,
        1.0
      ],
      step_sha256: "6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c",
      chain: #[],
    },
    fits: #[],
    features: #{},
    provider: #{
      name: "kernel-build123d",
      runtime_key: "00000000000000000000000000000000000000000000000000000000000000b2",
      launch: "00000000000000000000000000000000000000000000000000000000000000c2",
    },
    benchhand_version: "0.10.0",
  }
);

@@example(
  ResultKeyDocument,
  #{
    schema: "benchhand.fea-case-key/1",
    kind: "fea",
    pn: "SCL-0003",
    load_case: #{
      id: "tilt_left",
      fixed: #["pivot_bore"],
      forces: #[#{ feature: "head_mount", n: #[-5.0, 0.0, -10.0] }],
    },
    step_sha256: "4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a",
    features_sha256: "8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e",
    diagonal_mm: 212.5,
    mechanical: #{ e_mpa: 2000, nu: 0.35, strength_mpa: 40 },
    provider: #{
      name: "solver-calculix",
      runtime_key: "00000000000000000000000000000000000000000000000000000000000000d2",
      launch: "00000000000000000000000000000000000000000000000000000000000000e2",
    },
    tools_key: "00000000000000000000000000000000000000000000000000000000000000f2",
    images: true,
    benchhand_version: "0.10.0",
  }
);
