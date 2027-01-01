# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Read the user's and the project's ``benchhand.toml``, validate each on its own, merge them and locate the line
of each finding (spec 009, FR-061 and FR-063; research R6).

Each file is validated by itself as a partial config before the merge, so a valid project value can't hide a
broken user value (critique C9). A value that fails the contract is dropped from its file, so the layer below
gives the setting; ``providers.select`` is the exception, which a refusal never lets the layer below widen
(``providers.py``). A finding names the file, the line, the key and what the contract expects, and never copies
the value, the source text or a full host path (security S3, FR-065)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import stat
import tomllib
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, overload

from benchhand_contracts import ContractViolation, Finding, UnknownSchemaError, schema_at, violations
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.provider.settings_schema import ProviderSettings
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import root_schema_id

from benchhand_core.config.lines import (
    MAX_DEPTH,
    KeyPath,
    Position,
    depth_over,
    key_positions,
    locate,
    parse_error_position,
)
from benchhand_core.config.oserror import errno_name
from benchhand_core.config.providers import (
    SELECT,
    SETTINGS_SELECT,
    ProviderLocations,
    closed_selection,
    provider_locations,
    with_closed_selection,
    without_project_manifests,
)
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES

BENCHHAND_CONFIG_SCHEMA_ID = contract_id("config/benchhand.schema.json")
PROVIDER_SETTINGS_SCHEMA_ID = contract_id("provider/settings.schema.json")

_SELECT_AT: dict[str, tuple[type[ContractModel], KeyPath]] = {
    BENCHHAND_CONFIG_SCHEMA_ID: (BenchhandConfig, SELECT),
    PROVIDER_SETTINGS_SCHEMA_ID: (ProviderSettings, SETTINGS_SELECT),
}
"""Each root contract the loader loads, by its ``$id``: the model its document loads as and where it holds the
provider selection. The loader loads no other contract, since it can't prove that one holds no selection that a
refusal would widen (PR #213 review r1, P2; r2, P1)."""

CONFIG_FILE = "benchhand.toml"
"""The name of the user's configuration file in its folder, and of the project's in the project folder (FR-061)."""

SETTINGS_PARSE_ERROR = "settings.parse_error"
"""A file that isn't valid TOML, or that the parser can't hold, such as one nested too deep."""
SETTINGS_UNREADABLE = "settings.unreadable"
"""A file that exists but can't be read, or isn't UTF-8 text."""
SETTINGS_UNKNOWN_KEY = "settings.unknown_key"
"""A table or key the closed contract doesn't have, such as a typo."""
SETTINGS_RETIRED_KEY = "settings.retired_key"
"""A key of ``RETIRED_KEYS``: a warning, and its value is ignored (ADR-0024 amendment; ADR-0026)."""
SETTINGS_USER_ONLY = "settings.user_only"
"""A ``[user]`` table in a project's file: a warning, and the table is ignored, since only the user's own file says
who the user is (bead bhn-41rth)."""
SETTINGS_INVALID_VALUE = "settings.invalid_value"
"""A value that breaks its key's contract, such as a string where an integer belongs."""
SETTINGS_OUTSIDE_ROOTS = "settings.outside_roots"
"""A file whose path, links followed, lies outside the folder that holds it: the project folder or the
``user-config`` root. The loader refuses it before reading it, as it refuses an unreadable file (provisional,
spec 009 data-model.md)."""

RETIRED_KEYS: dict[KeyPath, str] = {
    ("jobs", "max_arguments_bytes"): "the chain's argument bound applies (spec 011, FR-069)",
    ("jobs", "result_max_bytes"): "a job's result is capped at a fixed 8 MiB",
    ("record", "max_matrix_bytes"): "a record text file is read up to a fixed 4 MiB",
    ("record", "max_matrix_rows"): "a record text file is read up to a fixed 4 MiB",
    ("record", "max_bom_bytes"): "a record text file is read up to a fixed 4 MiB",
    ("record", "max_bom_rows"): "a record text file is read up to a fixed 4 MiB",
    ("record", "max_document_bytes"): "a record text file is read up to a fixed 4 MiB",
    ("record", "max_document_depth"): "a record YAML file may nest to a fixed 64 levels",
    ("record", "max_part_folders"): "the number of part folders is not bounded",
    ("record", "max_journal_entries"): "a record transaction's journal has a fixed bound",
    ("record", "max_journal_bytes"): "a record transaction's journal has a fixed bound",
    ("record", "yaml_max_bytes"): "the record store that read a record YAML file is gone",
    ("record", "quote_max_chars"): "a violation's quote is cut at a fixed 120 characters",
    ("evidence", "yaml_aliases"): "a record YAML file may use a fixed 1000 aliases",
    ("storage", "max_git_file_bytes"): "git reads the repository itself; no file bound applies",
    ("storage", "max_path_bytes"): "a state subfolder's project marker is read up to a fixed 4,097 bytes",
    (
        "flow",
        "max_file_bytes",
    ): "a flow, policy or contribution file is read up to the fixed 4 MiB text-read cap",
    ("flow", "max_depth"): "a flow, policy or contribution file may nest to a fixed 64 levels",
    ("flow", "max_activation_entries"): "a list in an evaluation's activation has no entry bound",
    ("flow", "settled_retention_days"): "the flow engine keeps no settled commits to prune",
    (
        "flow",
        "escalate_after_attempts",
    ): "no attempts are counted across versions, so no finding escalates by count",
    ("flow", "max_view_packets"): "no issue view holds packets",
    ("assembly", "max_occurrences"): "an assembly holds at most a fixed 5,000 occurrences",
    ("assembly", "max_subassemblies"): "an assembly holds at most a fixed 1,000 subassemblies",
    ("assembly", "max_steps"): "an assembly holds at most a fixed 2,000 steps",
    ("assembly", "max_retained_by_ids"): "an assembly holds at most a fixed 10,000 retained-by ids",
    ("cel", "max_source_bytes"): "a rule-list source is read up to the fixed 4 MiB text-read cap",
    ("cel", "max_artifact_bytes"): "a bundle, manifest or descriptor set is bounded at a fixed 4 MiB",
    ("cel", "max_json_depth"): "CEL JSON nesting is bounded at a fixed 64 levels",
    ("cel", "max_expression_depth"): "CEL expression nesting is bounded at the CEL parser's fixed 32 levels",
    ("cel", "compile_timeout_seconds"): "a compile may run for a fixed 10 seconds",
    ("cel", "max_output_bytes"): "a compile's output is bounded at a fixed 1 MiB",
    ("cel", "max_error_bytes"): "a compile's error stream is bounded at a fixed 64 KiB",
    ("cel", "max_authored_text_bytes"): "authored text in a finding is bounded at a fixed 1 KiB",
    ("doctor", "probe_timeout_s"): "a doctor probe may run for a fixed 5 seconds",
    ("doctor", "probe_max_output_bytes"): "a doctor probe's output is bounded at a fixed 64 KiB",
    ("setup", "download_timeout_s"): "the managed download may run for a fixed 30 minutes",
    ("setup", "download_max_bytes"): "the managed download is bounded at a fixed 2 GiB",
    ("setup", "extract_max_bytes"): "the extraction of a download is bounded at a fixed 8 GiB",
    ("setup", "extract_max_entries"): "the extraction of a download is bounded at a fixed 200,000 entries",
    ("rules", "max_walk_entries"): "the walk of rules compile has no entry bound",
    ("rules", "max_walk_depth"): "the walk of rules compile has no depth bound",
    ("rules", "max_lists"): "rules compile has no bound on the number of rule lists",
    ("audit", "budget_bytes"): "the audit folder is held by its retention in days and its rotation size only",
    ("audit", "lock_wait_ms"): "the audit never waits for a file's lock",
}
"""The keys of ``benchhand.toml`` that were settings once and are no longer, each with what replaced it. The
loader removes each from its file before the contract check and warns with ``settings.retired_key``, so an older
file keeps loading. A retired key is never an unknown key, and never a setting that does nothing (ADR-0024
amendment; ADR-0026). It is taken out of the contract in the same change that adds it here."""

USER_CONFIG_LABEL = "<user-config>"
"""How a finding names the user configuration directory when the file isn't below the home folder, since a
finding never shows a full host path (FR-065)."""

_INDEX = re.compile(r"0|[1-9][0-9]*")
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_TYPE_NAMES = {
    "integer": "an integer",
    "number": "a number",
    "string": "a string",
    "boolean": "true or false",
    "object": "a table",
    "array": "an array",
    "null": "nothing",
}
_BOUNDS = {
    "minimum": "at least",
    "exclusiveMinimum": "more than",
    "maximum": "at most",
    "exclusiveMaximum": "less than",
    "minLength": "at least this many characters long:",
    "maxLength": "at most this many characters long:",
    "minItems": "at least this many items long:",
    "maxItems": "at most this many items long:",
}


@dataclass(frozen=True)
class ConfigPaths:
    """Where the two ``benchhand.toml`` files are. The edge computes them; the loader never reads the
    environment."""

    user_file: Path | None
    """``benchhand.toml`` in the platform's user configuration directory."""
    project_file: Path | None
    """``<project>/benchhand.toml``; ``None`` outside a project."""
    home: Path | None = None
    """The home folder, which a finding about a file below it shows as ``~``."""


@dataclass(frozen=True)
class LoadedConfig[ModelT: ContractModel]:
    """The merged configuration, with every setting a file leaves out at its default, a finding for each file
    or value that was refused, and each file that was read as its own layer, user file first. ``reads`` names
    every file whose bytes were read, user file first, including one that gave no layer because it couldn't be
    parsed or checked."""

    config: ModelT
    findings: tuple[Finding, ...]
    layers: tuple[ConfigLayer, ...] = ()
    providers: ProviderLocations = ProviderLocations()
    """The handoff to spec 010's discovery: the manifest locations the user's file authorized, each resolved
    under its root, the read-only list of those the loader didn't authorize, and the selection of
    ``providers.select`` (FR-061; spec 010, FR-074). Discovery reads this, never ``config.providers.manifests``
    or ``config.providers.select``."""
    reads: tuple[ConfigRead, ...] = ()
    unusable: tuple[Finding, ...] = ()
    """The loader's finding for each file that exists and gave no layer: it couldn't be read, was refused before
    its read, isn't UTF-8 text, isn't valid TOML or can't be checked. Every setting
    such a file may set is unknown, so no consumer runs on the defaults in its place: only a file whose entry
    ``lstat`` proves missing gives them (spec 009, FR-061, FR-063; PR #184 review r5, P1; r6, F1). A value refused
    inside a file that gave a layer isn't here."""


@dataclass(frozen=True)
class ConfigRead:
    """One file the loader read: where it is, the path it resolved to before the read, and the sha256 of the exact
    bytes it parsed, or tried to. The edge reports each to provenance under ``resolved``, never the name that may
    point elsewhere by then, so the stamp pairs the digest with the file those bytes came from (spec 009,
    FR-058)."""

    file: Path
    in_project: bool
    sha256: str
    resolved: Path
    """``file`` with links resolved, once, before the read; the read opened this path."""


@dataclass(frozen=True)
class ConfigLayer:
    """One file's document after its contract check, for the limit registry to resolve per layer (FR-073). It
    holds what the contract allows, and also each registered limit's value that broke only its minimum: the
    registry refuses that value with the range, and the merged ``config`` never holds it. ``values`` is the
    layer's own copy; nothing reads a value of it into a finding."""

    file: Path
    in_project: bool
    display: str
    """How a finding names the file: its name in a project, or ``~/…`` for the user's (FR-065)."""
    values: dict[str, Any]
    positions: dict[KeyPath, Position]
    sha256: str
    """The sha256 of the bytes this layer was parsed from."""
    kept: dict[KeyPath, tuple[int, ...]] = field(default_factory=dict)
    """For each array the contract check removed an item from, by its path as written: the original index of
    each item left in ``values``, so a finding about an item points at its own line."""
    refusals: tuple[tuple[KeyPath, Finding], ...] = ()
    """Each value or key of this file the loader refused, by its key path as written, with the loader's own
    finding about it, so a consumer can tell which settings a refusal leaves unknown by key path, never by a
    finding's text: the user's file has no pointer in its findings (FR-065)."""

    def written_path(self, parts: KeyPath) -> KeyPath:
        """``parts`` into ``values`` as the path the file wrote, each array index mapped back through ``kept``."""
        return _original_path(self.kept, parts)

    def finding(self, code: str, severity: Severity, parts: KeyPath, what: str) -> Finding:
        """A finding about the key at ``parts`` of ``values`` in this file, at the line the source names it on."""
        parts = _original_path(self.kept, parts)
        found = locate(self.positions, parts)
        place = _Place(
            line=found.line if found else None,
            column=found.column if found else None,
            pointer=_pointer(parts),
        )
        source = _Source(self.file, self.in_project, self.display)
        return _finding(source, code, what, place, severity)


@dataclass(frozen=True)
class _Source:
    """One file being loaded, and how its findings name it."""

    file: Path
    in_project: bool
    display: str
    root: str = ""
    """How a finding names the folder that holds the file, which the file must resolve inside."""


@dataclass(frozen=True)
class _Problem:
    """One refused value or key, without the value: the key path and what the contract expects there."""

    code: str
    parts: KeyPath
    expected: str
    keyword: str = ""
    """The schema keyword the value broke, such as ``minimum``."""


@dataclass(frozen=True)
class _Place:
    """Where in a file a finding points: a 1-based line and column, and a JSON pointer into the document."""

    line: int | None = None
    column: int | None = None
    pointer: str | None = None


@overload
def load_config(
    paths: ConfigPaths, *, limit_paths: Collection[KeyPath] = ()
) -> LoadedConfig[BenchhandConfig]: ...


@overload
def load_config[ModelT: ContractModel](
    paths: ConfigPaths, *, schema_id: str, model: type[ModelT], limit_paths: Collection[KeyPath] = ()
) -> LoadedConfig[ModelT]: ...


def load_config(
    paths: ConfigPaths,
    *,
    schema_id: str = BENCHHAND_CONFIG_SCHEMA_ID,
    model: type[ContractModel] = BenchhandConfig,
    limit_paths: Collection[KeyPath] = (),
) -> LoadedConfig[Any]:
    """Load the user's file, then the project's over it per key within a table (FR-061). A missing file adds
    nothing; settings no file sets take the defaults of the generated ``model``. Never raises on bad input: a
    file or value that is refused gives a finding and adds nothing. A file that exists and gives no layer, one
    that can't be read, parsed or checked, or whose path, links followed, leaves the folder that holds it (refused
    before it is read), also has its finding in ``unusable``, which a consumer refuses on rather than run on the
    defaults (FR-063). Such a file may have set the selection, so the merged config selects none, as the handoff
    does: a refusal never widens the selection in either output (PR #213 review r1, P1).

    ``schema_id`` is the contract's ``$id`` in any spelling the validator takes for that contract's root, and
    ``model`` its generated model: the loader knows the config and the standalone provider settings contract only.
    Any other reference, a part of a contract included, raises :class:`ValueError` naming it, and one that
    resolves to nothing :class:`UnknownSchemaError`, since the loader couldn't find the selection to close (PR
    #213 review r2, P1).

    ``limit_paths`` are the key paths of the registered limits. A value there that breaks only its minimum
    gets no finding here: it stays in its layer, and the registry refuses it with the allowed range (FR-073)."""
    merged: dict[str, Any] = {}
    findings: list[Finding] = []
    layers: list[ConfigLayer] = []
    reads: list[ConfigRead] = []
    unusable: list[Finding] = []
    schema_id, select_at = _known_root(schema_id, model)
    for source in _sources(paths):
        raw, resolved, unread = _read_source(source)
        findings.extend(unread)
        unusable.extend(unread)
        if raw is None or resolved is None:
            continue
        read = ConfigRead(source.file, source.in_project, hashlib.sha256(raw).hexdigest(), resolved)
        reads.append(read)
        data, found, layer = _load_source(source, raw, read.sha256, schema_id, frozenset(limit_paths))
        findings.extend(found)
        own = with_closed_selection(
            without_project_manifests(data, in_project=source.in_project), layer, at=select_at
        )
        merged = _merge(merged, own)
        if layer is not None:
            layers.append(layer)
        else:
            unusable.extend(found)
    if unusable:
        merged = closed_selection(merged, select_at)
    handoff, refused = provider_locations(layers, unusable=bool(unusable), select_at=select_at)
    findings.extend(refused)
    return LoadedConfig(
        config=model.model_validate(merged),
        findings=tuple(findings),
        layers=tuple(layers),
        providers=handoff,
        reads=tuple(reads),
        unusable=tuple(unusable),
    )


def _known_root(schema_id: str, model: type[ContractModel]) -> tuple[str, KeyPath]:
    """The ``$id`` of the root contract ``schema_id`` names, by the validator's own resolution, and where it holds
    the selection. Raise :class:`ValueError` naming the reference unless it is the root of a contract the loader
    knows and ``model`` is that contract's model: a reference spelled another way must never lose the selection
    path (PR #213 review r2, P1)."""
    root = root_schema_id(schema_id)
    known = _SELECT_AT.get(root) if root is not None else None
    if root is None or known is None or not issubclass(model, known[0]):
        raise ValueError(
            f"load_config loads the root of {BENCHHAND_CONFIG_SCHEMA_ID} or {PROVIDER_SETTINGS_SCHEMA_ID} with its "
            f"model only, not {schema_id!r} with {model.__name__}"
        )
    return root, known[1]


def _sources(paths: ConfigPaths) -> list[_Source]:
    sources = []
    if paths.user_file is not None:
        user_root = _host_path(paths.user_file.parent, paths.home, folder=True)
        sources.append(_Source(paths.user_file, False, _host_path(paths.user_file, paths.home), user_root))
    if paths.project_file is not None:
        sources.append(_Source(paths.project_file, True, paths.project_file.name, "the project folder"))
    return sources


def _host_path(file: Path, home: Path | None, *, folder: bool = False) -> str:
    """``~/…`` below the home folder, else the file's name in the user configuration directory, or that
    directory's label for the ``folder`` itself: never the full path (FR-065)."""
    if home is not None and file.is_relative_to(home):
        return "~/" + file.relative_to(home).as_posix()
    return USER_CONFIG_LABEL if folder else f"{USER_CONFIG_LABEL}/{file.name}"


def file_label(file: Path, home: Path | None) -> str:
    """How a finding or a report names the user's ``file``: ``~/…`` below ``home``, else its name in the user
    configuration directory, never the full path (FR-065)."""
    return _host_path(file, home)


def _read_source(source: _Source) -> tuple[bytes | None, Path | None, list[Finding]]:
    """The bytes of one file and the path they were read from, read once; None for a file whose entry ``lstat``
    proves absent (``_entry_absent``), or with a finding for one that can't be read, a dangling link, a FIFO, a
    file over the text cap and a file that isn't regular included, or that resolves outside the folder that holds
    it. The path is resolved once, before the read, and that path is the one read."""
    # Imported here, not at the top: ``storage`` imports ``config.limits``, which imports this module.
    from benchhand_core.storage.inside import (  # noqa: PLC0415
        FileOverCapError,
        NotRegularFileError,
        read_regular,
    )

    resolved = _resolved_inside_its_folder(source.file)
    if resolved is None:
        # ``_finding``, not ``described()``: a filesystem refusal, not a contract violation, whose fixed text
        # names the file and its folder by their display labels and quotes no path, link target or OS text.
        refused = _finding(source, SETTINGS_OUTSIDE_ROOTS, f"leads outside {source.root}, so it isn't read")
        action = f"replace the link with the file, or move it inside {source.root}"
        with_fix = Finding.model_validate({**refused.model_dump(exclude_none=True), "action": action})
        return None, None, [with_fix]
    try:
        raw = read_regular(resolved, MAX_TEXT_BYTES)
    except FileNotFoundError as error:
        if _entry_absent(source.file):
            return None, None, []
        # A present entry whose target is missing, such as a dangling link, isn't absent (PR #184 review r4, P1).
        what = f"can't be read ({errno_name(error)})"
        return None, None, [_finding(source, SETTINGS_UNREADABLE, what)]
    except FileOverCapError:
        return None, None, [_finding(source, SETTINGS_UNREADABLE, f"is larger than {MAX_TEXT_BYTES} bytes")]
    except NotRegularFileError:
        return None, None, [_finding(source, SETTINGS_UNREADABLE, "isn't a regular file")]
    except OSError as error:
        # The OS's message can quote the path, so only the errno name is kept (FR-065).
        what = f"can't be read ({errno_name(error)})"
        return None, None, [_finding(source, SETTINGS_UNREADABLE, what)]
    return raw, resolved, []


def _entry_absent(file: Path) -> bool:
    """Whether ``file`` has no directory entry at all, which ``lstat`` proves: the file's own entry is missing, and
    the folder that would hold it is a folder, or is itself absent by the same proof. A present entry whose target
    is missing, a dangling link at the file or at a folder above it, is not absent, and nor is an entry the system
    refuses to show; only a proven absence gives the defaults (spec 009, FR-061, FR-063)."""
    try:
        os.lstat(file)
    except FileNotFoundError:
        pass
    except OSError:
        return False
    else:
        return False
    if file.parent == file:
        return True
    try:
        return stat.S_ISDIR(os.stat(file.parent).st_mode)
    except FileNotFoundError:
        return _entry_absent(file.parent)
    except OSError:
        return False


def _resolved_inside_its_folder(file: Path) -> Path | None:
    """``file`` with links resolved, or None when that lies outside the folder that holds it, links followed, as
    the containment walk of spec 011 resolves it (FR-065). A missing file resolves to itself, so it is inside."""
    try:
        resolved = Path(os.path.realpath(file))
        return resolved if resolved.is_relative_to(os.path.realpath(file.parent)) else None
    except (OSError, ValueError):
        return None


def _load_source(
    source: _Source, raw: bytes, sha256: str, schema_id: str, limit_paths: frozenset[KeyPath]
) -> tuple[dict[str, Any], list[Finding], ConfigLayer | None]:
    """The valid part of one file's bytes ``raw``, a finding for each part that isn't, and the file as a layer
    whose digest is ``sha256``."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        line = raw.count(b"\n", 0, error.start) + 1
        return {}, [_finding(source, SETTINGS_UNREADABLE, "isn't UTF-8 text", _Place(line=line))], None
    try:
        data = tomllib.loads(text)
    except (
        ValueError,
        RecursionError,
    ) as error:  # TOMLDecodeError is a ValueError, as is an overlong integer.
        # The parser's message can quote the source, so only its position is kept.
        line, column = parse_error_position(error, text)
        return {}, [_finding(source, SETTINGS_PARSE_ERROR, "isn't valid TOML", _Place(line, column))], None
    if depth_over(data, MAX_DEPTH) > MAX_DEPTH:
        # The index of key positions is quadratic in the depth of a header, which the cap on size doesn't bound.
        return (
            {},
            [_finding(source, SETTINGS_INVALID_VALUE, "can't be checked: a value is too large or too deep")],
            None,
        )
    try:
        positions = key_positions(text)
        own = schema_id == BENCHHAND_CONFIG_SCHEMA_ID
        retired = _without_retired(source, data, positions) if own else []
        retired += _without_user_table(source, data, positions) if own else []
        parsed = copy.deepcopy(data)
        pruner = _Pruner(data, schema_id)
        problems = pruner.run()
    except (ValueError, RecursionError):
        # Input tomllib holds but the checks can't, such as a 5000-digit integer or a table nested near the
        # parser's depth. The error's text can quote the value, so it is never kept.
        return (
            {},
            [_finding(source, SETTINGS_INVALID_VALUE, "can't be checked: a value is too large or too deep")],
            None,
        )
    values, reported = _layer_values(data, parsed, problems, limit_paths)
    refusals = tuple((problem.parts, _problem_finding(source, problem, positions)) for problem in reported)
    layer = ConfigLayer(
        source.file,
        source.in_project,
        source.display,
        values,
        positions,
        sha256,
        {parts: tuple(indices) for parts, indices in pruner.kept.items()},
        refusals,
    )
    found = [*retired, *(finding for _, finding in refusals)]
    return data, sorted(found, key=lambda finding: (finding.line or 0, finding.column or 0)), layer


def _without_retired(
    source: _Source, data: dict[str, Any], positions: dict[KeyPath, Position]
) -> list[Finding]:
    """Remove each key of ``RETIRED_KEYS`` that ``data`` holds in its table, and give a warning for each, at its
    line. The value is never read, and a key whose table isn't a table is left to the contract check. A table
    that holds no key after that, one that a file already had empty included, is removed too."""
    found = []
    for parts, replaced in RETIRED_KEYS.items():
        table = _value_at(data, parts[:-1])
        if not isinstance(table, dict) or parts[-1] not in table:
            continue
        del table[parts[-1]]
        at = locate(positions, parts)
        place = _Place(
            line=at.line if at else None, column=at.column if at else None, pointer=_pointer(parts)
        )
        what = f"{dotted_key(parts)} is retired, so its value is ignored: {replaced}"
        retired = _finding(source, SETTINGS_RETIRED_KEY, what, place, Severity.warning)
        found.append(
            Finding.model_validate({**retired.model_dump(exclude_none=True), "action": "remove the key"})
        )
    for name in {str(parts[0]) for parts in RETIRED_KEYS if len(parts) == 2}:
        if data.get(name) == {}:
            del data[name]  # an empty table says what a missing one does, and the contract may lack it
    return found


def _without_user_table(
    source: _Source, data: dict[str, Any], positions: dict[KeyPath, Position]
) -> list[Finding]:
    """Remove the ``user`` table of a project's file, and warn at its line: who the user is comes from the user's own
    file, so a committed file never names the approver. A user's file keeps its table."""
    if not source.in_project or "user" not in data:
        return []
    del data["user"]
    at = locate(positions, ("user",))
    place = _Place(line=at.line if at else None, column=at.column if at else None, pointer="/user")
    what = "user is ignored in a project's file: set it in the user's own benchhand.toml"
    finding = _finding(source, SETTINGS_USER_ONLY, what, place, Severity.warning)
    return [Finding.model_validate({**finding.model_dump(exclude_none=True), "action": "remove the table"})]


def _layer_values(
    data: dict[str, Any], parsed: dict[str, Any], problems: list[_Problem], limit_paths: frozenset[KeyPath]
) -> tuple[dict[str, Any], list[_Problem]]:
    """A copy of the pruned ``data`` with each registered limit's integer that broke only its minimum put back
    from ``parsed``, and the problems still to report. A float on a registered limit's path is removed from
    ``data`` first, with its own problem. A limit whose table was refused as a whole keeps its contract
    finding."""
    reported = [
        _refuse_float(data, parts) for parts in sorted(limit_paths, key=str) if _is_float_at(data, parts)
    ]
    values = copy.deepcopy(data)
    for problem in problems:
        if not _restore_limit(values, parsed, problem, limit_paths):
            reported.append(problem)
    return values, reported


def _is_float_at(data: dict[str, Any], parts: KeyPath) -> bool:
    """Whether ``data`` holds a TOML float at ``parts``. The contract's ``integer`` type takes a whole-number
    float such as ``4801.0``, but a registered limit is an integer, so the float is refused."""
    return type(_value_at(data, parts)) is float


def _refuse_float(data: dict[str, Any], parts: KeyPath) -> _Problem:
    """Remove the float at ``parts`` from ``data``, so the merge never coerces it, and say what it broke."""
    parent = _value_at(data, parts[:-1])
    if isinstance(parent, dict):
        del parent[parts[-1]]
    return _Problem(SETTINGS_INVALID_VALUE, parts, "must be an integer", "type")


def _restore_limit(
    values: dict[str, Any], parsed: dict[str, Any], problem: _Problem, limit_paths: frozenset[KeyPath]
) -> bool:
    """Put a registered limit's integer that broke only its minimum back into ``values``, and say whether it
    was put back."""
    if problem.keyword != "minimum" or problem.parts not in limit_paths:
        return False
    raw = _value_at(parsed, problem.parts)
    parent = _value_at(values, problem.parts[:-1])
    if type(raw) is not int or not isinstance(parent, dict):
        return False
    parent[problem.parts[-1]] = raw
    return True


@dataclass
class _Pruner:
    """Removes from ``data`` each value the contract refuses, until what is left passes, and says what each
    removed value broke. A problem's path keeps the array indices of the file as written, though earlier
    removals shift the items of an array in ``data``."""

    data: dict[str, Any]
    schema_id: str
    problems: list[_Problem] = field(default_factory=list)
    kept: dict[KeyPath, list[int]] = field(default_factory=dict)
    """For each array an item was removed from, by its original path: the original index of each item left."""

    def run(self) -> list[_Problem]:
        """Each pass removes at least one value, so the loop ends. A value refused only because a pass removed
        a part of it, such as a table missing a required key, is removed without a second problem."""
        while found := violations(self.schema_id, self.data):
            current = [problem for violation in found for problem in _problems(violation, self.data)]
            for problem in current:
                original = self._original(problem.parts)
                if not any(_is_within(earlier.parts, original) for earlier in self.problems):
                    self.problems.append(replace(problem, parts=original))
            # The deepest values and the last array items go first, so a removal moves no index still to remove.
            paths = sorted({problem.parts for problem in current}, key=_removal_order, reverse=True)
            removed = [self._remove(parts) for parts in paths]
            if not any(removed):
                self.data.clear()
                break
        return self.problems

    def _original(self, parts: KeyPath) -> KeyPath:
        return _original_path(self.kept, parts)

    def _remove(self, parts: KeyPath) -> bool:
        """Remove the value at ``parts``, and say whether there was one. ``()`` clears the whole document."""
        if not parts:
            removed = bool(self.data)
            self.data.clear()
            return removed
        parent = _value_at(self.data, parts[:-1])
        last = parts[-1]
        if isinstance(parent, dict) and isinstance(last, str) and last in parent:
            del parent[last]
            return True
        if isinstance(parent, list) and isinstance(last, int) and last < len(parent):
            kept = self.kept.setdefault(self._original(parts[:-1]), list(range(len(parent))))
            del kept[last]
            del parent[last]
            return True
        return False


def _original_path(kept: Mapping[KeyPath, Sequence[int]], parts: KeyPath) -> KeyPath:
    """``parts`` into the pruned document as the path the file wrote, each array index mapped back through
    ``kept``, the original index of each item left in an array an item was removed from."""
    original: KeyPath = ()
    for part in parts:
        indices = kept.get(original) if isinstance(part, int) else None
        if isinstance(part, int) and indices is not None and part < len(indices):
            original = (*original, indices[part])
        else:
            original = (*original, part)
    return original


def _problems(violation: ContractViolation, data: dict[str, Any]) -> list[_Problem]:
    parts = _key_path(violation.pointer, data)
    location, _, keyword = violation.schema_path.rpartition("/")
    owner = _value_at(data, parts)
    if location.endswith("/propertyNames"):  # The pointer is the key's own, not the table's.
        expected = "is not a valid key here: a key " + _expected(keyword, _schema_node(location))
        return [_Problem(SETTINGS_UNKNOWN_KEY, parts, expected)]
    if keyword == "additionalProperties" and isinstance(owner, dict):
        unknown = [key for key in owner if _is_additional(location, key, owner[key])]
        if unknown:
            return [_Problem(SETTINGS_UNKNOWN_KEY, (*parts, key), "is not a setting") for key in unknown]
    return [_Problem(SETTINGS_INVALID_VALUE, parts, _expected(keyword, _schema_node(location)), keyword)]


def _is_additional(location: str, key: str, value: Any) -> bool:
    """Whether the table schema at ``location`` refuses ``key`` as a key it doesn't name, by ``properties`` or
    ``patternProperties``."""
    return any(
        found.pointer == "" and found.schema_path.endswith("/additionalProperties")
        for found in violations(location, {key: value})
    )


def _schema_node(location: str) -> dict[str, Any] | None:
    if not location:
        return None
    try:
        node = schema_at(location)
    except UnknownSchemaError:
        return None
    return node if isinstance(node, dict) else None


def _expected_type(rule: object) -> str:
    kinds = rule if isinstance(rule, list) else [rule]
    return "must be " + " or ".join(_TYPE_NAMES.get(str(kind), str(kind)) for kind in kinds)


def _expected_choice(keyword: str, rule: object) -> str:
    allowed = rule if keyword == "enum" and isinstance(rule, list) else [rule]
    return "must be one of " + ", ".join(json.dumps(choice) for choice in allowed)


# The words of each keyword that needs more than its rule dropped into a sentence.
_EXPECTED: dict[str, Callable[[str, Any], str]] = {
    "type": lambda _keyword, rule: _expected_type(rule),
    "pattern": lambda _keyword, rule: f"must match {rule}",
    "enum": _expected_choice,
    "const": _expected_choice,
    "required": lambda _keyword, rule: "must set " + ", ".join(str(name) for name in rule or []),
    "oneOf": lambda _keyword, _rule: "must take one of the forms the contract allows",
    "anyOf": lambda _keyword, _rule: "must take one of the forms the contract allows",
}


def _expected(keyword: str, node: dict[str, Any] | None) -> str:
    """What the rule ``keyword`` of the schema ``node`` asks for, in words built from the schema alone."""
    rule = node.get(keyword) if node is not None else None
    if keyword in _EXPECTED:
        return _EXPECTED[keyword](keyword, rule)
    if keyword in _BOUNDS:
        return f"must be {_BOUNDS[keyword]} {rule}"
    if not keyword:
        return "must be a finite number"
    return f"must meet the contract's {keyword} rule"


def _problem_finding(source: _Source, problem: _Problem, positions: dict[KeyPath, Position]) -> Finding:
    key = dotted_key(problem.parts) or "the file"
    found = locate(positions, problem.parts)
    place = _Place(
        line=found.line if found else None,
        column=found.column if found else None,
        pointer=_pointer(problem.parts),
    )
    return _finding(source, problem.code, f"{key} {problem.expected}", place)


def _finding(
    source: _Source, code: str, what: str, place: _Place | None = None, severity: Severity = Severity.error
) -> Finding:
    place = place or _Place()
    where = source.display if place.line is None else f"{source.display} line {place.line}"
    fields: dict[str, Any] = {
        "code": code,
        "severity": severity,
        "message": f"{where}: {what}",
        "subject": source.file.name,
    }
    if source.in_project:
        fields |= {"path": source.display, "pointer": place.pointer}
    else:
        # A pointer needs a project path; a line and its column may sit beside host_path (common/finding 1.3.0).
        fields["host_path"] = source.display
    fields["line"] = place.line
    fields["column"] = place.column if place.line is not None else None
    return Finding.model_validate({name: value for name, value in fields.items() if value is not None})


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """``over`` on ``base``: a table merges key by key, any other value replaces the one below."""
    merged = dict(base)
    for key, value in over.items():
        below = merged.get(key)
        if isinstance(below, dict) and isinstance(value, dict):
            merged[key] = _merge(below, value)
        else:
            merged[key] = value
    return merged


def _key_path(pointer: str, data: Any) -> KeyPath:
    """A JSON pointer into ``data`` as a key path: a part is an array index exactly where ``data`` holds an
    array, so a table key that looks like a number stays a key."""
    path: KeyPath = ()
    node = data
    for part in _pointer_parts(pointer):
        if isinstance(node, list) and _INDEX.fullmatch(part):
            index = int(part)
            path = (*path, index)
            node = node[index] if index < len(node) else None
        else:
            path = (*path, part)
            node = node.get(part) if isinstance(node, dict) else None
    return path


def _value_at(data: Any, parts: KeyPath) -> Any:
    for part in parts:
        if isinstance(data, dict) and isinstance(part, str) and part in data:
            data = data[part]
        elif isinstance(data, list) and isinstance(part, int) and part < len(data):
            data = data[part]
        else:
            return None
    return data


def _removal_order(parts: KeyPath) -> tuple[tuple[int, int, str], ...]:
    return tuple((0, part, "") if isinstance(part, int) else (1, 0, part) for part in parts)


def _is_within(parts: KeyPath, ancestor: KeyPath) -> bool:
    return parts[: len(ancestor)] == ancestor


def _pointer_parts(pointer: str) -> list[str]:
    if not pointer:
        return []
    return [part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/")]


def _pointer(parts: KeyPath) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def dotted_key(parts: KeyPath) -> str:
    """The TOML spelling of a key path, with an array index as ``[N]``: ``providers.manifests[0].path``."""
    text = ""
    for part in parts:
        if isinstance(part, int):
            text += f"[{part}]"
            continue
        name = part if _BARE_KEY.fullmatch(part) else json.dumps(part)
        text = f"{text}.{name}" if text else name
    return text
