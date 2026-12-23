// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// kernel/export: what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";
import "../../../project/shared.tsp";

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

    /** The part's print orientation, its `[hints.fdm]` orientation (design-v8.7 §6 FDM, M3.20a): the STL's corners are turned by it about the origin, and the 3MF keeps the part's mesh as modelled with the rotation as its one build item's transform. Absent, the part is exported as modelled. A rotation about an axis of no length is refused with `kernel.export_failed` */
    rotation?: Project.Shared.ProjectRotation;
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

/** A field of a print file that `fdm.print_readback` found wrong */
union KernelReadbackField {
  /** The 3MF doesn't open, isn't a mesh lib3mf reads, or is past the readback's limits on bytes, entries, build items or triangles */
  "3mf.read",

  /** The 3MF's unit isn't the millimetre */
  "3mf.unit",

  /** The 3MF has other than one build item */
  "3mf.build_items",

  /** The build item's transform isn't the part's rotation as the export writes it, at six decimals, with no shift */
  "3mf.transform",

  /** The 3MF's volume differs from the STEP's by more than the tolerance */
  "3mf.volume",

  /** The 3MF's mesh, as modelled, doesn't hold the STEP's shells, each with its volume, centre of mass and bounds, and each within reach of its shell's surface both ways, at points sampled on each */
  "3mf.bodies",

  /** The STL isn't the binary STL the export writes, is past the readback's limits, has a corner that isn't a finite number, or isn't a mesh trimesh reads */
  "stl.read",

  /** The STL is open */
  "stl.closed",

  /** The STL's faces aren't wound consistently */
  "stl.winding",

  /** The STL has a face of no area */
  "stl.degenerate",

  /** The STL's bounding box is more than 0.001 mm from that of the 3MF's mesh placed by the transform the 3MF carries */
  "stl.bounds",

  /** The STL and the placed 3MF don't hold the same triangles */
  "stl.triangles",

  /** The STL's signed volume isn't positive */
  "stl.volume",

  /** The STL, turned back by the part's rotation, doesn't hold the STEP's shells, each with its volume, centre of mass and bounds, and each within reach of its shell's surface both ways, at points sampled on each */
  "stl.bodies",
}

/** What a print-file readback found */
union KernelReadbackStatus {
  "pass",
  "fail",
  "unknown",
}

/** One field of a print file found wrong, and what was found */
model KernelReadbackFailure {
  field: KernelReadbackField;

  @minLength(1)
  @maxLength(500)
  message: string;
}

/** One part's print files read back by libraries other than their writer (`fdm.print_readback`, design-v8.7 §6 FDM, C-12): lib3mf reads the 3MF and trimesh the STL, and each file is held against the request's STEP. `pass` with no failure and no `reason`, `fail` with each field found wrong, or `unknown` with the `reason` code: `readback.oracle_missing` when an oracle isn't installed, as on Linux arm64, or `readback.not_compared` when the files' bodies are past the bounded comparison with the STEP's shells. A `pass` with a `reason` is no pass */
model KernelPrintReadback {
  pn: KernelPartNumber;
  status: KernelReadbackStatus;

  @maxItems(14)
  failures: KernelReadbackFailure[];

  reason?: KernelCode;
}

/** What a `kernel/export` result carries in `output`: each file at its destination, also listed as an artifact, each mesh check (FR-033), and each part's print-file readback */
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

  /** One per part exported in both formats whose two files were written, when the provider reads its print files back; a part exported in one format has none, and a provider before 2.6.0 sends none */
  @maxItems(5000)
  readback?: KernelPrintReadback[];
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
    parts: #[
      #{
        pn: "LMP-0003",
        colour: "#FF8000",
        material: "PETG",
        rotation: #{ axis: #[1, 0, 0], deg: 90 },
      }
    ],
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
    readback: #[
      #{
        pn: "LMP-0003",
        status: "fail",
        failures: #[
          #{ field: "stl.closed", message: "trimesh finds the STL open" }
        ],
      }
    ],
  }
);

@@example(
  KernelReadbackFailure,
  #{ field: "3mf.unit", message: "the 3MF's unit is Inch, not the millimetre" }
);

@@example(
  KernelPrintReadback,
  #{
    pn: "LMP-0003",
    status: "unknown",
    failures: #[],
    reason: "readback.oracle_missing",
  }
);
