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

/** What a `kernel/export` request carries in `input` (FR-030 to FR-033, FR-065): the geometry of the version the host resolved, a sealed version from spec 003's snapshot or a staged build by its job id, each part's colour and material from that version's record, the formats, and one destination per part and format. The request names no version: the provider never resolves one, and the version selector stays on the host-facing model.export call. `geometry` holds exactly one entry per part of `parts`, and `outputs` exactly one per part and format. A request of `plates` alone asks no format and no output; any other asks at least one of each */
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

  @minItems(0)
  @maxItems(2)
  @uniqueItems
  formats: KernelExportFormat[];

  /** Where each file goes, made by the host under `outDir/exports/` before dispatch (FR-069) */
  @minItems(0)
  @maxItems(10000)
  outputs: {
    pn: KernelPartNumber;
    format: KernelExportFormat;
    path: KernelAbsPath;
  }[];

  /** The print plates to lay out (design-v8.8 §14 M6.6a; provider/protocol 2.29.0): each plate's parts are parts of `parts`, lying in their `rotation`. A part's items may repeat, on one plate or across plates, one item per copy the BOM counts (provider/protocol 2.40.0), while the part is defined once in `parts` and `geometry` */
  @maxItems(1000)
  plates?: KernelExportPlate[];
}

/** A print plate's name, `<machine>-<n>`: the machine's id and the plate's number, from 1 */
@minLength(3)
@maxLength(69)
@pattern("^[a-z0-9][a-z0-9_-]{0,63}-[1-9][0-9]{0,3}$")
scalar KernelPlateName extends string;

/** A file of a print plate: the 3MF of its items' meshes, or the STEP of their shapes */
union KernelPlateFormat {
  "3mf",
  "step",
}

/** A length on the bed, in millimetres: finite, 0 or more */
@minValue(0)
@maxValue(100000)
scalar KernelBedMm extends float64;

/** One part on a print plate: `print`, the part's own 3MF as the host published it, whose one object, as modelled, is the item's object and whose build item's rotation is the item's, and `at_mm`, the X and Y on the bed where the low corner of the part's bounding box, turned by that rotation, goes. The provider rests the turned part's lowest point on the bed, the plane Z 0, and writes the item's transform as the rotation followed by that shift, at six decimals */
model KernelPlateItem {
  pn: KernelPartNumber;
  print: KernelFileRef;

  @minItems(2)
  @maxItems(2)
  at_mm: KernelBedMm[];
}

/** A print plate of a `kernel/export` request (design-v8.8 §14 M6.6a): its `name`, the bed's X and Y in millimetres, the material its parts are printed in, written as its 3MF's material, its items in their order, at most the 64 build items a readback reads, and one destination of each format, under `outDir/exports/`. The 3MF holds one object per item, named for its part, and one build item each, in the items' order; the STEP holds one product named for the plate, a compound of each part's shape turned by its rotation and moved by its item's shift */
model KernelExportPlate {
  name: KernelPlateName;

  @minItems(2)
  @maxItems(2)
  bed_mm: KernelBedMm[];

  @minLength(1)
  @maxLength(128)
  material?: string;

  @minItems(1)
  @maxItems(64)
  items: KernelPlateItem[];

  @minItems(2)
  @maxItems(2)
  outputs: {
    format: KernelPlateFormat;
    path: KernelAbsPath;
  }[];
}

/** A field of a print plate that its readback found wrong */
union KernelPlateField {
  /** The plate's 3MF doesn't open, isn't a mesh lib3mf reads, isn't in millimetres, or is past the readback's limits; or an item's own 3MF doesn't read so */
  "plate.read",

  /** The plate's 3MF doesn't hold one build item per item, in the items' order, each an object named for its part */
  "plate.items",

  /** An item's turn isn't the rotation of its part's own 3MF */
  "plate.transform",

  /** An item's triangles, placed by its transform, aren't those of its part's own 3MF placed by that transform */
  "plate.triangles",

  /** An item's placed mesh leaves the bed: a corner outside 0 to the bed's X or Y, or below the plane Z 0, by more than 0.001 mm */
  "plate.bed",

  /** An item's placed mesh doesn't have its low corner at the item's `at_mm` and its lowest point on the plane Z 0, within 0.001 mm */
  "plate.placement",

  /** An item's placed footprint, the X and Y extent of its placed mesh, shares an area wider than 0.001 mm on both axes with an earlier item's; the failure names the later item's part */
  "plate.overlap",

  /** The plate's STEP doesn't read back as one shape holding every item's solids within the bed */
  "plate.step",
}

/** One field of a print plate found wrong, the part whose item it is when it is one item's, and what was found */
model KernelPlateFailure {
  field: KernelPlateField;
  pn?: KernelPartNumber;

  @minLength(1)
  @maxLength(500)
  message: string;
}

/** A print plate read back (design-v8.8 §14 M6.6a): lib3mf reads the plate's 3MF and each item's own 3MF, and the kernel reads the STEP. `pass` with no failure and no `reason`, `fail` with each field found wrong, or `unknown` with the `reason` code: `readback.oracle_missing` when neither lib3mf nor py-lib3mf (the same binding, for Linux arm64) is installed, with no failure, or `readback.not_compared` when an item's coordinates are too large for lib3mf's 32-bit floats to hold it to 0.001 mm, with a `plate.read` entry naming its part, which is a finding and no failure. A `pass` with a `reason` is no pass */
model KernelPlateReadback {
  status: KernelReadbackStatus;

  @maxItems(256)
  failures: KernelPlateFailure[];

  reason?: KernelCode;
}

/** A print plate as written: each file at its destination, also listed as an artifact, and its readback */
model KernelPlateResult {
  name: KernelPlateName;

  @minItems(2)
  @maxItems(2)
  files: {
    format: KernelPlateFormat;
    path: KernelAbsPath;
    sha256: Sha256;

    @minValue(0)
    bytes: integer;
  }[];

  readback: KernelPlateReadback;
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

/** One part's print files read back by libraries other than their writer (`fdm.print_readback`, design-v8.7 §6 FDM, C-12): lib3mf reads the 3MF and trimesh the STL, and each file is held against the request's STEP. `pass` with no failure and no `reason`, `fail` with each field found wrong, or `unknown` with the `reason` code: `readback.oracle_missing` when an oracle isn't installed (lib3mf, or py-lib3mf on Linux arm64, and trimesh), or `readback.not_compared` when the files' bodies are past the bounded comparison with the STEP's shells. A `pass` with a `reason` is no pass */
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

  /** One per plate of the request, in its order, once both of its files are written; a provider before 2.29.0 sends none */
  @maxItems(1000)
  plates?: KernelPlateResult[];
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

@@example(
  KernelExportInput,
  #{
    geometry: #[
      #{
        pn: "LMP-0001",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      }
    ],
    parts: #[#{ pn: "LMP-0001", material: "PETG" }],
    formats: #[],
    outputs: #[],
    plates: #[
      #{
        name: "h2d-1",
        bed_mm: #[325, 320],
        material: "PETG",
        items: #[
          #{
            pn: "LMP-0001",
            print: #{
              path: "/work/lamp/out/print/LMP-0001.3mf",
              sha256: "3333333333333333333333333333333333333333333333333333333333333333",
            },
            at_mm: #[5, 5],
          }
        ],
        outputs: #[
          #{ format: "3mf", path: "/work/lamp/out/exports/h2d-1.3mf" },
          #{ format: "step", path: "/work/lamp/out/exports/h2d-1.step" }
        ],
      }
    ],
  }
);

@@example(
  KernelExportPlate,
  #{
    name: "h2d-1",
    bed_mm: #[325, 320],
    items: #[
      #{
        pn: "LMP-0004",
        print: #{
          path: "/work/lamp/out/print/LMP-0004.3mf",
          sha256: "4444444444444444444444444444444444444444444444444444444444444444",
        },
        at_mm: #[5, 5],
      }
    ],
    outputs: #[
      #{ format: "3mf", path: "/work/lamp/out/exports/h2d-1.3mf" },
      #{ format: "step", path: "/work/lamp/out/exports/h2d-1.step" }
    ],
  }
);

@@example(
  KernelPlateItem,
  #{
    pn: "LMP-0004",
    print: #{
      path: "/work/lamp/out/print/LMP-0004.3mf",
      sha256: "4444444444444444444444444444444444444444444444444444444444444444",
    },
    at_mm: #[135.5, 5],
  }
);

@@example(
  KernelPlateFailure,
  #{
    field: "plate.bed",
    pn: "LMP-0004",
    message: "LMP-0004's item reaches X 331.2 mm, off the bed's 325 mm",
  }
);

@@example(
  KernelPlateReadback,
  #{ status: "unknown", failures: #[], reason: "readback.oracle_missing" }
);

@@example(
  KernelPlateResult,
  #{
    name: "h2d-1",
    files: #[
      #{
        format: "3mf",
        path: "/work/lamp/out/exports/h2d-1.3mf",
        sha256: "5555555555555555555555555555555555555555555555555555555555555555",
        bytes: 40960,
      },
      #{
        format: "step",
        path: "/work/lamp/out/exports/h2d-1.step",
        sha256: "7777777777777777777777777777777777777777777777777777777777777777",
        bytes: 81920,
      }
    ],
    readback: #{
      status: "fail",
      failures: #[
        #{
          field: "plate.bed",
          pn: "LMP-0004",
          message: "LMP-0004's item reaches X 331.2 mm, off the bed's 325 mm",
        }
      ],
    },
  }
);
