# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The service-class table and its scope judgement (spec 007, FR-032, FR-033, SC-009; IR-049).

The oracle is service_scope.412b5d9.json, the prototype's `in_release_scope` answer and SERVICE_POLICY values at
release.toml reference_commit 412b5d9, written by capture_service_scope_412b5d9.py. The scope halves of
reference/skills/cad-record/tests/test_evidence.py:753, :756, :768, :782, :791 and :795 are ported below.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import shutil
import subprocess
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import replace
from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.common_schema import EvidenceLevel, ServiceClass
from benchhand_contracts.models.record.service_scope_schema import (
    ServiceScopeTable,
)
from benchhand_core.record import contracts, formats
from benchhand_core.record.evidence import scope
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.use_case import assess_use_case
from benchhand_core.record.evidence.view import RecordView, view
from benchhand_core.record.evidence.waivers import WaiverScope, service_class, waiver_problem
from benchhand_core.record.store import load_record
from benchhand_core.storage.observed import observing_packaged
from repo_support import CHECKOUT

ORACLE = json.loads((Path(__file__).parent / "service_scope.412b5d9.json").read_text(encoding="utf-8"))
LEVELS: list[str] = ORACLE["levels"]
NO_CLASS: str = ORACLE["no_class"]
CLASSES = sorted(ORACLE["classes"])
RECORD_CLASSES = {member.value for member in ServiceClass} - {"unknown"}
REPO = CHECKOUT
TABLE = REPO / "packages/benchhand-core/src/benchhand_core/record/evidence/data/service-scope.yaml"
# the generated contract artifacts, which may spell the classes out (`generated` in the Taskfile's contracts-drift)
GENERATED = (
    *(
        f"packages/benchhand-contracts/src/benchhand_contracts/{kind}/"
        for kind in ("models", "schemas", "examples", "tools")
    ),
    "ui/shared/contracts/",
)
UNKNOWN_CLASS = "the service class is unknown"
TODAY = date(2026, 6, 1)
CLASS_WORD = re.compile(rf"\b(?:{'|'.join(sorted(RECORD_CLASSES))})\b")
ENUM = ServiceClass.__name__
EVIDENCE_SRC = "packages/benchhand-core/src/benchhand_core/record/evidence"
# The one-class rules that are distinct policies, not a class list (review round 1, PR #165). Each keys on the
# recorded class, not the table, so a refused table can't lift it: a safety-critical use case needs its standards
# and approval authority (use_case.py, manufacturing_intent.py:2350), and none of its mandatory requirements or
# critical findings can be waived (waivers.py, evidence.py:360-369). A flow profile can't turn a check off or
# light for a safety-critical use case (spec 005, profile.conflict `safety_off`; record/profile/conflicts.py).
ALLOWED_CLASS_REFERENCES = Counter(
    {
        (f"{EVIDENCE_SRC}/use_case.py", "safety_critical"): 1,
        (f"{EVIDENCE_SRC}/waivers.py", "safety_critical"): 1,
        ("packages/benchhand-core/src/benchhand_core/record/profile/conflicts.py", "safety_critical"): 1,
    }
)
# an approved waiver of the lamp-arm record (test_evidence.py `waiver`)
WAIVER = {
    "decision": "DR-005",
    "subject": {"PN": "LMP-0001"},
    "criterion": "TST",
    "operating_envelope": "TST",
    "valid_until": "2026-12-31",
    "reason": "TST",
    "consequence": "TST",
    "authority": "the owner",
}

# reference/skills/cad-record/tests/test_evidence.py:54-58 and the levels of those obligations
CREEP = "engineering.creep"
STRENGTH = "engineering.strength"
TRIAL = {"family": "process.fdm.trial", "level": "physically_validated"}
EXPORT = {"family": "export.3mf", "level": "cad_valid"}


def shipped_data() -> dict[str, Any]:
    raw = (files("benchhand_core.record.evidence") / "data" / scope.TABLE_FILE).read_bytes()
    return yaml.safe_load(raw)


def table_of(data: Any) -> scope.ScopeTable:
    return scope.read_table(yaml.safe_dump(data).encode("utf-8"))


def obligation(family: str, level: str) -> dict[str, str]:
    return {"family": family, "level": level}


def with_class(record: RecordView, value: str) -> RecordView:
    use_case = {**record.use_case, "service_class": {"status": "known", "value": value}}
    return replace(record, product={**record.product, "use_case": use_case})


def finding_codes(root: Path) -> set[str]:
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    return {finding.code for finding in assess(record, built, TODAY).findings}


@pytest.fixture
def shipped_as(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Ship `raw` as the package's table for one test: the loader reads it through its real path."""

    def ship(raw: bytes | None) -> None:
        """Ship `raw`, or no table at all for None."""
        (tmp_path / "data").mkdir(exist_ok=True)
        if raw is not None:
            (tmp_path / "data" / scope.TABLE_FILE).write_bytes(raw)
        monkeypatch.setattr(scope, "files", lambda _package: tmp_path)
        scope._loaded.cache_clear()

    yield ship
    scope._loaded.cache_clear()


# --- the shipped table ------------------------------------------------------------------------------------------


def test_the_shipped_table_keeps_its_contract() -> None:
    data = shipped_data()
    assert contracts.violations(scope.CONTRACT, data) == []
    assert ServiceScopeTable.model_validate(data).always_in_scope == ["requirement.", "policy."]
    assert scope.shipped().findings == ()


def test_the_table_is_read_once_per_process(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[str] = []
    real = scope.files

    def counted(package: str) -> Any:
        reads.append(package)
        return real(package)

    monkeypatch.setattr(scope, "files", counted)
    scope._loaded.cache_clear()
    try:
        assert scope.shipped().findings == ()
        assert scope.in_scope(obligation(CREEP, "cad_valid"), "production")
        assert scope.service_classes() == scope.shipped().classes
    finally:
        scope._loaded.cache_clear()
    assert len(reads) == 1


def test_each_use_of_the_cached_table_tells_the_observer_the_digest_of_the_bytes_its_load_parsed(
    lamp_arm: Path, shipped_as: Any, tmp_path: Path
) -> None:
    """bhn-f9nh r1, P3, ported from the evidence tools' stamp test (M5.7b). No kept tool asks the table now
    (``record.validate``'s downgrade check reads the recorded class only), so this drives ``waivers.service_class``
    itself: one read and one digest. The table
    loads once a process; a later use tells the packaged-read observer, which stamps a tool's inputs, the bytes that
    load parsed, without reading the file again, though it changed since."""
    raw = (files("benchhand_core.record.evidence") / "data" / scope.TABLE_FILE).read_bytes()
    shipped_as(raw)
    table = tmp_path / "data" / scope.TABLE_FILE
    told: list[tuple[Path, str]] = []

    with observing_packaged(lambda path, sha256: told.append((path, sha256))):
        first = service_class(with_class(view(load_record(lamp_arm)), "production"))
        table.write_bytes(raw + b"# changed after the load\n")
        second = scope.service_classes()

    parsed = hashlib.sha256(raw).hexdigest()
    assert first == "production"
    assert "production" in second
    assert told == [(table, parsed), (table, parsed)]
    assert hashlib.sha256(table.read_bytes()).hexdigest() != parsed


def test_the_shipped_table_is_a_detached_snapshot() -> None:
    """A caller that changes what shipped() handed it changes no later answer."""
    handed = scope.shipped()
    assert handed.table is not None
    handed.table.always_in_scope.clear()
    appearance = handed.table.classes[ServiceClass.appearance_concept]
    assert isinstance(appearance.families, list)
    appearance.families.append("engineering.")
    appearance.levels.append(EvidenceLevel.physically_validated)
    assert scope.in_scope(obligation("requirement.REQ-001", "physically_validated"), "appearance_concept")
    assert not scope.in_scope(obligation(CREEP, "cad_valid"), "appearance_concept")
    again = scope.shipped().table
    assert again is not None and again.always_in_scope == ["requirement.", "policy."]


def test_a_refused_table_hands_out_detached_findings(shipped_as: Any) -> None:
    shipped_as(b"classes: [")
    handed = scope.shipped().findings
    handed[0].code = "evidence.tampered"
    handed[0].message = "tampered"
    assert [(f.code, f.message) for f in scope.shipped().findings] == [(scope.TABLE_REFUSED, scope.REFUSAL)]


def test_the_class_keys_are_the_record_service_classes_without_unknown() -> None:
    assert set(scope.service_classes()) == RECORD_CLASSES
    assert len(scope.service_classes()) == len(RECORD_CLASSES)


@pytest.mark.parametrize("name", CLASSES)
def test_each_class_policy_equals_the_prototype(name: str) -> None:
    """FR-032: families, levels, claims and trial are SERVICE_POLICY's; waivers is false exactly where a waiver
    draws release.waiver_forbidden (evidence.py:568-577)."""
    captured = ORACLE["classes"][name]
    policy = scope.policy(name)
    assert policy is not None
    assert policy.families == (captured["family_prefixes"] or "all")
    assert [level.value for level in policy.levels] == captured["levels"]
    assert [level.value for level in policy.claims] == captured["claims"]
    assert policy.trial is captured["trial"]
    forbidden = any("release.waiver_forbidden" in codes for codes in captured["waivers"].values())
    assert policy.waivers is not forbidden
    if policy.waivers:
        physical = captured["waivers"]["physically_validated"]
        assert ("release.trial_not_permitted" in physical) is not policy.trial


def test_the_table_covers_the_prototype_classes() -> None:
    assert set(CLASSES) == set(scope.service_classes())


def test_a_policy_is_a_copy() -> None:
    policy = scope.policy("appearance_concept")
    assert policy is not None and isinstance(policy.families, list)
    policy.families.append("engineering.")
    assert not scope.in_scope(obligation(CREEP, "cad_valid"), "appearance_concept")


# --- the scope judgement ----------------------------------------------------------------------------------------


def test_the_scope_judgement_equals_the_prototype_for_every_family_level_and_class() -> None:
    """SC-009: every family required_checks emits, at every level, for every class and for no class."""
    differing = [
        (family, level, name, expected)
        for family, by_level in ORACLE["scope"].items()
        for level, by_class in by_level.items()
        for name, expected in by_class.items()
        if scope.in_scope(obligation(family, level), None if name == NO_CLASS else name) is not expected
    ]
    assert differing == []
    assert set(LEVELS) == {level for by_level in ORACLE["scope"].values() for level in by_level}


@pytest.mark.parametrize("name", CLASSES)
def test_requirement_and_policy_families_are_in_scope_for_every_class(name: str) -> None:
    for prefix in ("requirement.", "policy."):
        for level in LEVELS:
            assert scope.in_scope(obligation(f"{prefix}{level}", level), name)
            assert scope.in_scope(obligation(f"{prefix}any_family", level), name)


@pytest.mark.parametrize("unknown", [None, "", "unknown", "bespoke_class"])
def test_an_unknown_or_absent_class_keeps_every_obligation_in_scope(unknown: str | None) -> None:
    for family in ORACLE["scope"]:
        for level in LEVELS:
            assert scope.in_scope(obligation(family, level), unknown), (family, level)


def test_the_judgement_takes_the_obligation_model() -> None:
    from benchhand_contracts.models.record.common_schema import Obligation

    model = Obligation.model_validate(
        {"id": "engineering.creep@TST-0001", "family": CREEP, "subject": {"PN": "TST-0001"},
         "level": "simulation_supported", "stage": "analysis", "basis": "TST-0001"}
    )  # fmt: skip
    assert not scope.in_scope(model, "appearance_concept")
    assert scope.in_scope(model, "functional_demo")


# --- the ported reference cases ---------------------------------------------------------------------------------


def test_with_no_service_class_every_obligation_is_in_scope() -> None:
    """test_evidence.py:753, the scope half: an unknown class leaves nothing out of scope. Its
    release.service_class finding is release packaging's."""
    for item in (obligation(CREEP, "simulation_supported"), TRIAL, EXPORT):
        assert scope.in_scope(item, None)
        assert scope.in_scope(item, "unknown")


def test_an_appearance_release_leaves_physical_and_engineering_obligations_out_of_scope() -> None:
    """test_evidence.py:756: creep and strength, and a physical trial, are out of scope for an appearance release,
    and an approved requirement's evidence is always in scope."""
    for family in (CREEP, STRENGTH):
        assert not any(scope.in_scope(obligation(family, level), "appearance_concept") for level in LEVELS)
    assert not scope.in_scope(TRIAL, "appearance_concept")
    requirement = obligation("requirement.physically_validated", "physically_validated")
    assert scope.in_scope(requirement, "appearance_concept"), (
        "an approved requirement's evidence is always in scope"
    )


@pytest.mark.parametrize("name", CLASSES)
def test_the_3mf_export_is_in_scope_for_every_service_class(name: str) -> None:
    """test_evidence.py:768: export.3mf is a make-stage check that every class lists."""
    assert scope.in_scope(EXPORT, name)


def test_a_fit_prototype_owes_its_trial_and_may_waive_it_as_a_trial() -> None:
    """test_evidence.py:782, the scope half: the trial is in scope for fit_assembly, which permits a trial."""
    assert scope.in_scope(TRIAL, "fit_assembly")
    policy = scope.policy("fit_assembly")
    assert policy is not None and policy.trial and policy.waivers


def test_production_is_never_a_trial_and_safety_critical_takes_no_waiver() -> None:
    """test_evidence.py:791, as table values: the release findings themselves are release packaging's."""
    production, safety = scope.policy("production"), scope.policy("safety_critical")
    assert production is not None and not production.trial and production.waivers
    assert safety is not None and not safety.trial and not safety.waivers


def test_a_class_claims_only_its_levels() -> None:
    """test_evidence.py:795, as table values: an appearance release claims no engineering evidence."""
    appearance, working = scope.policy("appearance_concept"), scope.policy("working_prototype")
    assert appearance is not None and working is not None
    assert "simulation_supported" not in {level.value for level in appearance.claims}
    assert "cad_valid" in {level.value for level in appearance.claims}
    assert "simulation_supported" in {level.value for level in working.claims}


# --- a malformed table ------------------------------------------------------------------------------------------


def _without_production(data: dict[str, Any]) -> None:
    del data["classes"]["production"]


def _with_unknown(data: dict[str, Any]) -> None:
    data["classes"]["unknown"] = copy.deepcopy(data["classes"]["production"])


def _without_claims(data: dict[str, Any]) -> None:
    del data["classes"]["fit_assembly"]["claims"]


def _repeated_level(data: dict[str, Any]) -> None:
    data["classes"]["production"]["levels"] = ["cad_valid", "cad_valid"]


def _bad_prefix(data: dict[str, Any]) -> None:
    data["always_in_scope"] = ["Requirement."]


def _without_always(data: dict[str, Any]) -> None:
    data["always_in_scope"] = []


def _without_policy(data: dict[str, Any]) -> None:
    data["always_in_scope"] = ["requirement."]


def _without_requirement(data: dict[str, Any]) -> None:
    data["always_in_scope"] = ["policy.", "intent."]


@pytest.mark.parametrize(
    "change",
    [
        _without_production,
        _with_unknown,
        _without_claims,
        _repeated_level,
        _bad_prefix,
        _without_always,
        _without_policy,
        _without_requirement,
    ],
)
def test_a_table_breaking_its_contract_or_classes_is_a_named_finding(change: Any) -> None:
    data = shipped_data()
    change(data)
    table = table_of(data)
    assert table.table is None
    assert [(f.code, f.severity.value, f.path, f.message) for f in table.findings] == [
        (scope.TABLE_REFUSED, "error", scope.TABLE_PATH, scope.REFUSAL)
    ]


@pytest.mark.parametrize("always", [[], ["requirement."], ["policy."]])
def test_a_table_without_both_mandatory_prefixes_takes_nothing_out_of_scope(always: list[str]) -> None:
    """FR-032: a table that drops `requirement.` or `policy.` is refused, so a physical requirement and a policy
    obligation stay in scope for an appearance release."""
    data = shipped_data()
    data["always_in_scope"] = always
    table = table_of(data)
    assert [f.code for f in table.findings] == [scope.TABLE_REFUSED]
    for family in ("requirement.REQ-001", "policy.approval"):
        assert table.in_scope(family, "physically_validated", "appearance_concept")


@pytest.mark.parametrize(
    "raw",
    [
        b'always_in_scope: [requirement., policy.]\nclasses: {}\n"\\ud800": 1\n',
        b'always_in_scope: [requirement., policy.]\nclasses:\n  "\\ud800": {}\n',
        b'always_in_scope: [requirement., policy.]\nclasses:\n  production: {"\\udc00": 1}\n',
        b'always_in_scope: [requirement., "policy.\\ud800"]\nclasses: {}\n',
    ],
)
def test_a_key_that_is_not_json_text_is_a_named_finding(raw: bytes) -> None:
    """A lone surrogate in a key or a value can't travel as I-JSON: the finding points only where the schema names,
    so its pointer is JSON text, and its fixed text quotes nothing of the table."""
    table = scope.read_table(raw)
    assert table.table is None
    [finding] = table.findings
    assert (finding.code, finding.message) == (scope.TABLE_REFUSED, scope.REFUSAL)
    assert not any(0xD800 <= ord(char) <= 0xDFFF for char in finding.pointer or "")
    json.loads(finding.model_dump_json().encode("utf-8"))


@pytest.mark.parametrize(
    "raw",
    [
        b"always_in_scope: &a [requirement., policy., *a]\nclasses: {}\n",
        b"always_in_scope: [requirement., policy.]\nclasses: &c {production: *c}\n",
    ],
)
def test_a_recursive_alias_is_a_named_finding(raw: bytes) -> None:
    """The table is parsed under the record reader's YAML bounds, so an alias that holds itself is refused before
    the schema walk sees it."""
    table = scope.read_table(raw)
    assert table.table is None
    assert [(f.code, f.message) for f in table.findings] == [(scope.TABLE_REFUSED, scope.REFUSAL)]


# the shipped table nests four levels deep: the document, classes, a class and its families
SHIPPED_DEPTH = 4


def aliased_table() -> bytes:
    """The shipped table with two classes taking their levels by alias: valid, nested as deep and with two aliases."""
    data = shipped_data()
    shared = data["classes"]["working_prototype"]["levels"]
    for name in ("production", "safety_critical"):
        assert data["classes"][name]["levels"] == shared
        data["classes"][name]["levels"] = shared
    raw = yaml.safe_dump(data).encode("utf-8")
    assert raw.count(b"*id") == 2
    return raw


@pytest.mark.parametrize(
    ("depth", "aliases", "accepted"),
    [(SHIPPED_DEPTH, 2, True), (SHIPPED_DEPTH - 1, 2, False), (SHIPPED_DEPTH, 1, False)],
)
def test_the_table_is_read_under_the_record_yaml_bounds(
    monkeypatch: pytest.MonkeyPatch, depth: int, aliases: int, accepted: bool
) -> None:
    """The table is read under the record reader's fixed depth and alias bounds, not a bound of its own: a valid
    table nested or aliased past them is refused with the fixed finding."""
    monkeypatch.setattr(formats, "MAX_YAML_DEPTH", depth)
    monkeypatch.setattr(formats, "MAX_YAML_ALIASES", aliases)
    table = scope.read_table(aliased_table())
    assert (table.table is not None) is accepted
    refused = [] if accepted else [(scope.TABLE_REFUSED, scope.REFUSAL)]
    assert [(f.code, f.message) for f in table.findings] == refused


@pytest.mark.parametrize("raw", [b"classes: [", b"\xff\xfe", b"a: 1\n---\nb: 2\n", b""])
def test_a_table_that_does_not_read_is_a_named_finding(raw: bytes) -> None:
    table = scope.read_table(raw)
    assert table.table is None
    assert [(f.code, f.message) for f in table.findings] == [(scope.TABLE_REFUSED, scope.REFUSAL)]


def test_a_missing_table_is_a_named_finding(shipped_as: Any) -> None:
    shipped_as(None)
    table = scope.shipped()
    assert table.table is None
    assert [(f.code, f.message) for f in table.findings] == [(scope.TABLE_REFUSED, scope.REFUSAL)]


def test_a_refused_table_keeps_every_obligation_in_scope_and_names_why(shipped_as: Any) -> None:
    shipped_as(b"classes: [")
    assert scope.service_classes() == ()
    assert scope.policy("production") is None
    assert scope.in_scope(obligation(CREEP, "simulation_supported"), "appearance_concept")
    assert [f.code for f in scope.shipped().findings] == [scope.TABLE_REFUSED]


# --- the consumers (FR-033) -------------------------------------------------------------------------------------


def test_the_assessment_takes_its_class_list_from_the_table(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A class the table keys is known to the assessment; take it out of the table and the assessment reads it as
    unknown, while a class the table still keys stays known. The loader refuses such a table, so the narrowed one
    stands in for the loaded table."""
    record = with_class(view(load_record(lamp_arm)), "production")
    assert service_class(record) == "production"
    assert UNKNOWN_CLASS not in assess_use_case(record).blocking
    data = shipped_data()
    _without_production(data)
    narrowed = scope.ScopeTable(ServiceScopeTable.model_validate(data))
    monkeypatch.setattr(scope, "_loaded", lambda: narrowed)
    assert service_class(record) is None
    assert UNKNOWN_CLASS in assess_use_case(record).blocking
    fit = with_class(record, "fit_assembly")
    assert service_class(fit) == "fit_assembly"
    assert UNKNOWN_CLASS not in assess_use_case(fit).blocking


def test_the_assessment_names_a_refused_table(built: tuple[Path, str], shipped_as: Any) -> None:
    root, _ = built
    assert scope.TABLE_REFUSED not in finding_codes(root)
    shipped_as(b"classes: [")
    assert scope.TABLE_REFUSED in finding_codes(root)


def test_a_refused_table_keeps_the_safety_critical_waiver_ban(lamp_arm: Path, shipped_as: Any) -> None:
    """Lead ruling, review round 1: a mandatory requirement or a critical finding of a safety_critical use case
    can't be waived (evidence.py:360-369), whatever the table's state."""
    record = with_class(view(load_record(lamp_arm)), "safety_critical")
    record = replace(
        record, requirements={**record.requirements, "REQ-901": {"id": "REQ-901", "priority": "must"}}
    )
    governed = WaiverScope(
        subject={"PN": "LMP-0001"},
        obligation="route.consistency@LMP-0001",
        family="route.consistency",
        obligation_requirements=("REQ-901",),
    )
    critical = WaiverScope(subject={"PN": "LMP-0001"}, critical=True)
    shipped_as(b"classes: [")
    assert service_class(record) is None
    for waived in (governed, critical):
        problem = waiver_problem(WAIVER, waived, record, TODAY)
        assert problem is not None and problem.code == "waiver.forbidden"
    # the same waiver stands for a class without the ban
    assert waiver_problem(WAIVER, governed, with_class(record, "production"), TODAY) is None


# --- one class list (FR-033) ------------------------------------------------------------------------------------


def _docstrings(tree: ast.AST) -> set[int]:
    """The ids of the docstring nodes of `tree`'s module, classes and functions."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _python_references(text: str) -> Iterator[str]:
    """The classes Python code names: in a string other than a docstring, or as an attribute such as
    ServiceClass.production. An identifier or a comment that spells a class names no class."""
    tree = ast.parse(text)
    docstrings = _docstrings(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or id(node) in docstrings:
            if isinstance(node, ast.Attribute) and node.attr in RECORD_CLASSES:
                yield node.attr
            continue
        if isinstance(node.value, str):
            yield from CLASS_WORD.findall(node.value)
        elif isinstance(node.value, bytes):
            yield from CLASS_WORD.findall(node.value.decode("utf-8", "replace"))


def class_references(root: Path, paths: Iterable[str]) -> Counter[tuple[str, str]]:
    """Each reference to a record service class in `paths` under `root`, by path and class: Python code as
    `_python_references` reads it, any other file by the class name as a whole word."""
    found: Counter[tuple[str, str]] = Counter()
    for path in paths:
        text = (root / path).read_bytes().decode("utf-8", "replace")
        names = _python_references(text) if path.endswith(".py") else CLASS_WORD.findall(text)
        found.update((path, name) for name in names)
    return found


def _reads_enum(text: str) -> bool:
    """Whether Python code names the record's class enum: imports it, or uses it by name or as an attribute."""
    for node in ast.walk(ast.parse(text)):
        named = (
            node.name if isinstance(node, ast.alias)
            else node.id if isinstance(node, ast.Name)
            else node.attr if isinstance(node, ast.Attribute)
            else None
        )  # fmt: skip
        if named == ENUM:
            return True
    return False


def enum_readers(root: Path, paths: Iterable[str]) -> set[str]:
    """The Python sources in `paths` under `root` that name the record's class enum."""
    return {path for path in paths if path.endswith(".py") and _reads_enum((root / path).read_text("utf-8"))}


def tracked_sources() -> list[str]:
    """The tracked package and UI sources, without the table and the generated contract artifacts."""
    git = shutil.which("git")
    assert git is not None
    listed = subprocess.run(
        [git, "ls-files", "-z", "--", ":(glob)packages/*/src/**", ":(glob)ui/**"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    table = str(TABLE.relative_to(REPO))
    assert table in listed
    return [path for path in listed if path and path != table and not path.startswith(GENERATED)]


def test_no_package_source_names_a_service_class_but_the_allowed_rules() -> None:
    """FR-033: outside the table and the generated contract artifacts, a package source names a class only in a
    rule the allowlist names, and only the table's module reads the record's class enum, so no other source can
    build a class list by walking it."""
    sources = tracked_sources()
    assert class_references(REPO, sources) == ALLOWED_CLASS_REFERENCES
    assert enum_readers(REPO, sources) == {f"{EVIDENCE_SRC}/scope.py"}


def test_the_guard_sees_a_class_list_split_across_files(tmp_path: Path) -> None:
    """A list spread one class per file is still seen, and a class spelled in an identifier, a comment or a
    docstring is not a reference."""
    (tmp_path / "a.py").write_text('RELEASE = "production"  # fit_assembly\n', encoding="utf-8")
    (tmp_path / "b.py").write_text(
        'def gate(safety_critical: str) -> bool:\n    """working_prototype"""\n'
        '    return safety_critical in {f"{ServiceClass.functional_demo}", "appearance_concept"}\n',
        encoding="utf-8",
    )
    (tmp_path / "c.yaml").write_text("classes: [working_prototype]\n", encoding="utf-8")
    (tmp_path / "d.py").write_text("from x import ServiceClass as S\nCLASSES = list(S)\n", encoding="utf-8")
    (tmp_path / "e.py").write_text("import x\nCLASSES = [*x.ServiceClass]\n", encoding="utf-8")
    (tmp_path / "f.py").write_text('RAW = b"safety_critical"\n', encoding="utf-8")
    paths = ["a.py", "b.py", "c.yaml", "d.py", "e.py", "f.py"]
    assert class_references(tmp_path, paths) == Counter(
        {
            ("a.py", "production"): 1,
            ("b.py", "functional_demo"): 1,
            ("b.py", "appearance_concept"): 1,
            ("c.yaml", "working_prototype"): 1,
            ("f.py", "safety_critical"): 1,
        }
    )
    assert enum_readers(tmp_path, paths) == {"b.py", "d.py", "e.py"}
