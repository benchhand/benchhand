// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A made part's key document (design-v8.7 §9 Part cache; M3.9a, bead bhn-ni4ib.39). Its RFC 8785 bytes' sha256 is
// the part's key in the part cache, <C>/part-cache/<key>/, and the receipt's parts rows will hold it whole, so the
// key recomputes after an entry is evicted and on a host with no provider installed. It holds every input a kernel
// result of the part consumes, read from the job's staged bytes, and never the version name, a path or a time.

import "@typespec/json-schema";
import "../project/shared.tsp";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/part-key/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/part-key.schema.json` (version `0.1.0`) is provisional and new. Its root, `PartKeyDocument`, is a made part's key document, format `benchhand.part-key/1` in `schema` (design-v8.7 §9 Part cache; M3.9a, bead `bhn-ni4ib.39`). It holds the part number, the kernel request without its paths, the sha256 of each staged file under `parts/<PN>/` and `lib/` but `part.toml`, the consumed projection of `part.toml`, the sha256 of each bound `[build.inputs]` copy by parameter, the resolved material, the machine snapshot's field values, the kernel provider's environment key, the optional environment keys of the solver and the sheet provider, the process plugins' versions and the benchhand version. The sha256 of its RFC 8785 bytes is the part's key. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.PartKey;

/** Provisional: everything a kernel result of one made part consumes. Its key is the sha256 of its RFC 8785 bytes. It never holds the version name, a commit, a path, a time or another part's files (design-v8.7 §9 Part cache). A reader goes by schema first. The object is closed */
@summary("PartKeyDocument")
@id("https://benchhand.dev/contracts/store/part-key.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model PartKeyDocument {
  schema: "benchhand.part-key/1";
  pn: Project.Shared.ProjectPartNumber;

  /** The kernel request the build sends for the part, without its paths: no model, outputs or inputs */
  @maxProperties(64)
  request: Record<unknown>;

  /** The sha256 of each staged file under parts/<PN>/ and lib/, but parts/<PN>/part.toml, by its path below the source */
  @maxProperties(100000)
  files: Record<Provider.Protocol.Sha256>;

  /** The part.toml fields a kernel result reads: material, process, kernel, model, step, manufacture, parameters, inputs, the part's process hints and load_case */
  @maxProperties(16)
  part: Record<unknown>;

  /** The sha256 of each staged [build.inputs] copy the part binds, by the model parameter it binds */
  @maxProperties(1000)
  inputs: Record<Provider.Protocol.Sha256>;

  /** The part's resolved material: its materials.toml entry with the part's process sub-table only, or the process plugin's built-in material; absent when neither names it */
  @maxProperties(64)
  material?: Record<unknown>;

  /** The field values of the version's machine snapshot for the part's process, without provenance; absent when the version has none */
  @maxProperties(256)
  machine?: Record<unknown>;

  /** The environment key of the kernel provider that builds the part, which covers its code */
  runtime: Provider.Protocol.Sha256;

  /** The environment key of solver-calculix, for a part with load cases */
  solver?: Provider.Protocol.Sha256;

  /** The environment key of sheet-flatmat, for a sheet part */
  sheet?: Provider.Protocol.Sha256;

  /** The version of the part's process plugin, by its id */
  @maxProperties(16)
  processes: Record<PluginVersion>;

  /** The version of benchhand that wrote the request and converts the results */
  benchhand_version: PluginVersion;
}

/** A version string: one to 64 characters, no whitespace */
@minLength(1)
@maxLength(64)
@pattern("^\\S+$")
scalar PluginVersion extends string;

@@example(
  PartKeyDocument,
  #{
    schema: "benchhand.part-key/1",
    pn: "LMP-0004",
    request: #{
      pn: "LMP-0004",
      kernel: "cadquery",
      expectedSolids: 1,
      parameters: #{ cap_wall: 3.0 },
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
    inputs: #{},
    material: #{
      name: "PETG",
      density_g_cm3: 1.27,
      fdm: #{ enclosure: "none" },
    },
    machine: #{ process: "fdm", build_volume_mm: #[325, 320, 325] },
    runtime: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    processes: #{ fdm: "0.1.0" },
    benchhand_version: "0.9.0",
  }
);
