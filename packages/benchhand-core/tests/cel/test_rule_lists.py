# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's judgement of a rule list's bundle by origin (spec 002, FR-024, FR-025, FR-039, FR-045, FR-046,
FR-048; SC-003, SC-009; research R12). Every bundle here is ``tests/fixtures/cel/stale/valid.celbundle.json``, which
the compile tool wrote for ``dispatch.celpolicy`` beside it, with one field changed, so no compile tool runs: the
``Compiler`` of a project's list is a recording double that copies the valid bundle into place."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.cel.bundle_schema import CompileReason, RuleListCompile, RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost
from benchhand_core.cel.bundle import (
    BundleRefused,
    Origin,
    RuleListSource,
    load_bundle,
)
from benchhand_core.cel.limits import MAX_ARTIFACT_BYTES
from benchhand_core.record.formats import MAX_TEXT_BYTES

REPO_ROOT = Path(__file__).resolve().parents[4]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cel" / "stale"
SCOPE = "rule_list.dispatch"
LIST = "dispatch.celpolicy"
BUNDLE = "dispatch.celbundle.json"
COMPILE = "benchhand rules compile"
DISPATCH = {ScopeSlot.dispatch: SCOPE}
PAYLOADS = 2  # the valid bundle holds an output and an explanation

Edit = Callable[[dict[str, Any]], None]


def _valid() -> dict[str, Any]:
    return json.loads((FIXTURES / "valid.celbundle.json").read_text(encoding="utf-8"))


def _write(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


def _set(path: tuple[str, ...], value: object) -> Edit:
    def edit(document: dict[str, Any]) -> None:
        node = document
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    return edit


def _drop(key: str) -> Edit:
    def edit(document: dict[str, Any]) -> None:
        del document[key]

    return edit


def _not_a_checked_expr(document: dict[str, Any]) -> None:
    payload = b"not a protobuf Any holding a CheckedExpr"
    document["output"] = {"payload": _b64(payload), "sha256": hashlib.sha256(payload).hexdigest()}


def _kind_and_output_type(document: dict[str, Any]) -> None:
    document["rule_list"].update({"kind": "rigor", "output_type": "list(string)"})


def _list_without_explanations(setup: Setup) -> None:
    text = 'name: dispatch\nrule:\n  match:\n    - condition: obligation.family == "process"\n      output: \'"p"\'\n    - output: \'"u"\'\n'
    (setup.root / LIST).write_text(text, encoding="utf-8")


def _hash_of_list(setup: Setup) -> Edit:
    """An edit that gives the bundle the hash of the list as it is now, so the source hash isn't what's wrong."""
    digest = hashlib.sha256((setup.root / LIST).read_bytes()).hexdigest()
    return _set(("rule_list", "source_sha256"), digest)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


# Each stale or broken bundle of the table, with the reason FR-045 gives it.
STALE: dict[str, tuple[Edit, CompileReason]] = {
    "profile_changed": (_set(("profile_sha256",), "a" * 64), CompileReason.profile_changed),
    "checker_changed": (_set(("checker", "version"), "9.9.9"), CompileReason.checker_changed),
    "source_changed": (_set(("rule_list", "source_sha256"), "b" * 64), CompileReason.source_changed),
    "payload_mismatch": (_set(("output", "sha256"), "c" * 64), CompileReason.payload_mismatch),
}
BROKEN: dict[str, tuple[Edit, CompileReason]] = {
    "malformed": (_drop("output"), CompileReason.malformed),
    "wrong_list": (_set(("rule_list", "scope"), "rule_list.fidelity"), CompileReason.wrong_list),
}
RESULTS = STALE | BROKEN


class Setup:
    """One list of one origin in a temporary folder: ``root`` is the project folder, the provider's package folder
    or benchhand's package data."""

    def __init__(self, origin: Origin, root: Path) -> None:
        self.origin = origin
        self.root = root
        self.source = RuleListSource(origin, RuleListKind.dispatch, LIST, root)
        folder = self.source.list_root
        folder.mkdir(parents=True)
        shutil.copy(FIXTURES / LIST, folder / LIST)

    @property
    def bundle(self) -> Path:
        return self.source.bundle_root / BUNDLE

    def publish(self, document: dict[str, Any] | None = None) -> Path:
        _write(self.bundle, _valid() if document is None else document)
        return self.bundle

    def publish_edited(self, edit: Edit) -> None:
        document = _valid()
        edit(document)
        self.publish(document)

    def snapshot(self) -> dict[str, bytes]:
        return {
            str(path.relative_to(self.root)): path.read_bytes()
            for path in sorted(self.root.rglob("*"))
            if path.is_file()
        }


class Recorder:
    """A ``Compiler`` double: it records each call and writes the valid bundle where the real tool would."""

    def __init__(self, *, writes: bool = True) -> None:
        self.calls: list[tuple[RuleListSource, bytes, CompileReason]] = []
        self._writes = writes

    def __call__(self, source: RuleListSource, text: bytes, reason: CompileReason) -> RuleListCompile:
        self.calls.append((source, text, reason))
        path = source.bundle_root / source.bundle_file
        if self._writes:
            _write(path, _valid())
        else:
            _write(path, {**_valid(), "profile_sha256": "d" * 64})
        return RuleListCompile.model_validate(
            {
                "file": source.file,
                "reason": reason.value,
                "bundle": f".benchhand/rules/{source.bundle_file}",
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )


@pytest.fixture
def host() -> CelHost:
    return CelHost(DISPATCH)


def setup_for(tmp_path: Path, origin: Origin) -> Setup:
    return Setup(origin, tmp_path / origin.value)


@pytest.fixture
def program_spy(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each payload deserialization the host runs: ``CelHost.program``."""
    calls: list[str] = []
    original = CelHost.program

    def spy(self: CelHost, scope: str, checked: Any) -> Any:
        calls.append(scope)
        return original(self, scope, checked)

    monkeypatch.setattr(CelHost, "program", spy)
    return calls


def refusal(host: CelHost, setup: Setup, compiler: Recorder | None = None) -> BundleRefused:
    with pytest.raises(BundleRefused) as raised:
        load_bundle(host, setup.source, compiler=compiler)
    return raised.value


def only(refused: BundleRefused) -> Any:
    assert len(refused.findings) == 1
    return refused.findings[0]


class TestBundle:
    @pytest.mark.parametrize(
        ("name", "code", "reason"),
        [
            ("profile-changed", "cel.bundle.stale", "profile_changed"),
            ("source-changed", "cel.bundle.stale", "source_changed"),
            ("checker-not-of-record", "cel.bundle.stale", "checker_changed"),
            ("payload-mismatch", "cel.bundle.payload_mismatch", "differs from its bytes"),
        ],
    )
    def test_provider_stale_bundles(
        self, tmp_path: Path, host: CelHost, name: str, code: str, reason: str
    ) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish(json.loads((FIXTURES / f"{name}.celbundle.json").read_text(encoding="utf-8")))
        found = only(refusal(host, setup))
        assert found.code == code
        assert reason in found.message
        assert "provider:dispatch.celbundle.json" in found.message
        assert COMPILE in found.action

    def test_provider_missing_bundle(self, tmp_path: Path, host: CelHost) -> None:
        found = only(refusal(host, setup_for(tmp_path, Origin.provider)))
        assert found.code == "cel.bundle.missing"
        assert found.host_path == "provider:dispatch.celbundle.json"

    def test_benchhand_missing_bundle(self, tmp_path: Path, host: CelHost) -> None:
        found = only(refusal(host, setup_for(tmp_path, Origin.benchhand)))
        assert found.code == "cel.bundle.missing"
        assert found.host_path == "package:dispatch.celbundle.json"

    def test_provider_valid_bundle_loads(self, tmp_path: Path, host: CelHost, program_spy: list[str]) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish()
        recorder = Recorder()
        loaded = load_bundle(host, setup.source, compiler=recorder)
        assert recorder.calls == []
        assert program_spy == [SCOPE, SCOPE]
        assert loaded.compiled is None
        assert (loaded.output.slot, loaded.output.output_type) == (ScopeSlot.dispatch, "string")
        assert loaded.explanation is not None
        assert [file.name for file in loaded.read] == [
            "provider:dispatch.celpolicy",
            "provider:dispatch.celbundle.json",
        ]

    def test_source_whitespace_edit(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish()
        with (setup.root / LIST).open("a", encoding="utf-8") as stream:
            stream.write(" \n")
        found = only(refusal(host, setup))
        assert (found.code, "reason source_changed" in found.message) == ("cel.bundle.stale", True)

    def test_a_bundle_with_its_explanation_deleted_is_stale(self, tmp_path: Path, host: CelHost) -> None:
        # The list's choices have explanations and its hash is the bundle's, so only the missing field is wrong.
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish_edited(_drop("explanation"))
        found = only(refusal(host, setup))
        assert (found.code, "reason source_changed" in found.message) == ("cel.bundle.stale", True)

    def test_a_project_bundle_with_its_explanation_deleted_is_compiled_again_once(
        self, tmp_path: Path, host: CelHost
    ) -> None:
        setup = setup_for(tmp_path, Origin.project)
        setup.publish_edited(_drop("explanation"))
        recorder = Recorder()
        load_bundle(host, setup.source, compiler=recorder)
        assert [call[2] for call in recorder.calls] == [CompileReason.source_changed]

    def test_a_bundle_with_an_explanation_the_list_doesnt_call_for_is_stale(
        self, tmp_path: Path, host: CelHost
    ) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        _list_without_explanations(setup)
        setup.publish_edited(_hash_of_list(setup))
        found = only(refusal(host, setup))
        assert (found.code, "reason source_changed" in found.message) == ("cel.bundle.stale", True)

    def test_a_list_without_explanations_loads_with_a_bundle_without_one(
        self, tmp_path: Path, host: CelHost
    ) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        _list_without_explanations(setup)
        hashed = _hash_of_list(setup)

        def edit(document: dict[str, Any]) -> None:
            hashed(document)
            document.pop("explanation")

        setup.publish_edited(edit)
        loaded = load_bundle(host, setup.source)
        assert (loaded.explanation, loaded.compiled) == (None, None)

    @pytest.mark.parametrize(
        "text",
        ["name: [unclosed\n", "rule: {}\n", "name: x\nrule:\n  match: []\n", "- not a mapping\n"],
        ids=["not_yaml", "no_match", "empty_match", "not_a_list"],
    )
    def test_a_list_that_doesnt_read_as_a_rule_list_is_stale(
        self, tmp_path: Path, host: CelHost, text: str
    ) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        (setup.root / LIST).write_text(text, encoding="utf-8")
        setup.publish_edited(_hash_of_list(setup))
        found = only(refusal(host, setup))
        assert (found.code, "reason source_changed" in found.message) == ("cel.bundle.stale", True)

    def test_an_explanation_deleted_is_judged_before_the_payload_digests(
        self, tmp_path: Path, host: CelHost, program_spy: list[str]
    ) -> None:
        setup = setup_for(tmp_path, Origin.provider)

        def edit(document: dict[str, Any]) -> None:
            _drop("explanation")(document)
            _set(("output", "sha256"), "c" * 64)(document)

        setup.publish_edited(edit)
        found = only(refusal(host, setup))
        assert (found.code, "reason source_changed" in found.message, program_spy) == (
            "cel.bundle.stale",
            True,
            [],
        )

    def test_a_bad_explanation_digest_is_judged_before_any_payload_is_deserialized(
        self, tmp_path: Path, host: CelHost, program_spy: list[str]
    ) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish_edited(_set(("explanation", "sha256"), "c" * 64))  # the output is valid
        found = only(refusal(host, setup))
        assert (found.code, "explanation payload's SHA-256" in found.message) == (
            "cel.bundle.payload_mismatch",
            True,
        )
        assert program_spy == []

    @pytest.mark.parametrize(
        "edit",
        [
            _set(("rule_list", "file"), "other.celpolicy"),
            _set(("rule_list", "scope"), "rule_list.fidelity"),
            _set(("rule_list", "kind"), "fidelity"),
            _kind_and_output_type,
        ],
        ids=["path", "scope", "kind", "kind_and_output_type"],
    )
    def test_wrong_list(self, tmp_path: Path, host: CelHost, edit: Edit) -> None:
        # The contract pairs a kind with its output type, so each bundle is self-consistent: a bundle of another
        # output type is of another kind too.
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish_edited(edit)
        found = only(refusal(host, setup))
        assert found.code == "cel.bundle.wrong_list"

    def test_wrong_list_of_a_project_compares_the_path_under_design_rules(
        self, tmp_path: Path, host: CelHost
    ) -> None:
        folder = tmp_path / "project"
        nested = RuleListSource(Origin.project, RuleListKind.dispatch, f"sub/{LIST}", folder)
        (folder / "design" / "rules" / "sub").mkdir(parents=True)
        shutil.copy(FIXTURES / LIST, folder / "design" / "rules" / "sub" / LIST)
        bundle = folder / ".benchhand" / "rules" / "sub" / BUNDLE
        _write(bundle, _valid())  # names dispatch.celpolicy, not sub/dispatch.celpolicy
        with pytest.raises(BundleRefused) as raised:
            load_bundle(host, nested)
        assert only(raised.value).code == "cel.bundle.wrong_list"
        document = _valid()
        document["rule_list"]["file"] = f"sub/{LIST}"
        _write(bundle, document)
        assert load_bundle(host, nested).compiled is None

    @pytest.mark.parametrize("origin", [Origin.benchhand, Origin.provider])
    def test_malformed(self, tmp_path: Path, host: CelHost, program_spy: list[str], origin: Origin) -> None:
        setup = setup_for(tmp_path, origin)
        setup.bundle.parent.mkdir(parents=True, exist_ok=True)
        cases: list[bytes] = [
            b'{"profile_sha256": ',
            json.dumps(_without_output()).encode(),
            json.dumps(_payload_not_base64()).encode(),
            b"\xff\xfe",
        ]
        for text in cases:
            setup.bundle.write_bytes(text)
            assert only(refusal(host, setup)).code == "cel.bundle.malformed"
        assert program_spy == []  # no payload was deserialized
        setup.bundle.write_text('{\n  "profile_sha256": ', encoding="utf-8")
        found = only(refusal(host, setup))
        assert (found.line, found.column) == (2, 21)
        setup.publish_edited(_not_a_checked_expr)
        found = only(refusal(host, setup))
        assert (found.code, "output payload isn't a CheckedExpr" in found.message) == (
            "cel.bundle.malformed",
            True,
        )
        assert program_spy == [SCOPE]  # every other check passed, so the output payload was deserialized

    def test_malformed_oversized_project_bundle_is_rebuilt_once(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.project)
        setup.bundle.parent.mkdir(parents=True)
        setup.bundle.write_bytes(b" " * (MAX_ARTIFACT_BYTES + 1))
        recorder = Recorder()
        loaded = load_bundle(host, setup.source, compiler=recorder)
        assert [call[2] for call in recorder.calls] == [CompileReason.malformed]
        assert loaded.compiled is not None
        assert loaded.compiled.reason is CompileReason.malformed

    @pytest.mark.parametrize("result", list(RESULTS))
    def test_check_order(self, tmp_path: Path, host: CelHost, program_spy: list[str], result: str) -> None:
        edit, reason = RESULTS[result]
        setup = setup_for(tmp_path, Origin.project)
        setup.publish_edited(edit)
        recorder = Recorder()
        loaded = load_bundle(host, setup.source, compiler=recorder)
        assert [call[2] for call in recorder.calls] == [reason]
        assert loaded.compiled is not None
        assert loaded.compiled.reason is reason
        # The failing bundle deserialized no payload; only the bundle the compile wrote did, output and explanation.
        assert program_spy == [SCOPE] * PAYLOADS

    @pytest.mark.parametrize(
        ("edits", "reason"),
        [
            ([RESULTS["malformed"][0], RESULTS["wrong_list"][0]], CompileReason.malformed),
            ([RESULTS["wrong_list"][0], RESULTS["profile_changed"][0]], CompileReason.wrong_list),
            ([RESULTS["profile_changed"][0], RESULTS["checker_changed"][0]], CompileReason.profile_changed),
            ([RESULTS["checker_changed"][0], RESULTS["source_changed"][0]], CompileReason.checker_changed),
            ([RESULTS["source_changed"][0], RESULTS["payload_mismatch"][0]], CompileReason.source_changed),
            ([_not_a_checked_expr, RESULTS["payload_mismatch"][0]], CompileReason.payload_mismatch),
        ],
        ids=["contract", "rule_list", "profile", "checker", "source", "payload"],
    )
    def test_check_order_of_two_faults(
        self, tmp_path: Path, host: CelHost, program_spy: list[str], edits: list[Edit], reason: CompileReason
    ) -> None:
        setup = setup_for(tmp_path, Origin.project)
        document = _valid()
        for edit in edits:
            edit(document)
        setup.publish(document)
        recorder = Recorder()
        load_bundle(host, setup.source, compiler=recorder)
        assert [call[2] for call in recorder.calls] == [reason]

    @pytest.mark.parametrize("result", ["missing", *RESULTS])
    def test_recovery_table(self, tmp_path: Path, host: CelHost, result: str) -> None:
        expected = CompileReason(result)
        project = setup_for(tmp_path, Origin.project)
        if result != "missing":
            project.publish_edited(RESULTS[result][0])
        recorder = Recorder()
        loaded = load_bundle(host, project.source, compiler=recorder)
        assert [(call[2], call[1]) for call in recorder.calls] == [
            (expected, (project.source.list_root / LIST).read_bytes())
        ]
        assert loaded.compiled is not None
        assert (loaded.compiled.reason, loaded.compiled.bundle) == (
            expected,
            ".benchhand/rules/dispatch.celbundle.json",
        )
        for origin in (Origin.benchhand, Origin.provider):
            setup = setup_for(tmp_path, origin)
            if result != "missing":
                setup.publish_edited(RESULTS[result][0])
            before = setup.snapshot()
            untouched = Recorder()
            refused = refusal(host, setup, untouched)
            assert untouched.calls == []
            assert refused.compiled is None
            assert (
                only(refused).host_path
                == f"{'package' if origin is Origin.benchhand else 'provider'}:dispatch.celbundle.json"
            )
            assert setup.snapshot() == before

    def test_recovery_table_judges_the_new_bundle_again(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.project)
        recorder = Recorder(writes=False)
        with pytest.raises(BundleRefused) as raised:
            load_bundle(host, setup.source, compiler=recorder)
        assert len(recorder.calls) == 1
        assert raised.value.compiled is not None
        assert only(raised.value).code == "cel.bundle.stale"

    def test_a_project_list_without_a_compiler_is_refused(self, tmp_path: Path, host: CelHost) -> None:
        found = only(refusal(host, setup_for(tmp_path, Origin.project)))
        assert (found.code, found.path) == ("cel.bundle.missing", ".benchhand/rules/dispatch.celbundle.json")

    def test_project_cache_hit(self, tmp_path: Path, host: CelHost, program_spy: list[str]) -> None:
        setup = setup_for(tmp_path, Origin.project)
        setup.publish()
        recorder = Recorder()
        loaded = load_bundle(host, setup.source, compiler=recorder)
        assert recorder.calls == []
        assert loaded.compiled is None
        assert [file.name for file in loaded.read] == [
            "design/rules/dispatch.celpolicy",
            ".benchhand/rules/dispatch.celbundle.json",
        ]

    @pytest.mark.parametrize("origin", list(Origin))
    def test_descriptor_set_mismatch(
        self, tmp_path: Path, profiles: Path, origin: Origin, program_spy: list[str]
    ) -> None:
        with (profiles / "rule_list.dispatch.binpb").open("ab") as stream:
            stream.write(b"\x00")
        setup = setup_for(tmp_path, origin)
        setup.publish()
        recorder = Recorder()
        refused = refusal(CelHost(DISPATCH), setup, recorder)
        found = only(refused)
        assert found.code == "cel.descriptor_set.mismatch"
        assert "benchhand_contracts/cel/rule_list.dispatch.binpb" in found.message
        assert found.action is not None
        assert "Reinstall benchhand" in found.action
        assert (recorder.calls, refused.read, program_spy) == ([], (), [])

    @pytest.mark.parametrize("origin", list(Origin))
    def test_confinement(self, tmp_path: Path, host: CelHost, origin: Origin) -> None:
        setup = setup_for(tmp_path, origin)
        setup.publish()
        outside = tmp_path / "outside.celbundle.json"
        _write(outside, _valid())
        setup.bundle.unlink()
        setup.bundle.symlink_to(outside)  # a link that leads out of the root
        found = only(refusal(host, setup))
        assert (found.code, "resolves outside its root" in found.message) == ("cel.path.outside_root", True)
        setup.bundle.unlink()
        os.mkfifo(setup.bundle)  # a file that isn't regular must not block the read
        assert only(refusal(host, setup)).code == "cel.path.outside_root"
        setup.bundle.unlink()
        setup.bundle.mkdir()
        assert only(refusal(host, setup)).code == "cel.path.outside_root"
        setup.bundle.rmdir()
        setup.publish()
        escaped = RuleListSource(origin, RuleListKind.dispatch, f"../{LIST}", setup.root)
        shutil.copy(FIXTURES / LIST, tmp_path / LIST)
        with pytest.raises(BundleRefused) as raised:
            load_bundle(host, escaped)
        assert only(raised.value).code == "cel.path.outside_root"
        assert "../dispatch.celpolicy" in only(raised.value).message

    @pytest.mark.parametrize("origin", list(Origin))
    def test_size_bounds(self, tmp_path: Path, host: CelHost, origin: Origin) -> None:
        setup = setup_for(tmp_path, origin)
        recorder = Recorder()
        (setup.source.list_root / LIST).write_bytes(b"#" * (MAX_TEXT_BYTES + 1))
        found = only(refusal(host, setup, recorder))
        assert (found.code, str(MAX_TEXT_BYTES) in found.message) == ("cel.limit.exceeded", True)
        shutil.copy(FIXTURES / LIST, setup.source.list_root / LIST)
        setup.bundle.parent.mkdir(parents=True, exist_ok=True)
        deep = {"a": 1}
        for _ in range(65):
            deep = {"a": deep}
        setup.bundle.write_text(json.dumps(deep), encoding="utf-8")
        found = only(refusal(host, setup, recorder))
        assert (found.code, "MAX_JSON_DEPTH" in found.message) == ("cel.limit.exceeded", True)
        assert recorder.calls == []
        setup.bundle.write_bytes(b" " * (MAX_ARTIFACT_BYTES + 1))
        if origin is Origin.project:
            load_bundle(host, setup.source, compiler=recorder)
            assert [call[2] for call in recorder.calls] == [CompileReason.malformed]
        else:
            found = only(refusal(host, setup, recorder))
            assert (found.code, "MAX_ARTIFACT_BYTES" in found.message) == ("cel.limit.exceeded", True)
            assert recorder.calls == []

    @pytest.mark.parametrize("file", ["rule_list.dispatch.profile.json", "rule_list.dispatch.binpb"])
    @pytest.mark.parametrize("origin", list(Origin))
    def test_size_bounds_of_the_packaged_files(
        self, tmp_path: Path, profiles: Path, origin: Origin, file: str
    ) -> None:
        (profiles / file).write_bytes(b" " * (MAX_ARTIFACT_BYTES + 1))
        setup = setup_for(tmp_path, origin)
        setup.publish()
        recorder = Recorder()
        found = only(refusal(CelHost(DISPATCH), setup, recorder))
        assert (found.code, "MAX_ARTIFACT_BYTES" in found.message, file in found.message) == (
            "cel.limit.exceeded",
            True,
            True,
        )
        assert recorder.calls == []

    @pytest.mark.parametrize("origin", [Origin.benchhand, Origin.provider])
    def test_refusal_messages(self, tmp_path: Path, host: CelHost, origin: Origin) -> None:
        root = "package" if origin is Origin.benchhand else "provider"
        setup = setup_for(tmp_path, origin)
        before = setup.snapshot()
        for result in ["missing", *RESULTS]:
            if result != "missing":
                setup.publish_edited(RESULTS[result][0])
            found = only(refusal(host, setup))
            assert found.host_path == f"{root}:dispatch.celbundle.json"
            assert found.path is None
            assert found.message.startswith(f"{root}:dispatch.celbundle.json: ")
            assert found.action == "Compile the list again with `benchhand rules compile`."
            if result != "missing":
                setup.bundle.unlink()
        setup.bundle.write_text('{\n  "profile_sha256": ', encoding="utf-8")
        found = only(refusal(host, setup))
        assert (found.line, found.column) == (2, 21)
        setup.bundle.unlink()
        assert setup.snapshot() == before

    def test_reads_each_input_once_through_the_opener(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish()
        opened: list[Path] = []

        def opener(path: Path) -> Any:
            handle = path.open("rb")
            opened.append(path)
            return handle

        loaded = load_bundle(host, setup.source, opener=opener)
        assert [path.name for path in opened] == ["dispatch.celpolicy", "dispatch.celbundle.json"]
        assert [file.name for file in loaded.read] == [
            "provider:dispatch.celpolicy",
            "provider:dispatch.celbundle.json",
        ]

    def test_the_bundle_a_compile_wrote_is_not_an_input(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.project)
        opened: list[Path] = []

        def opener(path: Path) -> Any:
            handle = path.open("rb")
            opened.append(path)
            return handle

        loaded = load_bundle(host, setup.source, opener=opener, compiler=Recorder())
        assert [path.name for path in opened] == ["dispatch.celpolicy"]  # the missing bundle never opened
        assert [file.name for file in loaded.read] == ["design/rules/dispatch.celpolicy"]

    def test_a_missing_list_is_an_error_not_a_refusal(self, tmp_path: Path, host: CelHost) -> None:
        source = RuleListSource(Origin.provider, RuleListKind.dispatch, "absent.celpolicy", tmp_path)
        with pytest.raises(FileNotFoundError):
            load_bundle(host, source)

    def test_a_verified_bundle_is_evaluated_without_a_check(
        self, tmp_path: Path, host: CelHost, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def checker(*_: object, **__: object) -> None:
            raise AssertionError(
                "the checker ran: a verified bundle is neither loaded nor evaluated through it"
            )

        monkeypatch.setattr(CelHost, "check", checker)
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish()
        loaded = load_bundle(host, setup.source)
        obligation = {
            "id": "process@product",
            "family": "process",
            "subject": {"PN": "LMP-0002"},
            "level": "process_planned",
            "stage": "parts",
            "basis": "the fdm route operation print",
        }
        activation = {"obligation": obligation, "operation": {"kind": "fdm"}}
        result = host.eval(loaded.output, activation)
        assert (result.value, result.unknown) == ("process-check", None)


def _without_output() -> dict[str, Any]:
    document = _valid()
    del document["output"]
    return document


def _payload_not_base64() -> dict[str, Any]:
    document = _valid()
    document["output"]["payload"] = "this is not base64!"
    return document
