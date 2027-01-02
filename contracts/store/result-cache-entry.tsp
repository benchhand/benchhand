// SPDX-FileCopyrightText: 2027 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A result-cache entry, <C>/result-cache/<kind>/<key>/entry.json (result cache design, beads bhn-kagsv and bhn-f01qs;
// contracts slice bhn-2nzqh): the raw output of one sweep side, one interference pair or one load case, stored by the
// build that ran it. A later build reuses it only when its key document equals the one it computes and its payload
// still hashes to payload_sha256. It holds kernel and solver output, never a check result: the checks judge it
// again with the current record. An output that was unknown or didn't converge is never stored.

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "../process/check-result.tsp";
import "../provider/protocol.tsp";
import "../solver/analysis.tsp";
import "./result-key.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/result-cache-entry/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `store/result-cache-entry.schema.json` 0.3.0 follows `store/result-key` 0.2.0: a sweep entry's `key_document` holds the required `walk`, the sampling rule of the kernel walk that produced the side (ADR-0035, bead `bhn-5tni5`). Migration note: an entry the grid walk stored has no `walk`, so it fails this schema and is read as a miss; the side reruns and is stored again.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/result-cache-entry.schema.json` 0.2.0 binds a sweep side's `near` to its entry (result cache design §2; slice 3, bead `bhn-amdbz`). `SweepSideCacheEntry` gains the required `near_sha256`, the sha256 of the RFC 8785 bytes of the typed form of its key document's `near`, in the request's occurrence order. The key leaves `near` out, so without it an edit to a stored `near` would let a lookup reuse the side in a scene it wasn't swept in. Migration note: a 0.1.0 sweep entry has no `near_sha256`, so it fails the schema and is a miss that runs again; a pair or load-case entry is unchanged.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/result-cache-entry.schema.json` (version `0.1.0`) is provisional and new (bead `bhn-2nzqh`; result cache design, beads `bhn-kagsv` and `bhn-f01qs`). Its root, `ResultCacheEntry`, is `entry.json` of `<C>/result-cache/<kind>/<key>/`, one of three closed entries told apart by `kind`. Each holds `format` (`benchhand.result-cache-entry/1`), the `key` and its whole `key_document` (`store/result-key`), `payload_sha256`, the sha256 of the RFC 8785 bytes of its `payload`'s typed form, `reusable`, false once two stores of the key disagreed, and `produced`, the version, commit and job that ran it and when it was stored. A `SweepSideCacheEntry`'s payload is the kernel's identity and the side's subject, `pass` or `fail` only, with its `moving`, `engaged` and `envelope` required, and `moving` and `envelope` each holding at least one item, since a side with no envelope can't be reused; a `PairCacheEntry`'s is the kernel's identity and the pair's row as the kernel gave it; a `FeaCaseCacheEntry`'s is the case's `solver/analysis` report, `converged` only, and its picture, a file of the entry's folder with its sha256 and size, present exactly when the key document's `images` is true, so a failed render is never stored and a hit never drops the picture. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.ResultCacheEntry;

/** Provisional: one result-cache entry. key is the sha256 of the RFC 8785 bytes of key_document's typed form, as store/result-key defines it, and payload_sha256 that of payload's. A reader goes by format and kind first. Each entry is closed */
@summary("ResultCacheEntry")
@id("${ID_PREFIX}store/result-cache-entry.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@oneOf
union ResultCacheEntry {
  SweepSideCacheEntry,
  PairCacheEntry,
  FeaCaseCacheEntry,
}

/** The fields every entry holds besides its kind, key document and payload */
model ResultCacheCommon {
  format: "benchhand.result-cache-entry/1";
  key: Provider.Protocol.Sha256;

  /** The sha256 of the RFC 8785 bytes of the payload's typed form */
  payload_sha256: Provider.Protocol.Sha256;

  /** False once two stores of this key disagreed: a build then runs it again */
  reusable: boolean;

  produced: ResultCacheProduced;
}

/** One sweep side, stored only from a reply whose coverage was pass: its subject is pass or fail, and holds the side's moving, at least one occurrence, engaged and envelope, at least one box. A side with no envelope can't be reused, so it is never stored. The object is closed */
@extension(
  "allOf",
  #[
    #{
      properties: #{
        payload: #{
          properties: #{
            subject: #{
              properties: #{
                moving: #{ type: "array", minItems: 1 },
                engaged: #{ type: "array" },
                envelope: #{ type: "array", minItems: 1 },
              },
              required: #["moving", "engaged", "envelope"],
            },
          },
        },
      },
    }
  ]
)
model SweepSideCacheEntry {
  ...ResultCacheCommon;
  kind: "sweep";
  key_document: Store.ResultKey.SweepSideKeyDocument;

  /** The sha256 of the RFC 8785 bytes of the typed form of key_document's near, in its order: the key leaves near out, so this binds it to the entry */
  near_sha256: Provider.Protocol.Sha256;

  payload: ResultCacheSweepPayload;
}

/** One interference pair, stored only from a reply whose coverage was pass. The object is closed */
model PairCacheEntry {
  ...ResultCacheCommon;
  kind: "pair";
  key_document: Store.ResultKey.PairKeyDocument;
  payload: ResultCachePairPayload;
}

/** One load case, stored only when it converged. An entry whose key document asks for the picture holds it, a file the store verified, so a render that failed is never stored and a hit always gives the picture; one that asks for none holds none. The object is closed */
@extension(
  "allOf",
  #[
    #{
      properties: #{
        payload: #{
          properties: #{
            report: #{ properties: #{ status: #{ `const`: "converged" } } },
          },
        },
      },
    },
    #{
      `if`: #{
        properties: #{
          key_document: #{ properties: #{ images: #{ `const`: true } } },
        },
      },
      then: #{
        properties: #{
          payload: #{
            properties: #{ image: #{ type: "object" } },
            required: #["image"],
          },
        },
      },
      `else`: #{ properties: #{ payload: #{ properties: #{ image: false } } } },
    }
  ]
)
model FeaCaseCacheEntry {
  ...ResultCacheCommon;
  kind: "fea";
  key_document: Store.ResultKey.FeaCaseKeyDocument;
  payload: ResultCacheFeaPayload;
}

/** A sweep side's output: the kernel that swept it and its subject, pass or fail. The object is closed */
model ResultCacheSweepPayload {
  kernel: Provider.Protocol.KernelIdentity;
  subject: ResultCacheSweepSubject;
}

/** A stored side's subject: pass or fail, never unknown */
@oneOf
union ResultCacheSweepSubject {
  Provider.Protocol.KernelSweepPass,
  Provider.Protocol.KernelSweepFail,
}

/** An interference pair's output: the kernel that checked it and the pair's row as it gave it. The object is closed */
model ResultCachePairPayload {
  kernel: Provider.Protocol.KernelIdentity;
  pair: Provider.Protocol.KernelInterferencePairRow;
}

/** A load case's output: its converged report and, exactly when the key document's images is true, its picture. The object is closed */
model ResultCacheFeaPayload {
  report: Solver.Analysis.AnalysisReport;
  image?: ResultCacheFile;
}

/** A file of the entry's folder: its name, and the sha256 and size of its bytes. The object is closed */
model ResultCacheFile {
  /** The file's name in the entry's folder, such as image.png: no separator, never . or .. */
  @pattern("^[A-Za-z0-9][A-Za-z0-9._-]*$")
  @maxLength(128)
  path: string;

  sha256: Provider.Protocol.Sha256;

  /** The file's size in bytes, 1 to 16 MiB, the most one picture may be */
  @minValue(1)
  @maxValue(16777216)
  size: integer;
}

/** The build that ran the output and stored the entry, and when: what a reused result names as reused_from. The object is closed */
model ResultCacheProduced {
  ...Process.CheckResult.CheckResultReusedFrom;

  /** When the entry was stored */
  at: Jobs.Job.UtcTimestamp;
}

@@example(
  ResultCacheEntry,
  #{
    format: "benchhand.result-cache-entry/1",
    kind: "pair",
    key: "9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e9a1c",
    key_document: #{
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
        chain: #[],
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
    },
    payload_sha256: "b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e7b9d1f3a5c7e9b1d3",
    reusable: true,
    produced: #{
      version: "0.9.1",
      version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      job: "01JFZ8Q4K3V7X2M9N5P6R8S0TA",
      at: "2027-01-02T10:00:00Z",
    },
    payload: #{
      kernel: #{ name: "build123d", version: "0.9.0" },
      pair: #{ a: "arm-upper", b: "shelf", overlap_mm3: 0.0, components: #[] },
    },
  }
);

@@example(
  ResultCacheEntry,
  #{
    format: "benchhand.result-cache-entry/1",
    kind: "sweep",
    key: "7c9e1a3c5e7a9c1e3a5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e9a1c3e5a7c9e",
    key_document: #{
      schema: "benchhand.sweep-side-key/1",
      kind: "sweep",
      joint: #{
        joint: "j-001",
        type: "revolute",
        parent: "fixed",
        child: "moving",
        axis: #[1.0, 0.0, 0.0],
        origin: #[0.0, 0.0, 0.0],
        nominal: 0.0,
        range: #[-45.0, 90.0],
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
          joint: "j-001",
          type: "revolute",
          parent: "fixed",
          child: "moving",
          axis: #[1.0, 0.0, 0.0],
          origin: #[0.0, 0.0, 0.0],
          nominal: 0.0,
        }
      ],
      moving: #[
        #{
          occurrence: "moving",
          pn: "HSW-0002",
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
          step_sha256: "5e91c0ffee0123456789abcdef0123456789abcdef0123456789abcdef012345",
        }
      ],
      fits: #[],
      fit_ends: #[],
      features: #{},
      near: #[
        #{
          occurrence: "fixed",
          pn: "HSW-0001",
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
          step_sha256: "3a7bd3e2360a3d29eea436fcfd7e7c35b9d1b8a6c0f1b4a6f1e8b1a1e2f9c001",
        }
      ],
      provider: #{
        name: "kernel-build123d",
        runtime_key: "00000000000000000000000000000000000000000000000000000000000000b2",
        launch: "00000000000000000000000000000000000000000000000000000000000000c2",
      },
      benchhand_version: "0.10.0",
    },
    near_sha256: "a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4",
    payload_sha256: "d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e7b9d1f3a5c7e9b1d3f5",
    reusable: true,
    produced: #{
      version: "0.9.1",
      version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      job: "01JFZ8Q4K3V7X2M9N5P6R8S0TA",
      at: "2027-01-02T10:00:00Z",
    },
    payload: #{
      kernel: #{ name: "build123d", version: "0.9.0" },
      subject: #{
        joint: "j-001",
        side: "low",
        unit: "deg",
        deflection_mm: 0.05,
        samples: 46,
        left_out: #[],
        moving: #["moving"],
        engaged: #["fixed"],
        envelope: #[#{ min: #[-15.1, -20.3, -4.6], max: #[15.1, 4.6, 12.8] }],
        status: "pass",
        measured: 45.0,
      },
    },
  }
);

@@example(
  ResultCacheEntry,
  #{
    format: "benchhand.result-cache-entry/1",
    kind: "fea",
    key: "5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e",
    key_document: #{
      schema: "benchhand.fea-case-key/1",
      kind: "fea",
      pn: "BEAM-0001",
      load_case: #{
        id: "tip",
        fixed: #["fixed_end"],
        forces: #[#{ feature: "load_end", n: #[0.0, 0.0, -10.0] }],
      },
      step_sha256: "4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a",
      features_sha256: "8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e",
      diagonal_mm: 121.6,
      mechanical: #{ e_mpa: 2000, nu: 0.35, strength_mpa: 40 },
      provider: #{
        name: "solver-calculix",
        runtime_key: "00000000000000000000000000000000000000000000000000000000000000d2",
        launch: "00000000000000000000000000000000000000000000000000000000000000e2",
      },
      tools_key: "00000000000000000000000000000000000000000000000000000000000000f2",
      images: true,
      benchhand_version: "0.10.0",
    },
    payload_sha256: "f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f3a5",
    reusable: true,
    produced: #{
      version: "0.9.1",
      version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      job: "01JFZ8Q4K3V7X2M9N5P6R8S0TA",
      at: "2027-01-02T10:00:00Z",
    },
    payload: #{
      report: #{
        part: "BEAM-0001",
        load_case: "tip",
        label: "homogeneous solid model; infill and orientation not modelled",
        status: "converged",
        levels: #[
          #{
            level: 1,
            size_mm: 7.2,
            nodes: 1180,
            max_displacement_mm: 1.335,
            max_von_mises_mpa: 6.03,
            nodes_outside_zone: 410,
          },
          #{
            level: 2,
            size_mm: 4.8,
            nodes: 3920,
            max_displacement_mm: 1.36,
            max_von_mises_mpa: 6.1,
            nodes_outside_zone: 1630,
          }
        ],
        convergence: #{ displacement_pct: 1.8, stress_pct: 1.1 },
        zone: #{ exclude_mm: 5, features: #["fixed_end", "load_end"] },
        loads: #[
          #{
            feature: "load_end",
            applied_n: #[0, 0, -10],
            resultant_n: #[0, 0, -10],
          }
        ],
        reaction_n: #[0, 0, 10],
        eligibility: #{
          eligible: true,
          kept_fraction: 0.42,
          bands: #[
            #{ feature: "fixed_end", nodes: 310, max_von_mises_mpa: 2.4 },
            #{ feature: "load_end", nodes: 260, max_von_mises_mpa: 0.5 }
          ],
        },
        displacement_mm: 1.36,
        regional_safety_factor: 6.5,
      },
      image: #{
        path: "image.png",
        sha256: "e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f3",
        size: 184320,
      },
    },
  }
);

@@example(
  ResultCacheFile,
  #{
    path: "image.png",
    sha256: "e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f3",
    size: 184320,
  }
);

@@example(
  ResultCacheProduced,
  #{
    version: "0.9.1",
    version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
    job: "01JFZ8Q4K3V7X2M9N5P6R8S0TA",
    at: "2027-01-02T10:00:00Z",
  }
);
