# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Write the lamp-fdm goldens of test_version_documents.py from the fixture and the design's rules, independently of
the code under test: this script imports nothing of benchhand's, and serialises RFC 8785 with its own few lines.

    uv run python packages/benchhand-core/tests/project/goldens/make_lamp_fdm.py

The rules, design-v4 §3 (Entity JSON) as design-v8.7 §§2, 3 keep them, with contract store/entities:

- one file per entity, entities/<kind>/<key>.json, {"schema": "benchhand.<kind>/1", "key": <key>, ...fields};
- requirements.toml, materials.toml and interfaces.toml: one entity per top-level key;
- a material's table under a process id (fdm) nests as {"schema": "benchhand.material.fdm/1", ...fields};
- part.toml: the part PN, less [parameters] (parameter PN/<name>: the long form's fields, else {"value": v}),
  [inputs] (input PN/<param>: {"input": name}) and [hints.<process>] (hints PN/<process>,
  "benchhand.hints.<process>/1");
- assembly.toml: subassembly, occurrence and joint by id;
- flow.toml: each top-level table (save, build, release, args) as a flow entity by its name.

derived.json holds the manifest's source-side digests: each file's sha256, the font input, each part's source_sha256
(the sha256 of the RFC 8785 bytes of {files, inputs}) and entities_sha256 (of {path: sha256} over the documents)."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import tomllib
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parents[4] / "tests" / "fixtures" / "lamp-fdm"
OUT = HERE / "lamp-fdm"


def jcs(value: Any) -> str:
    """RFC 8785 for the values the fixture holds: strings, booleans, integers, finite floats, arrays, tables."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _number(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, list):
        return "[" + ",".join(jcs(item) for item in value) + "]"
    if isinstance(value, dict):
        names = sorted(value, key=lambda name: name.encode("utf-16-be"))
        return "{" + ",".join(f"{_string(name)}:{jcs(value[name])}" for name in names) + "}"
    raise TypeError(f"no RFC 8785 form here for {type(value).__name__}")


def _number(value: float) -> str:
    """ECMAScript's Number to String, for numbers whose shortest form has no exponent in either language."""
    if not math.isfinite(value):
        raise ValueError("not finite")
    if value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    text = repr(value)
    if "e" in text or "E" in text:
        raise ValueError(f"{text}: this script writes no exponent form")
    return text


def _string(text: str) -> str:
    escapes = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}
    out = []
    for char in text:
        if char in escapes:
            out.append(escapes[char])
        elif ord(char) < 0x20:
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(char)
    return '"' + "".join(out) + '"'


def toml(relative: str) -> dict[str, Any]:
    return tomllib.loads((FIXTURE / relative).read_text(encoding="utf-8"))


def entity(
    kind: str, key: str, fields: dict[str, Any], schema: str | None = None
) -> tuple[str, dict[str, Any]]:
    return f"{kind}/{key}.json", {**fields, "schema": schema or f"benchhand.{kind}/1", "key": key}


def entities() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for key, fields in toml("requirements.toml").items():
        out.update([entity("requirement", key, fields)])
    for key, fields in toml("interfaces.toml").items():
        out.update([entity("interface", key, fields)])
    for key, fields in toml("materials.toml").items():
        nested = {
            name: ({**value, "schema": f"benchhand.material.{name}/1"} if isinstance(value, dict) else value)
            for name, value in fields.items()
        }
        out.update([entity("material", key, nested)])
    assembly = toml("assembly.toml")
    for table, kind in (("subassembly", "subassembly"), ("occurrence", "occurrence"), ("joint", "joint")):
        for key, fields in assembly[table].items():
            out.update([entity(kind, key, fields)])
    for name, value in toml("flow.toml").items():
        out.update([entity("flow", name, value)])
    for part in sorted((FIXTURE / "parts").iterdir()):
        out.update(part_entities(part.name, toml(f"parts/{part.name}/part.toml")))
    return out


def part_entities(pn: str, document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, value in document.pop("parameters", {}).items():
        out.update(
            [entity("parameter", f"{pn}/{name}", value if isinstance(value, dict) else {"value": value})]
        )
    for name, value in document.pop("inputs", {}).items():
        out.update([entity("input", f"{pn}/{name}", {"input": value})])
    for process, value in document.pop("hints", {}).items():
        out.update([entity("hints", f"{pn}/{process}", value, f"benchhand.hints.{process}/1")])
    out.update([entity("part", pn, document)])
    return out


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def derived(documents: dict[str, bytes]) -> dict[str, Any]:
    files = sorted(path for path in FIXTURE.rglob("*") if path.is_file())
    source = {path.relative_to(FIXTURE).as_posix(): sha256(path.read_bytes()) for path in files}
    font = "assets/fonts/base-engraving.ttf"
    bindings = {"LMP-0001": {"font": source[font]}}
    parts = {}
    for part in sorted((FIXTURE / "parts").iterdir()):
        own = {
            path: digest
            for path, digest in source.items()
            if path.startswith((f"parts/{part.name}/", "lib/"))
        }
        hashed = jcs({"files": own, "inputs": bindings.get(part.name, {})}).encode()
        parts[part.name] = sha256(hashed)
    digests = {path: sha256(data) for path, data in documents.items()}
    return {
        "source": source,
        "inputs": {"font": {"path": font, "sha256": source[font]}},
        "part_sources": parts,
        "entities_sha256": sha256(jcs(digests).encode()),
    }


def main() -> None:
    documents = {path: jcs(document).encode() for path, document in sorted(entities().items())}
    shutil.rmtree(OUT / "entities", ignore_errors=True)
    for path, data in documents.items():
        target = OUT / "entities" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (OUT / "derived.json").write_text(json.dumps(derived(documents), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
