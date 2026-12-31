// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// kernel/build: what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";
import "../../../store/features.tsp";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

/** What a `kernel/build` request carries in `input`: a `parts` stage, one per kernel provider with parts to build, then one `assemble` stage (FR-057, FR-058) */
@oneOf
union KernelBuildInput {
  KernelBuildPartsInput,
  KernelBuildAssembleInput,
}

/** The `parts` stage: the parts this provider builds, at most 5,000. The parts are unique by `pn`, every part names this provider's kernel, and the result follows their order (FR-002) */
model KernelBuildPartsInput {
  stage: "parts";

  @minItems(1)
  @maxItems(5000)
  parts: KernelPartRequest[];

  /** The workers the host granted at dispatch: kernel.build_workers, capped by the parts and by the server-wide bound (FR-018, FR-067) */
  @minValue(1)
  @maxValue(64)
  workers: integer;

  /** The pinned font, required when a part has text; no system font is used. An unusable font is kernel.font_unusable (FR-027, FR-070) */
  font?: KernelFileRef;
}

/** One part to build (FR-002, FR-008, FR-025, FR-026) */
model KernelPartRequest {
  pn: KernelPartNumber;

  /** Written as the STEP product name, encoded as data (FR-022, FR-029) */
  name?: KernelLabel;

  /** The part's model.py, or the STEP file of an imported part when `modelFormat` is `step` */
  `model`: KernelAbsPath;

  /** What `model` is: `script`, a model.py whose hooks the worker calls, or `step`, the STEP file of an imported part (design-v8.7 §2), whose one top-level shape the worker reads as the part's shape, then writes, reads back and measures as it does a built one. An imported part runs no hook: a `manufacture` fails it with kernel.manufacture_refused, and its features document holds the features of its `recordFeatures`, none when it has none. A `step` part's `model` is the path its part.toml declares, it must name its `sources`, else it fails with kernel.source_changed, and the host sends it only to a provider that lists the feature `step-import`. Omitted, `script` (protocol 2.23.0) */
  modelFormat?: "script" | "step";

  /** The [features] table of the part.toml of a part imported as STEP, whose `modelFormat` is `step` (store/features RecordFeatures; protocol 2.32.0). When `outputs.features` is given, the worker checks each patch against the shape the part's STEP reads back as, as it checks a hook's: its witness on exactly one face, its normal that face's outward normal and its support_type that face's surface type, and each kind's geometry. It writes them with source `record`, or fails the part with kernel.features_invalid and writes no features file. A `script` part with it fails the same way, as its features are its hook's */
  recordFeatures?: Store.Features.RecordFeatures;

  /** From the part record's model_frame */
  modelFrame?: "assembly_zero" | "part_local";

  /** From the model.py inline header; a different value fails the part (FR-008) */
  kernel: KernelName;

  /** Where the part's files go, each made by the host under `outDir/parts/<pn>/` before dispatch (FR-069). A part whose output lies outside `outDir`, already holds a file, is another of its outputs or is a file the part reads fails with kernel.destination_refused before anything of it is read or written (protocol 2.23.0). The part's scratch folder, `outDir/scratch/<pn>/`, is its working directory, and the provider removes it before it replies (FR-066) */
  outputs: {
    step: KernelAbsPath;
    glb: KernelAbsPath;
    manufactureStep?: KernelAbsPath;

    /** The part's PartBuildRecord (record/part-build), whose metrics.per_solid holds each solid's box and pose, measured from the STEP file the kernel wrote (protocol 2.11.0) */
    record: KernelAbsPath;

    /** The part's features document (store/features FeaturesDocument), holding this part alone. When it is given, the worker calls the model's drawing_features(params, shape) on the built shape, writes the document, with no feature when the model defines no such hook, and lists it under the role features. A result that breaks store/features' DrawingFeaturesResult fails the part with kernel.features_invalid (design-v8.7 §2 Features) */
    features?: KernelAbsPath;
  };

  /** The part record's different manufacturing state and its volume tolerance (FR-026) */
  manufacture?: {
    @maxLength(64)
    @pattern("^[a-z][a-z0-9_]*$")
    state: string;

    @minProperties(1)
    tolerance: {
      /** allowed |V_manufactured - V_installed| / V_installed */
      @minValueExclusive(0)
      @maxValue(0.1)
      rel?: float64;

      /** the absolute floor of the allowed volume difference, in mm³ */
      @minValueExclusive(0)
      @maxValue(1000)
      absMm3?: float64;
    };
  };

  /** The solid count the record declares, for the read-back (FR-025): an integer of 1 or more */
  @minValue(1)
  expectedSolids: integer;

  /** The part's parameters by the name the model reads, as part.toml's [parameters] holds them, a long form by its value. The model's hooks get exactly these and the bound inputs, never a PARAMS default, so a hook that reads one the request lacks fails the part with parameters.missing; one that no hook reads is a parameters.unused warning (design-v8.7 §2 Parameters). Omitted, the part has none */
  @maxProperties(1000)
  @extension("propertyNames", KernelParameterName)
  parameters?: Record<KernelParameter>;

  /** The part's bound inputs, by the model parameter that receives each: a staged file and its sha256. The provider reads each once, checks its sha256 and gives the model the path of a verified copy. font_path is the pinned font: it must be the stage's font, and a part gets the font only through it (design-v8.7 §2 Input bindings) */
  @maxProperties(64)
  @extension("propertyNames", KernelParameterName)
  inputs?: Record<KernelFileRef>;

  /** The model's source as the saved version holds it: each file below the part's folder but its part.toml, whose values the request carries, and each below `lib/`, `model` among them, with its sha256. The provider reads each once, checks its sha256, writes a verified copy below the part's scratch folder and loads the model from its copy, so the model, its sibling files and its `lib/` helpers are only ever the saved version's bytes, whether or not the part can be cached. A file that is missing or isn't its sha256 fails the part with kernel.source_changed, and so does a `model` that isn't among the files. Omitted, the model is loaded from its path (bead bhn-zr467) */
  sources?: KernelPartSources;
}

/** The files a part's model may read, below the staged source folder `root`, by their path below it */
model KernelPartSources {
  /** The staged source folder of the job: it holds `model` */
  root: KernelAbsPath;

  /** Each file by its path below `root`, with the sha256 the saved version lists */
  @minProperties(1)
  @maxProperties(10000)
  @extension("propertyNames", KernelSourcePath)
  files: Record<Sha256>;
}

@@example(
  KernelPartSources,
  #{
    root: "/work/lamp/job/source",
    files: #{
      `parts/LMP-0003/model.py`: "3f9a0c6d2b7e4815a9c0d3e6f1b2a4c5d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2",
      `lib/shade.py`: "8c1d2e3f4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d",
    },
  }
);

/** A file's path below a part's staged source folder, with / separators: not absolute, and no . or .. segment */
@minLength(1)
@maxLength(1024)
@pattern("^[^/\\\\][^\\\\]*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar KernelSourcePath extends string;

/** A parameter name as a model reads it: a Python identifier */
@maxLength(128)
@pattern("^[A-Za-z_][A-Za-z0-9_]*$")
scalar KernelParameterName extends string;

/** One parameter a model reads: an integer, a number or a vector in project units, a string of at most 256 characters, or a boolean, passed as it is. An integer stays an integer, as part.toml's TOML types it, so a model can count with it (`range(n)`); a number with a fraction or a decimal point, such as `20.0`, stays a number */
union KernelParameter {
  float64,
  KernelParameterVector,
  KernelParameterText,
  boolean,
  integer,
}

/** A vector of 1 to 1,000 numbers, in project units */
@minItems(1)
@maxItems(1000)
model KernelParameterVector is float64[];

/** A string parameter, at most 256 characters */
@maxLength(256)
scalar KernelParameterText extends string;

/** The `assemble` stage: the product and scene files of each exported model, from the trees and the verified geometry of every part a leaf names, whichever kernel built it or whether it was reused (FR-021, FR-058). `geometry` holds exactly one entry for each part a leaf of any tree names, and no other. A leafless request is prohibited: the trees together reference at least one part, so `geometry` holds at least one entry */
model KernelBuildAssembleInput {
  stage: "assemble";

  /** One per exported model, an assembly or a single part */
  @minItems(1)
  @maxItems(8000)
  trees: ExportTree[];

  @minItems(1)
  @maxItems(5000)
  geometry: PartGeometry[];

  /** One per tree, each path made by the host under `outDir/models/<model>/` before dispatch (FR-069) */
  @minItems(1)
  @maxItems(8000)
  outputs: {
    `model`: KernelModelName;
    productStep: KernelAbsPath;
    sceneStep: KernelAbsPath;
    productGlb: KernelAbsPath;
    sceneGlb: KernelAbsPath;
  }[];
}

/** An exported model: an assembly or subassembly id, or a part number. A definition of its own, so that kernel/build-jobs references it */
@maxLength(64)
@pattern("^([a-z][a-z0-9_-]*|[A-Z0-9][A-Z0-9-]{1,31})$")
scalar KernelModelName extends string;

/** A part's verified geometry: a host verified copy (spec 010 FR-015), a stored output that passed the reuse check (FR-020), or a version's snapshot output (FR-065). The provider reads each file once, hashes those bytes, uses only them, and fails the request with kernel.geometry_mismatch on a difference (FR-070). source is for the log and the payload only */
model PartGeometry {
  pn: KernelPartNumber;
  step: KernelFileRef;
  glb: KernelFileRef;
  source: "built" | "reused";
}

/** One exported model's product and scene trees, from spec 006's resolver (research R14). The trees carry occurrences and the groups that hold them, and `joints` the scene's joints, which the assemble stage writes into the scene GLB as joint frames under a hidden `[Joints]` group (spec 006 FR-041; design-v8.8 M6.3b). Nothing else is carried: no pose, envelope, finding, other construction item or saved view, so the assemble stage writes none of them, and no file but the scene GLB holds a joint (FR-021) */
model ExportTree {
  `model`: KernelModelName;
  product: ExportTreeNode;
  scene: ExportTreeNode;

  /** The scene's joints, in joint id order, each as the record has it: every joint whose `parent` and `child` are both leaves of the scene tree, a fixed one included, because a fixed joint's child rides on its parent. The assemble stage refuses a joint whose `parent` or `child` isn't one, or a joint id given twice, with kernel.tree_refused. Omitted, the scene has none (protocol 2.26.0) */
  @maxItems(5000)
  joints?: KernelSweepJoint[];
}

/** A tree node: a subassembly or a reserved group, with its key, label, hidden flag and children in order, each another node or a leaf (data-model.md, TreeNode). A tree has two bounds, counted from its root, which is at depth 0: its children nest at most 288 deep, spec 006's nesting ceiling of 256 plus the reserved groups (x-max-depth), and it holds at most 20,000 nodes and leaves, the root included (x-max-nodes). JSON Schema can't count either across a recursive tree, so the schema holds only each node's children to 20,000 and the receiver enforces both bounds, before it validates the tree against this schema, with benchhand_contracts.kernel_tree_bounds: the host refuses a tree past either bound before dispatch, and the provider refuses a request that holds one with invalid-params */
@extension("x-max-depth", 288)
@extension("x-max-nodes", 20000)
model ExportTreeNode {
  /** A subassembly id or a reserved group name */
  key: KernelSlug;

  label: KernelLabel;
  hidden: boolean;

  /** The node's children in order, at most 20,000 */
  @maxItems(20000)
  children: ExportTreeChild[];
}

/** A child of a tree node: another node, or a leaf */
@oneOf
union ExportTreeChild {
  ExportTreeNode,
  ExportTreeLeaf,
}

/** The instance path of an occurrence: the ids of the occurrences that place its subassemblies, from the top, then its own id, joined with /, each id at most 64 characters as a KernelSlug is (design-v8 §2, instance paths). A subassembly placed twice gives each of its occurrences two paths, such as arm-l/ring and arm-r/ring. An occurrence at the top has its id alone, which is a KernelSlug. Spec 006 FR-055's nesting ceiling of 256 allows at most 256 placing ids and the occurrence's own, so the bound is 257 ids of 64 characters and 256 separators */
@maxLength(16704)
@pattern("^[a-z][a-z0-9_-]{0,63}(/[a-z][a-z0-9_-]{0,63})*$")
scalar KernelInstancePath extends string;

/** One occurrence of a part. Its pn resolves to the part's PartGeometry, so it carries no path */
model ExportTreeLeaf {
  /** The occurrence's instance path; an occurrence at the top of a model has its id alone */
  occurrence: KernelInstancePath;

  pn: KernelPartNumber;

  /** A 4×4 row-major matrix, in mm */
  @minItems(16)
  @maxItems(16)
  placement: float64[];

  /** What the occurrence is to a viewer: the supply of a part that ships, `existing` for an existing part, else `context` or `tooling`. The `assemble` stage writes it into the GLB node's mark (viewer/glb-extras) and refuses a leaf without one with kernel.tree_refused; `kernel/inspect` doesn't read it */
  role?: Viewer.GlbExtras.GlbRole;
}

/** What a `kernel/build` result carries in `output`: the request's stage, and the kernel it ran */
@oneOf
union KernelBuildOutput {
  KernelBuildPartsOutput,
  KernelBuildAssembleOutput,
}

model KernelBuildPartsOutput {
  stage: "parts";
  kernel: KernelIdentity;

  /** One per requested part, in request order (FR-002) */
  @minItems(1)
  @maxItems(5000)
  parts: KernelPartResult[];
}

/** A part's build: pass or fail */
union KernelPartStatus {
  "pass",
  "fail",
}

/** What one part's build says of itself, apart from the file it wrote: its part number, its status, the time it took, a failure and its location, and the kernel's warnings. A provider's KernelPartResult adds the record's path to it, and a build child job's result (kernel/build-jobs) states it without any path (FR-003, FR-060) */
model KernelPartDiagnostics {
  pn: KernelPartNumber;
  status: KernelPartStatus;

  @minValue(0)
  seconds?: float64;

  /** The failure and its location, so the envelope's first finding names the part number, the file and the line (FR-003). code names the rule, such as kernel.glb_disagrees or kernel.worker_died, and is never kernel.agreement_unknown. A part whose model, kernel or STEP write raised fails with kernel.model_failed, and a part whose STEP file reads back as an invalid shape, or with another number of solids than expectedSolids, with kernel.step_invalid */
  error?: {
    @extension("not", #{ `const`: "kernel.agreement_unknown" })
    code: KernelCode;

    message: KernelText;

    /** The file, relative to the project root */
    @minLength(1)
    @maxLength(4096)
    @pattern("^[^/\\\\][^\\\\]*$")
    @extension("not", #{ pattern: "(^|/)\\.\\.(/|$)" })
    file?: string;

    @minValue(1)
    line?: integer;
  };

  /** Kernel warnings, for diagnosis only (FR-046) */
  @maxItems(64)
  warnings: KernelText[];
}

/** One part's build. A fail carries its error and no record, and a pass its record and no error (FR-003). A GLB that disagrees is a fail with kernel.glb_disagrees, and a dead worker a fail with kernel.worker_died (FR-068). An agreement that abstained is a pass, with its record, and never an error: the record's readback.agreement says unknown, the host derives the kernel.agreement_unknown finding from it, and no consumer credits it (FR-024) */
@extension("if", #{ properties: #{ status: #{ `const`: "fail" } } })
@extension("then", #{ required: #["error"], not: #{ required: #["record"] } })
@extension("else", #{ required: #["record"], not: #{ required: #["error"] } })
model KernelPartResult {
  ...KernelPartDiagnostics;

  /** The part's PartBuildRecord, the request's outputs.record relative to `outDir` */
  record?: KernelOutDirPath;
}

model KernelBuildAssembleOutput {
  stage: "assemble";
  kernel: KernelIdentity;

  /** One per tree, in request order; each file is the request's destination and is also listed as an artifact */
  @minItems(1)
  @maxItems(8000)
  models: {
    `model`: KernelModelName;

    @minItems(1)
    @maxItems(4)
    files: KernelFileRef[];
  }[];
}

@@example(
  KernelBuildInput,
  #{
    stage: "parts",
    parts: #[
      #{
        pn: "LMP-0003",
        `model`: "/work/lamp/design/parts/LMP-0003/model.py",
        kernel: "build123d",
        outputs: #{
          step: "/work/lamp/out/parts/LMP-0003/part.step",
          glb: "/work/lamp/out/parts/LMP-0003/part.glb",
          record: "/work/lamp/out/parts/LMP-0003/build.json",
        },
        expectedSolids: 1,
      }
    ],
    workers: 1,
  }
);

@@example(
  KernelBuildInput,
  #{
    stage: "assemble",
    trees: #[
      #{
        `model`: "LMP-0003",
        product: #{
          key: "product",
          label: "LMP-0003",
          hidden: false,
          children: #[
            #{
              occurrence: "arm",
              pn: "LMP-0003",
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
            }
          ],
        },
        scene: #{
          key: "scene",
          label: "LMP-0003",
          hidden: false,
          children: #[
            #{
              occurrence: "arm",
              pn: "LMP-0003",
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
            }
          ],
        },
      }
    ],
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/out/verified/LMP-0003.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/out/verified/LMP-0003.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      }
    ],
    outputs: #[
      #{
        `model`: "LMP-0003",
        productStep: "/work/lamp/out/models/LMP-0003/product.step",
        sceneStep: "/work/lamp/out/models/LMP-0003/scene.step",
        productGlb: "/work/lamp/out/models/LMP-0003/product.glb",
        sceneGlb: "/work/lamp/out/models/LMP-0003/scene.glb",
      }
    ],
  }
);

@@example(
  KernelBuildPartsInput,
  #{
    stage: "parts",
    parts: #[
      #{
        pn: "LMP-0003",
        name: "arm link",
        `model`: "/work/lamp/design/parts/LMP-0003/model.py",
        modelFrame: "part_local",
        kernel: "build123d",
        outputs: #{
          step: "/work/lamp/out/parts/LMP-0003/part.step",
          glb: "/work/lamp/out/parts/LMP-0003/part.glb",
          record: "/work/lamp/out/parts/LMP-0003/build.json",
        },
        expectedSolids: 1,
        parameters: #{
          engraving: "LMP",
          text_size: 8.0,
          text_at: #[0.0, -44.0],
          stop: false,
        },
        inputs: #{
          font_path: #{
            path: "/work/lamp/fonts/osifont.ttf",
            sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
          },
        },
      },
      #{
        pn: "LMP-0007",
        `model`: "/work/lamp/design/parts/LMP-0007/model.py",
        kernel: "build123d",
        outputs: #{
          step: "/work/lamp/out/parts/LMP-0007/part.step",
          glb: "/work/lamp/out/parts/LMP-0007/part.glb",
          manufactureStep: "/work/lamp/out/parts/LMP-0007/manufacture.step",
          record: "/work/lamp/out/parts/LMP-0007/build.json",
        },
        manufacture: #{ state: "flat", tolerance: #{ rel: 0.005 } },
        expectedSolids: 1,
      }
    ],
    workers: 2,
    font: #{
      path: "/work/lamp/fonts/osifont.ttf",
      sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    },
  }
);

@@example(
  KernelPartRequest,
  #{
    pn: "LMP-0004",
    `model`: "/work/lamp/design/parts/LMP-0004/model.py",
    kernel: "cadquery",
    outputs: #{
      step: "/work/lamp/out/parts/LMP-0004/part.step",
      glb: "/work/lamp/out/parts/LMP-0004/part.glb",
      record: "/work/lamp/out/parts/LMP-0004/build.json",
    },
    expectedSolids: 2,
  }
);

@@example(
  KernelBuildAssembleInput,
  #{
    stage: "assemble",
    trees: #[
      #{
        `model`: "lamp",
        product: #{
          key: "product",
          label: "Desk lamp",
          hidden: false,
          children: #[
            #{
              key: "arm",
              label: "Arm",
              hidden: false,
              children: #[
                #{
                  occurrence: "arm-lower",
                  pn: "LMP-0003",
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
                    40.0,
                    0.0,
                    0.0,
                    0.0,
                    1.0
                  ],
                }
              ],
            }
          ],
        },
        scene: #{
          key: "scene",
          label: "Desk lamp",
          hidden: false,
          children: #[
            #{
              occurrence: "arm-lower",
              pn: "LMP-0003",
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
                40.0,
                0.0,
                0.0,
                0.0,
                1.0
              ],
            },
            #{
              key: "context",
              label: "Context",
              hidden: true,
              children: #[
                #{
                  occurrence: "desk",
                  pn: "LMP-0009",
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
                }
              ],
            }
          ],
        },
      }
    ],
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/out/verified/LMP-0003.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/out/verified/LMP-0003.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      },
      #{
        pn: "LMP-0009",
        step: #{
          path: "/work/lamp/.benchhand/objects/44/4444.step",
          sha256: "4444444444444444444444444444444444444444444444444444444444444444",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/55/5555.glb",
          sha256: "5555555555555555555555555555555555555555555555555555555555555555",
        },
        source: "reused",
      }
    ],
    outputs: #[
      #{
        `model`: "lamp",
        productStep: "/work/lamp/out/models/lamp/product.step",
        sceneStep: "/work/lamp/out/models/lamp/scene.step",
        productGlb: "/work/lamp/out/models/lamp/product.glb",
        sceneGlb: "/work/lamp/out/models/lamp/scene.glb",
      }
    ],
  }
);

@@example(
  PartGeometry,
  #{
    pn: "LMP-0009",
    step: #{
      path: "/work/lamp/.benchhand/objects/44/4444.step",
      sha256: "4444444444444444444444444444444444444444444444444444444444444444",
    },
    glb: #{
      path: "/work/lamp/.benchhand/objects/55/5555.glb",
      sha256: "5555555555555555555555555555555555555555555555555555555555555555",
    },
    source: "reused",
  }
);

@@example(
  ExportTree,
  #{
    `model`: "LMP-0003",
    product: #{
      key: "product",
      label: "LMP-0003",
      hidden: false,
      children: #[
        #{
          occurrence: "arm",
          pn: "LMP-0003",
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
        }
      ],
    },
    scene: #{
      key: "scene",
      label: "LMP-0003",
      hidden: false,
      children: #[
        #{
          occurrence: "arm",
          pn: "LMP-0003",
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
        }
      ],
    },
  }
);

@@example(
  ExportTreeNode,
  #{
    key: "scene",
    label: "Desk lamp",
    hidden: false,
    children: #[
      #{
        key: "tooling",
        label: "Tooling",
        hidden: true,
        children: #[
          #{
            occurrence: "jig",
            pn: "LMP-0011",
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
          },
          #{
            key: "fasteners",
            label: "[Fasteners]",
            hidden: false,
            children: #[
              #{
                occurrence: "screw-1",
                pn: "LMP-0012",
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
              }
            ],
          }
        ],
      }
    ],
  }
);

@@example(
  ExportTreeLeaf,
  #{
    occurrence: "arm-upper",
    pn: "LMP-0003",
    placement: #[
      0.0,
      -1.0,
      0.0,
      10.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      120.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
  }
);

@@example(
  KernelBuildOutput,
  #{
    stage: "parts",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    parts: #[
      #{
        pn: "LMP-0004",
        status: "pass",
        seconds: 1.8,
        warnings: #[],
        record: "parts/LMP-0004/build.json",
      }
    ],
  }
);

@@example(
  KernelBuildPartsOutput,
  #{
    stage: "parts",
    kernel: #{ name: "build123d", version: "0.9.1" },
    parts: #[
      #{
        pn: "LMP-0003",
        status: "pass",
        seconds: 2.4,
        warnings: #["fillet radius clamped to 0.4 mm on a cosmetic edge"],
        record: "parts/LMP-0003/build.json",
      },
      #{
        pn: "LMP-0006",
        status: "pass",
        seconds: 1.1,
        warnings: #[],
        record: "parts/LMP-0006/build.json",
      },
      #{
        pn: "LMP-0007",
        status: "fail",
        seconds: 0.6,
        error: #{
          code: "kernel.glb_disagrees",
          message: "the GLB of LMP-0007 does not depict its STEP shape",
        },
        warnings: #[],
      }
    ],
  }
);

@@example(
  KernelPartDiagnostics,
  #{
    pn: "LMP-0006",
    status: "pass",
    seconds: 1.8,
    warnings: #["a fillet was relaxed by 0.01 mm"],
  }
);

@@example(
  KernelPartDiagnostics,
  #{
    pn: "LMP-0005",
    status: "fail",
    error: #{
      code: "kernel.model_raised",
      message: "ValueError: fillet radius 3.0 mm is larger than the edge allows",
      file: "design/parts/LMP-0005/model.py",
      line: 42,
    },
    warnings: #[],
  }
);

@@example(
  KernelPartResult,
  #{
    pn: "LMP-0005",
    status: "fail",
    error: #{
      code: "kernel.model_raised",
      message: "ValueError: fillet radius 3.0 mm is larger than the edge allows",
      file: "design/parts/LMP-0005/model.py",
      line: 42,
    },
    warnings: #[],
  }
);

@@example(
  KernelPartResult,
  #{
    pn: "LMP-0006",
    status: "pass",
    warnings: #[],
    record: "parts/LMP-0006/build.json",
  }
);

@@example(
  KernelPartResult,
  #{
    pn: "LMP-0008",
    status: "fail",
    error: #{
      code: "kernel.worker_died",
      message: "the worker building LMP-0008 exited with signal 9",
    },
    warnings: #[],
  }
);

@@example(
  KernelBuildAssembleOutput,
  #{
    stage: "assemble",
    kernel: #{ name: "build123d", version: "0.9.1" },
    models: #[
      #{
        `model`: "lamp",
        files: #[
          #{
            path: "/work/lamp/out/models/lamp/product.step",
            sha256: "1111111111111111111111111111111111111111111111111111111111111111",
          },
          #{
            path: "/work/lamp/out/models/lamp/scene.step",
            sha256: "2222222222222222222222222222222222222222222222222222222222222222",
          }
        ],
      }
    ],
  }
);
