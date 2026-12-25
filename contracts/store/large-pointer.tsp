// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A large output's pointer: the blob an attached build tree holds at an output's role in place of an output of 50 MB
// or more, whose bytes are <C>/large/<sha256> in git's common dir (design-v8.7 §3 Large files, §5 Attach; M4.3, bead
// bhn-hdcaj.3) [C-07]. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/large-pointer/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/large-pointer.schema.json` (version `0.1.0`) is provisional and new. Its root, `LargePointer`, is the blob an attached build tree holds at the role of an output of 50 MB or more (design-v8.7 §3 Large files, §5 Attach; M4.3, bead `bhn-hdcaj.3`) [C-07]. It holds `format` (`benchhand.large/1`, the format dispatch key [C-40]), and the `sha256` and `size` of the output's bytes, which attach installed and synced as `<C>/large/<sha256>` before it wrote the build commit. The receipt's row of the role names the same `sha256` and `size`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.LargePointer;

/** Provisional: the blob at a large output's role in an attached build tree (design-v8.7 §3 Large files). The bytes are <C>/large/<sha256>, with this sha256 and size, the receipt row's. The object is closed */
@summary("LargePointer")
@id("https://benchhand.dev/contracts/store/large-pointer.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model LargePointer {
  format: "benchhand.large/1";

  /** The sha256 of the output's bytes, the name of its file under <C>/large/ */
  sha256: Provider.Protocol.Sha256;

  /** The output's size in bytes */
  @minValue(1)
  @maxValue(9007199254740991)
  size: integer;
}

@@example(
  LargePointer,
  #{
    format: "benchhand.large/1",
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    size: 73400320,
  }
);
