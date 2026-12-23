// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// kernel/export: what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

/** An export format */
union KernelExportFormat {
  "stl",
  "3mf",
}

/** What a `kernel/export` request carries in `input` (FR-030 to FR-033, FR-065): the geometry of the version the host resolved, a sealed version from spec 003's snapshot or a staged build by its job id, each part's colour and material from that version's record, the formats, and one destination per part and format. The request names no version: the provider never resolves one, and the version selector stays on the host-facing model.export call. `geometry` holds exactly one entry per part of `parts`, and `outputs` exactly one per part and format */
model KernelExportInput {
  @minItems(1)
  @maxItems(5000)
  geometry: PartGeometry[];

  @minItems(1)
  @maxItems(5000)
  parts: {
    pn: KernelPartNumber;

    /** sRGB #RRGGBB */
    @pattern("^#[0-9A-F]{6}$")
    colour?: string;

    @minLength(1)
    @maxLength(128)
    material?: string;
  }[];

  @minItems(1)
  @maxItems(2)
  @uniqueItems
  formats: KernelExportFormat[];

  /** Where each file goes, made by the host under `outDir/exports/` before dispatch (FR-069) */
  @minItems(1)
  @maxItems(10000)
  outputs: {
    pn: KernelPartNumber;
    format: KernelExportFormat;
    path: KernelAbsPath;
  }[];
}

/** What a `kernel/export` result carries in `output`: each file at its destination, also listed as an artifact, and each mesh check (FR-033) */
model KernelExportOutput {
  kernel: KernelIdentity;

  @maxItems(10000)
  files: {
    pn: KernelPartNumber;
    format: KernelExportFormat;
    path: KernelAbsPath;
    sha256: Sha256;

    @minValue(0)
    bytes: integer;
  }[];

  @maxItems(10000)
  checks: {
    pn: KernelPartNumber;
    format: KernelExportFormat;
    closed: boolean;
    outward: boolean;

    /** The crack found, when the mesh has one */
    @minLength(1)
    @maxLength(500)
    crack?: string;
  }[];
}

@@example(
  KernelExportInput,
  #{
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    parts: #[#{ pn: "LMP-0003", colour: "#FF8000", material: "PETG" }],
    formats: #["stl", "3mf"],
    outputs: #[
      #{
        pn: "LMP-0003",
        format: "stl",
        path: "/work/lamp/out/exports/LMP-0003.stl",
      },
      #{
        pn: "LMP-0003",
        format: "3mf",
        path: "/work/lamp/out/exports/LMP-0003.3mf",
      }
    ],
  }
);

@@example(
  KernelExportOutput,
  #{
    kernel: #{ name: "build123d", version: "0.9.1" },
    files: #[
      #{
        pn: "LMP-0003",
        format: "stl",
        path: "/work/lamp/out/exports/LMP-0003.stl",
        sha256: "6666666666666666666666666666666666666666666666666666666666666666",
        bytes: 68484,
      },
      #{
        pn: "LMP-0003",
        format: "3mf",
        path: "/work/lamp/out/exports/LMP-0003.3mf",
        sha256: "3333333333333333333333333333333333333333333333333333333333333333",
        bytes: 20480,
      }
    ],
    checks: #[
      #{ pn: "LMP-0003", format: "3mf", closed: true, outward: true },
      #{
        pn: "LMP-0003",
        format: "stl",
        closed: false,
        outward: true,
        crack: "edge (12, 13) has one triangle",
      }
    ],
  }
);
