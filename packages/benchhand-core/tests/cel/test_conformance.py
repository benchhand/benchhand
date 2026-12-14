# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's half of the supported-profile conformance run (spec 002, FR-035, FR-038, FR-040; SC-001, SC-005,
SC-006). ``just cel-conformance`` runs this file and the compile tool's half, ``tools/celcheck/conformance_test.go``,
over the same case sets in ``tests/fixtures/cel/`` (accept, reject, profile, presence, explanations, stale).

Each set gives one verdict per case, as a string. The expected verdicts come from the case file, so an engine that
drops a case from its run or gives another verdict fails ``assert_same``, which reports the case by name. The host
doesn't compile rule lists: the explanation cases that compile are compiled by the built tool and then judged and
evaluated by the host, and the refusals of a list are the tool's alone."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.cel.bundle_schema import CompileReason, RuleListCompile, RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, CheckIssue, ScopeRefused, host
from benchhand_core.cel.bundle import BundleRefused, Origin, RuleListSource, load_bundle
from benchhand_core.cel.host import EXPLANATION_UNBOUND_MESSAGE, PACKAGED_PROFILES, Evaluation, ProgramRole

from .conftest import REPO_ROOT, generated_host

CASES = REPO_ROOT / "tests" / "fixtures" / "cel"
GATE = "flow.gate"
SC_001_KINDS = ("wrong_field", "wrong_operand", "undeclared_variable")
OMITTED = "omitted_field"
EXPLANATION_BLOCKER = "bhn-jyf5 binds explanation evaluation (FR-029)"

type Verdicts = dict[str, str]


def _cases(name: str) -> dict[str, Any]:
    document = yaml.safe_load((CASES / name / "cases.yaml").read_text(encoding="utf-8"))
    assert document["cases"], f"{name}/cases.yaml holds no case"
    return document  # type: ignore[no-any-return]


def shipped_scopes() -> dict[str, dict[str, Any]]:
    """Each scope of ``contracts/cel/scopes.yaml`` with its slot and the fields it omits."""
    document = yaml.safe_load((REPO_ROOT / "contracts" / "cel" / "scopes.yaml").read_text(encoding="utf-8"))
    return {scope["name"]: scope for scope in document["scopes"]}


def _slots() -> dict[str, ScopeSlot]:
    test = yaml.safe_load((CASES / "test-scopes.yaml").read_text(encoding="utf-8"))
    return {
        scope["name"]: ScopeSlot(scope["slot"]) for scope in [*shipped_scopes().values(), *test["scopes"]]
    }


def diff_verdicts(want: Mapping[str, str], got: Mapping[str, str]) -> list[str]:
    """Each way ``got``, an engine's run, differs from ``want``, the case file's verdicts: a case it didn't run,
    one the file doesn't hold and one that gave another verdict."""
    lines = [f"{name}: not run" for name in sorted(want.keys() - got.keys())]
    lines += [f"{name}: not in the case file" for name in sorted(got.keys() - want.keys())]
    lines += [
        f"{name}: gave {got[name]!r}, the case file expects {want[name]!r}"
        for name in sorted(want.keys() & got.keys())
        if want[name] != got[name]
    ]
    return lines


def assert_same(want: Mapping[str, str], got: Mapping[str, str]) -> None:
    assert want, "no case to run"
    assert not (differences := diff_verdicts(want, got)), "\n".join(differences)


def assert_values(want: Mapping[str, object], got: Mapping[str, Evaluation]) -> None:
    """Each evaluation gave exactly its case's typed value and no ``unknown``: the value and the type are compared as
    they are, never through a formatted string, so ``"True"`` isn't ``true`` and a tuple isn't its text."""
    assert_same(dict.fromkeys(want, ""), dict.fromkeys(got, ""))
    wrong = [
        f"{name}: gave {got[name].value!r} (unknown {got[name].unknown!r}), the case file expects {expected!r}"
        for name, expected in want.items()
        if got[name].unknown is not None
        or type(got[name].value) is not type(expected)
        or got[name].value != expected
    ]
    assert not wrong, "\n".join(wrong)


def uncovered(cases: list[dict[str, Any]], scopes: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Each shipped scope that lacks an SC-001 reject case: all but the omitted field's, which a scope needs when it
    omits a field."""
    have = {(case["scope"], case["kind"]) for case in cases}
    return [
        f"{name} has no {kind} case"
        for name, scope in scopes.items()
        for kind in (*SC_001_KINDS, *([OMITTED] if scope["omit"] else []))
        if (name, kind) not in have
    ]


def _issues(issues: tuple[CheckIssue, ...]) -> str:
    return ",".join(f"{issue.code}@{issue.line}:{issue.column}" for issue in issues)


def _host_for(scope: str, generated: Path) -> CelHost:
    slot = _slots()[scope]
    return generated_host(generated, {slot: scope}) if scope.startswith("test.") else CelHost({slot: scope})


# --- the sets, run on the host --------------------------------------------------------------------------------


def run_accept(cases: list[dict[str, Any]]) -> Verdicts:
    verdicts = {}
    for case in cases:
        result = _host_for(case["scope"], Path()).check(_slots()[case["scope"]], case["expression"])
        verdicts[case["name"]] = _issues(result.issues) or f"accepted:{result.output_type}"
    return verdicts


def run_reject(cases: list[dict[str, Any]], generated: Path) -> Verdicts:
    verdicts = {}
    for case in cases:
        result = _host_for(case["scope"], generated).check(_slots()[case["scope"]], case["expression"])
        assert result.program is None, f"{case['name']}: a refused expression has no program to evaluate"
        verdicts[case["name"]] = _issues(result.issues) or "accepted"
    return verdicts


def run_presence(document: dict[str, Any], generated: Path) -> tuple[Verdicts, dict[str, Evaluation]]:
    scope, slot = document["scope"], ScopeSlot(document["slot"])
    cel_host = generated_host(generated, {slot: scope})
    verdicts, evaluations = {}, {}
    for case in document["cases"]:
        result = cel_host.check(slot, case["expression"])
        verdicts[case["name"]] = _issues(result.issues) or "accepted"
        if "activation" in case:
            assert result.program is not None, case["name"]
            evaluation = cel_host.eval(cel_host.program(scope, result.program), case["activation"])
            evaluations[case["name"]] = evaluation
    return verdicts, evaluations


def run_profile(document: dict[str, Any], work: Path, environments: list[object]) -> Verdicts:
    verdicts = {}
    for case in document["cases"]:
        folder = work / case["name"]
        folder.mkdir(parents=True)
        for suffix in ("profile.json", "binpb"):
            shutil.copy(Path(str(PACKAGED_PROFILES)) / f"{document['scope']}.{suffix}", folder)
        manifest = folder / f"{document['scope']}.profile.json"
        manifest.write_text(
            json.dumps({**json.loads(manifest.read_text()), **case.get("manifest", {})}, indent=2),
            encoding="utf-8",
        )
        if case.get("descriptor_set") == "flip_last_byte":
            binary = folder / f"{document['scope']}.binpb"
            data = bytearray(binary.read_bytes())
            data[-1] ^= 0x01
            binary.write_bytes(bytes(data))
        built = len(environments)
        verdicts[case["name"]] = _loads(folder, document["scope"])
        assert (len(environments) == built) == (verdicts[case["name"]] != "loads"), (
            f"{case['name']}: a refused profile builds no environment, an accepted one does"
        )
    return verdicts


def _loads(folder: Path, scope: str) -> str:
    try:
        generated_host(folder, {ScopeSlot.gate_requirement: scope}).load(scope)
    except ScopeRefused as refused:
        return ",".join(finding.code for finding in refused.findings)
    return "loads"


# --- the expected verdicts of each case file --------------------------------------------------------------------


def want_accept(cases: list[dict[str, Any]]) -> Verdicts:
    return {case["name"]: f"accepted:{case['type']}" for case in cases}


def want_reject(cases: list[dict[str, Any]]) -> Verdicts:
    return {case["name"]: f"{case['code']}@{case['line']}:{case['column']}" for case in cases}


def want_presence(document: dict[str, Any]) -> Verdicts:
    return {
        case["name"]: ",".join(f"{c}@{line}:{col}" for c, line, col in case.get("refused", [])) or "accepted"
        for case in document["cases"]
    }


def want_presence_values(document: dict[str, Any]) -> dict[str, object]:
    return {case["name"]: case["value"] for case in document["cases"] if "activation" in case}


def want_profile(document: dict[str, Any]) -> Verdicts:
    return {case["name"]: ",".join(case["refused"]) or "loads" for case in document["cases"]}


# --- the tool, for what the host only judges --------------------------------------------------------------------


@pytest.fixture(scope="module")
def tool(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The compile tool, built from ``tools/celcheck``. Skipped without go on a developer's machine; CI installs it,
    so a missing go fails there and no case drops out."""
    if shutil.which("go") is None:
        if os.environ.get("CI"):
            pytest.fail("go isn't installed: the conformance run builds the compile tool, and CI installs go")
        pytest.skip("go isn't installed: run `mise install` to build the compile tool")
    binary = tmp_path_factory.mktemp("celcheck-bin") / "benchhand-celcheck"
    built = subprocess.run(
        ["go", "build", "-o", str(binary), "."],
        cwd=REPO_ROOT / "tools" / "celcheck",
        env={**os.environ, "GOTOOLCHAIN": "local"},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    return binary


def _compile(tool: Path, kind: str, *args: str | Path) -> None:
    manifest = Path(str(PACKAGED_PROFILES)) / f"rule_list.{kind}.profile.json"
    done = subprocess.run(
        [tool, "compile", "--scope", manifest, "--kind", kind, *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "", ""), done


def _provider_list(tool: Path, work: Path, case: dict[str, Any]) -> RuleListSource:
    """A provider's list of an explanation case, compiled by the tool beside the list."""
    root = work / case["file"]
    root.mkdir(parents=True)
    name = f"{case['file']}.celpolicy"
    shutil.copy(CASES / "explanations" / name, root / name)
    _compile(tool, case["kind"], root / name)
    return RuleListSource(Origin.provider, RuleListKind(case["kind"]), name, root)


def _compiling(explanation_cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The explanation cases whose list compiles: the ones that carry an evaluation to run."""
    return [case for case in explanation_cases if "explanations" in case]


def _slot_host(kind: str) -> CelHost:
    return CelHost({ScopeSlot(kind): f"rule_list.{kind}"})


def _value(raw: object) -> object:
    return tuple(raw) if isinstance(raw, list) else raw


# --- accept, reject, profile and presence -----------------------------------------------------------------------


def test_the_accept_cases_give_their_type_on_the_host() -> None:
    cases = _cases("accept")["cases"]
    assert_same(want_accept(cases), run_accept(cases))


def test_the_reject_cases_are_refused_at_their_place_and_none_is_evaluated(
    generated_profiles: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("a refused expression was evaluated")

    for method in ("eval", "program", "constant"):
        monkeypatch.setattr(CelHost, method, never)
    cases = _cases("reject")["cases"]
    assert_same(want_reject(cases), run_reject(cases, generated_profiles))


def test_every_shipped_scope_has_each_sc_001_reject_case() -> None:
    cases = _cases("reject")["cases"]
    assert uncovered(cases, shipped_scopes()) == []
    assert {case["scope"] for case in cases if case["kind"] == "wrong_field"} >= set(shipped_scopes())


def test_a_shipped_scope_without_a_reject_case_fails_the_run() -> None:
    cases = _cases("reject")["cases"]
    dropped = [case for case in cases if case["name"] != "flow.edge.wrong_operand"]
    assert uncovered(dropped, shipped_scopes()) == ["flow.edge has no wrong_operand case"]
    omitting = {**shipped_scopes(), "flow.edge": {**shipped_scopes()["flow.edge"], "omit": [{"path": "x"}]}}
    assert uncovered(cases, omitting) == ["flow.edge has no omitted_field case"]


def test_the_profile_cases_are_refused_with_their_codes_before_an_environment_is_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environments: list[object] = []
    real = host.cel.NewEnv

    def counting(*args: Any, **kwargs: Any) -> Any:
        environments.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(host.cel, "NewEnv", counting)
    document = _cases("profile")
    assert_same(want_profile(document), run_profile(document, tmp_path, environments))


def test_the_presence_cases_give_their_verdict_on_check_and_their_value_on_eval(
    generated_profiles: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evaluated: list[object] = []
    real = CelHost.eval

    def counting(self: CelHost, program: Any, activation: Mapping[str, object]) -> Any:
        evaluated.append(program)
        return real(self, program, activation)

    monkeypatch.setattr(CelHost, "eval", counting)
    document = _cases("presence")
    verdicts, evaluations = run_presence(document, generated_profiles)
    assert_same(want_presence(document), verdicts)
    assert_values(want_presence_values(document), evaluations)
    assert len(evaluated) == sum("activation" in case for case in document["cases"]) > 0


# --- a run that drops a case or gives another verdict fails -----------------------------------------------------


def test_a_run_without_a_case_fails_and_names_it() -> None:
    cases = _cases("accept")["cases"]
    with pytest.raises(AssertionError, match="flow.edge: not run"):
        assert_same(want_accept(cases), run_accept([case for case in cases if case["name"] != "flow.edge"]))


def test_a_run_that_gives_another_verdict_fails_and_names_the_case(monkeypatch: pytest.MonkeyPatch) -> None:
    cases = _cases("accept")["cases"]
    real = CelHost.check

    def wrong(self: CelHost, slot: ScopeSlot, expression: str) -> Any:
        return real(self, slot, "1" if slot is ScopeSlot.void_scope else expression)

    monkeypatch.setattr(CelHost, "check", wrong)
    with pytest.raises(AssertionError, match="flow.void_scope: gave 'cel.check.output_type@1:1'"):
        assert_same(want_accept(cases), run_accept(cases))


def test_a_case_the_file_doesnt_hold_fails() -> None:
    assert diff_verdicts({"a": "x"}, {"a": "x", "b": "x"}) == ["b: not in the case file"]
    assert diff_verdicts({"a": "x"}, {}) == ["a: not run"]
    assert diff_verdicts({"a": "x"}, {"a": "y"}) == ["a: gave 'y', the case file expects 'x'"]
    with pytest.raises(AssertionError, match="no case to run"):
        assert_same({}, {})


# --- the explanation cases and the stale bundles, through the tool's bundles ------------------------------------


def test_each_list_that_compiles_loads_with_the_explanations_its_case_expects(
    tool: Path, tmp_path: Path
) -> None:
    cases = _compiling(_cases("explanations")["cases"])
    got = {}
    for case in cases:
        loaded = load_bundle(_slot_host(case["kind"]), _provider_list(tool, tmp_path, case))
        got[case["file"]] = "compiled+explanation" if loaded.explanation is not None else "compiled"
    want = {case["file"]: "compiled+explanation" if case["explanations"] else "compiled" for case in cases}
    assert_same(want, got)


def test_the_host_evaluates_every_compiled_output_to_the_value_of_its_case(
    tool: Path, tmp_path: Path
) -> None:
    cases = _compiling(_cases("explanations")["cases"])
    got, want = {}, {}
    for case in cases:
        source = _provider_list(tool, tmp_path, case)
        cel_host = _slot_host(case["kind"])
        loaded = load_bundle(cel_host, source)
        for index, evaluation in enumerate(case["evaluations"]):
            got[f"{case['file']}/{index}"] = cel_host.eval(loaded.output, evaluation["activation"])
            want[f"{case['file']}/{index}"] = _value(evaluation["value"])
    assert len(want) == sum(len(case["evaluations"]) for case in cases) > 0
    assert_values(want, got)


def _explanation_run(tool: Path, work: Path) -> tuple[dict[str, str], dict[str, Evaluation]]:
    """The expected text and the host's evaluation of each explanation of a list that compiles with one. A list that
    lost its explanation, or a case without its text, fails here: that is no case of the unbound result."""
    texts, evaluations = {}, {}
    for case in _compiling(_cases("explanations")["cases"]):
        if not case["explanations"]:
            continue
        cel_host = _slot_host(case["kind"])
        loaded = load_bundle(cel_host, _provider_list(tool, work, case))
        if loaded.explanation is None or loaded.explanation._role is not ProgramRole.explanation:
            pytest.fail(f"{case['file']}: the list compiled without an explanation program")
        for index, evaluation in enumerate(case["evaluations"]):
            key = f"{case['file']}/{index}"
            text = evaluation.get("explanation")
            if not isinstance(text, str) or not text:
                pytest.fail(f"{key}: the case file holds no expected explanation text")
            texts[key] = text
            evaluations[key] = cel_host.eval(loaded.explanation, evaluation["activation"])
    assert texts, "no explanation case to run"
    return texts, evaluations


def test_every_compiled_explanation_has_its_text_and_the_host_gives_the_unbound_unknown(
    tool: Path, tmp_path: Path
) -> None:
    """The one known gap: until bhn-jyf5 binds explanation evaluation, ``CelHost.eval`` gives an explanation program
    ``cel.eval.unknown`` and no value. Any other result fails here, and so does binding it: then drop the xfail
    below and this test."""
    texts, evaluations = _explanation_run(tool, tmp_path)
    assert texts.keys() == evaluations.keys()
    for name, result in evaluations.items():
        assert result.value is None, name
        assert result.unknown is not None, name
        assert result.unknown.code == "cel.eval.unknown", name
        assert EXPLANATION_UNBOUND_MESSAGE in result.unknown.message, name


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=EXPLANATION_BLOCKER)
def test_the_host_evaluates_every_compiled_explanation_to_the_text_of_its_case(
    tool: Path, tmp_path: Path
) -> None:
    """The text comparison, strict xfail for the unbound result only: a missing text or a list that compiled without
    its explanation fails the run (``_explanation_run``), and so does a pass, which asks for the mark's removal."""
    texts, evaluations = _explanation_run(tool, tmp_path)
    assert_values(texts, evaluations)


STALE = CASES / "stale"
DISPATCH = {ScopeSlot.dispatch: "rule_list.dispatch"}


def _stale_cases() -> list[dict[str, Any]]:
    return _cases("stale")["cases"]  # type: ignore[no-any-return]


def _provider_bundle(work: Path, name: str) -> RuleListSource:
    root = work / f"provider-{name}"
    root.mkdir(parents=True)
    shutil.copy(STALE / "dispatch.celpolicy", root)
    shutil.copy(STALE / f"{name}.celbundle.json", root / "dispatch.celbundle.json")
    return RuleListSource(Origin.provider, RuleListKind.dispatch, "dispatch.celpolicy", root)


def _refused(source: RuleListSource) -> BundleRefused:
    with pytest.raises(BundleRefused) as raised:
        load_bundle(CelHost(DISPATCH), source)
    return raised.value


def test_a_providers_tampered_bundles_are_refused_with_their_code_and_reason(tmp_path: Path) -> None:
    cases = _stale_cases()
    want = {"valid": "loads", **{case["file"]: f"{case['code']}/{case['reason']}" for case in cases}}
    got = {"valid": "loads"}
    load_bundle(CelHost(DISPATCH), _provider_bundle(tmp_path, "valid"))
    for case in cases:
        (found,) = _refused(_provider_bundle(tmp_path, case["file"])).findings
        reason = case["reason"]
        got[case["file"]] = f"{found.code}/{reason if reason in found.message else '?'}"
    assert_same(want, got)


def _tool_compiler(
    tool: Path, calls: list[str]
) -> Callable[[RuleListSource, bytes, CompileReason], RuleListCompile]:
    """The real compiler, the built tool, with each call's reason noted in ``calls``."""

    def compile_list(source: RuleListSource, _text: bytes, reason: CompileReason) -> RuleListCompile:
        calls.append(reason.value)
        bundle = source.bundle_root / source.bundle_file
        _compile(
            tool, source.kind.value, "--root", source.root, "--file", source.file, "--out", bundle,
            source.list_root / source.file,
        )  # fmt: skip
        return RuleListCompile.model_validate(
            {
                "file": source.file,
                "reason": reason.value,
                "bundle": f".benchhand/rules/{source.bundle_file}",
                "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
            }
        )

    return compile_list


def _project_source(work: Path, file: str) -> RuleListSource:
    source = RuleListSource(
        Origin.project, RuleListKind.dispatch, "dispatch.celpolicy", work / f"project-{file}"
    )
    source.list_root.mkdir(parents=True)
    source.bundle_root.mkdir(parents=True)
    shutil.copy(STALE / "dispatch.celpolicy", source.list_root)
    shutil.copy(STALE / f"{file}.celbundle.json", source.bundle_root / "dispatch.celbundle.json")
    return source


def test_a_projects_tampered_bundles_are_recompiled_once_and_the_new_bundle_evaluates(
    tool: Path, tmp_path: Path
) -> None:
    """FR-040: one call to the real compiler per stale bundle, with the case's reason, and a replacement bundle that
    the host evaluates to the fixture's literal."""
    cases = _stale_cases()
    probe = _cases("stale")["evaluation"]
    want = {case["file"]: f"recompiled:{case['compile_reason']} in 1 call" for case in cases}
    got, evaluations = {}, {}
    cel_host = CelHost(DISPATCH)
    for case in cases:
        calls: list[str] = []
        loaded = load_bundle(
            cel_host, _project_source(tmp_path, case["file"]), compiler=_tool_compiler(tool, calls)
        )
        reason = loaded.compiled.reason.value if loaded.compiled else None
        got[case["file"]] = f"recompiled:{reason} in {len(calls)} call" + ("" if len(calls) == 1 else "s")
        evaluations[case["file"]] = cel_host.eval(loaded.output, probe["activation"])
    assert_same(want, got)
    assert_values(dict.fromkeys(want, probe["value"]), evaluations)
