# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Run the conformance cases against one provider command and report the outcome."""

from __future__ import annotations

import json
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import violations
from benchhand_contracts.provider_manifest import PROVIDER_MANIFEST_SCHEMA_ID

from .. import contract
from . import expect, messages
from .cases import CASES, Kit
from .kit import refuse_links
from .session import (
    CaseFailure,
    CaseIncomplete,
    CaseNotApplicable,
    SuiteError,
    Timers,
    provider_environment,
)

EXIT_PASSED = 0
EXIT_FAILED = 1
EXIT_INCOMPLETE = 2
STATUSES = ("pass", "fail", "incomplete", "not-applicable")
UNKNOWN = "unknown"
INPUT_KINDS = ("call", "slow", "outside", "overlap", "expect")
SEVERAL = ("call", "expect")
"""The kinds of input that may be a list of objects, one per ``call``."""
FIXTURES_KEY = "$fixtures"
"""The inputs file's key for a folder of fixtures the kit copies into each session's project root."""


class Inputs(dict[str, dict[str, Any]]):
    """What :func:`load_inputs` returns: the per-hook inputs, and the fixtures folder the file declared, if any
    (``None`` for a file without ``$fixtures``). ``run_conformance`` reads it from here."""

    fixtures: Path | None = None


@dataclass(frozen=True)
class CaseResult:
    name: str
    summary: str
    status: str  # one of STATUSES
    detail: str = ""


WRITE_SCOPE = CaseResult(
    "write-scope",
    "a hook writes only in its own outDir (protocol section 4)",
    UNKNOWN,
    "watched only in the project root and the TMPDIR each session gets; writes to the provider's package "
    "directory, HOME or any other path are unchecked",
)
"""Coverage the kit can't give, reported in every run. It doesn't change the exit status."""


@dataclass
class Report:
    results: list[CaseResult] = field(default_factory=list)
    unchecked: list[CaseResult] = field(default_factory=lambda: [WRITE_SCOPE])

    @property
    def failed(self) -> list[CaseResult]:
        return [r for r in self.results if r.status == "fail"]

    @property
    def exit_code(self) -> int:
        """0 only when every case passed or doesn't apply; 1 when one failed; 2 when one is incomplete."""
        if self.failed:
            return EXIT_FAILED
        if any(r.status == "incomplete" for r in self.results):
            return EXIT_INCOMPLETE
        return EXIT_PASSED

    def to_text(self) -> str:
        lines = []
        for r in (*self.results, *self.unchecked):
            lines.append(f"{r.status.upper():14} {r.name}: {r.summary}")
            if r.detail:
                lines.extend(f"{'':15}{line}" for line in r.detail.splitlines())
        counts = {s: sum(r.status == s for r in self.results) for s in STATUSES}
        lines.append(
            f"{counts['pass']} passed, {counts['fail']} failed, {counts['incomplete']} incomplete, "
            f"{counts['not-applicable']} not applicable"
        )
        return "\n".join(lines)

    def to_json(self) -> str:
        return json.dumps([r.__dict__ for r in (*self.results, *self.unchecked)], indent=2)


def load_manifest(path: Path) -> dict[str, Any]:
    """A ``benchhand-provider.toml``, validated against the manifest contract."""
    manifest = tomllib.loads(path.read_text(encoding="utf-8"))
    found = violations(PROVIDER_MANIFEST_SCHEMA_ID, manifest)
    if found:
        raise SuiteError(f"{path} doesn't match the manifest contract: {found[0]}")
    return manifest


def load_inputs(path: Path) -> Inputs:
    """Per-hook inputs: ``{"<kind>/<hook>": {"call": {...}, "slow": {...}, "outside": {...}, "overlap": {...}}}``.

    Each value is a hook's ``input`` object. ``call`` is a normal input (default ``{}``), or a list of them, each
    put in turn; ``slow`` one that runs long enough to cancel, ``outside`` one outside the hook's coverage, and
    ``overlap`` one that returns only once as many calls with it are in flight together as the provider's
    ``maxInFlight``, capped at 16. ``expect`` says what each ``call`` must give, one entry per call
    (``expect.EXPECT_KEYS``): the coverage status, the artifacts and a subset of the ``output``. Whatever it
    says, a hook with a typed ``input`` and ``output`` in the contract is held to them (``expect``). In any
    string, ``${inputsDir}`` is the folder of this file, for a fixture beside it; the kit fills in ``${outDir}``
    and ``${projectRoot}`` for each call. A hook hands the provider a path only beneath its project root, so a
    file it reads from a fixture folder must be in that root: the optional ``"$fixtures"`` key names a folder
    (relative to this file) that the kit copies into each session's project root as ``fixtures/``, and an input
    names a file in it as ``${projectRoot}/fixtures/<name>``. A file without the key behaves as before."""
    inputs = json.loads(path.read_text(encoding="utf-8"))
    fixtures = _fixtures_folder(path, inputs.pop(FIXTURES_KEY, _ABSENT))
    for method, entry in inputs.items():
        if method not in contract.HOOK_METHODS:
            raise SuiteError(f"{path}: {method} is not a hook method")
        for which, value in entry.items():
            _check_input(path, method, which, value)
        _check_expect(path, method, entry)
    expanded = Inputs(messages.expand(inputs, {"inputsDir": str(path.resolve().parent)}))
    expanded.fixtures = fixtures
    return expanded


_ABSENT = object()
"""What ``$fixtures`` holds when the key is missing, so an explicit ``null`` is told apart and refused."""


def _fixtures_folder(path: Path, declared: Any) -> Path | None:
    """The folder ``$fixtures`` names, resolved beside ``path``; ``None`` when the key is absent."""
    if declared is _ABSENT:
        return None
    if not isinstance(declared, str) or not declared or Path(declared).is_absolute():
        raise SuiteError(f"{path}: {FIXTURES_KEY} must be a folder, relative to this file")
    folder = (path.resolve().parent / declared).resolve()
    if not folder.is_dir():
        raise SuiteError(f"{path}: {FIXTURES_KEY} names {declared}, which is not a folder")
    refuse_links(folder)
    return folder


def _check_input(path: Path, method: str, which: str, value: Any) -> None:
    several = isinstance(value, list) and bool(value) and all(isinstance(each, dict) for each in value)
    if which not in INPUT_KINDS or not (isinstance(value, dict) or (which in SEVERAL and several)):
        raise SuiteError(
            f"{path}: {method}.{which} must be one of {', '.join(INPUT_KINDS)}, with an object "
            "(`call` and `expect` may hold a list of them)"
        )


def _check_expect(path: Path, method: str, entry: dict[str, Any]) -> None:
    """``expect`` names only the keys of ``expect.EXPECT_KEYS``, and has an entry for each ``call``."""
    if "expect" not in entry:
        return
    wanted = entry["expect"] if isinstance(entry["expect"], list) else [entry["expect"]]
    calls = entry.get("call", {})
    if len(wanted) != (len(calls) if isinstance(calls, list) else int("call" in entry)):
        raise SuiteError(f"{path}: {method}.expect needs one entry for each of its `call` inputs")
    for each in wanted:
        if unknown := sorted(set(each) - set(expect.EXPECT_KEYS)):
            raise SuiteError(f"{path}: {method}.expect names {unknown}, not {list(expect.EXPECT_KEYS)}")


def run_conformance(  # noqa: PLR0913 - the CLI's options, passed through
    command: list[str],
    *,
    manifest: dict[str, Any] | None = None,
    inputs: dict[str, dict[str, Any]] | None = None,
    timers: Timers | None = None,
    probe_deadline: float = 0.5,
    pass_env: list[str] | None = None,
    only: list[str] | None = None,
) -> Report:
    """Run every case, or those named in ``only``. Raises :class:`SuiteError` when the kit can't run."""
    if timers is None:
        timers = Timers(
            manifest_timeouts={k: float(v) for k, v in (manifest or {}).get("timeouts", {}).items()}
        )
    selected = [c for c in CASES if only is None or c.name in only]
    unknown = sorted(set(only or ()) - {c.name for c in CASES})
    if unknown:
        raise SuiteError(f"no such cases: {', '.join(unknown)}")
    report = Report()
    with tempfile.TemporaryDirectory(prefix="benchhand-conformance-") as scratch:
        kit = Kit(
            command=command,
            scratch=Path(scratch).resolve(),
            env=provider_environment(pass_env or []),
            timers=timers,
            manifest=manifest,
            inputs=inputs or {},
            fixtures=inputs.fixtures if isinstance(inputs, Inputs) else None,
            probe_deadline=probe_deadline,
        )
        for selected_case in selected:
            report.results.append(
                _run_case(kit, selected_case.name, selected_case.summary, selected_case.run)
            )
    return report


def _run_case(kit: Kit, name: str, summary: str, run: Any) -> CaseResult:
    try:
        note = run(kit)
    except CaseNotApplicable as exc:
        return CaseResult(name, summary, "not-applicable", str(exc))
    except CaseIncomplete as exc:
        return CaseResult(name, summary, "incomplete", str(exc))
    except CaseFailure as exc:
        return CaseResult(name, summary, "fail", str(exc))
    except SuiteError:
        raise
    except Exception as exc:  # a kit bug must not end the run, or pass: the case has no verdict
        return CaseResult(name, summary, "incomplete", f"the kit failed: {type(exc).__name__}: {exc}")
    return CaseResult(name, summary, "pass", note or "")
