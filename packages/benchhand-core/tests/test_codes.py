# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding code registry (bead bhn-67c): `benchhand_core.codes` holds each code once, with its summary, and the
scan that the docs-site build runs finds each code at the place it is emitted, and each code position that holds a
computed value."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import benchhand_core
import pytest
from benchhand_contracts.models.common.finding_schema import Finding
from benchhand_contracts.models.provider.protocol_schema import KernelRefusalCode
from benchhand_core import codes
from benchhand_core.providers.diagnostics import HOST_DIAGNOSTICS, finding_code
from benchhand_provider import contract
from repo_support import CHECKOUT

PACKAGE = Path(benchhand_core.__file__).parent


@pytest.fixture(scope="module")
def package_emissions() -> list[codes.Emission]:
    """Every code position of the package, scanned once for the module: the scan reads every source file, and each
    test below reads this one result."""
    return codes.emissions(PACKAGE)


@pytest.fixture(scope="module")
def package_codes(package_emissions: list[codes.Emission]) -> frozenset[str]:
    """The codes the package emits."""
    return frozenset(found.code for found in package_emissions if found.code is not None)


@pytest.mark.parametrize("code", sorted(codes.CODES))
def test_every_registered_code_is_a_finding_code_of_the_contract(code: str) -> None:
    finding = Finding.model_validate({"code": code, "severity": "info", "message": "m", "subject": "s"})
    assert finding.code == code
    assert codes.CODES[code].strip() == codes.CODES[code] != ""


def test_each_area_module_holds_its_codes_in_name_order() -> None:
    # bhn-3y56y: a new code goes in its area's module at its place by name, so two changes that add codes to one
    # area touch different lines unless their codes sort next to each other
    unsorted = [area.__name__ for area in codes.AREAS if list(area.CODES) != sorted(area.CODES)]
    assert unsorted == []
    assert codes.CODES.keys() == codes.flow_findings.SUMMARIES.keys() | {
        c for a in codes.AREAS for c in a.CODES
    }


def test_a_code_that_two_area_modules_hold_is_refused() -> None:
    with pytest.raises(ValueError, match=r"registered twice: kernel\.twice$"):
        codes._merged([{"kernel.once": "a", "kernel.twice": "b"}, {"kernel.twice": "c"}])


def test_the_package_uses_no_code_the_registry_lacks(package_codes: frozenset[str]) -> None:
    assert sorted(package_codes - codes.CODES.keys()) == []


def test_no_code_position_of_the_package_holds_a_computed_value(
    package_emissions: list[codes.Emission],
) -> None:
    computed = [found for found in package_emissions if found.code is None]
    assert [f"{found.path.relative_to(PACKAGE).as_posix()}:{found.line}" for found in computed] == []


KERNEL_PROVIDER = CHECKOUT / "providers" / "kernel" / "src" / "benchhand_kernel"


@pytest.mark.parametrize(
    "code",
    [
        "kernel.agreement_unknown",
        "kernel.assembly_failed",
        "kernel.font_outside_project",
        "kernel.font_refused",
        "kernel.font_unusable",
        "kernel.manufacture_failed",
        "kernel.model_failed",
        "kernel.step_invalid",
        "kernel.worker_died",
        # the host also refuses an interference's malformed pair with kernel.query_invalid, before it sends it
        *(each.value for each in KernelRefusalCode if each is not KernelRefusalCode.kernel_query_invalid),
    ],
)
def test_the_codes_the_kernel_provider_sets_are_registered_as_unemitted_here(code: str) -> None:
    assert code in codes.CODES
    assert code in codes.UNEMITTED


def test_every_code_the_kernel_provider_emits_is_registered() -> None:
    """The kernel provider is outside this package's scan, and its codes reach the host in a part's result, a
    warning or a coverage reason, so the scan runs on its source here. ``kernel.agreement_unknown`` is the prefix of
    a warning's text, which is no code position, so it is named above."""
    assert codes.used_codes(KERNEL_PROVIDER) >= {"kernel.assembly_failed", "kernel.font_unusable"}
    assert codes.computed(KERNEL_PROVIDER) == []
    assert codes.unregistered(KERNEL_PROVIDER) == []


def test_every_code_of_the_registry_but_the_flow_catalogues_is_emitted_or_listed_as_unemitted(
    package_codes: frozenset[str],
) -> None:
    own = set(codes.CODES) - set(codes.flow_findings.SUMMARIES)
    assert sorted(own - package_codes - codes.UNEMITTED) == []


def test_a_code_listed_as_unemitted_has_no_emission_site(package_codes: frozenset[str]) -> None:
    assert sorted(codes.UNEMITTED & package_codes) == []
    assert codes.UNEMITTED <= set(codes.CODES)


def _write(root: Path, name: str, source: str) -> None:
    (root / name).write_text(textwrap.dedent(source), encoding="utf-8")


def test_a_code_used_but_not_registered_is_found(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        def undo(path):
            return error("migrate.undo_skipped", path, "the undo was skipped")
        """,
    )
    assert codes.unregistered(tmp_path) == ["migrate.undo_skipped"]


def test_a_code_passed_as_code_or_set_as_code_is_found_in_any_family(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        class Refusal(Exception):
            code = "newarea.refused"

        def fail(path):
            raise RecordError(path, "no", code="other.failed")
            raise RecordError(path, "no", code="NotACode")
        """,
    )
    assert codes.unregistered(tmp_path) == ["NotACode", "newarea.refused", "other.failed"]


def test_a_registered_code_and_a_string_in_no_code_position_are_not_found(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        FILE = "flow.yaml"
        LIMIT = "record.link_files"
        OTHER_FAMILY = "assembly.access"
        MESSAGE = "the decision.duplicate code names this"
        TOOLS = ("flow.guide", "newarea.tool")

        def ok(path):
            return error("decision.duplicate", path, "two files")
        """,
    )
    assert codes.unregistered(tmp_path) == []
    assert codes.computed(tmp_path) == []


def test_a_name_that_is_no_code_stays_a_code_in_a_code_position(tmp_path: Path) -> None:
    """Nothing exempts a string in a code position: `flow.guide` is a tool name, and a finding that passes it as its
    code has to register it, or to name a code."""
    _write(
        tmp_path,
        "emitter.py",
        """
        def refuse(path):
            return error(code="flow.guide", path=path)

        def other(path):
            return error("flow.yaml", path, "m")
        """,
    )
    assert codes.unregistered(tmp_path) == ["flow.guide", "flow.yaml"]


def test_a_computed_code_is_refused_with_its_file_and_line(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        TABLE = {"a": "migrate.a_skipped"}

        def f(operation, path):
            yield error(f"migrate.{operation}_skipped", path, "m")
            yield error("migrate." + operation, path, "m")
            yield error(TABLE[operation], path, "m")
            yield error(codes_of(operation), path, "m")
            for code in ("migrate.x", "migrate.y"):
                yield error(code, path, "m")
            yield Finding(code=f"x.{operation}")
        """,
    )
    assert codes.computed(tmp_path) == [f"emitter.py:{line}" for line in (5, 6, 7, 8, 10, 11)]


def test_a_doctor_fact_named_code_holds_a_code_in_its_value(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        FIXED = "doctor.fixed.probe_timeout"

        def f(outcome, name, value):
            code = "doctor.a.probe_timeout" if outcome else "doctor.a.probe_output"
            yield DoctorFact(name="code", value=code)
            yield DoctorFact(name="code", value=FIXED)
            yield DoctorFact("code", "doctor.positional.probe_output")
            yield DoctorFact(name="code", value=f"doctor.{outcome}.probe_timeout")
            yield DoctorFact(name="version", value="doctor.not_a_code.here")
            yield DoctorFact(name=name, value=value)
        """,
    )
    assert codes.unregistered(tmp_path) == [
        "doctor.a.probe_output",
        "doctor.a.probe_timeout",
        "doctor.fixed.probe_timeout",
        "doctor.positional.probe_output",
    ]
    assert codes.computed(tmp_path) == ["emitter.py:9"]


def test_a_code_the_function_assigns_is_checked_at_its_assignments(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        def literal(path, blocks):
            code = "area.blocked" if blocks else "area.passed"
            return error(code, path, "m")

        def computed(path, table):
            code = table.get(path)
            return error(code, path, "m")
        """,
    )
    assert codes.computed(tmp_path) == ["emitter.py:8"]
    assert codes.unregistered(tmp_path) == ["area.blocked", "area.passed"]


def test_a_code_that_passes_on_a_code_set_elsewhere_adds_none(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        def forward(code, path, problem, item, other):
            yield error(code, path, "m")
            yield error(problem.code, path, "m")
            yield error(item["code"], path, "m")
            yield error(getattr(other, "code", None), path, "m")
            yield error(None, path, "m")
        """,
    )
    assert codes.computed(tmp_path) == []
    assert codes.unregistered(tmp_path) == []


def test_a_code_is_found_through_constants_imports_methods_and_defaults(tmp_path: Path) -> None:
    name = tmp_path.name
    _write(tmp_path, "__init__.py", "")
    _write(
        tmp_path,
        "findings.py",
        """
        NOT_FOUND = "area.not_found"
        TOOL = "area.tool"
        """,
    )
    _write(
        tmp_path,
        "emitter.py",
        f"""
        from {name} import findings as codes
        from {name}.findings import NOT_FOUND
        from dataclasses import dataclass

        LOCAL = "area.local"

        @dataclass
        class Problem:
            code: str
            text: str

        class Layer:
            def finding(self, code, severity):
                return code

            def refuse(self, code: str = "area.default"):
                return code

        def emit(layer, exit_code):
            layer.finding(NOT_FOUND, "error")
            layer.finding(codes.TOOL, "error")
            Problem(LOCAL, "m")
            return {{"code": "area.in_a_dict", "n": exit_code}}

        def ended(code: int):
            return finish(code)
        """,
    )
    assert codes.computed(tmp_path) == []
    assert codes.unregistered(tmp_path) == [
        "area.default",
        "area.in_a_dict",
        "area.local",
        "area.not_found",
        "area.tool",
    ]


def test_a_function_takes_its_code_where_the_module_that_defines_it_puts_it(tmp_path: Path) -> None:
    """Two modules define `refused`, one with the code first and one with it second; a call counts by the one its
    module defines or imports."""
    name = tmp_path.name
    _write(tmp_path, "__init__.py", "")
    _write(
        tmp_path,
        "helpers.py",
        """
        def refused(path, code):
            return error(code, path, "m")
        """,
    )
    _write(
        tmp_path,
        "other.py",
        """
        def refused(code, path):
            return error(code, path, "m")

        def use(path):
            return refused("area.first", path)
        """,
    )
    _write(
        tmp_path,
        "emitter.py",
        f"""
        from {name}.helpers import refused

        def use(path):
            return refused(path, "area.second")
        """,
    )
    assert codes.unregistered(tmp_path) == ["area.first", "area.second"]


def test_the_registry_holds_each_code_the_provider_host_derives_from_a_protocol_name() -> None:
    """FR-065: a host diagnostic or a refusal at load is `infra.provider.<name>`, and a provider's own error or a
    host UNKNOWN reason is `provider.<name>`."""
    refusals = {"protocol-version-unsupported", "required-feature-missing"}
    infra = {finding_code(name, infra=True) for name in HOST_DIAGNOSTICS | refusals}
    own = {finding_code(name, infra=False) for name in [*contract.error_codes(), "hook-missing"]}
    assert len(infra) == len(HOST_DIAGNOSTICS) + len(refusals)
    assert sorted((infra | own) - codes.CODES.keys()) == []


def test_the_provider_host_emits_derived_codes_the_registry_holds(package_codes: frozenset[str]) -> None:
    used = package_codes
    assert {"infra.provider.timeout", "infra.provider.protocol_violation", "provider.hook_missing"} <= used
    assert "provider.internal_error" in used
    assert "invalid-request" not in used


def test_a_code_derived_from_a_protocol_name_is_found_at_the_call_that_names_it(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        PROVIDER_SLOW = "provider-slow"

        def finding_code(name, *, infra):
            return name

        def host_failure(diagnostic, message):
            return Failure(diagnostic, finding_code(diagnostic, infra=True), message)

        def provider_failure(name, message):
            return Failure(name, finding_code(name, infra=False), message)

        def fail(data, flag):
            host_failure(PROVIDER_SLOW, "m")
            provider_failure("hook-gone", "m")
            provider_failure(data["code"], "m")
            provider_failure(f"x-{flag}", "m")
        """,
    )
    assert codes.unregistered(tmp_path) == ["infra.provider.slow", "provider.hook_gone"]
    assert codes.computed(tmp_path) == ["emitter.py:17"]


def test_the_module_scans_the_directory_it_is_given(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        def f(operation, path):
            yield error("migrate.undo_skipped", path, "m")
            yield error(f"migrate.{operation}_skipped", path, "m")
        """,
    )
    run = subprocess.run(
        [sys.executable, "-m", "benchhand_core.codes", "--source", str(tmp_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(run.stdout)
    assert report["unregistered"] == ["migrate.undo_skipped"]
    assert report["computed"] == ["emitter.py:4"]
    assert report["codes"] == codes.CODES


def test_decision_approval_missing_describes_a_stated_status_and_a_requested_one_without_the_approval() -> None:
    """bhn-ygz0f: the old gate flow, which also raised it for a gate decision, is gone. bhn-1frvd: a write that
    requests accepted or rejected is refused with it too, before any file is read."""
    assert codes.CODES["decision.approval_missing"] == (
        "a decision states, or a write requests, accepted or rejected without the required user approval"
    )
