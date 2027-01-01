# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``benchhand.toml`` loader: defaults, the per-key merge, per-file validation and the line of each finding
(spec 009, FR-061 and FR-063; critique C9; security S3).

``BenchhandConfig`` 0.1.0 had no tables, so most cases load the closed ``provider/settings`` contract as the root
instead: it has defaults (``hook_timeout_s``), a table (``timeouts``) and an array (``manifests``). The
``providers`` table itself, and its authority rule, are in ``test_config_providers``."""

from __future__ import annotations

import errno
import hashlib
import os
import subprocess
import sys
import tomllib
import typing
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.provider.settings_schema import (
    PinnedManifest,
    ProviderSettings,
)
from benchhand_core.config import (
    BENCHHAND_CONFIG_SCHEMA_ID,
    REGISTRY,
    SETTINGS_INVALID_VALUE,
    SETTINGS_OUTSIDE_ROOTS,
    SETTINGS_PARSE_ERROR,
    SETTINGS_UNKNOWN_KEY,
    SETTINGS_UNREADABLE,
    ConfigPaths,
    ConfigRead,
    LimitSource,
    LimitValue,
    LoadedConfig,
    load_config,
    resolve_limits,
)
from benchhand_core.config import load as config_load
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.inside import PathOutsideRootError, inside
from pydantic import BaseModel

SETTINGS_ID = "https://benchhand.dev/contracts/provider/settings.schema.json"
SECRET = "sk-live-4f9c2a7e1b8d3f60"  # gitleaks:allow (a seeded fake secret the findings must never copy)


def _paths(tmp_path: Path, user: str | None = None, project: str | None = None) -> ConfigPaths:
    home = tmp_path / "home"
    user_file = home / ".config" / "benchhand" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        if text is not None:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
    return ConfigPaths(user_file=user_file, project_file=project_file, home=home)


def _load(paths: ConfigPaths) -> LoadedConfig[ProviderSettings]:
    return load_config(paths, schema_id=SETTINGS_ID, model=ProviderSettings)


def _only(findings: tuple[Finding, ...]) -> Finding:
    assert len(findings) == 1, findings
    return findings[0]


def test_no_files_gives_every_default(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    assert load_config(paths) == LoadedConfig(config=BenchhandConfig(), findings=())
    loaded = _load(paths)
    assert loaded.findings == ()
    assert (loaded.config.hook_timeout_s, loaded.config.long_hook_timeout_s) == (300, 3600)
    assert loaded.config.timeouts is None


def test_the_audit_retention_is_30_days_with_no_audit_table(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path))

    assert loaded.config.audit is None
    assert resolve_limits(loaded.layers).values["audit.retention_days"] == LimitValue(
        "audit.retention_days", 30, LimitSource.default
    )


def test_the_audit_retention_comes_from_the_audit_table_when_the_file_has_one(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, project="[audit]\nretention_days = 7\n"))

    assert loaded.findings == ()
    assert loaded.config.audit is not None
    assert loaded.config.audit.retention_days == 7
    assert resolve_limits(loaded.layers).values["audit.retention_days"] == LimitValue(
        "audit.retention_days", 7, LimitSource.project, "benchhand.toml"
    )


def test_outside_a_project_only_the_user_file_counts(tmp_path: Path) -> None:
    paths = _paths(tmp_path, user="hook_timeout_s = 600\n")

    loaded = _load(ConfigPaths(user_file=paths.user_file, project_file=None))

    assert loaded.findings == ()
    assert loaded.config.hook_timeout_s == 600


def test_the_project_file_overrides_the_user_file_per_key(tmp_path: Path) -> None:
    user = 'hook_timeout_s = 600\nlong_hook_timeout_s = 7200\n[timeouts]\n"solver/solve" = 100\n"collision/sweep" = 50\n'
    project = 'hook_timeout_s = 900\n[timeouts]\n"solver/solve" = 200\n'

    loaded = _load(_paths(tmp_path, user=user, project=project))

    assert loaded.findings == ()
    assert loaded.config.hook_timeout_s == 900
    assert loaded.config.long_hook_timeout_s == 7200
    assert loaded.config.timeouts is not None
    assert dict(loaded.config.timeouts) == {
        "solver/solve": 200,
        "collision/sweep": 50,
    }


def test_an_invalid_user_value_masked_by_the_project_still_gives_its_finding(tmp_path: Path) -> None:
    user = 'long_hook_timeout_s = 7200\nhook_timeout_s = "ten minutes"\n'
    project = "hook_timeout_s = 900\n"

    loaded = _load(_paths(tmp_path, user=user, project=project))

    assert loaded.config.hook_timeout_s == 900
    assert loaded.config.long_hook_timeout_s == 7200, "the rest of the user's file still counts"
    finding = _only(loaded.findings)
    assert finding.code == SETTINGS_INVALID_VALUE
    assert finding.host_path == "~/.config/benchhand/benchhand.toml"
    assert finding.path is None
    # The user's file carries its line and column beside host_path, and no pointer, which needs a project path.
    assert (finding.line, finding.column, finding.pointer) == (2, 1, None)
    assert finding.message == "~/.config/benchhand/benchhand.toml line 2: hook_timeout_s must be an integer"


def test_an_invalid_value_falls_back_to_the_layer_below(tmp_path: Path) -> None:
    loaded = _load(_paths(tmp_path, user="hook_timeout_s = 600\n", project="hook_timeout_s = 0\n"))

    assert loaded.config.hook_timeout_s == 600
    finding = _only(loaded.findings)
    assert (finding.code, finding.path, finding.line, finding.pointer) == (
        SETTINGS_INVALID_VALUE,
        "benchhand.toml",
        1,
        "/hook_timeout_s",
    )
    assert finding.message == "benchhand.toml line 1: hook_timeout_s must be at least 1"


def test_a_toml_syntax_error_gives_the_file_and_the_line(tmp_path: Path) -> None:
    user = "hook_timeout_s = 600\n\nlong_hook_timeout_s = = 3\n"
    project = '[timeouts]\n"solver/solve" = 200\nhook_timeout_s 5\n'

    loaded = _load(_paths(tmp_path, user=user, project=project))

    assert loaded.config.hook_timeout_s == 300, "a file that doesn't parse adds nothing"
    user_finding, project_finding = loaded.findings
    assert user_finding.code == SETTINGS_PARSE_ERROR
    assert user_finding.host_path == "~/.config/benchhand/benchhand.toml"
    assert (user_finding.line, user_finding.pointer) == (3, None)
    assert user_finding.message.startswith("~/.config/benchhand/benchhand.toml line 3: ")
    assert project_finding.code == SETTINGS_PARSE_ERROR
    assert (project_finding.path, project_finding.line) == ("benchhand.toml", 3)
    assert project_finding.column is not None


def test_an_unknown_key_gives_the_line_of_that_key(tmp_path: Path) -> None:
    project = "# deadlines\nhook_timeout_s = 600\n\nhook_deadline_s = 900\n"

    loaded = _load(_paths(tmp_path, project=project))

    finding = _only(loaded.findings)
    assert (finding.code, finding.line, finding.pointer) == (SETTINGS_UNKNOWN_KEY, 4, "/hook_deadline_s")
    assert "hook_deadline_s" in finding.message
    assert loaded.config.hook_timeout_s == 600


def test_an_unknown_table_of_benchhand_config_gives_its_header_line(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, project='\n\n[jobz]\nretention_days = 3\n"dotted.key" = 1\n'))

    finding = _only(loaded.findings)
    assert (finding.code, finding.path, finding.line) == (SETTINGS_UNKNOWN_KEY, "benchhand.toml", 3)
    assert loaded.config == BenchhandConfig()


@pytest.mark.parametrize("layer", ["project", "user"])
def test_a_compile_tool_named_in_the_cel_table_is_an_unknown_table(tmp_path: Path, layer: str) -> None:
    """``benchhand.toml`` holds no cel table, so no file, a cloned project's above all, can point the pipeline at
    a program of its choosing. The table is refused as an error, and the loaded config has no place to hold it."""
    marker = "celcheck-planted-by-the-file"
    text = f'[cel]\ncelcheck_path = "/opt/{marker}"\n'

    loaded = load_config(_paths(tmp_path, **{layer: text}))

    finding = _only(loaded.findings)
    assert (finding.code, finding.severity) == (SETTINGS_UNKNOWN_KEY, Severity.error)
    if layer == "project":
        assert (finding.line, finding.pointer) == (1, "/cel")
    else:
        assert "line 1" in finding.message
    assert marker not in finding.message and "/opt" not in finding.message
    assert str(tmp_path) not in finding.model_dump_json()
    assert "cel" not in BenchhandConfig.model_fields
    assert loaded.config == BenchhandConfig()


# The tables of a v8 project's benchhand.toml (design-v8.3 §§1, 2) that hold text, by kind. A path is a file or glob
# relative to the project; an id is a fixed token; display text is shown in the report and never opened, run or
# fetched. No field holds a command or a URL that benchhand acts on. ("machines", "*") is each value of the keyed map.
PATH_FIELDS = {("build", "inputs"), ("source", "extra"), ("source", "no_redistribute")}
ID_FIELDS = {
    ("flow", "stage"),
    ("project", "id"),
    ("project", "units"),
    ("build", "kernel"),
    ("git", "branch"),
    ("git", "tag_prefix"),
    ("machines", "*"),
}
DISPLAY_FIELDS = {("project", "title"), ("project", "maker"), ("project", "contact"), ("project", "licensor")}
APPROVER_FIELDS = {("user", "name")}
"""The approver's name, recorded in an approval and never opened, run or fetched; unlike display text it is nonblank."""
DRAWING_FIELDS = {
    ("drawing", "definition"),
    ("drawing", "projection"),
    ("drawing", "standards"),
    ("drawing", "default_sheet"),
    ("drawing", "tolerance_policies"),
    ("drawing", "general_tolerance_policy"),
}
"""The part-sheet defaults: enums, policy ids, sheet sizes and scales, and the standards' and policies' names a sheet
prints. None is opened, run or fetched."""
MINIMAL_TABLES: dict[str, dict[str, Any]] = {
    "drawing": {
        "definition": "model_and_drawing",
        "projection": "first_angle",
        "standards": {"dimensioning": "ISO 129-1"},
        "default_sheet": {"sizes": ["A3"]},
        "tolerance_policies": {
            "general": {
                "kind": "standard",
                "standard": "ISO 2768-1:1989",
                "class": "m",
                "applies_to": ["fdm"],
            }
        },
        "general_tolerance_policy": "general",
    },
}
"""A valid table for each closed table that has required keys, which the unknown-key test adds its key to."""
CLOSED_TABLES = sorted(
    name
    for name, field in BenchhandConfig.model_fields.items()
    if any(isinstance(arg, type) and issubclass(arg, BaseModel) for arg in typing.get_args(field.annotation))
)


def _text_fields(name: str, annotation: object) -> set[tuple[str, str]]:
    """The fields of one top-level table that hold something other than an integer: each field of a table model,
    or ``*`` for the values of a keyed map such as [machines]."""
    for arg in typing.get_args(annotation):
        if isinstance(arg, type) and issubclass(arg, BaseModel):
            return {(name, key) for key, inner in arg.model_fields.items() if inner.annotation is not int}
        if typing.get_origin(arg) is dict:
            return {(name, "*")}
    raise AssertionError(f"[{name}] is neither a table nor a keyed map")


def test_a_composed_table_brings_no_path_command_or_url_into_benchhand_toml() -> None:
    """Every table but ``providers`` holds integer limits, ids, display text, or, in ``[build.inputs]`` and
    ``[source]`` alone, paths inside the project, and ``[drawing]``'s part-sheet defaults. ``providers.manifests`` is
    a location, which a project's file can't start without the user's file (FR-061, ``without_project_manifests``).
    A field of another kind fails here until it is classified."""
    text_fields: set[tuple[str, str]] = set()
    for name, field in BenchhandConfig.model_fields.items():
        if name != "providers":
            text_fields |= _text_fields(name, field.annotation)

    assert text_fields == PATH_FIELDS | ID_FIELDS | DISPLAY_FIELDS | APPROVER_FIELDS | DRAWING_FIELDS


def _instance(field: tuple[str, str], value: str) -> tuple[dict[str, Any], str]:
    """A benchhand.toml document that sets ``field`` to ``value``, and the pointer of the value in it."""
    table, key = field
    if field in {("source", "extra"), ("source", "no_redistribute")}:
        return {table: {key: [value]}}, f"/{table}/{key}/0"
    if field == ("build", "inputs"):
        return {table: {key: {"font": value}}}, f"/{table}/{key}/font"
    if key == "*":
        return {table: {"fdm": value}}, f"/{table}/fdm"
    return {table: {key: value}}, f"/{table}/{key}"


def _pointers(instance: dict[str, Any]) -> list[str]:
    return [violation.pointer for violation in violations(BENCHHAND_CONFIG_SCHEMA_ID, instance)]


@pytest.mark.parametrize("table", CLOSED_TABLES)
def test_each_table_of_benchhand_toml_refuses_an_unknown_key(table: str) -> None:
    assert _pointers({table: MINIMAL_TABLES.get(table, {})}) == []
    assert _pointers({table: {**MINIMAL_TABLES.get(table, {}), "run_on_load": "sh -c 'touch x'"}}) == [
        f"/{table}"
    ]


@pytest.mark.parametrize("value", ["https://example.com/about", "sh -c 'touch x'", "Ada <ada@example.com>"])
@pytest.mark.parametrize("field", sorted(APPROVER_FIELDS), ids="-".join)
def test_the_approver_s_name_in_benchhand_toml_is_any_nonblank_text(
    field: tuple[str, str], value: str
) -> None:
    instance, _ = _instance(field, value)

    assert _pointers(instance) == []


@pytest.mark.parametrize("field", sorted(APPROVER_FIELDS), ids="-".join)
def test_the_approver_s_name_in_benchhand_toml_can_t_be_blank(field: tuple[str, str]) -> None:
    blank, pointer = _instance(field, " ")

    assert _pointers(blank) == [pointer]


@pytest.mark.parametrize("value", ["sh -c 'touch x'", "https://example.com/x", "$(touch x)"])
@pytest.mark.parametrize("field", sorted(ID_FIELDS), ids="-".join)
def test_an_id_in_benchhand_toml_can_t_hold_a_command_or_a_url(field: tuple[str, str], value: str) -> None:
    instance, pointer = _instance(field, value)

    assert _pointers(instance) == [pointer]


@pytest.mark.parametrize(
    "value", ["", "https://example.com/about", "sh -c 'touch x'", "Ada <ada@example.com>"]
)
@pytest.mark.parametrize("field", sorted(DISPLAY_FIELDS), ids="-".join)
def test_display_text_in_benchhand_toml_is_any_text(field: tuple[str, str], value: str) -> None:
    """Display text is shown in the report and never opened, run or fetched, so it isn't restricted."""
    instance, _ = _instance(field, value)

    assert _pointers(instance) == []


@pytest.mark.parametrize(
    "value",
    [
        "/etc/passwd",
        "../outside.ttf",
        "assets/../../outside.ttf",
        "./font.ttf",
        "https://example.com/f.ttf",
        "C:\\f.ttf",
    ],
)
@pytest.mark.parametrize("field", sorted(PATH_FIELDS), ids="-".join)
def test_a_path_in_benchhand_toml_can_t_be_absolute_a_url_or_leave_the_project(
    field: tuple[str, str], value: str
) -> None:
    instance, pointer = _instance(field, value)

    assert _pointers(instance) == [pointer]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (field, value)
        for field in sorted(PATH_FIELDS)
        for value in ["assets/fonts/base-engraving.ttf", "jigs/**", "lib/x.py", ".hidden/a"]
        if not (field == ("build", "inputs") and "*" in value)  # an input is one file, never a glob
    ],
)
def test_a_path_the_contract_accepts_is_inside_the_project(
    tmp_path: Path, field: tuple[str, str], value: str
) -> None:
    instance, _ = _instance(field, value)

    assert _pointers(instance) == []
    inside(tmp_path, value)


@pytest.mark.parametrize("field", sorted(PATH_FIELDS), ids="-".join)
def test_a_path_through_a_link_that_leads_out_is_refused_where_the_file_is_used(
    tmp_path: Path, field: tuple[str, str]
) -> None:
    """The schema reads a path's text only, so ``shared/font.ttf`` passes it; resolving it below the project,
    as every reader of a project file does (``inside``), refuses the link that leads out."""
    project, outside = tmp_path / "project", tmp_path / "outside"
    project.mkdir()
    outside.mkdir()
    (outside / "font.ttf").write_bytes(b"font")
    (project / "shared").symlink_to(outside, target_is_directory=True)
    instance, _ = _instance(field, "shared/font.ttf")

    assert _pointers(instance) == []
    with pytest.raises(PathOutsideRootError) as refused:
        inside(project, "shared/font.ttf")
    assert refused.value.relative == "shared/font.ttf"


@pytest.mark.parametrize("field", sorted(PATH_FIELDS), ids="-".join)
def test_the_loader_drops_a_path_that_leaves_the_project_and_keeps_the_rest(
    tmp_path: Path, field: tuple[str, str]
) -> None:
    table, key = field
    if field == ("build", "inputs"):
        project, pointer = (
            '[build.inputs]\nfont = "../outside.ttf"\nlogo = "assets/logo.svg"\n',
            "/build/inputs/font",
        )
        kept: object = {"logo": "assets/logo.svg"}
    else:
        project, pointer = f'[{table}]\n{key} = ["../outside/**", "jigs/**"]\n', f"/{table}/{key}/0"
        kept = ["jigs/**"]

    loaded = load_config(_paths(tmp_path, project=project))

    finding = _only(loaded.findings)
    assert (finding.code, finding.line, finding.pointer) == (SETTINGS_INVALID_VALUE, 2, pointer)
    assert getattr(getattr(loaded.config, table), key) == kept


def test_a_value_in_an_array_of_tables_gives_the_line_of_its_element(tmp_path: Path) -> None:
    project = (
        '[[manifests]]\npath = "a/benchhand-provider.toml"\nsha256 = "' + "0" * 64 + '"\n\n'
        '[[manifests]]\npath = "b/benchhand-provider.toml"\nsha256 = "short"\n'
    )

    loaded = _load(_paths(tmp_path, project=project))

    finding = _only(loaded.findings)
    assert (finding.code, finding.line, finding.pointer) == (SETTINGS_INVALID_VALUE, 7, "/manifests/1/sha256")
    assert loaded.config.manifests is not None and len(loaded.config.manifests) == 1


def test_two_bad_array_items_are_both_removed_and_the_good_one_kept(tmp_path: Path) -> None:
    good = '[[manifests]]\npath = "b/benchhand-provider.toml"\nsha256 = "' + "0" * 64 + '"\n'
    project = "[[manifests]]\npath = 1\n" + good + "[[manifests]]\npath = 2\n"

    loaded = _load(_paths(tmp_path, project=project))

    assert [(finding.line, finding.pointer) for finding in loaded.findings] == [
        (2, "/manifests/0/path"),
        (7, "/manifests/2/path"),
    ]
    assert loaded.config.manifests is not None
    (kept,) = loaded.config.manifests
    assert isinstance(kept, PinnedManifest)
    assert kept.path == "b/benchhand-provider.toml"


def test_a_multi_line_string_is_not_read_as_keys(tmp_path: Path) -> None:
    project = 'manifests = ["""\nhook_timeout_s = 1\n"""]\nhook_timeout_s = 0\n'

    finding = _only(_load(_paths(tmp_path, project=project)).findings)

    assert (finding.code, finding.line, finding.column) == (SETTINGS_INVALID_VALUE, 4, 1)


def test_a_comment_that_holds_quotes_opens_no_string(tmp_path: Path) -> None:
    project = 'hook_timeout_s = 600 # """\nhook_deadline_s = 1\n'

    finding = _only(_load(_paths(tmp_path, project=project)).findings)

    assert (finding.code, finding.line, finding.column) == (SETTINGS_UNKNOWN_KEY, 2, 1)


def test_an_inline_table_on_its_own_line_of_an_array_gives_its_own_line(tmp_path: Path) -> None:
    project = (
        "manifests = [\n"
        '  { path = "a/benchhand-provider.toml", sha256 = "' + "0" * 64 + '" },\n'
        '  { path = "b/benchhand-provider.toml", sha256 = "short" },\n'
        "]\n"
    )

    finding = _only(_load(_paths(tmp_path, project=project)).findings)

    assert (finding.line, finding.column, finding.pointer) == (3, 41, "/manifests/1/sha256")


def test_a_seeded_secret_in_a_bad_key_never_appears_in_a_finding(tmp_path: Path) -> None:
    user = f'api_token = "{SECRET}"\nhook_timeout_s = "{SECRET}"\n[timeouts]\n"solver/solve" = "{SECRET}"\n'
    project = f'hook_timeout_s = 600\ntoken = "{SECRET}" "{SECRET}"\n'

    loaded = _load(_paths(tmp_path, user=user, project=project))

    assert {finding.code for finding in loaded.findings} == {
        SETTINGS_UNKNOWN_KEY,
        SETTINGS_INVALID_VALUE,
        SETTINGS_PARSE_ERROR,
    }
    assert len(loaded.findings) == 4
    for finding in loaded.findings:
        assert SECRET not in finding.model_dump_json()
        assert SECRET[:6] not in finding.model_dump_json()


def test_a_file_that_is_not_utf8_gives_its_line(tmp_path: Path) -> None:
    paths = _paths(tmp_path, project="")
    assert paths.project_file is not None
    paths.project_file.write_bytes(b"hook_timeout_s = 600\nname = '\xff'\n")

    finding = _only(_load(paths).findings)

    assert (finding.code, finding.line) == (SETTINGS_UNREADABLE, 2)


def test_a_file_that_cannot_be_read_gives_a_finding(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert paths.user_file is not None
    paths.user_file.mkdir(parents=True)

    finding = _only(_load(paths).findings)

    assert finding.code == SETTINGS_UNREADABLE
    assert finding.host_path == "~/.config/benchhand/benchhand.toml"
    assert finding.message == "~/.config/benchhand/benchhand.toml: isn't a regular file"


def test_an_unreadable_file_finding_names_the_errno_never_the_os_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path, project="hook_timeout_s = 600\n")
    os_text = f"Permission denied: {tmp_path}/secret"

    real_open = os.open

    def refuse(path: Path, *given: typing.Any, **named: typing.Any) -> int:
        if Path(path).name != "benchhand.toml":
            return real_open(path, *given, **named)
        raise PermissionError(errno.EACCES, os_text)

    monkeypatch.setattr(os, "open", refuse)
    finding = _only(_load(ConfigPaths(user_file=None, project_file=paths.project_file)).findings)

    assert (finding.code, finding.message) == (SETTINGS_UNREADABLE, "benchhand.toml: can't be read (EACCES)")
    assert "Permission denied" not in finding.model_dump_json()
    assert str(tmp_path) not in finding.model_dump_json()


FIFO_LOAD = """
import sys
from pathlib import Path
from benchhand_core.config import ConfigPaths, load_config

loaded = load_config(ConfigPaths(user_file=None, project_file=Path(sys.argv[1])))
print([finding.code for finding in loaded.findings], len(loaded.unusable))
"""


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_fifo_for_a_config_file_is_unreadable_without_blocking(tmp_path: Path) -> None:
    fifo = tmp_path / "benchhand.toml"
    os.mkfifo(fifo)

    # A blocking read waits for a writer forever; the timeout fails the test instead of hanging it.
    done = subprocess.run(
        [sys.executable, "-c", FIFO_LOAD, str(fifo)], capture_output=True, text=True, timeout=10, check=True
    )

    assert done.stdout.strip() == f"['{SETTINGS_UNREADABLE}'] 1"


def test_a_config_file_over_the_text_cap_is_unreadable(tmp_path: Path) -> None:
    paths = _paths(tmp_path, project="")
    assert paths.project_file is not None
    paths.project_file.write_bytes(b"#" * (MAX_TEXT_BYTES + 1))

    loaded = _load(paths)

    assert [finding.code for finding in loaded.findings] == [SETTINGS_UNREADABLE]
    assert loaded.reads == ()


def test_a_user_file_outside_home_never_shows_its_full_path(tmp_path: Path) -> None:
    user_file = tmp_path / "elsewhere" / "benchhand.toml"
    user_file.parent.mkdir()
    user_file.write_text("hook_timeout_s = true\n", encoding="utf-8")

    for home in (tmp_path / "home", None):
        finding = _only(_load(ConfigPaths(user_file=user_file, project_file=None, home=home)).findings)

        assert finding.host_path == "<user-config>/benchhand.toml"
        assert finding.message == "<user-config>/benchhand.toml line 1: hook_timeout_s must be an integer"
        assert str(tmp_path) not in finding.model_dump_json()


def test_a_key_that_looks_like_a_number_is_a_key(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, project='"\u00b2" = 1\n"7" = 2\n'))

    assert [(finding.code, finding.pointer, finding.line) for finding in loaded.findings] == [
        (SETTINGS_UNKNOWN_KEY, "/\u00b2", 1),
        (SETTINGS_UNKNOWN_KEY, "/7", 2),
    ]
    assert loaded.config == BenchhandConfig()


def test_an_integer_too_long_to_read_is_a_parse_error(tmp_path: Path) -> None:
    loaded = _load(_paths(tmp_path, project="hook_timeout_s = " + "1" * 5000 + "\n"))

    finding = _only(loaded.findings)
    assert (finding.code, finding.path, finding.message) == (
        SETTINGS_PARSE_ERROR,
        "benchhand.toml",
        "benchhand.toml: isn't valid TOML",
    )
    assert loaded.config.hook_timeout_s == 300


def test_input_nested_too_deep_is_a_parse_error(tmp_path: Path) -> None:
    user = "manifests = " + "[" * 5000 + "]" * 5000 + "\n"

    finding = _only(_load(_paths(tmp_path, user=user)).findings)

    assert finding.code == SETTINGS_PARSE_ERROR
    assert finding.message == "~/.config/benchhand/benchhand.toml: isn't valid TOML"


def test_a_quoted_key_that_mimics_a_position_does_not_set_the_line(tmp_path: Path) -> None:
    project = '\n["(at line 0, column 0)"]\n["(at line 0, column 0)"]\n'

    finding = _only(load_config(_paths(tmp_path, project=project)).findings)

    assert (finding.code, finding.line, finding.column) == (SETTINGS_PARSE_ERROR, 3, 25)
    assert "(at line" not in finding.message


def test_a_parse_error_at_the_end_of_the_document_is_on_the_last_line(tmp_path: Path) -> None:
    project = "hook_timeout_s = 600\n\nlong_hook_timeout_s ="

    finding = _only(_load(_paths(tmp_path, project=project)).findings)

    assert (finding.code, finding.line, finding.column) == (SETTINGS_PARSE_ERROR, 3, 22)


def test_a_line_separator_in_a_comment_starts_no_line(tmp_path: Path) -> None:
    project = "hook_timeout_s = 600 # a\u2028b\r\nlong_hook_timeout_s ="

    finding = _only(_load(_paths(tmp_path, project=project)).findings)

    assert (finding.code, finding.line, finding.column) == (SETTINGS_PARSE_ERROR, 2, 22)


def _dotted_header(depth: int) -> str:
    return "[" + ".".join(["a"] * depth) + "]\n"


def _deepest_header_tomllib_reads() -> int:
    low, high = 1, 5000
    while low < high:
        middle = (low + high + 1) // 2
        try:
            tomllib.loads(_dotted_header(middle))
            low = middle
        except RecursionError:
            high = middle - 1
    return low


def test_a_header_tomllib_reads_but_too_deep_to_check_gives_one_finding(tmp_path: Path) -> None:
    # A few frames under the parser's own limit, so tomllib reads it inside load_config and the checks can't.
    depth = _deepest_header_tomllib_reads() - 5

    loaded = load_config(_paths(tmp_path, project=_dotted_header(depth)))

    finding = _only(loaded.findings)
    assert (finding.code, finding.path, finding.line) == (SETTINGS_INVALID_VALUE, "benchhand.toml", None)
    assert finding.message == "benchhand.toml: can't be checked: a value is too large or too deep"
    # The file gave no layer and may have set the selection, so the merged config selects none (PR #213 r1, P1).
    assert loaded.config == BenchhandConfig.model_validate({"providers": {"select": []}})


def test_a_document_nested_past_64_levels_is_refused_before_its_keys_are_indexed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index of key positions is quadratic in the depth of a header, so a document past the cap of
    ``MAX_DEPTH`` levels never reaches it, as a project file doesn't."""

    def refused(_: str) -> dict[Any, Any]:
        raise AssertionError("the key positions were indexed")

    monkeypatch.setattr(config_load, "key_positions", refused)

    loaded = load_config(_paths(tmp_path, project=_dotted_header(65)))

    finding = _only(loaded.findings)
    assert (finding.code, finding.path) == (SETTINGS_INVALID_VALUE, "benchhand.toml")
    assert finding.message == "benchhand.toml: can't be checked: a value is too large or too deep"


def test_an_integer_too_long_to_check_gives_one_finding(tmp_path: Path) -> None:
    loaded = _load(_paths(tmp_path, project="hook_timeout_s = 600\nmanifests = 0x" + "f" * 5000 + "\n"))

    finding = _only(loaded.findings)
    assert finding.code == SETTINGS_INVALID_VALUE
    assert "f" * 20 not in finding.model_dump_json()
    assert loaded.config.hook_timeout_s == 300, "a file the checks can't hold adds nothing"


def test_one_bad_key_of_a_map_drops_only_that_key(tmp_path: Path) -> None:
    user = '[timeouts]\n"solver/solve" = 100\n"collision/sweep" = 50\n'
    project = '[timeouts]\n"solver/solve" = 200\n"typo" = 1\n'

    loaded = _load(_paths(tmp_path, user=user, project=project))

    assert loaded.config.timeouts is not None
    assert dict(loaded.config.timeouts) == {"solver/solve": 200, "collision/sweep": 50}
    finding = _only(loaded.findings)
    assert (finding.code, finding.line, finding.column, finding.pointer) == (
        SETTINGS_UNKNOWN_KEY,
        3,
        1,
        "/timeouts/typo",
    )
    assert finding.message.startswith(
        "benchhand.toml line 3: timeouts.typo is not a valid key here: a key must match "
    )


def test_items_removed_in_separate_passes_keep_their_original_indices(tmp_path: Path) -> None:
    project = 'manifests = [nan, nan, "ok.toml"]\n'

    loaded = _load(_paths(tmp_path, project=project))

    assert [(finding.pointer, finding.line, finding.column) for finding in loaded.findings] == [
        ("/manifests/0", 1, 14),
        ("/manifests/1", 1, 19),
    ]
    assert loaded.config.manifests == ["ok.toml"]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


UNUSABLE_PROJECT_FILES = {
    "not TOML": b"[nope\n",
    "not UTF-8": b"hook_timeout_s = 600\n\xff\n",
    "too large to check": b"hook_timeout_s = 600\nmanifests = 0x" + b"f" * 5000 + b"\n",
}


@pytest.mark.parametrize("project", UNUSABLE_PROJECT_FILES.values(), ids=UNUSABLE_PROJECT_FILES.keys())
def test_each_file_read_keeps_the_digest_of_its_bytes_whether_or_not_it_could_be_used(
    tmp_path: Path, project: bytes
) -> None:
    """FR-058: a file the loader read but could not use is still a file it read, so the edge can report it."""
    user = b"hook_timeout_s = 600\n"
    paths = _paths(tmp_path, user=user.decode())
    assert paths.project_file is not None and paths.user_file is not None
    paths.project_file.parent.mkdir(parents=True)
    paths.project_file.write_bytes(project)

    loaded = _load(paths)

    assert [(layer.file, layer.sha256) for layer in loaded.layers] == [(paths.user_file, _sha256(user))]
    assert loaded.reads == (
        ConfigRead(paths.user_file, False, _sha256(user), paths.user_file.resolve()),
        ConfigRead(paths.project_file, True, _sha256(project), paths.project_file.resolve()),
    )


def test_a_missing_file_is_not_read(tmp_path: Path) -> None:
    project = b"hook_timeout_s = 600\n"
    paths = _paths(tmp_path, project=project.decode())
    assert paths.project_file is not None

    loaded = _load(paths)

    assert loaded.reads == (
        ConfigRead(paths.project_file, True, _sha256(project), paths.project_file.resolve()),
    )
    assert [layer.sha256 for layer in loaded.layers] == [_sha256(project)]


OUTSIDE_WORDING = {
    "user": ("~/.config/benchhand/benchhand.toml", "~/.config/benchhand"),
    "project": ("benchhand.toml", "the project folder"),
}


@pytest.mark.parametrize("which", ["user", "project"])
def test_a_dangling_config_link_out_of_its_folder_is_refused_before_it_is_read(
    tmp_path: Path, which: str
) -> None:
    """Review round 2, P1-2, fail closed: the loader refuses the file as it refuses an unreadable one, with one
    finding and no read or layer, so its settings take their defaults with that finding, never silently. A
    dangling link is refused too, never taken for a missing file."""
    paths = _paths(tmp_path, user="long_hook_timeout_s = 7200\n" if which == "project" else None)
    file = paths.user_file if which == "user" else paths.project_file
    assert file is not None
    file.parent.mkdir(parents=True, exist_ok=True)
    file.symlink_to(tmp_path / "dotfiles" / "benchhand.toml")

    loaded = _load(paths)

    display, root = OUTSIDE_WORDING[which]
    finding = _only(loaded.findings)
    assert (finding.code, finding.message) == (
        SETTINGS_OUTSIDE_ROOTS,
        f"{display}: leads outside {root}, so it isn't read",
    )
    assert finding.action == f"replace the link with the file, or move it inside {root}"
    assert "dotfiles" not in finding.model_dump_json()
    assert loaded.config.hook_timeout_s == 300
    assert [read.in_project for read in loaded.reads] == ([False] if which == "project" else [])
    assert [layer.in_project for layer in loaded.layers] == ([False] if which == "project" else [])


def test_a_config_link_inside_its_folder_is_read(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert paths.user_file is not None
    shared = paths.user_file.parent / "shared" / "settings.toml"
    shared.parent.mkdir(parents=True)
    shared.write_text("hook_timeout_s = 600\n", encoding="utf-8")
    paths.user_file.symlink_to(shared)

    loaded = _load(paths)

    assert loaded.findings == ()
    assert loaded.config.hook_timeout_s == 600
    assert loaded.reads == (
        ConfigRead(paths.user_file, False, _sha256(b"hook_timeout_s = 600\n"), paths.user_file.resolve()),
    )


# --- PR #184 round 4: only an entry lstat proves absent is a missing file ---------------------------------------


def test_a_dangling_link_as_the_user_folder_is_unreadable_never_a_missing_file(tmp_path: Path) -> None:
    """PR #184 review r4, P1, fail closed (spec 009, FR-061, FR-063): a dangling link whose target would lie inside
    the folder that holds it passes the containment check, then its open finds no file. That is no missing file:
    the entry is there, so the loader refuses it with settings.unreadable and the errno's name, naming the file by
    its display label alone, and never quotes the link's target. The user's configuration folder is the dangling
    link, so the file's own entry can't be found and the folder's link is what is there."""
    paths = _paths(tmp_path)
    assert paths.user_file is not None
    paths.user_file.parent.parent.mkdir(parents=True, exist_ok=True)
    paths.user_file.parent.symlink_to("gone-folder", target_is_directory=True)

    loaded = _load(paths)

    finding = _only(loaded.findings)
    assert (finding.code, finding.message) == (
        SETTINGS_UNREADABLE,
        f"{OUTSIDE_WORDING['user'][0]}: can't be read (ENOENT)",
    )
    assert "gone-" not in finding.model_dump_json()
    assert str(tmp_path) not in finding.model_dump_json()
    assert loaded.reads == ()


def test_a_file_whose_folders_are_missing_is_a_missing_file_with_no_finding(tmp_path: Path) -> None:
    """The proof of absence walks up: neither the user's configuration folder nor the project folder exists, so
    each file's entry is proven absent, and both give the defaults with no finding."""
    paths = _paths(tmp_path)
    assert paths.user_file is not None and paths.project_file is not None
    assert not paths.user_file.parent.parent.exists() and not paths.project_file.parent.exists()

    loaded = _load(paths)

    assert loaded.findings == () and loaded.reads == ()
    assert loaded.config.hook_timeout_s == 300


def test_no_jobs_table_gives_spec_004s_default_retention(tmp_path: Path) -> None:
    loaded = load_config(
        _paths(tmp_path, project="[assembly]\nmax_depth = 8\n"), limit_paths=REGISTRY.key_paths()
    )

    assert loaded.findings == ()
    assert loaded.config.jobs is None
    assert resolve_limits(loaded.layers).values["jobs.journal_retention_days"].value == 30


def test_a_jobs_table_sets_the_retention_and_leaves_spec_004s_other_defaults(tmp_path: Path) -> None:
    loaded = load_config(
        _paths(tmp_path, project="[jobs]\njournal_retention_days = 14\n"), limit_paths=REGISTRY.key_paths()
    )

    assert loaded.findings == ()
    assert loaded.config.jobs is not None
    assert (loaded.config.jobs.journal_retention_days, loaded.config.jobs.max_running_jobs) == (14, 8)
    assert resolve_limits(loaded.layers).values["jobs.journal_retention_days"].value == 14
