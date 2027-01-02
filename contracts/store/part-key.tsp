// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A made part's key document (design-v8.7 §9 Part cache; M3.9a, bead bhn-ni4ib.39). The sha256 of the RFC 8785 bytes
// of its typed form is the part's key in the part cache, <C>/part-cache/<key>/, and the receipt's parts rows will
// hold it whole, so the key recomputes after an entry is evicted and on a host with no provider installed. It holds
// every input a kernel result of the part consumes, read from the job's staged bytes, and never the version name,
// a path or a time.

import "@typespec/json-schema";
import "../project/shared.tsp";
import "../provider/protocol.tsp";
import "../provider/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/part-key/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `store/part-key.schema.json` moves from `0.3.0` to `0.4.0`, a breaking change, announced by the minor version while the contract is 0.x (result cache design §2 and §8, slice 4; bead `bhn-cxy7r`). The key document's `schema` is `benchhand.part-key/2`. It no longer holds `solver`, `part` no longer holds `load_case`, `launches` no longer holds the solver's launch, and `outputs` no longer holds a load case's picture: a part's solves are cached per load case in the result cache (`store/result-key` `FeaCaseKeyDocument`), never in its part-cache entry, so a load-case, solver or picture change no longer rebuilds the part's geometry and print files. The schema's root accepts only `benchhand.part-key/2`; the new `PartKeyDocumentV1` is the `benchhand.part-key/1` document as 0.3.0 defined it, and `KeptPartKeyDocument` is either one, which a receipt's part rows hold (`store/receipt` 0.6.0). Migration note: a part-cache entry holds only a `benchhand.part-key/2` document, so every entry stored before this misses once and each part builds again. A kept build's receipt still reads, and its `benchhand.part-key/1` rows still bind to the version's source, a reused part's load-case pictures still owned by its part-cache entry, so no kept build needs building again.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `store/part-key.schema.json` moves from `0.2.0` to `0.3.0` and gains the optional `launches`: the launch digest of each provider the key names, its kernel, solver, sheet provider and print exporter, by provider name (bead `bhn-krsec`). A launch digest is the sha256 of what the provider's process is started from: its parsed manifest, where it was found, its `env_passthrough` names and a digest of the values they pass, never the values. A change to any of them changes the part's key, so an entry is reused only under the launch that made it. The change is additive: the schema refuses nothing `0.2.0` accepted. Migration note: none for a reader. A writer keys `launches` for every part whose providers the host serves, so the first build after this lands builds each part again: an entry without launches is never looked up.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/part-key.schema.json` moves from `0.1.0` to `0.2.0` and gains the optional `exporter`, a `PartKeyExporter`: the provider that exports the print files of an FDM part whose entry holds them, `kernel-build123d` whatever kernel built the part (M3.20), and its environment key (M4.3b, bead `bhn-dj75r`). A change to that environment changes the part's key, so an entry's print files are never reused after a fresh export would differ. The change is additive: the schema refuses nothing `0.1.0` accepted. Migration note: none for a reader. A writer keys `exporter` for every FDM part with print roles, and a part whose exporter has no environment key has no key, so the first build after this lands builds each such part again.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/part-key.schema.json` (version `0.1.0`) is provisional and new. Its root, `PartKeyDocument`, is a made part's key document, format `benchhand.part-key/1` in `schema` (design-v8.7 §9 Part cache; M3.9a, bead `bhn-ni4ib.39`). It holds the part number, the kernel request without its paths, each of its outputs by its file name, the sha256 of each staged file under `parts/<PN>/` and `lib/` but `part.toml`, the consumed projection of `part.toml`, the file name and sha256 of each bound `[build.inputs]` copy by parameter, the output roles its entry holds, each a kernel role or a path in the build tree that the build's plan gives the part's process plugin, such as `print/LMP-0004.3mf`, the resolved material, the machine snapshot's field values, the kernel provider's environment key, the optional environment keys of the solver and the sheet provider, the process plugins' versions and the benchhand version. The part's key is the sha256 of the RFC 8785 bytes of the document's typed form, in which each array is `["l", items]`, each integer `["i", decimal]` and each number with a fraction or exponent `["f", hex]` (Python's `float.hex`), so `-0.0` and `0.0`, and `3` and `3.0`, give different keys. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.PartKey;

/** Provisional: everything a kernel result of one made part consumes. Its key is the sha256 of the RFC 8785 bytes of its typed form: each array written as ["l", items], each integer as ["i", its decimal digits] and each other number as ["f", its float.hex], so every distinction a model sees between two numbers, -0.0 against 0.0 and 3 against 3.0, changes the key. It never holds the version name, a commit, a path, a time or another part's files (design-v8.7 §9 Part cache). A reader goes by schema first. The object is closed */
@summary("PartKeyDocument")
@id("${ID_PREFIX}store/part-key.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
model PartKeyDocument {
  schema: "benchhand.part-key/2";
  pn: Project.Shared.ProjectPartNumber;

  /** The kernel request the build sends for the part, without its paths: no model or inputs, and its outputs by each one's file name, so whether it asks for the features document is keyed */
  @maxProperties(64)
  request: Record<unknown>;

  /** The sha256 of each staged file under parts/<PN>/ and lib/, but parts/<PN>/part.toml, by its path below the source */
  @maxProperties(100000)
  files: Record<Provider.Protocol.Sha256>;

  /** The part.toml fields a kernel result reads: material, process, kernel, model, step, manufacture, parameters, inputs and the part's process hints. Its load cases are keyed per case in the result cache, never here */
  @maxProperties(16)
  part: Record<unknown>;

  /** Each staged [build.inputs] copy the part binds, by the model parameter it binds: the file name the model gets and the sha256 of the staged bytes */
  @maxProperties(1000)
  inputs: Record<PartKeyInput>;

  /** The output roles the part's entry holds, each once, in order: the kernel's step and glb, its manufacture-step for a part with a different manufacturing state, its features when the request asks for the features document, and the roles the build's plan gives the part's process plugin, such as print/LMP-0004.3mf */
  @minItems(2)
  @maxItems(32)
  @uniqueItems
  outputs: OutputRole[];

  /** The part's resolved material: its whole materials.toml entry, every process sub-table included, or the process plugin's built-in material; absent when neither names it */
  @maxProperties(64)
  material?: Record<unknown>;

  /** The field values of the version's machine snapshot for the part's process, without provenance; absent when the version has none */
  @maxProperties(256)
  machine?: Record<unknown>;

  /** The environment key of the kernel provider that builds the part, which covers its code */
  runtime_key: Provider.Protocol.Sha256;

  /** The environment key of sheet-flatmat, for a sheet part */
  sheet?: Provider.Protocol.Sha256;

  /** The provider that exports the print files of an FDM part with print roles, whatever kernel built the part, and its environment key; absent for a part whose entry holds no print files */
  exporter?: PartKeyExporter;

  /** The launch digest of each provider the key names, its kernel, sheet provider and print exporter, by provider name: the sha256 of its parsed manifest, where it was found, its env_passthrough names and a digest of their values, never the values */
  @maxProperties(8)
  launches?: Record<Provider.Protocol.Sha256>;

  /** The version of the part's process plugin, by its id */
  @maxProperties(16)
  processes: Record<PluginVersion>;

  /** The version of benchhand that wrote the request and converts the results */
  benchhand_version: PluginVersion;
}

/** A part row's key document in a kept build's receipt: a benchhand.part-key/2 document, or the benchhand.part-key/1 document of a build made before store/part-key 0.4.0, told apart by schema. A receipt keeps either, so a kept build stays readable and its rows bind to the version's source; a part-cache entry holds only the /2 schema, so no lookup matches a /1 key */
@oneOf
union KeptPartKeyDocument {
  PartKeyDocument,
  PartKeyDocumentV1,
}

/** The benchhand.part-key/1 document, as store/part-key 0.3.0 defined it, read only from a kept build's receipt: the fields of benchhand.part-key/2, but that for a part with load cases its part also holds load_case, solver holds the solver's key, launches holds the solver's launch, and, when the build drew them, outputs holds each load case's picture role, analysis/<PN>/<case>.png, which the part's entry gave. The object is closed */
model PartKeyDocumentV1 {
  schema: "benchhand.part-key/1";
  ...OmitProperties<PartKeyDocument, "schema">;

  /** The environment key of solver-calculix and its tools, for a part with load cases */
  solver?: Provider.Protocol.Sha256;
}

/** One bound input of a part: the file name of the copy the model gets and the sha256 of the staged bytes. The object is closed */
model PartKeyInput {
  /** The copy's file name, which the model sees: the staged file's name, no separator */
  @minLength(1)
  @maxLength(255)
  @pattern("^[^/\\u0000]+$")
  name: string;

  sha256: Provider.Protocol.Sha256;
}

/** The print exporter of a part: the provider that exports its print files and that provider's environment key, which covers its code. The object is closed */
model PartKeyExporter {
  provider: Provider.Manifest.ProviderName;
  key: Provider.Protocol.Sha256;
}

/** A role a part's output is listed under: a kernel role such as step or glb, or a path in the build tree a process plugin plans, such as print/LMP-0004.3mf. Each of its one to 16 segments starts with a letter or a digit and holds only letters, digits, dots, underscores and hyphens, so no segment is empty, . or .., and the role never starts or ends with a separator */
@pattern("^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*){0,15}$")
@minLength(1)
@maxLength(255)
scalar OutputRole extends string;

/** A version string: one to 64 characters, no space, tab or line break */
@minLength(1)
@maxLength(64)
@pattern("^[^ \\t\\n\\r]+$")
scalar PluginVersion extends string;

@@example(
  PartKeyDocument,
  #{
    schema: "benchhand.part-key/2",
    pn: "LMP-0004",
    request: #{
      pn: "LMP-0004",
      kernel: "cadquery",
      expectedSolids: 1,
      parameters: #{ cap_wall: 3.0 },
      outputs: #{
        step: "part.step",
        glb: "part.glb",
        record: "build.json",
        features: "features.json",
      },
    },
    files: #{
      `parts/LMP-0004/model.py`: "5b9f3c1d7e2a4b6c8d0e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c",
    },
    part: #{
      material: "petg",
      process: "fdm",
      `model`: "model.py",
      parameters: #{ cap_wall: 3.0 },
      hints: #{ orientation: "as-modelled" },
    },
    inputs: #{
      font_path: #{
        name: "base-engraving.ttf",
        sha256: "7d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f3a5b7c9d1e",
      },
    },
    outputs: #[
      "features",
      "glb",
      "print/LMP-0004.3mf",
      "print/LMP-0004.stl",
      "step"
    ],
    material: #{
      name: "PETG",
      density_g_cm3: 1.27,
      fdm: #{ enclosure: "none" },
    },
    machine: #{ process: "fdm", build_volume_mm: #[325, 320, 325] },
    runtime_key: "00000000000000000000000000000000000000000000000000000000000000b2",
    exporter: #{
      provider: "kernel-build123d",
      key: "00000000000000000000000000000000000000000000000000000000000000b3",
    },
    processes: #{ fdm: "0.1.0" },
    benchhand_version: "0.9.0",
  }
);
