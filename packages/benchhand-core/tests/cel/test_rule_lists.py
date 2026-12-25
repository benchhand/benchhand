# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's judgement of a rule list's bundle by origin (spec 002, FR-024, FR-025, FR-039, FR-045, FR-046,
FR-048; SC-003, SC-009; research R12), its compile, and the evaluation and load report of ``rule_lists``. Every bundle here is ``tests/fixtures/cel/stale/valid.celbundle.json``, which
the compile tool wrote for ``dispatch.cel.toml`` beside it, with one field changed, so no compile tool runs: the
``Compiler`` of a project's list is a recording double that copies the valid bundle into place."""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.cel.bundle_schema import CompileReason, RuleListCompile, RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, PreparedActivation
from benchhand_core.cel import compile as celcompile
from benchhand_core.cel import host as host_module
from benchhand_core.cel.bundle import (
    BundleRefused,
    CompileRefused,
    Origin,
    RuleListSource,
    load_bundle,
)
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.limits import MAX_ARTIFACT_BYTES
from benchhand_core.cel.profile import ScopeProfile
from benchhand_core.cel.rule_lists import (
    RuleListResult,
    RuleLoadReport,
    authored_text,
    evaluate_rule_list,
    load_rule_list,
    load_rule_lists,
)
from benchhand_core.codes import CODES
from benchhand_core.middleware.containment import NamedRoot
from benchhand_core.middleware.step import CallContext, Surface, ToolReport
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.store import Store, find_store
from benchhand_core.record.finding import Finding
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock
from job_support import wait_until
from repo_support import CHECKOUT

REPO_ROOT = CHECKOUT
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cel" / "stale"
SCOPE = "rule_list.dispatch"
LIST = "dispatch.cel.toml"
BUNDLE = "dispatch.celbundle.json"
COMPILE = "benchhand rules compile"
DISPATCH = {ScopeSlot.dispatch: SCOPE}
PROVIDER = "acme-policy"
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
    text = (
        "name = 'dispatch'\n\n[[rule.match]]\ncondition = 'obligation.family == \"process\"'\noutput = '\"p\"'\n\n"
        "[[rule.match]]\noutput = '\"u\"'\n"
    )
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
        provider = PROVIDER if origin is Origin.provider else None
        self.source = RuleListSource(origin, RuleListKind.dispatch, LIST, root, provider)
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
        self.profiles: list[ScopeProfile] = []
        self._writes = writes

    def __call__(
        self, source: RuleListSource, text: bytes, reason: CompileReason, profile: ScopeProfile
    ) -> RuleListCompile:
        self.calls.append((source, text, reason))
        self.profiles.append(profile)
        path = source.bundle_root / source.bundle_file
        if self._writes:
            _write(path, _valid())
        else:
            _write(path, {**_valid(), "profile_sha256": "d" * 64})
        return RuleListCompile.model_validate(
            {
                "file": source.file,
                "reason": reason.value,
                "bundle": f"rules/{source.bundle_file}",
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
            "provider:dispatch.cel.toml",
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
        ["name = [unclosed\n", "rule = {}\n", "name = 'x'\n[rule]\nmatch = []\n", "- not a mapping\n"],
        ids=["not_toml", "no_match", "empty_match", "not_a_list"],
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
            _set(("rule_list", "file"), "other.cel.toml"),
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

    def test_wrong_list_of_a_project_compares_the_path_under_rules(
        self, tmp_path: Path, host: CelHost
    ) -> None:
        folder = tmp_path / "project"
        nested = RuleListSource(Origin.project, RuleListKind.dispatch, f"sub/{LIST}", folder)
        (folder / "rules" / "sub").mkdir(parents=True)
        shutil.copy(FIXTURES / LIST, folder / "rules" / "sub" / LIST)
        bundle = folder / "rules" / "sub" / BUNDLE
        _write(bundle, _valid())  # names dispatch.cel.toml, not sub/dispatch.cel.toml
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
        setup.bundle.parent.mkdir(parents=True, exist_ok=True)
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
            "rules/dispatch.celbundle.json",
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

    def test_a_bundle_changed_after_its_compile_is_refused(self, tmp_path: Path, host: CelHost) -> None:
        """The bundle judged and evaluated is the one the compile reported: a bundle that changed between the
        compile's digest and the load's read is refused, though it is valid, and the compile is kept (FR-050)."""
        setup = setup_for(tmp_path, Origin.project)

        class Swapping(Recorder):
            def __call__(self, *args: Any) -> RuleListCompile:
                compiled = super().__call__(*args)
                setup.bundle.write_text(
                    json.dumps(_valid(), indent=4), encoding="utf-8"
                )  # valid, other bytes
                return compiled

        swapping = Swapping()
        refused = refusal(host, setup, swapping)

        found = only(refused)
        assert (found.code, found.path) == ("cel.compile.failed", PROJECT_BUNDLE)
        assert found.message == f"{PROJECT_BUNDLE}: the bundle changed after the compile published it"
        assert refused.compiled is not None
        assert len(swapping.calls) == 1

    def test_a_project_list_without_a_compiler_is_refused(self, tmp_path: Path, host: CelHost) -> None:
        found = only(refusal(host, setup_for(tmp_path, Origin.project)))
        assert (found.code, found.path) == ("cel.bundle.missing", "rules/dispatch.celbundle.json")

    def test_project_cache_hit(self, tmp_path: Path, host: CelHost, program_spy: list[str]) -> None:
        setup = setup_for(tmp_path, Origin.project)
        setup.publish()
        recorder = Recorder()
        loaded = load_bundle(host, setup.source, compiler=recorder)
        assert recorder.calls == []
        assert loaded.compiled is None
        assert [file.name for file in loaded.read] == [
            "rules/dispatch.cel.toml",
            "rules/dispatch.celbundle.json",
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
        assert found.host_path == "benchhand_contracts/cel/rule_list.dispatch.binpb"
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
        assert "../dispatch.cel.toml" in only(raised.value).message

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
        assert (found.code, "MAX_ARTIFACT_BYTES" in found.message, found.host_path) == (
            "cel.limit.exceeded",
            True,
            f"benchhand_contracts/cel/{file}",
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
        assert [path.name for path in opened] == ["dispatch.cel.toml", "dispatch.celbundle.json"]
        assert [file.name for file in loaded.read] == [
            "provider:dispatch.cel.toml",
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
        assert [path.name for path in opened] == ["dispatch.cel.toml"]  # the missing bundle never opened
        assert [file.name for file in loaded.read] == ["rules/dispatch.cel.toml"]

    def test_a_missing_list_is_refused(self, tmp_path: Path, host: CelHost) -> None:
        """A list that isn't there is refused with ``cel.bundle.missing``, never a ``FileNotFoundError``."""
        source = RuleListSource(Origin.provider, RuleListKind.dispatch, "absent.cel.toml", tmp_path, PROVIDER)

        with pytest.raises(BundleRefused) as raised:
            load_bundle(host, source)

        [found] = raised.value.findings
        assert (found.code, found.host_path) == ("cel.bundle.missing", "provider:absent.cel.toml")
        assert found.message == "provider:absent.cel.toml: the list isn't there"
        assert raised.value.read == ()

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


# --- the host's compile of a project's list (bhn-9143; FR-040, FR-041, FR-045 to FR-049) ------------------------

PROJECT_BUNDLE = "rules/dispatch.celbundle.json"
MANIFEST = (
    REPO_ROOT / "packages/benchhand-contracts/src/benchhand_contracts/cel/rule_list.dispatch.profile.json"
)
VARIABLE = celcompile.ENVIRONMENT_VARIABLE
WAIT_SECONDS = 15.0


@pytest.fixture(scope="session")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The compile tool, built once from tools/celcheck/ into a folder of the session (research R18). A missing
    ``go`` skips locally; in CI it fails, so the cases can't drop out unseen."""
    if shutil.which("go") is None:
        if os.environ.get("CI"):
            pytest.fail(
                "go not installed: the compile cases need the compile tool, and CI installs go (mise.toml)"
            )
        pytest.skip("go not installed: run `mise install` to build the compile tool")
    out = tmp_path_factory.mktemp("celcheck") / "benchhand-celcheck"
    environment = {**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0"}
    subprocess.run(  # noqa: S603
        ["go", "build", "-trimpath", "-o", str(out), "."],  # noqa: S607
        cwd=REPO_ROOT / "tools" / "celcheck",
        env=environment,
        check=True,
    )
    return out


def _checker_of_record() -> dict[str, str]:
    records = json.loads(MANIFEST.read_text(encoding="utf-8"))["checkers_of_record"]
    return next(record for record in records if record["engine"] == "benchhand-celcheck")


def fake_tool(folder: Path, body: str = "", *, real: Path | None = None) -> Path:
    """A stand-in compile tool: a script that answers ``version`` as the checker of record and, for ``compile``,
    runs ``body`` (Python); with ``real`` it then runs the real tool with the same arguments."""
    script = folder / "benchhand-celcheck"
    folder.mkdir(parents=True, exist_ok=True)
    handoff = (
        f"os.execv({str(real)!r}, [{str(real)!r}, *sys.argv[1:]])" if real is not None else "sys.exit(0)"
    )
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        f"if sys.argv[1] == 'version':\n    print(json.dumps({_checker_of_record()!r}))\n    sys.exit(0)\n"
        f"{textwrap.dedent(body)}\n{handoff}\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


class Project:
    """A synthetic project folder with one project list, a few files that no compile may touch and, as the
    tests need, a bundle. It holds no ``design/``, the prototype's layout, which a project's compile refuses as
    ``project.old_layout`` (``compile.publish_project_bundle``)."""

    def __init__(self, root: Path, file: str = LIST) -> None:
        self.root = root
        self.source = RuleListSource(Origin.project, RuleListKind.dispatch, file, root)
        (root / "rules" / file).parent.mkdir(parents=True)
        shutil.copy(FIXTURES / LIST, root / "rules" / file)
        for name in (
            "parts/lamp.FCStd",
            "out/sealed/lamp.bin",
            "out/released/lamp.bin",
            ".benchhand/flow.json",
        ):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(f"untouched {name}".encode())

    @property
    def list_path(self) -> Path:
        return self.root / "rules" / self.source.file

    @property
    def bundle(self) -> Path:
        return self.source.bundle_root / self.source.bundle_file

    def publish(self, edit: Edit | None = None) -> None:
        document = _valid()
        if edit is not None:
            edit(document)
        _write(self.bundle, document)

    def snapshot(self, *, without_rules: bool = False) -> dict[str, bytes]:
        return {
            str(path.relative_to(self.root)): path.read_bytes()
            for path in sorted(self.root.rglob("*"))
            if path.is_file() and not (without_rules and path.name.endswith(".celbundle.json"))
        }


class CountingCompiler:
    """The production ``compile_rule_list``, counting its calls."""

    def __init__(self) -> None:
        self.calls: list[CompileReason] = []

    def __call__(
        self, source: RuleListSource, text: bytes, reason: CompileReason, profile: ScopeProfile
    ) -> RuleListCompile:
        self.calls.append(reason)
        return celcompile.compile_rule_list(source, text, reason, profile)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path / "project")


@pytest.fixture
def selected(celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The real tool, selected as a development build."""
    monkeypatch.setenv(VARIABLE, str(celcheck))
    return celcheck


def select(monkeypatch: pytest.MonkeyPatch, tool: Path) -> None:
    monkeypatch.setenv(VARIABLE, str(tool))


def refused_load(host: CelHost, project: Project, compiler: CountingCompiler | None = None) -> BundleRefused:
    with pytest.raises(BundleRefused) as raised:
        load_bundle(host, project.source, compiler=compiler or CountingCompiler())
    return raised.value


def bound_the_compile_after(monkeypatch: pytest.MonkeyPatch, started: Path) -> None:
    """Bound the compile run to a short time that begins once the tool has made ``started``, not when the tool is
    spawned. The ``version`` run keeps its bound of ``COMPILE_TIMEOUT_SECONDS``, and a slow start of the stand-in
    interpreter, which a fixed short bound from the spawn would count, can't end either run early. The wait, the
    kill and the refusal are the production ones."""
    real_wait = celcompile._wait  # noqa: SLF001

    def wait(process: subprocess.Popen[bytes], deadline: float) -> Any:
        if cast("list[str]", process.args)[1] == "compile":
            assert wait_until(started.exists, WAIT_SECONDS), "the tool never reached its stall"
            deadline = time.monotonic() + 0.2
        return real_wait(process, deadline)

    monkeypatch.setattr(celcompile, "_wait", wait)


class TestCompile:
    @pytest.mark.parametrize("name", [*RESULTS, "missing"])
    def test_project_compile_reasons(
        self, project: Project, host: CelHost, selected: Path, name: str
    ) -> None:
        if name != "missing":
            project.publish(RESULTS[name][0])
        expected = CompileReason.missing if name == "missing" else RESULTS[name][1]
        compiler = CountingCompiler()

        loaded = load_bundle(host, project.source, compiler=compiler)

        assert compiler.calls == [expected]
        assert loaded.compiled == RuleListCompile.model_validate(
            {
                "file": LIST,
                "reason": expected.value,
                "bundle": PROJECT_BUNDLE,
                "sha256": hashlib.sha256(project.bundle.read_bytes()).hexdigest(),
            }
        )
        assert loaded.explanation is not None

    def test_a_valid_project_bundle_is_not_compiled(
        self, project: Project, host: CelHost, selected: Path
    ) -> None:
        project.publish()
        compiler = CountingCompiler()

        loaded = load_bundle(host, project.source, compiler=compiler)

        assert (compiler.calls, loaded.compiled) == ([], None)

    def test_project_bundle_destination(self, tmp_path: Path, host: CelHost, selected: Path) -> None:
        project = Project(tmp_path / "project", "sub/dispatch.cel.toml")
        before = project.snapshot()

        loaded = load_bundle(host, project.source, compiler=CountingCompiler())

        assert loaded.compiled is not None
        assert loaded.compiled.bundle == "rules/sub/dispatch.celbundle.json"
        assert (project.root / "rules/sub/dispatch.celbundle.json").is_file()
        after = project.snapshot(without_rules=True)
        assert (
            after == before
        )  # the other project files, sealed and released output and the flow state, byte for byte
        written = set(project.snapshot()) - set(before)
        assert written == {"rules/sub/dispatch.celbundle.json"}

    def test_a_list_saved_during_its_compile_publishes_nothing(
        self, tmp_path: Path, project: Project, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original = project.list_path.read_bytes()
        edit = f"open({str(project.list_path)!r}, 'ab').write(b'# edited during the compile\\n')"
        select(monkeypatch, fake_tool(tmp_path / "tool", edit, real=celcheck))

        found = only(refused_load(host, project))

        assert (found.code, found.path) == ("write.conflict", f"rules/{LIST}")
        assert project.list_path.read_bytes() != original
        assert not project.bundle.exists()

    @pytest.mark.parametrize("undone", [False, True], ids=["saved", "saved-then-undone"])
    def test_an_older_compile_never_replaces_a_newer_bundle(  # noqa: PLR0913 - the fixtures and the case
        self,
        tmp_path: Path,
        project: Project,
        host: CelHost,
        celcheck: Path,
        monkeypatch: pytest.MonkeyPatch,
        undone: bool,
    ) -> None:
        """Compile A has read the list when an editor saves a new one and compile B publishes its bundle; only
        then does A's tool run. A must not replace B's bundle, nor report success. With the save undone, the list
        holds A's bytes again, and the bundle B published still stops A."""
        older = project.list_path.read_bytes()
        newer = older + b"# saved by an editor\n"
        undo = f"open({str(project.list_path)!r}, 'wb').write({older!r})" if undone else ""
        compile_b = f"""
            import subprocess
            open({str(project.list_path)!r}, 'wb').write({newer!r})
            b = sys.argv[1:]
            b[b.index('--root') + 1] = {str(project.bundle.parent)!r}
            b[b.index('--out') + 1] = {str(project.bundle)!r}
            subprocess.run([{str(celcheck)!r}, *b], input={newer!r}, stdout=subprocess.DEVNULL, check=True)
            {undo}
        """
        select(monkeypatch, fake_tool(tmp_path / "tool", compile_b, real=celcheck))

        found = only(refused_load(host, project))

        conflicted = PROJECT_BUNDLE if undone else f"rules/{LIST}"
        assert (found.code, found.path) == ("write.conflict", conflicted)
        published = json.loads(project.bundle.read_text(encoding="utf-8"))
        assert published["rule_list"]["source_sha256"] == hashlib.sha256(newer).hexdigest()

    def test_a_compile_paused_before_its_publish_never_replaces_the_bundle_of_a_later_one(
        self, project: Project, host: CelHost, selected: Path
    ) -> None:
        """The review's case through the host on both sides: compile A stops at the seam between its tool's run
        and its publish, an editor saves the list and compile B runs to its end, then A goes on."""
        newer = project.list_path.read_bytes() + b"# saved by an editor\n"
        b_ran: list[RuleListCompile | None] = []

        def pause_a(point: str) -> None:
            if point != celcompile.COMPILED_POINT or b_ran:
                return
            b_ran.append(None)
            project.list_path.write_bytes(newer)
            b_ran[0] = load_bundle(host, project.source, compiler=CountingCompiler()).compiled

        with fault_hook(pause_a):
            found = only(refused_load(host, project))

        assert (found.code, found.path) == ("write.conflict", f"rules/{LIST}")
        b = b_ran[0]
        assert b is not None
        assert hashlib.sha256(project.bundle.read_bytes()).hexdigest() == b.sha256
        published = json.loads(project.bundle.read_text(encoding="utf-8"))
        assert published["rule_list"]["source_sha256"] == hashlib.sha256(newer).hexdigest()

    def test_a_publication_that_fails_leaves_no_rules_cache_folder(
        self, project: Project, host: CelHost, selected: Path
    ) -> None:
        """bhn-hm9mn: a write failure (a full disk) while the bundle is published refuses the compile and leaves no
        ``.benchhand/rules`` folder behind, in a project that had none: the bundle is published beside its list in
        the folder the list is in, so no folder of the cache is made before it is written."""
        shutil.rmtree(project.root / ".benchhand")

        def full_disk(point: str) -> None:
            if point == "classified":
                raise OSError(errno.ENOSPC, "no space left on device")

        with fault_hook(full_disk), pytest.raises(OSError, match="no space left"):
            load_bundle(host, project.source, compiler=CountingCompiler())

        assert not (project.root / ".benchhand" / "rules").exists()
        assert not project.bundle.exists()

    def test_an_opened_projects_compile_publishes_under_its_store_lock(
        self, tmp_path: Path, host: CelHost, selected: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The publish is a one-path write, which runs under the store lock that an open's recovery takes: while
        another step holds it, the compile is ``storage.busy`` and publishes nothing."""
        folder = tmp_path / "lamp"
        (folder / "rules").mkdir(parents=True)
        shutil.copy(FIXTURES / LIST, folder / "rules" / LIST)
        opened = open_project(folder, init=True)
        assert isinstance(opened, Opened), opened
        store = find_store(folder)
        assert isinstance(store, Store)
        source = RuleListSource(Origin.project, RuleListKind.dispatch, LIST, folder)
        monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)

        with hold_store_lock(store.common_dir, opened.project_id), pytest.raises(BundleRefused) as raised:
            load_bundle(host, source, compiler=CountingCompiler())

        assert [finding.code for finding in raised.value.findings] == ["storage.busy"]
        assert not (folder / PROJECT_BUNDLE).exists()
        loaded = load_bundle(host, source, compiler=CountingCompiler())
        assert loaded.compiled is not None
        assert (folder / PROJECT_BUNDLE).is_file()

    @pytest.mark.parametrize("other", [True, False], ids=["other-source", "this-source"])
    def test_a_bundle_of_another_source_is_refused(  # noqa: PLR0913 - the fixtures and the case
        self,
        tmp_path: Path,
        project: Project,
        host: CelHost,
        monkeypatch: pytest.MonkeyPatch,
        other: bool,
    ) -> None:
        """The tool publishes at ``--out`` a bundle that is valid but for its ``source_sha256``: refused, and
        with the list's own hash the same bundle is installed, so the hash alone refuses it."""
        valid = _valid()
        recorded = "e" * 64 if other else valid["rule_list"]["source_sha256"]
        bundle = json.dumps(valid | {"rule_list": valid["rule_list"] | {"source_sha256": recorded}})
        publish = f"open(sys.argv[sys.argv.index('--out') + 1], 'w').write({bundle!r})"
        select(monkeypatch, fake_tool(tmp_path / "tool", publish))

        if other:
            found = only(refused_load(host, project))
            assert (found.code, found.path) == ("cel.compile.failed", "rules/dispatch.cel.toml")
            assert not project.bundle.exists()
        else:
            loaded = load_bundle(host, project.source, compiler=CountingCompiler())
            assert loaded.compiled is not None
            assert project.bundle.read_text(encoding="utf-8") == bundle

    @pytest.mark.parametrize("old", [True, False])
    def test_compile_atomic_publish(
        self, tmp_path: Path, project: Project, host: CelHost, monkeypatch: pytest.MonkeyPatch, old: bool
    ) -> None:
        """The tool writes half a bundle at ``--out`` and stalls: it is killed, and the project's bundle is the one
        it held before, or none."""
        if old:
            project.publish(_set(("profile_sha256",), "a" * 64))
        before = project.bundle.read_bytes() if old else None
        stalled = tmp_path / "stalled"
        stall = f"""
            out = sys.argv[sys.argv.index('--out') + 1]
            open(out, 'w').write('{{"profile')
            open({str(stalled)!r}, 'w').write(out)
            time.sleep(60)
        """
        select(monkeypatch, fake_tool(tmp_path / "tool", stall))
        bound_the_compile_after(monkeypatch, stalled)

        found = only(refused_load(host, project))

        assert found.code == "cel.compile.timeout"
        assert not Path(stalled.read_text()).is_relative_to(
            project.root
        )  # the half bundle was the tool's own
        assert (project.bundle.read_bytes() if project.bundle.exists() else None) == before

    def test_compile_destination_outside_root(
        self, tmp_path: Path, project: Project, host: CelHost, selected: Path
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        (project.root / "rules").rename(elsewhere)
        (project.root / "rules").symlink_to(elsewhere)
        before = project.snapshot()
        kept = sorted(path.name for path in elsewhere.iterdir())

        found = only(refused_load(host, project))

        assert found.code == "cel.path.outside_root"
        assert (sorted(path.name for path in elsewhere.iterdir()), project.snapshot()) == (kept, before)


def opened_project(tmp_path: Path) -> tuple[Path, RuleListSource, Opened, Store]:
    """A project folder with the list under ``rules/``, opened with init, and its store."""
    folder = tmp_path / "lamp"
    (folder / "rules").mkdir(parents=True)
    shutil.copy(FIXTURES / LIST, folder / "rules" / LIST)
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    store = find_store(folder)
    assert isinstance(store, Store)
    return folder, RuleListSource(Origin.project, RuleListKind.dispatch, LIST, folder), opened, store


def killed_at(point: str, work: Callable[[], object]) -> None:
    """Run ``work`` in a forked child that stops itself with SIGKILL at the fault point ``point``."""
    pid = os.fork()
    if pid == 0:

        def kill(name: str) -> None:
            if name == point:
                os.kill(os.getpid(), signal.SIGKILL)

        try:
            with fault_hook(kill):
                work()
        finally:
            os._exit(1)
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


def stale(document: dict[str, Any]) -> None:
    document["profile_sha256"] = "a" * 64


class TestProjectPublish:
    """The one-path write that installs a project's bundle (ADR-0026; design-v8.7 section 5, One-path writes)."""

    @pytest.mark.parametrize("held", [False, True], ids=["no-bundle", "stale-bundle"])
    def test_a_list_saved_once_the_write_has_its_plan_publishes_nothing(
        self, project: Project, host: CelHost, selected: Path, held: bool
    ) -> None:
        """The list is checked again inside the write, after its plan is synced and the path classified, before
        anything moves: a save there is ``write.conflict``, and the bundle, the slots and ``tmp/`` are untouched."""
        if held:
            project.publish(stale)
        before = project.bundle.read_bytes() if held else None
        saved = project.list_path.read_bytes() + b"# saved by an editor\n"

        def editor(point: str) -> None:
            if point == "plan.synced":
                project.list_path.write_bytes(saved)

        with fault_hook(editor):
            found = only(refused_load(host, project))

        assert (found.code, found.path) == ("write.conflict", f"rules/{LIST}")
        assert (project.bundle.read_bytes() if project.bundle.exists() else None) == before
        assert not (project.root / ".benchhand" / "recovered").exists()
        assert list((project.root / ".benchhand" / "tmp").iterdir()) == []

    @pytest.mark.parametrize("system", [True, False], ids=["system-temp", "none-outside"])
    def test_a_tmpdir_inside_the_project_is_never_where_the_tool_works(  # noqa: PLR0913 - the fixtures and the case
        self,
        tmp_path: Path,
        project: Project,
        host: CelHost,
        celcheck: Path,
        monkeypatch: pytest.MonkeyPatch,
        system: bool,
    ) -> None:
        """With ``TMPDIR`` inside the project the tool works in a system temporary folder outside it, and with
        none there the compile is refused, naming ``TMPDIR``; either way nothing is written under ``TMPDIR``."""
        inner = project.root / "tmp"
        inner.mkdir()
        outer = tmp_path / "system"
        outer.mkdir()
        worked = tmp_path / "worked"
        select(
            monkeypatch,
            fake_tool(tmp_path / "tool", f"open({str(worked)!r}, 'w').write(os.getcwd())", real=celcheck),
        )
        monkeypatch.setenv("TMPDIR", str(inner))
        monkeypatch.setattr(tempfile, "tempdir", None)
        monkeypatch.setattr(celcompile, "SYSTEM_TEMP", (str(outer) if system else str(inner),))

        if system:
            loaded = load_bundle(host, project.source, compiler=CountingCompiler())
            assert loaded.compiled is not None
            assert Path(worked.read_text()).is_relative_to(outer)
        else:
            found = only(refused_load(host, project))
            assert (found.code, found.action) == (
                "cel.compile.failed",
                "Set TMPDIR to a folder outside the project.",
            )
            assert not worked.exists()
        assert list(inner.iterdir()) == []

    def test_a_bundle_past_its_bound_is_refused_by_name_and_kept(
        self, project: Project, host: CelHost, selected: Path
    ) -> None:
        oversized = b" " * (MAX_ARTIFACT_BYTES + 1)
        project.bundle.write_bytes(oversized)

        found = only(refused_load(host, project))

        assert (found.code, found.path) == ("cel.limit.exceeded", PROJECT_BUNDLE)
        assert project.bundle.read_bytes() == oversized

    def test_bytes_an_editor_wrote_into_the_replaced_bundle_are_named_by_the_compile(
        self, project: Project, host: CelHost, selected: Path
    ) -> None:
        """An editor that held the old bundle open writes into it once the new one is installed: the compile
        succeeds, and its result names the slot that keeps those bytes as ``write.recovered``."""
        project.publish(stale)
        held = os.open(project.bundle, os.O_WRONLY | os.O_APPEND)

        def editor(point: str) -> None:
            if point == "installed":
                os.write(held, b"\n")

        try:
            with fault_hook(editor):
                loaded = load_bundle(host, project.source, compiler=CountingCompiler())
        finally:
            os.close(held)

        assert loaded.compiled is not None
        findings = loaded.compiled.findings or []
        assert [(finding.code, finding.severity.value) for finding in findings] == [
            ("write.recovered", "warning")
        ]
        [slot] = (project.root / ".benchhand" / "recovered").glob("*/*/dispatch.celbundle.json")
        assert findings[0].path == slot.relative_to(project.root).as_posix()

    def test_a_folder_an_open_records_after_the_first_look_publishes_under_its_store_lock(
        self, tmp_path: Path, host: CelHost, selected: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An open records the folder between the compile's first look and its folder lock: the compile looks
        again under that lock and takes the project's store lock too, so the write holds the lock another step
        of the project would take."""
        folder = tmp_path / "lamp"
        (folder / "rules").mkdir(parents=True)
        shutil.copy(FIXTURES / LIST, folder / "rules" / LIST)
        source = RuleListSource(Origin.project, RuleListKind.dispatch, LIST, folder)
        first_look = celcompile.inspect_project
        opened: list[Opened] = []

        def look(root: Path) -> Any:
            seen = first_look(root)
            if not opened:
                recorded = open_project(folder, init=True)
                assert isinstance(recorded, Opened), recorded
                opened.append(recorded)
            return seen

        monkeypatch.setattr(celcompile, "inspect_project", look)
        monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
        busy: list[bool] = []

        def probe(point: str) -> None:
            if point != "plan.synced" or not opened:  # the open's own write of benchhand.toml comes first
                return
            store = find_store(folder)
            assert isinstance(store, Store)
            try:
                with hold_store_lock(store.common_dir, opened[0].project_id):
                    busy.append(False)
            except StorageBusyError:
                busy.append(True)

        with fault_hook(probe):
            loaded = load_bundle(host, source, compiler=CountingCompiler())

        assert loaded.compiled is not None
        assert busy == [True]

    def test_a_project_whose_write_is_pending_recovery_publishes_nothing(
        self, tmp_path: Path, host: CelHost, selected: Path
    ) -> None:
        """An inspection that finds a recorded project it can't name, here a ``benchhand.toml`` a write left
        displaced, refuses the publish with its finding rather than fall back to the folder lock."""
        folder, source, _, _ = opened_project(tmp_path)
        (folder / "benchhand.toml").unlink()

        with pytest.raises(BundleRefused) as raised:
            load_bundle(host, source, compiler=CountingCompiler())

        assert [finding.code for finding in raised.value.findings] == ["project.pending_recovery"]
        assert not (folder / PROJECT_BUNDLE).exists()

    @pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")
    def test_a_compile_killed_after_displacing_the_bundle_has_it_back_on_the_next_open(
        self, tmp_path: Path, host: CelHost, selected: Path
    ) -> None:
        """A kill after the old bundle moved into its slot and before the new one is installed leaves the path
        empty; the next open of the project puts the old bundle back (recover on open)."""
        folder, source, _, _ = opened_project(tmp_path)
        bundle = folder / PROJECT_BUNDLE
        document = _valid()
        stale(document)
        _write(bundle, document)
        old = bundle.read_bytes()

        killed_at("displaced", lambda: load_bundle(host, source, compiler=CountingCompiler()))
        assert not bundle.exists()

        reopened = open_project(folder)

        assert isinstance(reopened, Opened), reopened
        assert bundle.read_bytes() == old


class TestCompileFailures:
    @pytest.mark.parametrize(
        ("failure", "code"),
        [
            ("list", "cel.compile.failed"),
            ("no_findings", "cel.compile.failed"),
            ("missing", "infra.celcheck.missing"),
            ("another_version", "infra.celcheck.version"),
            ("not_json", "infra.celcheck.version"),
            ("silent", "infra.celcheck.version"),
        ],
    )
    def test_compile_failures(  # noqa: PLR0913
        self,
        project: Project,
        host: CelHost,
        celcheck: Path,
        monkeypatch: pytest.MonkeyPatch,
        program_spy: list[str],
        failure: str,
        code: str,
    ) -> None:
        project.publish(_set(("profile_sha256",), "a" * 64))  # an older bundle that must not be evaluated
        before = project.bundle.read_bytes()
        tools = project.root.parent / "tool"
        announced = {
            "another_version": '{"engine": "benchhand-celcheck", "version": "9.9.9", "cel_go": "v0.33.4"}',
            "not_json": "not json",
            "silent": "",
        }
        if failure == "list":
            select(monkeypatch, celcheck)
            project.list_path.write_text("name = 'dispatch'\nrule = [\n", encoding="utf-8")
        elif failure == "no_findings":
            select(monkeypatch, fake_tool(tools, "sys.exit(2)"))
        elif failure == "missing":
            monkeypatch.delenv(VARIABLE, raising=False)
        else:
            tool = tools / "benchhand-celcheck"
            tool.parent.mkdir()
            tool.write_text(f"#!/bin/sh\necho '{announced[failure]}'\n", encoding="utf-8")
            tool.chmod(0o755)
            select(monkeypatch, tool)

        refused = refused_load(host, project)

        assert [f.code for f in refused.findings][0] == code
        assert all(f.path == "rules/dispatch.cel.toml" for f in refused.findings)
        assert refused.compiled is None
        assert program_spy == []  # the older bundle is never evaluated
        assert project.bundle.read_bytes() == before

    def test_a_missing_tool_names_the_variable(
        self, project: Project, host: CelHost, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(VARIABLE, raising=False)

        found = only(refused_load(host, project))

        assert VARIABLE in found.message
        assert found.action is not None
        assert VARIABLE in found.action

    def test_a_list_that_doesnt_compile_is_located(
        self, project: Project, host: CelHost, selected: Path
    ) -> None:
        project.list_path.write_text("name = 'dispatch'\nrule = [\n", encoding="utf-8")

        found = only(refused_load(host, project))

        assert (found.code, found.path, found.line) == (
            "cel.compile.failed",
            "rules/dispatch.cel.toml",
            2,
        )


# A dispatch list whose first condition reads a name the scope doesn't declare: line 4, column 18.
UNDECLARED = (
    "name = 'dispatch'\n\n[[rule.match]]\n"
    "condition = 'nothing_here == \"weld\"'\n"
    "output = '\"weld-check\"'\n\n"
    "[[rule.match]]\noutput = '\"other\"'\n"
)
RELAYED_MESSAGE = "the compile tool refused the list with cel.check.failed"


RULES_ID = "https://benchhand.dev/contracts/flow/rules.schema.json"


def _two_choices(condition: str, explanation: str) -> tuple[dict[str, Any], str]:
    """A dispatch list of a conditional choice and the final one, as the schema reads it and as its file."""
    document = {
        "name": "dispatch",
        "rule": {
            "match": [
                {"condition": condition, "output": '"p"', "explanation": explanation},
                {"output": '"u"', "explanation": '"not process"'},
            ]
        },
    }
    text = (
        f"name = 'dispatch'\n\n[[rule.match]]\ncondition = '{condition}'\noutput = '\"p\"'\n"
        f"explanation = '{explanation}'\n\n[[rule.match]]\noutput = '\"u\"'\nexplanation = '\"not process\"'\n"
    )
    return document, text


FAMILY_IS_PROCESS = 'obligation.family == "process"'


class TestSchemaAcceptsWhatTheCompilerRefuses:
    """The rule-list schema types a condition and an explanation as CEL source, so it can't see what the source
    gives. The compile tool does, and refuses the list (FR-017, FR-019). Each case asserts both halves."""

    @pytest.mark.parametrize(
        "explanation",
        [
            pytest.param("obligation.id.size()", id="int"),
            pytest.param("[obligation.family]", id="list"),
            pytest.param(FAMILY_IS_PROCESS, id="bool"),
            pytest.param("obligation.missing", id="missing-field"),
        ],
    )
    def test_an_explanation_that_cannot_give_a_string(
        self, project: Project, host: CelHost, selected: Path, explanation: str
    ) -> None:
        document, text = _two_choices(FAMILY_IS_PROCESS, explanation)
        assert violations(RULES_ID, document) == []
        project.list_path.write_text(text, encoding="utf-8")

        refused = refused_load(host, project)

        assert [(f.code, f.path) for f in refused.findings] == [
            ("cel.compile.failed", PROJECT_LIST),
            ("cel.check.failed", PROJECT_LIST),
        ]
        assert refused.compiled is None

    @pytest.mark.parametrize(
        ("condition", "place"),
        [
            pytest.param("obligation.id.size()", (4, 1), id="int"),
            pytest.param("[obligation.family]", (4, 1), id="list"),
            pytest.param("obligation.missing", (4, 24), id="missing-field"),
        ],
    )
    def test_a_condition_that_cannot_give_a_bool(
        self, project: Project, host: CelHost, selected: Path, condition: str, place: tuple[int, int]
    ) -> None:
        document, text = _two_choices(condition, '"e"')
        assert violations(RULES_ID, document) == []
        project.list_path.write_text(text, encoding="utf-8")

        refused = refused_load(host, project)

        assert [(f.code, f.path, f.line, f.column) for f in refused.findings] == [
            ("cel.compile.failed", PROJECT_LIST, None, None),
            ("cel.check.failed", PROJECT_LIST, *place),
        ]
        assert refused.compiled is None


class TestListRefusalLocations:
    """The finding of a refused list names its file in ``path`` (a project's) or ``host_path`` (any other) and its
    place in ``line`` and ``column``, and its message names neither (FR-026, SC-009). The real tool refuses."""

    def test_a_shipped_list_is_named_by_host_path(self, tmp_path: Path, selected: Path) -> None:
        source = RuleListSource(Origin.benchhand, RuleListKind.dispatch, LIST, tmp_path)

        with pytest.raises(CompileRefused) as raised:
            celcompile.compile_rule_list(source, UNDECLARED.encode(), CompileReason.missing)

        assert [
            (f.code, f.host_path, f.path, f.line, f.column, f.subject, f.message)
            for f in raised.value.findings
        ] == [
            (
                "cel.compile.failed",
                "package:dispatch.cel.toml",
                None,
                None,
                None,
                SCOPE,
                "the list doesn't compile",
            ),
            ("cel.check.failed", "package:dispatch.cel.toml", None, 4, 14, SCOPE, RELAYED_MESSAGE),
        ]

    def test_a_project_list_is_named_by_path(self, project: Project, host: CelHost, selected: Path) -> None:
        project.list_path.write_text(UNDECLARED, encoding="utf-8")

        refused = refused_load(host, project)

        assert [
            (f.code, f.path, f.host_path, f.line, f.column, f.subject, f.message) for f in refused.findings
        ] == [
            (
                "cel.compile.failed",
                "rules/dispatch.cel.toml",
                None,
                None,
                None,
                SCOPE,
                "the list doesn't compile",
            ),
            (
                "cel.check.failed",
                "rules/dispatch.cel.toml",
                None,
                4,
                14,
                SCOPE,
                RELAYED_MESSAGE,
            ),
        ]

    def test_a_tool_failure_names_no_place_in_its_message(
        self, project: Project, host: CelHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        select(monkeypatch, fake_tool(tmp_path / "tool", "sys.exit(2)"))

        found = only(refused_load(host, project))

        assert (found.code, found.path, found.message) == (
            "cel.compile.failed",
            "rules/dispatch.cel.toml",
            "the list doesn't compile",
        )


def _write_dist(site: Path, tool: Path) -> None:
    """An installed ``benchhand-celcheck`` distribution in ``site``, whose RECORD lists ``tool``."""
    info = site / "benchhand_celcheck-0.1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: benchhand-celcheck\nVersion: 0.1.0\n", encoding="utf-8"
    )
    (info / "RECORD").write_text(f"bin/{tool.name},,\n", encoding="utf-8")


class TestCompileToolOrigin:
    def test_tool_origin(
        self, tmp_path: Path, project: Project, host: CelHost, monkeypatch: pytest.MonkeyPatch, celcheck: Path
    ) -> None:
        site = tmp_path / "site"
        log = tmp_path / "log"
        installed = fake_tool(
            site / "bin", f"open({str(log)!r}, 'a').write('installed compile\\n')", real=celcheck
        )
        _write_dist(site, installed)
        monkeypatch.syspath_prepend(str(site))
        other = fake_tool(tmp_path / "other", f"open({str(log)!r}, 'a').write('selected compile\\n')")
        select(monkeypatch, other)

        assert celcompile.find_celcheck(project.root) == installed
        load_bundle(host, project.source, compiler=CountingCompiler())

        assert log.read_text(encoding="utf-8") == "installed compile\n"

    def test_tool_origin_variable(self, project: Project, selected: Path) -> None:
        assert celcompile.find_celcheck(project.root) == selected

    @pytest.mark.parametrize(
        "why", ["relative", "directory", "absent", "inside_the_project", "link_into_the_project"]
    )
    def test_tool_origin_refused_selection(
        self, tmp_path: Path, project: Project, celcheck: Path, why: str
    ) -> None:
        inside_tool = project.root / "tools" / "benchhand-celcheck"
        inside_tool.parent.mkdir(parents=True)
        shutil.copy(celcheck, inside_tool)
        link = tmp_path / "link"
        link.symlink_to(inside_tool)
        value = {
            "relative": "benchhand-celcheck",
            "directory": str(tmp_path),
            "absent": str(tmp_path / "absent"),
            "inside_the_project": str(inside_tool),
            "link_into_the_project": str(link),
        }[why]

        with pytest.raises(CompileRefused) as raised:
            celcompile.find_celcheck(project.root, {VARIABLE: value})

        (found,) = raised.value.findings
        assert found.code == "infra.celcheck.missing"
        assert VARIABLE in found.message

    def test_tool_origin_no_selection(
        self, project: Project, celcheck: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checkout = REPO_ROOT / "build" / "celcheck"
        planted = [
            project.root / "benchhand-celcheck",
            project.root / "celcheck",
            tmp_path / "bin" / "benchhand-celcheck",
        ]
        built = checkout / "benchhand-celcheck"
        made_checkout = not checkout.exists()
        made = not built.exists()
        if made:
            checkout.mkdir(parents=True, exist_ok=True)
            shutil.copy(celcheck, built)
        try:
            for path in planted:
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(celcheck, path)
            (project.root / "benchhand.toml").write_text(
                f'[cel]\ncelcheck_path = "{celcheck}"\n', encoding="utf-8"
            )
            monkeypatch.chdir(project.root)
            monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "bin"), os.environ["PATH"]]))
            monkeypatch.delenv(VARIABLE, raising=False)

            with pytest.raises(CompileRefused) as raised:
                celcompile.find_celcheck(project.root)
        finally:
            # Remove only what this test made: a checkout that was there before holds other files.
            if made:
                built.unlink(missing_ok=True)
            if made_checkout:
                checkout.rmdir()
        (found,) = raised.value.findings
        assert found.code == "infra.celcheck.missing"
        assert VARIABLE in found.message
        assert found.action is not None
        assert VARIABLE in found.action


class TestCompileLaunch:
    def test_tool_launch(
        self, tmp_path: Path, project: Project, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = tmp_path / "launch.json"
        record = (
            f"open({str(log)!r}, 'a').write(json.dumps({{'argv': sys.argv, 'cwd': os.getcwd(),"
            " 'env': dict(os.environ), 'stdin': os.pread(0, 1 << 20, 0).decode()}) + '\\n')"
        )
        tool = fake_tool(tmp_path / "tool dir; $(touch pwned)", record, real=celcheck)
        select(monkeypatch, tool)
        monkeypatch.setenv("SECRET_TOKEN", "synthetic-secret")
        monkeypatch.setenv("PATH", "/usr/bin")

        load_bundle(host, project.source, compiler=CountingCompiler())

        launch = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
        out = f"{launch['cwd']}/out"  # the tool publishes into its own folder, never the project's
        manifest = f"{launch['cwd']}/profile/{MANIFEST.name}"  # the copy of the profile the load read
        assert launch["argv"] == [
            str(tool), "compile", "--scope", manifest, "--kind", "dispatch",
            "--root", out, "--file", LIST, "--out", f"{out}/dispatch.celbundle.json",
            "--project-path", f"rules/{LIST}", "-",
        ]  # fmt: skip
        assert launch["stdin"] == (FIXTURES / LIST).read_text(encoding="utf-8")
        assert Path(launch["cwd"]).name.startswith("benchhand-celcheck-")
        assert Path(launch["cwd"]).parent == Path(tempfile.gettempdir())
        assert not Path(launch["cwd"]).exists()
        # The Python interpreter of the stand-in tool adds LC_CTYPE to its own environment (PEP 538).
        assert sorted(set(launch["env"]) - {"LC_CTYPE"}) == ["HOME", "TMPDIR"]
        assert not (tmp_path / "pwned").exists()
        assert not Path("pwned").exists()

    def test_the_compile_reads_the_profile_the_load_read(
        self,
        tmp_path: Path,
        project: Project,
        profiles: Path,
        celcheck: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The tool compiles against the manifest and descriptor-set bytes the load read and reported, never a
        second read of the packaged files (FR-046, FR-050). The copy's manifest is the packaged one spaced out:
        other bytes, the same profile digest."""
        manifest = profiles / MANIFEST.name
        manifest.write_text(json.dumps(json.loads(MANIFEST.read_text(encoding="utf-8")), indent=7), "utf-8")
        log = tmp_path / "profile.json"
        record = (
            "scope = sys.argv[sys.argv.index('--scope') + 1]\n"
            f"open({str(log)!r}, 'w').write(json.dumps({{'manifest': open(scope).read(), "
            "'descriptor_set': open(os.path.join(os.path.dirname(scope), "
            f"{DESCRIPTOR_FILE!r}), 'rb').read().hex()}}))"
        )
        select(monkeypatch, fake_tool(tmp_path / "tool", record, real=celcheck))
        host = CelHost(DISPATCH)

        loaded = load_bundle(host, project.source, compiler=CountingCompiler())

        seen = json.loads(log.read_text(encoding="utf-8"))
        assert (
            seen["manifest"] == manifest.read_text(encoding="utf-8") != MANIFEST.read_text(encoding="utf-8")
        )
        assert bytes.fromhex(seen["descriptor_set"]) == (profiles / DESCRIPTOR_FILE).read_bytes()
        assert loaded.compiled is not None


class TestCompileBounds:
    @pytest.mark.parametrize(
        ("kind", "code", "bound"),
        [
            ("timeout", "cel.compile.timeout", "COMPILE_TIMEOUT_SECONDS"),
            ("output", "cel.limit.exceeded", "MAX_OUTPUT_BYTES"),
        ],
    )
    def test_tool_bounds(  # noqa: PLR0913
        self,
        project: Project,
        host: CelHost,
        celcheck: Path,
        monkeypatch: pytest.MonkeyPatch,
        program_spy: list[str],
        kind: str,
        code: str,
        bound: str,
    ) -> None:
        pidfile = project.root.parent / "grandchild"
        flood = "sys.stdout.write('x' * (1_048_576 + 1)); sys.stdout.flush()\n" if kind == "output" else ""
        stall = (
            "import subprocess\n"
            f"open({str(pidfile) + '.part'!r}, 'w').write(str(subprocess.Popen(['sleep', '60']).pid))\n"
            f"os.replace({str(pidfile) + '.part'!r}, {str(pidfile)!r})\n"
            f"{flood}time.sleep(60)"
        )
        select(monkeypatch, fake_tool(project.root.parent / "tool", stall))
        bound_seconds = celcompile.COMPILE_TIMEOUT_SECONDS
        wait = celcompile._wait  # noqa: SLF001
        if kind == "timeout":
            bound_the_compile_after(monkeypatch, pidfile)  # the stand-in's version run keeps its own bound
        else:
            monkeypatch.setattr(celcompile, "COMPILE_TIMEOUT_SECONDS", 1.5)
            monkeypatch.setattr(celcompile, "_wait", _timed_from_the_marker(wait, pidfile))

        found = only(refused_load(host, project))

        assert (found.code, bound in found.message) == (code, True)
        assert not project.bundle.exists()  # no bundle, so the next load compiles it again
        assert program_spy == []
        grandchild = int(pidfile.read_text(encoding="utf-8"))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and _alive(grandchild):
            time.sleep(0.05)
        assert not _alive(grandchild)  # the child's process group is killed with it
        monkeypatch.setattr(celcompile, "COMPILE_TIMEOUT_SECONDS", bound_seconds)
        monkeypatch.setattr(celcompile, "_wait", wait)  # the real tool's compile has the whole bound again
        select(monkeypatch, celcheck)
        compiler = CountingCompiler()
        load_bundle(host, project.source, compiler=compiler)
        assert compiler.calls == [CompileReason.missing]

    def test_the_tool_is_waited_for_only_the_time_left_of_the_deadline(
        self, tmp_path: Path, project: Project, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The wait is the time that remains of one deadline, not a fresh allowance. The clock is held, so the time
        # left is exact: a selector that waited the whole allowance, or a long fixed one, is told so by what it is
        # asked to wait. Nothing here is timed.
        select(monkeypatch, fake_tool(tmp_path / "tool", "time.sleep(60)", real=celcheck))
        monkeypatch.setattr(celcompile, "COMPILE_TIMEOUT_SECONDS", 4.0)
        now = [1000.0]
        compiling: list[bool] = []
        asked: list[float | None] = []

        class Recording(selectors.DefaultSelector):
            def select(self, timeout: float | None = None) -> list[tuple[selectors.SelectorKey, int]]:
                if not compiling:
                    return super().select(timeout)
                asked.append(timeout)
                return super().select(0.3)  # the tool stalls: a short real wait, however much is asked

        monkeypatch.setattr(celcompile, "time", SimpleNamespace(monotonic=lambda: now[0]))
        monkeypatch.setattr(
            celcompile,
            "selectors",
            SimpleNamespace(DefaultSelector=Recording, EVENT_READ=selectors.EVENT_READ),
        )
        wait = celcompile._wait  # noqa: SLF001

        def one_second_gone(process: subprocess.Popen[bytes], deadline: float) -> object:
            if "compile" in cast("list[str]", process.args):
                now[0] += 1.0  # the host is back at its wait one second into the deadline
                compiling.append(True)
            return wait(process, deadline)

        monkeypatch.setattr(celcompile, "_wait", one_second_gone)

        found = only(refused_load(host, project))

        assert found.code == "cel.compile.timeout"
        assert asked == [3.0]

    def test_a_tool_that_finishes_just_past_the_deadline_is_refused(
        self, tmp_path: Path, project: Project, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The tool writes all of its output and exits, but the host is only back at its wait after the deadline,
        # so output at EOF and an exited child must not read as success.
        finish = "sys.stdout.write('done'); sys.stdout.flush()"
        select(monkeypatch, fake_tool(tmp_path / "tool", finish, real=celcheck))
        monkeypatch.setattr(celcompile, "COMPILE_TIMEOUT_SECONDS", 0.5)
        wait = celcompile._wait  # noqa: SLF001

        def late(process: subprocess.Popen[bytes], deadline: float) -> object:
            if "compile" in cast("list[str]", process.args):
                time.sleep(1.5)  # the tool has finished and the deadline has passed when the host looks
            return wait(process, deadline)

        monkeypatch.setattr(celcompile, "_wait", late)

        found = only(refused_load(host, project))

        assert found.code == "cel.compile.timeout"

    def test_a_child_that_outlives_its_kill_is_not_waited_for(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class Stuck:
            pid = 2**22 + 1  # no such process group
            stdout = None

            def kill(self) -> None:
                pass

            def wait(self, timeout: float | None = None) -> int:
                if timeout is None:
                    raise AssertionError("the wait after the kill has no bound")
                raise subprocess.TimeoutExpired("tool", timeout)

        monkeypatch.setattr(celcompile, "KILL_WAIT_SECONDS", 0.01)

        celcompile._kill(Stuck())  # type: ignore[arg-type]  # noqa: SLF001

    def test_output_at_the_bound_is_accepted(
        self, tmp_path: Path, project: Project, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        select(monkeypatch, fake_tool(tmp_path / "tool", "sys.stdout.write('x' * 1_048_576)", real=celcheck))
        # Nothing but the compile's own refusal findings read standard output, so the bytes don't matter at exit 0.

        load_bundle(host, project.source, compiler=CountingCompiler())

        assert project.bundle.is_file()

    def test_an_error_stream_past_its_bound_is_cut_and_the_compile_goes_on(
        self, tmp_path: Path, project: Project, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        noisy = "sys.stderr.write('e' * (65_536 * 4)); sys.stderr.flush()"
        select(monkeypatch, fake_tool(tmp_path / "tool", noisy, real=celcheck))

        loaded = load_bundle(host, project.source, compiler=CountingCompiler())

        assert loaded.compiled is not None


def _timed_from_the_marker(wait: Callable[..., object], marker: Path) -> Callable[..., object]:
    """``celcompile._wait`` with the compile's deadline started once the stand-in tool has written ``marker``, so
    the time its interpreter takes to start, which a loaded host stretches, doesn't count against the bound."""

    def started(process: subprocess.Popen[bytes], deadline: float) -> object:
        if "compile" in cast("list[str]", process.args):
            while not marker.exists() and process.poll() is None:
                time.sleep(0.01)
            deadline = time.monotonic() + celcompile.COMPILE_TIMEOUT_SECONDS
        return wait(process, deadline)

    return started


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class TestCompileDiagnostics:
    def test_compile_diagnostics(
        self, tmp_path: Path, project: Project, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        secrets = ("SECRET-IN-SOURCE", "SECRET-IN-STDERR", "SECRET-IN-ENVIRONMENT")
        monkeypatch.setenv("SECRET_TOKEN", secrets[2])
        project.list_path.write_text(f"name = '{secrets[0]}'\nrule = [\n", encoding="utf-8")
        noisy = fake_tool(tmp_path / "noisy", f"sys.stderr.write({secrets[1]!r})\nsys.exit(2)")
        findings = []
        for tool in (celcheck, noisy):
            select(monkeypatch, tool)
            findings += refused_load(host, project).findings

        assert len(findings) >= 2
        assert not [
            secret
            for secret in secrets
            if secret in json.dumps([f.model_dump(mode="json") for f in findings])
        ]

    def test_a_tools_finding_is_relayed_by_code_and_place_only(
        self, tmp_path: Path, project: Project, host: CelHost, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        given = {
            "code": "cel.check.failed",
            "severity": "error",
            "line": 4,
            "column": 9,
            "message": "SECRET-IN-SOURCE",
        }
        refuse = f"print(json.dumps({given!r}))\nsys.exit(1)"
        select(monkeypatch, fake_tool(tmp_path / "tool", refuse))

        refused = refused_load(host, project)

        assert [(f.code, f.path, f.line, f.column) for f in refused.findings] == [
            ("cel.compile.failed", "rules/dispatch.cel.toml", None, None),
            ("cel.check.failed", "rules/dispatch.cel.toml", 4, 9),
        ]
        assert "SECRET-IN-SOURCE" not in json.dumps([f.model_dump(mode="json") for f in refused.findings])

    def test_an_unknown_code_of_a_tool_is_not_relayed(
        self, tmp_path: Path, project: Project, host: CelHost, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sentinel = "cel.leak.sentinel_of_source_text"
        known = {"code": "cel.check.failed", "line": 2, "column": 3}
        lines = [{"code": sentinel, "line": 1, "column": 1}, known]
        refuse = "".join(f"print(json.dumps({line!r}))\n" for line in lines) + "sys.exit(1)"
        select(monkeypatch, fake_tool(tmp_path / "tool", refuse))

        refused = refused_load(host, project)

        assert [(f.code, f.line, f.column) for f in refused.findings] == [
            ("cel.compile.failed", None, None),
            ("cel.check.failed", 2, 3),
        ]
        assert "sentinel_of_source_text" not in json.dumps(
            [f.model_dump(mode="json") for f in refused.findings]
        )

    def test_the_relayable_codes_are_the_registry_and_the_tools(self) -> None:
        tool = {
            code
            for path in (REPO_ROOT / "tools" / "celcheck").rglob("*.go")
            if not path.name.endswith("_test.go")
            for code in re.findall(r'"(cel\.[a-z_]+\.[a-z_]+)"', path.read_text(encoding="utf-8"))
        }
        registered = {code for code in CODES if code.startswith("cel.")}

        assert tool <= celcompile.COMPILE_CODES
        assert celcompile.COMPILE_CODES <= tool | registered
        assert {"cel.compile.failed", "cel.compile.timeout"} <= registered


class TestCompileSameOperation:
    def test_same_operation(
        self, tmp_path: Path, project: Project, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        select(monkeypatch, celcheck)
        ran = subprocess.run([str(celcheck), "version"], capture_output=True, check=True)  # noqa: S603
        reported = json.loads(ran.stdout)
        identity = host.identity(SCOPE).checker

        assert celcompile.find_celcheck(project.root) == celcheck
        assert reported == {"engine": identity.engine, "version": identity.version, "cel_go": identity.cel_go}
        loaded = load_bundle(host, project.source, compiler=CountingCompiler())
        assert (
            loaded.bundle.checker == identity
        )  # the bundle the host compiled is of the checker the host names


@pytest.mark.parametrize("code", [[], {}, 1, None], ids=["array", "object", "number", "null"])
def test_a_diagnostic_whose_code_is_not_a_string_is_not_relayed(code: object) -> None:
    """#487 delta1: a non-string code is dropped, never hashed into the allowlist lookup."""
    from benchhand_core.cel.compile import _tool_finding

    assert _tool_finding(json.dumps({"code": code, "line": 1}).encode()) is None


# --- evaluating a loaded list, and the load report (bhn-jyf5; FR-025, FR-029, FR-030, FR-040, FR-046, FR-049, FR-050)

SECRET = "SECRET-7f3a91"
PACKAGED = "benchhand_contracts/cel"
MANIFEST_FILE = "rule_list.dispatch.profile.json"
DESCRIPTOR_FILE = "rule_list.dispatch.binpb"
DECLARATION_FILE = "rule_list.dispatch.declaration.json"
PROFILE_FILES = [
    ("package", f"{PACKAGED}/{MANIFEST_FILE}"),
    ("package", f"{PACKAGED}/{DESCRIPTOR_FILE}"),
    ("package", f"{PACKAGED}/{DECLARATION_FILE}"),
]
PROJECT_LIST = "rules/dispatch.cel.toml"
PROJECT_BUNDLE_PATH = "rules/dispatch.celbundle.json"


def dispatch_activation(
    family: str = "process", level: str = "process_planned", basis: str = "b"
) -> dict[str, Any]:
    obligation = {
        "id": "process@product",
        "family": family,
        "subject": {"PN": "LMP-0002"},
        "level": level,
        "stage": "parts",
        "basis": basis,
    }
    return {"obligation": obligation, "operation": {"kind": "fdm"}}


def named(report: RuleLoadReport) -> list[tuple[str | None, str]]:
    return [(item.root, item.path) for item in report.read]


def loaded_list(host: CelHost, setup: Setup) -> Any:
    setup.publish()
    report = load_rule_list(host, setup.source)
    assert report.findings == ()
    return report.lists[0]


class Evaluations:
    """``CelHost.eval``, recording each activation it is given."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.activations: list[Any] = []
        original = CelHost.eval

        def spy(host: CelHost, program: Any, activation: Any) -> Any:
            self.activations.append(activation)
            return original(host, program, activation)

        monkeypatch.setattr(CelHost, "eval", spy)


class TestEvaluate:
    def test_explanation_same_activation(
        self, tmp_path: Path, host: CelHost, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        loaded = loaded_list(host, setup_for(tmp_path, Origin.provider))
        evaluations = Evaluations(monkeypatch)
        activation = dispatch_activation("geometry", "cad_valid")

        result = evaluate_rule_list(host, loaded, activation)

        assert result == RuleListResult(
            "geometry-check", "the obligation is a geometry check, level cad_valid", None
        )
        assert len(evaluations.activations) == 2
        # both programs ran on the one activation typed from it
        assert isinstance(evaluations.activations[0], PreparedActivation)
        assert evaluations.activations[0] is evaluations.activations[1]

    def test_explanation_reads_the_activation_typed_once(
        self, tmp_path: Path, host: CelHost, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The mapping is typed once: a change to it after the output ran doesn't reach the explanation, so the
        explanation describes the choice the output made."""
        loaded = loaded_list(host, setup_for(tmp_path, Origin.provider))
        activation = dispatch_activation("geometry", "cad_valid")
        typed = host_module.typed_activation
        calls: list[object] = []
        original = host_module._evaluated

        def evaluated(program: Any, data: Any) -> Any:
            result = original(program, data)
            activation["obligation"]["family"] = "process"  # the caller's mapping changes between the two
            calls.append(program)
            return result

        def counted(*args: Any) -> Any:
            calls.append("typed")
            return typed(*args)

        monkeypatch.setattr(host_module, "_evaluated", evaluated)
        monkeypatch.setattr(host_module, "typed_activation", counted)

        result = evaluate_rule_list(host, loaded, activation)

        assert result == RuleListResult(
            "geometry-check", "the obligation is a geometry check, level cad_valid", None
        )
        assert calls == ["typed", loaded.output, loaded.explanation]

    def test_process_explanation_is_the_matched_choices(self, tmp_path: Path, host: CelHost) -> None:
        loaded = loaded_list(host, setup_for(tmp_path, Origin.benchhand))

        result = evaluate_rule_list(host, loaded, dispatch_activation("process"))

        assert result == RuleListResult("process-check", "the obligation is a process check", None)

    def test_dispatch_unknown(self, tmp_path: Path, host: CelHost) -> None:
        loaded = loaded_list(host, setup_for(tmp_path, Origin.provider))

        result = evaluate_rule_list(host, loaded, dispatch_activation("interface.fit"))
        decided = evaluate_rule_list(host, loaded, dispatch_activation("process"))

        assert (result.value, result.explanation) == ("unknown", "no handler for family interface.fit")
        assert result.unknown is not None
        assert (result.unknown.code, result.unknown.subject) == ("cel.dispatch.unknown", SCOPE)
        assert (
            result.unknown.message == "no handler for family interface.fit"
        )  # FR-029: its text is the result
        assert (result.unknown.host_path, result.unknown.path) == (f"provider:{LIST}", None)  # FR-049
        assert decided.unknown is None  # each list keeps its own finding: this result never saw the other's

    @pytest.mark.parametrize(
        ("choice", "message"),
        [
            (
                "condition = 'size(obligation.id) / (size(obligation.id) - size(obligation.id)) == 1'\noutput = '\"p\"'\nexplanation = '\"e\"'",
                "the evaluation divided by zero",
            ),
            (
                "condition = 'obligation.family == \"process\"'\noutput = '\"p\"'\nexplanation = 'string(size(obligation.id) / (size(obligation.id) - size(obligation.id)))'",
                "the evaluation divided by zero",
            ),
            (
                "condition = 'obligation.family == \"process\"'\noutput = 'string(size(obligation.id) / (size(obligation.id) - size(obligation.id)))'\nexplanation = '\"e\"'",
                "the evaluation divided by zero",
            ),
        ],
        ids=["condition", "explanation", "selected_output"],
    )
    def test_eval_error(
        self, tmp_path: Path, host: CelHost, selected: Path, choice: str, message: str
    ) -> None:
        project = Project(tmp_path / "project")
        text = f"name = 'dispatch'\n\n[[rule.match]]\n{choice}\n\n[[rule.match]]\noutput = '\"unknown\"'\nexplanation = '\"none\"'\n"
        project.list_path.write_text(text, encoding="utf-8")
        report = load_rule_list(host, project.source, compiler=CountingCompiler())
        assert report.findings == ()

        result = evaluate_rule_list(host, report.lists[0], dispatch_activation("process"))

        assert (result.value, result.explanation) == (None, None)
        assert result.unknown is not None
        assert (result.unknown.code, result.unknown.message) == ("cel.eval.unknown", message)
        assert (result.unknown.path, result.unknown.host_path) == (PROJECT_LIST, None)  # FR-049
        # a failed evaluation is not the dispatch's no-match: it has no value and its own code
        assert result.unknown.code != "cel.dispatch.unknown"

    def test_a_list_without_explanations_explains_nothing(
        self, tmp_path: Path, host: CelHost, selected: Path
    ) -> None:
        project = Project(tmp_path / "project")
        text = (
            "name = 'dispatch'\n\n[[rule.match]]\ncondition = 'obligation.family == \"process\"'\noutput = '\"p\"'\n\n"
            "[[rule.match]]\noutput = '\"u\"'\n"
        )
        project.list_path.write_text(text, encoding="utf-8")
        report = load_rule_list(host, project.source, compiler=CountingCompiler())
        assert report.findings == ()
        loaded = report.lists[0]
        assert loaded.explanation is None

        chosen = evaluate_rule_list(host, loaded, dispatch_activation("process"))
        fallen = evaluate_rule_list(host, loaded, dispatch_activation("geometry"))

        assert chosen == RuleListResult("p", None, None)
        assert (fallen.value, fallen.explanation) == ("u", None)

    def test_no_recheck(
        self,
        tmp_path: Path,
        host: CelHost,
        monkeypatch: pytest.MonkeyPatch,
        program_spy: list[str],
    ) -> None:
        launches: list[object] = []
        monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: launches.append(args))
        monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: launches.append(args))
        checks: list[object] = []
        monkeypatch.setattr(CelHost, "check", lambda *args, **kwargs: checks.append(args))
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish()

        report = load_rule_list(host, setup.source, compiler=Recorder())
        deserialized = len(program_spy)
        results = [
            evaluate_rule_list(host, report.lists[0], dispatch_activation(f)) for f in ("process", "geometry")
        ]

        assert [result.value for result in results] == ["process-check", "geometry-check"]
        assert (launches, checks) == ([], [])
        assert (deserialized, len(program_spy)) == (
            PAYLOADS,
            PAYLOADS,
        )  # evaluating deserializes nothing again
        assert report.compiles == ()

    def test_explanation_bounds(self, tmp_path: Path, host: CelHost, selected: Path) -> None:
        project = Project(tmp_path / "project")
        explanation = "'\"a\\nb\\u001b[2Jc\" + obligation.basis'"
        text = f"name = 'dispatch'\n\n[[rule.match]]\noutput = '\"p\"'\nexplanation = {explanation}\n"
        project.list_path.write_text(text, encoding="utf-8")
        loaded = load_rule_list(host, project.source, compiler=CountingCompiler()).lists[0]

        result = evaluate_rule_list(host, loaded, dispatch_activation(basis="x" * 5000))

        assert result.explanation == "a\\nb\\x1b[2Jc" + "x" * (1024 - len("a\\nb\\x1b[2Jc"))
        assert result.explanation is not None
        assert len(result.explanation.encode()) == 1024

    def test_authored_text_escapes_and_cuts_whole_characters(self) -> None:
        assert authored_text("a\tb\r\n\x00\x7f\x85\u2028") == "a\\tb\\r\\n\\x00\\x7f\\x85\\u2028"
        assert authored_text("é" * 2000) == "é" * 512
        assert authored_text("x" * 1023 + "é") == "x" * 1023  # the two-byte character doesn't fit whole
        assert authored_text("x" * 1022 + "\n") == "x" * 1022 + "\\n"
        assert authored_text("x" * 1023 + "\n") == "x" * 1023  # nor does a two-character escape


READS_BASIS = """name = 'dispatch'

[[rule.match]]
condition = 'obligation.family == "process"'
output = '"p"'
explanation = '"basis " + obligation.basis'

[[rule.match]]
output = '"unknown"'
explanation = '"no handler, basis " + obligation.basis'
"""


def call_report(root: Path, *, provider: Path | None = None, package: bool = True) -> ToolReport:
    """The step interface's report of a call: the project at ``root``, and the installed packages' folder as the
    ``package`` root, which holds ``benchhand_contracts/cel/``."""
    packages = Path(str(PACKAGED_PROFILES)).parents[1] if package else None
    context = CallContext(
        project_root=root,
        session_id="s",
        call_id="c",
        benchhand_version="0",
        surface=Surface.cli,
        package_roots=() if packages is None else (packages,),
        provider_roots=() if provider is None else (provider,),
    )
    return ToolReport(context)


class RecordingOpener:
    """An opener over a ``ToolReport``'s ``open_input``, recording each path it opens, with an optional action
    run just before a given file is opened."""

    def __init__(self, report: ToolReport) -> None:
        self._report = report
        self.opened: list[Path] = []
        self.before: dict[str, Callable[[], None]] = {}

    def __call__(self, path: Path) -> Any:
        action = self.before.get(path.name)
        if action is not None:
            action()
        self.opened.append(path)
        return self._report.open_input(path)


class NoOpen:
    """A packaged folder that no file may be opened from, except through the opener: it names the folder."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def __str__(self) -> str:
        return str(self._folder)

    def joinpath(self, *names: str) -> Any:
        raise AssertionError(f"{names} was opened without the caller's opener")


class TestReport:
    @pytest.mark.parametrize("origin", list(Origin))
    def test_report_roots(self, tmp_path: Path, host: CelHost, origin: Origin) -> None:
        setup = setup_for(tmp_path, origin)
        setup.publish()
        list_name = (
            (None, PROJECT_LIST)
            if origin is Origin.project
            else ("package" if origin is Origin.benchhand else "provider", LIST)
        )
        bundle_name = (None, PROJECT_BUNDLE_PATH) if origin is Origin.project else (list_name[0], BUNDLE)

        report = load_rule_list(host, setup.source)

        assert (report.findings, report.compiles, report.written) == ((), (), ())
        assert named(report) == [*PROFILE_FILES, list_name, bundle_name]
        assert report.providers == ((PROVIDER,) if origin is Origin.provider else ())
        assert [loaded.source for loaded in report.lists] == [setup.source]

    def test_report_names_the_compile_and_the_bundle_it_wrote(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.project)
        compiler = Recorder()

        report = load_rule_list(host, setup.source, compiler=compiler)

        assert [call[2] for call in compiler.calls] == [CompileReason.missing]
        # the missing bundle was not read, and the one the compile wrote is an output, not an input
        assert named(report) == [*PROFILE_FILES, (None, PROJECT_LIST)]
        assert [(item.root, item.path) for item in report.written] == [(None, PROJECT_BUNDLE_PATH)]
        assert [(c.file, c.reason, c.bundle) for c in report.compiles] == [
            (LIST, CompileReason.missing, PROJECT_BUNDLE_PATH)
        ]

    def test_report_of_a_refused_load_names_what_was_read(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish_edited(_set(("profile_sha256",), "a" * 64))

        report = load_rule_list(host, setup.source)

        assert [(f.code, f.host_path) for f in report.findings] == [
            ("cel.bundle.stale", f"provider:{BUNDLE}")
        ]
        assert report.refused
        assert named(report) == [*PROFILE_FILES, ("provider", LIST), ("provider", BUNDLE)]
        assert (report.lists, report.providers, report.written) == ((), (), ())

    def test_report_of_a_missing_bundle_names_no_bundle(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.benchhand)

        report = load_rule_list(host, setup.source)

        assert [f.code for f in report.findings] == ["cel.bundle.missing"]
        assert named(report) == [*PROFILE_FILES, ("package", LIST)]

    def test_report_of_a_compile_whose_bundle_is_still_invalid(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.project)

        report = load_rule_list(host, setup.source, compiler=Recorder(writes=False))

        assert [f.code for f in report.findings] == ["cel.bundle.stale"]
        assert len(report.compiles) == 1
        assert [(item.root, item.path) for item in report.written] == [(None, PROJECT_BUNDLE_PATH)]
        assert named(report) == [*PROFILE_FILES, (None, PROJECT_LIST)]

    def test_report_of_a_refused_scope_names_the_profile_files_read(
        self, tmp_path: Path, profiles: Path
    ) -> None:
        descriptor = profiles / DESCRIPTOR_FILE
        descriptor.write_bytes(descriptor.read_bytes() + b"\x00")
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish()

        report = load_rule_list(CelHost(DISPATCH), setup.source)

        assert [f.code for f in report.findings] == ["cel.descriptor_set.mismatch"]
        assert (
            named(report) == PROFILE_FILES[:2]
        )  # both were read; the declaration and the list weren't reached
        assert report.lists == ()

    def test_report_stops_at_the_first_refusal(self, tmp_path: Path, host: CelHost) -> None:
        good = setup_for(tmp_path / "a", Origin.benchhand)
        good.publish()
        bad = setup_for(tmp_path / "b", Origin.provider)
        bad.publish_edited(_set(("rule_list", "source_sha256"), "b" * 64))
        never = setup_for(tmp_path / "c", Origin.benchhand)
        never.publish()

        report = load_rule_lists(host, [good.source, bad.source, never.source])

        assert [loaded.source for loaded in report.lists] == [good.source]
        assert [f.code for f in report.findings] == ["cel.bundle.stale"]
        assert named(report) == [
            *PROFILE_FILES,  # once for the scope, though two lists share it
            ("package", LIST),
            ("package", BUNDLE),
            ("provider", LIST),
            ("provider", BUNDLE),
        ]
        assert report.providers == ()  # the provider's list was refused, not applied

    def test_a_providers_list_must_name_its_provider(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        nameless = RuleListSource(Origin.provider, RuleListKind.dispatch, LIST, setup.root)

        with pytest.raises(ValueError, match="names its provider"):
            load_rule_list(host, nameless)
        with pytest.raises(ValueError, match="only a provider's list"):
            RuleListSource(Origin.project, RuleListKind.dispatch, LIST, setup.root, "acme")

    @pytest.mark.parametrize("origin", [Origin.provider, Origin.project])
    def test_reads_through_opener(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: Origin
    ) -> None:
        setup = setup_for(tmp_path, origin)
        setup.publish()
        if origin is Origin.project:
            tool = call_report(setup.root)
        else:
            (tmp_path / "project").mkdir()
            tool = call_report(tmp_path / "project", provider=setup.root)
        opener = RecordingOpener(tool)
        list_file = setup.source.list_root / LIST
        original = list_file.read_bytes()

        def edit_list() -> None:
            list_file.write_text("# edited after its read\n", encoding="utf-8")

        opener.before[BUNDLE] = edit_list
        host = CelHost(DISPATCH)
        monkeypatch.setattr(host, "_profiles", NoOpen(Path(str(PACKAGED_PROFILES))))
        monkeypatch.setattr("benchhand_core.cel.bundle.read_regular", _unexpected_read)

        report = load_rule_list(host, setup.source, opener=opener)

        assert report.findings == ()
        # each reported input was opened through the opener exactly once, and nothing else was opened
        assert len(opener.opened) == len(report.read) == 5
        assert set(Counter(opener.opened).values()) == {1}
        stamped = {(item.root, item.path): item.sha256 for item in tool.inputs}
        # the stamp names a provider's file from its package folder's name on, the load from the folder in
        package = f"{setup.root.name}/"
        assert set(stamped) == {
            (None, path)
            if root is None
            else (NamedRoot(root), package + path if root == "provider" else path)
            for root, path in named(report)
        }
        # the list changed on disk after its read, and the stamp is the digest of the bytes evaluated
        assert list_file.read_bytes() != original
        list_key = (None, PROJECT_LIST) if origin is Origin.project else (NamedRoot.provider, package + LIST)
        assert stamped[list_key] == hashlib.sha256(original).hexdigest()
        result = evaluate_rule_list(host, report.lists[0], dispatch_activation("process"))
        assert result.value == "process-check"  # the declaration too came through the opener, at the load
        assert len(opener.opened) == 5

    def test_the_declaration_is_read_once_through_the_opener_and_reported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The packaged declaration is an input of the load (FR-046, FR-050): read once, through the opener, at
        the load, reported and stamped, and read again by the next load, never held from an earlier one."""
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish()
        (tmp_path / "project").mkdir()
        host = CelHost(DISPATCH)
        monkeypatch.setattr(host, "_profiles", NoOpen(Path(str(PACKAGED_PROFILES))))
        for _ in range(2):  # two tool calls, each its own load
            tool = call_report(tmp_path / "project", provider=setup.root)
            opener = RecordingOpener(tool)

            report = load_rule_list(host, setup.source, opener=opener)
            for family in ("process", "geometry"):
                evaluate_rule_list(host, report.lists[0], dispatch_activation(family))

            assert report.findings == ()
            assert [path.name for path in opener.opened].count(DECLARATION_FILE) == 1
            assert ("package", f"{PACKAGED}/{DECLARATION_FILE}") in named(report)
            stamped = {(item.root, item.path): item.sha256 for item in tool.inputs}
            declaration = Path(str(PACKAGED_PROFILES)) / DECLARATION_FILE
            assert (
                stamped[(NamedRoot.package, f"{PACKAGED}/{DECLARATION_FILE}")]
                == hashlib.sha256(declaration.read_bytes()).hexdigest()
            )

    def test_report_of_a_missing_list_names_what_was_read_before_it(
        self, tmp_path: Path, host: CelHost
    ) -> None:
        """A list that isn't there refuses the load, and the report keeps every file read before it (FR-050)."""
        good = setup_for(tmp_path / "a", Origin.benchhand)
        good.publish()
        absent = RuleListSource(Origin.provider, RuleListKind.dispatch, "absent.cel.toml", tmp_path, PROVIDER)

        report = load_rule_lists(host, [good.source, absent])

        assert [(f.code, f.host_path) for f in report.findings] == [
            ("cel.bundle.missing", "provider:absent.cel.toml")
        ]
        assert named(report) == [*PROFILE_FILES, ("package", LIST), ("package", BUNDLE)]
        assert [loaded.source for loaded in report.lists] == [good.source]

    def test_report_of_a_profile_outside_the_roots_of_the_call(self, tmp_path: Path, host: CelHost) -> None:
        setup = setup_for(tmp_path, Origin.provider)
        setup.publish()
        tool = call_report(tmp_path, provider=setup.root, package=False)

        report = load_rule_list(host, setup.source, opener=RecordingOpener(tool))

        assert [(f.code, f.subject) for f in report.findings] == [("cel.path.outside_root", SCOPE)]
        assert (report.read, report.lists) == ((), ())

    def test_load_leaves_record(self, tmp_path: Path, host: CelHost, selected: Path) -> None:
        project = Project(tmp_path / "project")
        before = project.snapshot()
        tool = call_report(project.root)

        report = load_rule_list(
            host, project.source, opener=RecordingOpener(tool), compiler=CountingCompiler()
        )

        assert report.findings == ()
        assert (
            project.snapshot(without_rules=True) == before
        )  # the other project files, sealed, released and the flow state
        assert set(project.snapshot()) - set(before) == {PROJECT_BUNDLE_PATH}
        assert [(item.root, item.path) for item in report.written] == [(None, PROJECT_BUNDLE_PATH)]

    def test_finding_secrets(
        self, tmp_path: Path, host: CelHost, celcheck: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        state = tmp_path / "state"
        state.mkdir()
        (state / "mac.key").write_text(f"key {SECRET}-KEY", encoding="utf-8")
        monkeypatch.setenv("BENCHHAND_STATE_DIR", str(state))
        findings: list[Finding] = []
        # a comment of the list's source, and the tool's error stream, through a compile that succeeds ...
        project = Project(tmp_path / "project")
        project.list_path.write_text(READS_BASIS + f"# {SECRET}-COMMENT\n", encoding="utf-8")
        noisy = fake_tool(tmp_path / "tool", f"sys.stderr.write({SECRET + '-STDERR'!r})", real=celcheck)
        select(monkeypatch, noisy)
        report = load_rule_list(host, project.source, compiler=CountingCompiler())
        findings += report.findings
        # ... and through one that fails and a bundle that is refused
        failing = Project(tmp_path / "failing")
        failing.list_path.write_text(f"# {SECRET}-COMMENT\nname = 'dispatch'\nrule = 1\n", encoding="utf-8")
        select(
            monkeypatch,
            fake_tool(tmp_path / "tool2", f"sys.stderr.write({SECRET + '-STDERR'!r})\nsys.exit(1)"),
        )
        findings += load_rule_list(host, failing.source, compiler=CountingCompiler()).findings
        stale = setup_for(tmp_path / "stale", Origin.provider)
        stale.publish_edited(_set(("profile_sha256",), "a" * 64))
        findings += load_rule_list(host, stale.source).findings
        # an activation field that no explanation reads, and one that an explanation reads on purpose
        provider = loaded_list(host, setup_for(tmp_path / "quiet", Origin.provider))
        quiet = evaluate_rule_list(
            host, provider, dispatch_activation("interface.fit", basis=f"{SECRET}-BASIS")
        )
        read = evaluate_rule_list(
            host, report.lists[0], dispatch_activation("interface.fit", basis=f"{SECRET}-BASIS")
        )
        assert quiet.unknown is not None
        assert read.unknown is not None
        findings += [quiet.unknown]

        assert [f.code for f in findings] == [
            "cel.compile.failed",
            "cel.bundle.stale",
            "cel.dispatch.unknown",
        ]
        assert not [f for f in findings if SECRET in f.model_dump_json()]
        # the value an explanation reads on purpose shows only in that explanation's text, which the finding quotes
        assert read.explanation == f"no handler, basis {SECRET}-BASIS"
        assert read.unknown.message == read.explanation
        assert quiet.explanation == "no handler for family interface.fit"


def _unexpected_read(*args: object, **kwargs: object) -> bytes:
    raise AssertionError("a file was read without the caller's opener")
