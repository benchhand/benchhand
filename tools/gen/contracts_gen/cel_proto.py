# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each rule scope's ``.proto`` files and its FileDescriptorSet (ADR-0020, "The environment profile manifest"
and "Structural scopes"; spec 002 FR-005 and FR-006; research R4).

``write_descriptor_sets`` takes the scopes ``cel_scopes.load_scope_file`` typed and writes, for each, below
``packages/benchhand-contracts/src/benchhand_contracts/cel/``:

- ``proto/<scope>/``: the scope's own build tree, one ``.proto`` file per contract the scope reaches, at its
  package's path (``benchhand/contracts/record/part.proto`` for ``benchhand.contracts.record.part``). A message
  holds only the fields the scope keeps, so two scopes that omit different fields of one schema node each
  write their own projection of it, in their own tree;
- ``<scope>.binpb``: the FileDescriptorSet ``buf build --exclude-source-info`` compiles from that tree, with
  ``google/protobuf/wrappers.proto`` included when a nullable scalar uses it. A scope whose variables are all
  scalars reaches no message and has no build tree; its descriptor set is the empty one, zero bytes, which
  buf won't build from an empty tree.

Each field is typed by ADR-0020's table:

==================================  ==================================
CEL type of the schema node         proto3 field
==================================  ==================================
``string``, ``int``, ``double``,    ``string``, ``int64``, ``double``, ``bool``; ``optional`` when the
``bool``                            property isn't required
``wrapper(T)``                      ``google.protobuf.StringValue``, ``Int64Value``, ``DoubleValue``,
                                    ``BoolValue``
a message                           the message, by its full name; ``optional`` when the property isn't
                                    required, so the descriptor says which messages may be absent
``list(T)``                         ``repeated T``
``map(string, V)``                  ``map<string, V>``
==================================  ==================================

Fields are numbered from 1 in the order of the schema's ``properties``, without the omitted ones. Every type is
named by its full name, so no proto3 scope lookup is involved.

The bytes of each descriptor set are committed and under the drift check, so the generator refuses any ``buf``
but ``BUF_VERSION``, which ``mise.toml`` pins. A descriptor set larger than ``MAX_ARTIFACT_BYTES``, the
fixed bound the host and the cel-go tool read it with (FR-048), refuses its scope with ``cel.limit.exceeded`` before
any descriptor set is written.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.finding import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.cel.limits import MAX_ARTIFACT_BYTES

from .cel_scopes import (
    LIMIT_EXCEEDED,
    SCOPE_FILE,
    CelType,
    MessageField,
    MessageType,
    ScopeFileRefused,
    TypedScope,
)
from .sources import GENERATED_NOTICE

BUF_VERSION = "1.76.0"
BUF_COMMAND = "buf"
BUF_TIMEOUT_SECONDS = 120
"""How long one ``buf build`` may run. A generator setting, like D2's render timeout, and not a CEL limit."""
PROTO_DIR = "proto"
CEL_EXPR_DIR = Path(__file__).parent / "cel_expr"
"""cel-spec's ``cel/expr/checked.proto`` and ``syntax.proto``, vendored from the tag and commit REUSE.toml names."""
CEL_EXPR_DESCRIPTOR = "cel-expr.binpb"
"""The descriptor set of the vendored protos, without the ``google/protobuf`` files they import (the packaged tree
holds none; a test fixes that), written beside the scopes' descriptor sets. The host's presence lint decodes a
``CheckedExpr`` against it, taking those files from protobuf's runtime (spec 002, research R10)."""
DESCRIPTOR_SET_SUFFIX = ".binpb"
WRAPPERS_PROTO = "google/protobuf/wrappers.proto"
EMPTY_DESCRIPTOR_SET = b""
"""A FileDescriptorSet with no file: protobuf encodes a message with no field set as no bytes."""
BUF_CONFIG = '{"version":"v2"}'
"""The build tree is its own module, whatever ``buf.yaml`` a parent directory holds."""

_SCALARS = {"string": "string", "int": "int64", "double": "double", "bool": "bool"}
_WRAPPERS = {
    "string": ".google.protobuf.StringValue",
    "int": ".google.protobuf.Int64Value",
    "double": ".google.protobuf.DoubleValue",
    "bool": ".google.protobuf.BoolValue",
}
_VERSION_PATTERN = re.compile(r"^v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$")
_LIMIT_ACTION = (
    "Omit fields from the scope in contracts/cel/scopes.yaml until its descriptor set fits, then run "
    "`task contracts`."
)


class BufVersionError(Exception):
    """No ``buf`` is on PATH, or it isn't the version that built the committed descriptor sets."""


@dataclass(frozen=True)
class ProtoFile:
    """One ``.proto`` file of a scope's build tree: its path in the tree and its text."""

    path: str
    text: str


# --- the entry point ---------------------------------------------------------------------------------------


def write_descriptor_sets(
    scopes: Sequence[TypedScope], out_dir: Path, *, max_artifact_bytes: int = MAX_ARTIFACT_BYTES
) -> None:
    """Write each scope's build tree and descriptor set below ``out_dir``. ``scopes`` are in the scope file's
    order, as ``load_scope_file`` returns them. A descriptor set past ``max_artifact_bytes`` raises
    ``ScopeFileRefused`` with ``cel.limit.exceeded``, and then the function writes no descriptor set."""
    check_buf_version()
    built: list[tuple[TypedScope, bytes]] = []
    for scope in scopes:
        tree = out_dir / PROTO_DIR / scope.name
        for proto in proto_files(scope):
            target = tree / proto.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(proto.text, encoding="utf-8", newline="\n")
        built.append((scope, build_descriptor_set(tree) if scope.messages else EMPTY_DESCRIPTOR_SET))
    too_large = [
        _too_large(index, scope, len(data), max_artifact_bytes)
        for index, (scope, data) in enumerate(built)
        if len(data) > max_artifact_bytes
    ]
    if too_large:
        raise ScopeFileRefused(too_large)
    out_dir.mkdir(parents=True, exist_ok=True)
    for scope, data in built:
        (out_dir / f"{scope.name}{DESCRIPTOR_SET_SUFFIX}").write_bytes(data)


def write_cel_expr_descriptor(out_dir: Path) -> None:
    """Write ``cel-expr.binpb``, the descriptor set of the vendored ``cel.expr`` protos, below ``out_dir``."""
    check_buf_version()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / CEL_EXPR_DESCRIPTOR).write_bytes(build_descriptor_set(CEL_EXPR_DIR, exclude_imports=True))


def _too_large(index: int, scope: TypedScope, size: int, bound: int) -> Finding:
    return Finding(
        code=LIMIT_EXCEEDED,
        severity=Severity.error,
        path=SCOPE_FILE,
        pointer=f"/scopes/{index}",
        message=(
            f"the descriptor set of scope {scope.name} is {size} bytes, past the fixed artifact bound ({bound})"
        ),
        action=_LIMIT_ACTION,
    )


# --- buf ---------------------------------------------------------------------------------------------------


def parse_buf_version(output: str) -> str:
    """The version in the output of ``buf --version``: ``1.75.0`` for ``1.75.0``, or for ``v1.75.0``."""
    found = _VERSION_PATTERN.match(output.strip())
    if not found:
        raise BufVersionError(f"can't read a buf version from {output!r}")
    return found.group(1)


def check_buf_version(output: str | None = None) -> None:
    """Refuse any buf but ``BUF_VERSION``: the repository commits the descriptor-set bytes. ``output`` stands
    in for ``buf --version``."""
    if output is None:
        try:
            output = subprocess.run(
                [BUF_COMMAND, "--version"], capture_output=True, text=True, check=True, timeout=30
            ).stdout
        except (OSError, subprocess.SubprocessError) as error:
            raise BufVersionError(
                f"can't run `{BUF_COMMAND} --version` ({error}); run `mise install`, mise.toml pins buf"
            ) from error
    found = parse_buf_version(output)
    if found != BUF_VERSION:
        raise BufVersionError(
            f"buf {found} is installed, and the descriptor sets are pinned to buf {BUF_VERSION}"
        )


def build_descriptor_set(tree: Path, *, exclude_imports: bool = False) -> bytes:
    """The FileDescriptorSet of the ``.proto`` files in ``tree``, without source info, with their imports unless
    ``exclude_imports``. buf runs in ``tree``, so the tree is the one module of the build wherever it lies."""
    command = [BUF_COMMAND, "build", ".", "--config", BUF_CONFIG, "--exclude-source-info", "-o", "-"]
    if exclude_imports:
        command.insert(-2, "--exclude-imports")
    result = subprocess.run(command, capture_output=True, timeout=BUF_TIMEOUT_SECONDS, check=False, cwd=tree)
    if result.returncode:
        stderr = result.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"buf build failed on {tree}:\n{stderr}")
    return result.stdout


# --- the .proto files --------------------------------------------------------------------------------------


def proto_files(scope: TypedScope) -> list[ProtoFile]:
    """The ``.proto`` files of ``scope``'s build tree: one per package its messages are in, by path."""
    by_package: dict[str, list[MessageType]] = {}
    for message in scope.messages:
        by_package.setdefault(_package(message.full_name), []).append(message)
    return [
        ProtoFile(_proto_path(package), _render(scope.name, package, messages))
        for package, messages in sorted(by_package.items(), key=lambda item: _proto_path(item[0]))
    ]


def _package(full_name: str) -> str:
    """The package of a message's full name. A message name has no dot (``cel_scopes.message_name``)."""
    return full_name.rpartition(".")[0]


def _proto_path(package: str) -> str:
    return package.replace(".", "/") + ".proto"


def _render(scope_name: str, package: str, messages: Sequence[MessageType]) -> str:
    sources = sorted({message.source.rel_path for message in messages})
    lines = [
        f"// {GENERATED_NOTICE}",
        f"// Scope {_comment(scope_name)}, from {_comment(', '.join(sources))}.",
        'syntax = "proto3";',
        "",
        f"package {package};",
    ]
    imports = _imports(package, messages)
    if imports:
        lines.append("")
        lines += [f'import "{path}";' for path in imports]
    for message in messages:
        lines += [
            "",
            f"// {_comment(str(message.source))}",
            f"message {message.full_name.rpartition('.')[2]} {{",
        ]
        lines += [_field_line(number, field) for number, field in enumerate(message.fields, start=1)]
        lines.append("}")
    return "\n".join(lines) + "\n"


def _comment(text: str) -> str:
    """``text`` on one line of ASCII, so that no schema name ends a ``//`` comment."""
    return text.encode("unicode_escape").decode("ascii")


def _imports(package: str, messages: Sequence[MessageType]) -> list[str]:
    imports: set[str] = set()
    for message in messages:
        for field in message.fields:
            leaf = _leaf(field.type)
            if leaf.kind == "message" and _package(leaf.name) != package:
                imports.add(_proto_path(_package(leaf.name)))
            elif leaf.nullable:
                imports.add(WRAPPERS_PROTO)
    return sorted(imports)


def _leaf(cel_type: CelType) -> CelType:
    """A list's item or a map's value type, or ``cel_type`` itself. ``cel_scopes`` refuses a list or map of
    lists or maps, which proto3 can't declare."""
    if cel_type.kind not in ("list", "map"):
        return cel_type
    element = cel_type.element
    if element is None or element.kind in ("list", "map"):
        raise ValueError(f"{cel_type.cel_name} has no proto3 field type")
    return element


def _field_line(number: int, field: MessageField) -> str:
    cel_type = field.type
    leaf = _proto_type(_leaf(cel_type))
    if cel_type.kind == "list":
        declared = f"repeated {leaf}"
    elif cel_type.kind == "map":
        declared = f"map<string, {leaf}>"
    elif cel_type.kind in ("scalar", "message") and not cel_type.nullable and not field.required:
        declared = f"optional {leaf}"
    else:
        declared = leaf
    return f"  {declared} {field.name} = {number};"


def _proto_type(cel_type: CelType) -> str:
    if cel_type.kind == "message":
        return f".{cel_type.name}"
    if cel_type.nullable:
        return _WRAPPERS[cel_type.name]
    return _SCALARS[cel_type.name]
