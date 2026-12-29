# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand/flags.py and benchhand/flag_provider.py over flags.yaml: the shipped file turns every flag off but
kernel-tools, which ships on so an installed server lists ``model.build``, the provider reads a turned-on flag, and every way the file can fail to serve a flag gives the caller's
default with an error code."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml
from benchhand import flags
from benchhand.flag_provider import FlagsFileProvider
from openfeature.exception import ErrorCode
from openfeature.flag_evaluation import Reason

KEY = flags.JOBS_START.key
SHIPPED_ON = {"kernel-tools"}
"""The flags the shipped flags.yaml turns on; every other one ships off. ``kernel-tools``' own default, served
when the file can't be read, stays off."""


def _flags_file(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "flags.yaml"
    path.write_text(body)
    return path


def _flag_body(**fields: str) -> str:
    """A flags.yaml with the jobs-start flag from these fields; an empty field is left out. "on" is quoted
    because bare, YAML reads it as true."""
    flag = {"state": "ENABLED", "variants": '{"on": true, "off": false}', "defaultVariant": '"on"'} | fields
    lines = "".join(f"    {name}: {value}\n" for name, value in flag.items() if value)
    return f"flags:\n  {KEY}:\n{lines}"


def test_the_shipped_flags_file_defines_each_flag_with_its_default_variant() -> None:
    shipped = yaml.safe_load(flags.FLAGS_FILE.read_text())["flags"]
    assert sorted(shipped) == sorted(flag.key for flag in flags.FLAGS)
    for flag in flags.FLAGS:
        definition = shipped[flag.key]
        assert definition["variants"][definition["defaultVariant"]] is (flag.key in SHIPPED_ON), flag.key


def test_the_record_migration_flag_is_no_shipped_flag() -> None:
    """The flag was removed with `record migrate` (owner, 2026-12-21, bead bhn-g4zs0)."""
    shipped = yaml.safe_load(flags.FLAGS_FILE.read_text())["flags"]
    assert "record-migration" not in shipped
    assert "record-migration" not in {flag.key for flag in flags.FLAGS}


def test_the_flow_migration_flag_is_no_shipped_flag() -> None:
    """The flag was removed with `flow.migrate` (design-v8.7 §14, M5.7b; bead bhn-dvcjf.7)."""
    shipped = yaml.safe_load(flags.FLAGS_FILE.read_text())["flags"]
    assert "flow-migration" not in shipped
    assert "flow-migration" not in {flag.key for flag in flags.FLAGS}


def test_the_shipped_flags_file_decides_every_flag_off_but_kernel_tools() -> None:
    decisions = flags.decide(flags.file_provider())
    assert decisions == flags.FlagDecisions(enabled=frozenset({"kernel-tools"}))


def _turned_on(key: str) -> str:
    return f'  {key}:\n    state: ENABLED\n    variants: {{"on": true, "off": false}}\n    defaultVariant: "on"\n'


def test_a_flag_added_to_flags_is_decided_with_no_new_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    added = flags.BooleanFlag(
        key="added-flag", default=False, kind="release", owner="sjors", remove_by=date(2030, 1, 1)
    )
    monkeypatch.setattr(flags, "FLAGS", (*flags.FLAGS, added))
    decisions = flags.decide(flags.file_provider(_flags_file(tmp_path, "flags:\n" + _turned_on(added.key))))
    assert decisions.enabled == {added.key}


def test_a_key_flags_yaml_turns_on_but_flags_lacks_is_never_enabled(tmp_path: Path) -> None:
    """Fails closed: only a flag in ``FLAGS`` is decided, so a tool gated on an unknown key stays out of every
    view, and the registry refuses a descriptor that names one (tool.flag_unknown)."""
    body = "flags:\n" + _turned_on("ghost-flag") + _turned_on(KEY)
    decisions = flags.decide(flags.file_provider(_flags_file(tmp_path, body)))
    assert decisions.enabled == {KEY}


def test_a_flags_file_with_every_flag_on_decides_each_on(tmp_path: Path) -> None:
    body = flags.FLAGS_FILE.read_text().replace('defaultVariant: "off"', 'defaultVariant: "on"')
    decisions = flags.decide(flags.file_provider(_flags_file(tmp_path, body)))
    assert decisions.enabled == {flag.key for flag in flags.FLAGS}


def test_an_enabled_flag_serves_its_default_variant_on_or_off(tmp_path: Path) -> None:
    path = _flags_file(tmp_path, _flag_body())
    on = FlagsFileProvider(path).resolve_boolean_details(KEY, False)
    assert (on.value, on.variant, on.reason, on.error_code) == (True, "on", Reason.STATIC, None)
    path = _flags_file(tmp_path, _flag_body(defaultVariant='"off"'))
    off = FlagsFileProvider(path).resolve_boolean_details(KEY, True)
    assert (off.value, off.variant, off.reason, off.error_code) == (False, "off", Reason.STATIC, None)


@pytest.mark.parametrize(
    ("body", "reason", "code"),
    [
        (None, Reason.ERROR, ErrorCode.GENERAL),
        ("flags: [\n", Reason.ERROR, ErrorCode.PARSE_ERROR),
        ("- not a mapping\n", Reason.ERROR, ErrorCode.FLAG_NOT_FOUND),
        ("flags: {other: {}}\n", Reason.ERROR, ErrorCode.FLAG_NOT_FOUND),
        (f"flags: {{{KEY}: 1}}\n", Reason.ERROR, ErrorCode.FLAG_NOT_FOUND),
        (_flag_body(state="DISABLED"), Reason.DISABLED, ErrorCode.FLAG_NOT_FOUND),
        (_flag_body(state=""), Reason.ERROR, ErrorCode.PARSE_ERROR),
        (_flag_body(defaultVariant='"neither"'), Reason.ERROR, ErrorCode.PARSE_ERROR),
        (_flag_body(defaultVariant='["on"]'), Reason.ERROR, ErrorCode.PARSE_ERROR),
        (_flag_body(variants='{"on": "yes", "off": "no"}'), Reason.ERROR, ErrorCode.TYPE_MISMATCH),
    ],
    ids=[
        "missing file",
        "bad yaml",
        "not a mapping",
        "flag missing",
        "flag not a mapping",
        "disabled",
        "no state",
        "default variant not in variants",
        "default variant not a string",
        "non-boolean variant",
    ],
)
def test_a_flag_the_file_cannot_serve_gives_the_callers_default_with_an_error_code(
    tmp_path: Path, body: str | None, reason: Reason, code: ErrorCode
) -> None:
    path = tmp_path / "flags.yaml" if body is None else _flags_file(tmp_path, body)
    for default in (True, False):
        details = FlagsFileProvider(path).resolve_boolean_details(KEY, default)
        assert (details.value, details.reason, details.error_code) == (default, reason, code)
        assert details.error_message
    assert flags.decide(FlagsFileProvider(path)).enabled == frozenset()


def test_a_flag_asked_for_as_another_type_gives_the_default_with_a_type_mismatch(tmp_path: Path) -> None:
    provider = FlagsFileProvider(_flags_file(tmp_path, _flag_body()))
    for details in (
        provider.resolve_string_details(KEY, "x"),
        provider.resolve_integer_details(KEY, 3),
        provider.resolve_float_details(KEY, 1.5),
        provider.resolve_object_details(KEY, {"a": 1}),
    ):
        assert (details.reason, details.error_code) == (Reason.ERROR, ErrorCode.TYPE_MISMATCH)
    assert provider.resolve_integer_details(KEY, 3).value == 3
