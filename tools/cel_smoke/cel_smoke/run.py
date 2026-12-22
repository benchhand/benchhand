# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CEL rules smoke's steps, on a fresh folder (spec 002 Phase 2 review gate, bead bhn-b52q).

1. Copy the record to `<dir>/project/design/`, write the project's rule list under `design/rules/`, and hash
   `design/`.
2. Build the environment of every packaged scope on a fresh host, timed.
3. Load benchhand's four lists by their bundles: each loads with no compile and writes nothing.
4. Load the project's list through spec 001's loader: one compile into `.benchhand/rules/`, whose compile record's
   SHA-256 is the written bundle's, and a bundle with no `mac`. A second load is a cache hit: no compile, and the
   bundle's bytes unchanged.
5. Evaluate every loaded list on activations built from the record, migrated and read, and from the example
   record the same way. A record that doesn't read is a finding, not a problem.
6. Hash `design/` again: it must be byte-identical. Measure the sizes and depths against FR-048's bounds.

A problem is an unexpected outcome of the pipeline; the run exits 1 when there is one."""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_core.cel import CelHost
from benchhand_core.cel.activation import EvalRefused
from benchhand_core.cel.bundle import PROJECT_BUNDLES, PROJECT_LISTS, BundleRefused, LoadedBundle
from benchhand_core.cel.rule_lists import evaluate_rule_list, load_rule_lists
from benchhand_core.gateflow.project_lists import load_project_rule_lists
from benchhand_core.record import documents

from .activations import Activation, record_activations
from .lists import (
    PROJECT_FLOW,
    PROJECT_LIST,
    RULE_LIST_SCOPES,
    CountingCompiler,
    project_source,
    scope_names,
    shipped_data,
    shipped_sources,
)
from .measure import Measure, measures
from .records import copy_record, migrated_record, tree_digest

EVAL_UNKNOWN = "cel.eval.unknown"


@dataclass
class Report:
    """What the smoke found: one line per outcome, the timings in milliseconds, the measures, and each problem."""

    lines: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    measures: list[Measure] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


@contextmanager
def _timed(report: Report, name: str) -> Iterator[None]:
    started = time.perf_counter()
    try:
        yield
    finally:
        report.timings[name] = (time.perf_counter() - started) * 1000


class _Smoke:
    def __init__(self, folder: Path, compiler: CountingCompiler) -> None:
        self.report = Report()
        self.project = folder / "project"
        self.design = self.project / documents.DESIGN
        self.bundle = self.project / PROJECT_BUNDLES / project_source(self.project).bundle_file
        self.compiler = compiler
        self.host = CelHost(RULE_LIST_SCOPES)
        self.loaded: list[LoadedBundle] = []

    def say(self, line: str) -> None:
        self.report.lines.append(line)

    def problem(self, line: str) -> None:
        self.report.problems.append(line)

    def copy(self, record: Path) -> bool:
        if self.project.exists():
            self.problem(f"{self.project} exists: give a fresh folder")
            return False
        copied = copy_record(record, self.design)
        listed = self.design / "rules" / project_source(self.project).file
        if listed.exists():
            self.problem("the record holds its own design/rules list of the smoke's name")
            return False
        listed.parent.mkdir(parents=True, exist_ok=True)
        listed.write_text(PROJECT_LIST, encoding="utf-8")
        self.say(
            f"record copy: {copied} files under design/, and the project list {PROJECT_LISTS}/{listed.name}"
        )
        return True

    def environments(self) -> None:
        fresh = CelHost({})
        each: dict[str, float] = {}
        for scope in scope_names():
            started = time.perf_counter()
            fresh.load(scope)
            each[scope] = (time.perf_counter() - started) * 1000
        self.report.timings["environment build, all scopes"] = sum(each.values())
        slowest = max(each, key=each.__getitem__)
        self.report.timings[f"environment build, slowest scope ({slowest})"] = each[slowest]
        self.say(f"environments: {len(each)} scopes built")
        for scope in RULE_LIST_SCOPES.values():
            self.host.load(scope)

    def shipped(self) -> None:
        for source in shipped_sources():
            before = len(self.compiler.calls)
            with _timed(self.report, f"bundle judge, {source.file}"):
                loaded = load_rule_lists(self.host, [source], compiler=self.compiler)
            compiled = len(self.compiler.calls) - before
            self.say(
                f"shipped {source.file}: findings {[f.code for f in loaded.findings]}, compiles {compiled}, "
                f"written {len(loaded.written)}"
            )
            if loaded.findings or loaded.compiles or loaded.written or compiled:
                self.problem(f"shipped {source.file} didn't load from its bundle alone")
            self.loaded.extend(loaded.lists)

    def project_first(self) -> bytes | None:
        try:
            with _timed(self.report, "project load, first (with its compile)"):
                load_project_rule_lists(self.host, self.project, PROJECT_FLOW, compiler=self.compiler)
        except BundleRefused as refused:
            self.problem(f"the project list refused: {[f.code for f in refused.findings]}")
            return None
        calls = self.compiler.calls
        reasons = [call.reason for call in calls]
        self.say(f"project load 1: compiles {len(calls)} ({reasons})")
        if len(calls) != 1:
            self.problem(f"the first project load compiled {len(calls)} times, not once")
            return None
        self.report.timings["compile, the tool's runs included"] = calls[0].seconds * 1000
        return self._published(calls[0].record)

    def _published(self, record: object) -> bytes | None:
        if not self.bundle.is_file():
            self.problem(f"no bundle at {PROJECT_BUNDLES}/{self.bundle.name}")
            return None
        data = self.bundle.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        matches = getattr(record, "sha256", None) == sha
        document = json.loads(data)
        self.say(
            f"project bundle: {len(data)} bytes, compile record SHA-256 matches {matches}, mac {'mac' in document}"
        )
        if not matches:
            self.problem("the compile record's SHA-256 isn't the written bundle's")
        if "mac" in document:
            self.problem("the project bundle carries a mac, which ADR-0026 dropped")
        return data

    def project_again(self, published: bytes) -> None:
        before = len(self.compiler.calls)
        try:
            with _timed(self.report, "project load, second (cache hit)"):
                load_project_rule_lists(self.host, self.project, PROJECT_FLOW, compiler=self.compiler)
            again = load_rule_lists(self.host, [project_source(self.project)], compiler=self.compiler)
        except BundleRefused as refused:
            self.problem(f"the second project load refused: {[f.code for f in refused.findings]}")
            return
        compiled = len(self.compiler.calls) - before + len(again.compiles)
        same = self.bundle.is_file() and self.bundle.read_bytes() == published
        self.say(
            f"project load 2: compiles {compiled}, bundle bytes unchanged {same}, findings {len(again.findings)}"
        )
        if compiled or not same or again.findings:
            self.problem("the second project load wasn't a cache hit")
        self.loaded.extend(again.lists)

    def evaluate(self, name: str, source_hw: Path, work: Path) -> None:
        migrated = migrated_record(source_hw, work)
        self.say(
            f"{name}: migrate {migrated.status}, {migrated.changes} changes, refusals {dict(migrated.refusals)}; "
            f"read {'ok' if migrated.record is not None else 'refused'}, findings {dict(migrated.findings)}"
        )
        if migrated.record is None:
            self.say(f"FINDING: {name} doesn't read after migration, so no list is evaluated on it")
            return
        activations = record_activations(migrated.record)
        with _timed(self.report, f"evaluation, {name}"):
            for loaded in self.loaded:
                self._evaluate(name, loaded, activations[loaded.source.kind])

    def _evaluate(self, name: str, loaded: LoadedBundle, activations: list[Activation]) -> None:
        values: Counter[str] = Counter()
        codes: Counter[str] = Counter()
        for activation in activations:
            try:
                result = evaluate_rule_list(self.host, loaded, activation)
            except EvalRefused as refused:
                codes.update(finding.code for finding in refused.findings)
                continue
            values[_shown(loaded.source.kind, result.value)] += 1
            if result.unknown is not None:
                codes[result.unknown.code] += 1
        origin = loaded.source.origin.value
        self.say(
            f"  {origin} {loaded.source.file} on {len(activations)}: values {dict(values)}, findings {dict(codes)}"
        )
        failed = sum(
            count
            for code, count in codes.items()
            if code.startswith("cel.activation") or code == EVAL_UNKNOWN
        )
        if failed:
            self.problem(
                f"{name}: {origin} {loaded.source.file} failed {failed} of {len(activations)} evaluations"
            )

    def measure(self) -> None:
        data = shipped_data()
        sources = [data / source.file for source in shipped_sources()]
        sources.append(self.design / "rules" / project_source(self.project).file)
        bundles = [data / source.bundle_file for source in shipped_sources()] + [self.bundle]
        outputs = self.compiler.outputs
        largest = (max(outputs), "compile tool run") if outputs else (0, "no compile ran")
        self.report.measures = measures(sources, bundles, largest)
        for found in self.report.measures:
            if not found.within:
                self.problem(f"{found.name} {found.value} ({found.where}) is past its bound {found.bound}")


def _shown(kind: RuleListKind, value: object) -> str:
    """A value as counted: the fidelity and dispatch outcome as given, a list by its length."""
    if isinstance(value, tuple):
        return f"{len(value)} entries"
    if kind is RuleListKind.dispatch and value != "unknown":
        return "a handler"
    return str(value)


def run(
    folder: Path,
    record: Path,
    example: Path,
    compiler_factory: Callable[[], CountingCompiler] = CountingCompiler,
) -> Report:
    """Run the smoke in `folder`, on a copy of the prototype record at `record` (its `hw/`) and of the example
    record at `example`."""
    smoke = _Smoke(folder, compiler_factory())
    if not smoke.copy(record):
        return smoke.report
    before = tree_digest(smoke.design)
    smoke.environments()
    smoke.shipped()
    published = smoke.project_first()
    if published is not None:
        smoke.project_again(published)
    smoke.evaluate("record", record, folder / "record-work")
    smoke.evaluate("example", example, folder / "example-work")
    after = tree_digest(smoke.design)
    smoke.say(f"design/ sha256 before: {before}")
    smoke.say(f"design/ sha256 after:  {after}")
    if before != after:
        smoke.problem("design/ changed during the run")
    if smoke.bundle.is_file():
        smoke.measure()
    return smoke.report
