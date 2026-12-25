# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 4 acceptance (docs/release/candidates.md): the record core of specs 003, 005, 006 and 007,
run from installed wheels outside this checkout. The release gate runs it as `pytest -m rc4`.

The project is a copy of the reference lamp-arm record converted to `design/` (the record_support.convert of the
core's own tests, which runs the installed wheels' `migrate`). Every tool call goes through the installed
`benchhand debug call TOOL --json`, the shipped registry and chain, and the test reads the envelope it prints. The
envelopes and the audit lines of each test are then checked against their contracts inside the installed wheels.

On that copy the wheels read and validate the record, validate its assembly structure and steps and report a
broken joint and a broken step, run the three profile tools of spec 005 through the chain (questions, check,
record, check), stage a build and seal it through spec 003's seal service, and pass `version.verify` on the
sealed version and fail it on a changed snapshot.

Left out because main does not give the wheels a public way to do it: a seal through the `version.seal` tool, whose
body is on main (#840) but which the chain's policy step refuses with `chain.policy.stage_unknown` until the flow
stage check ships (`bhn-ibwg`, rc.5), so the build is staged and sealed by Python calls of the storage service and
only the verify goes through a tool call, and a kernel build, so the staged build holds a written output and a
binary from a file.

The wheels come from tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's own.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from _rc_wheels import ROOT, UV, install_wheels, ok, run

CORE_TESTS = ROOT / "packages" / "benchhand-core" / "tests"
# record_support imports storage_run, a checkout tool the wheels don't hold: the script puts its folder on sys.path.
STORAGE_RUN = ROOT / "tools" / "storage_run"
LAMP_ARM_HW = ROOT / "reference" / "examples" / "lamp-arm" / "hw"
ASSEMBLY = "design/assembly.yaml"
PRODUCT = "design/product.yaml"
SEALED = ".benchhand/sealed/versions/v1"
CHECK_BUNDLE = ".benchhand/sealed/checks/v1/rc4-check"

# One xdist group, so `-n 4 --dist loadgroup` builds the module's venv once, on one worker (`task test-wheel`).
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.rc4,
    pytest.mark.xdist_group("rc4"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]

# Converts the prototype's lamp-arm hw/ to design/ with the installed wheels' migrate (sealed history stays out).
CONVERT = """
import sys
from pathlib import Path

import benchhand_core

sys.path[:0] = [sys.argv[1], sys.argv[5]]
from record_support import convert

assert not benchhand_core.__file__.startswith(sys.argv[4]), benchhand_core.__file__
convert(Path(sys.argv[2]), Path(sys.argv[3]))
"""

# Each envelope file passes the envelope contract and its stamp tool/provenance, and each audit line of the project
# passes tool/audit. Prints the audit's (tool, status) pairs in the order they were written.
CHECK = """
import json
import sys
from pathlib import Path

import benchhand_core
from benchhand_contracts import AuditEntry, Envelope, ProvenanceStamp
from benchhand_core.middleware.audit import AUDIT_PATH

assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
for path in sorted(Path(sys.argv[2]).glob("*.json")):
    wire = json.loads(path.read_text(encoding="utf-8"))
    Envelope.model_validate(wire)
    ProvenanceStamp.model_validate(wire["provenance"])
audit = []
for project in sys.argv[3:]:
    for log in sorted((Path(project) / AUDIT_PATH).glob("*.jsonl")):
        for line in log.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            AuditEntry.model_validate(entry)
            audit.append([entry["tool"], entry["status"]])
print(json.dumps(audit))
"""

# The assembly as the installed wheels' record reader types it, against record/assembly.
ASSEMBLY_SHAPE = """
import json
import sys
from pathlib import Path

from benchhand_core.record.store import load_record

assembly = load_record(Path(sys.argv[1])).assembly
print(json.dumps({
    "occurrences": len(assembly.occurrences),
    "subassemblies": len(assembly.subassemblies),
    "joints": len(assembly.joints),
    "operations": [operation.id for operation in assembly.operations],
}))
"""

# Spec 003's storage service: the setup, a build written by the staged-build writer (one output, one binary from
# the object store), one staged check result bound to the build's digest, and the seal. Prints what each returned.
STAGE_AND_SEAL = """
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import benchhand_core
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage import ProjectLayout
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.project_setup import SetupResult, setup
from benchhand_core.storage.seal import SealOutcome, seal
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import BuildWriter

assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
project, scratch = Path(sys.argv[2]), Path(sys.argv[3])
layout = ProjectLayout(project)
set_up = setup(layout)
assert isinstance(set_up, SetupResult), set_up.findings

store = FilesystemObjectStore(layout)
writer = BuildWriter.start(layout, "rc4-build")
writer.write_output("metrics/report.json", json.dumps({"written_by": "rc4"}).encode())
binary = scratch / "rc4.stl"
binary.write_bytes(b"solid rc4\\nendsolid rc4\\n")
writer.link_binary(store.put(binary), "parts/rc4.stl")
digest = writer.complete(snapshot(project), completed_at=datetime.now(UTC))

product = (project / "design" / "product.yaml").read_bytes()
staged = write_staged_result(
    layout,
    store,
    job_id="rc4-build",
    build_digest=digest,
    kind=BundleKind.checks,
    subject="rc4-check",
    files={"result.json": json.dumps({"status": "pass"}).encode()},
    inputs={"design/product.yaml": hashlib.sha256(product).hexdigest()},
)
sealed = seal(layout)
assert isinstance(sealed, SealOutcome), sealed.findings
design = project / "design"
snapshot_root = project / sealed.path / "record"
print(json.dumps({
    "setup": [finding.code for finding in set_up.findings],
    "staged": {"carried": staged.carried, "findings": [finding.code for finding in staged.findings]},
    "version": sealed.version,
    "path": sealed.path,
    "same_build": sealed.build_digest == digest,
    "carried": [entry.subject for entry in sealed.carried],
    "not_carried": list(sealed.not_carried),
    "staging_removed": list(sealed.staging_removed),
    "findings": [finding.code for finding in sealed.findings],
    "record_snapshot_is_design": {
        path.relative_to(snapshot_root).as_posix(): path.read_bytes() for path in snapshot_root.rglob("*") if path.is_file()
    } == {path.relative_to(design).as_posix(): path.read_bytes() for path in design.rglob("*") if path.is_file()},
}))
"""


class Calls:
    """Tool calls through the installed `benchhand debug call --json`, each envelope kept for the contract check."""

    def __init__(self, venv: Path, folder: Path) -> None:
        self.venv = venv
        self.folder = folder
        folder.mkdir()
        self.count = 0

    def __call__(self, project: Path, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        raw = json.dumps(arguments or {})
        done = run(
            project,
            self.venv / "bin" / "benchhand",
            "debug",
            "call",
            tool,
            raw,
            "--json",
            "--project",
            project,
        )
        # 0 for a pass and 1 for a fail or an error; the envelope on stdout says which, and the test judges that.
        assert done.returncode in (0, 1), f"{tool}:\n{done.stdout}{done.stderr}"
        wire = json.loads(done.stdout)
        self.count += 1
        (self.folder / f"{self.count:02d}-{tool}.json").write_text(done.stdout, encoding="utf-8")
        return wire

    def audit(self, *projects: Path) -> list[list[str]]:
        """The kept envelopes and the projects' audit lines, checked against their contracts in the installed
        wheels: the audit's (tool, status) pairs in order."""
        python = self.venv / "bin" / "python"
        return json.loads(ok(self.folder, python, "-c", CHECK, ROOT, self.folder, *projects))


def codes(wire: dict[str, Any]) -> list[tuple[str, str, str | None, str | None]]:
    """Each finding of an envelope as (code, severity, path, pointer)."""
    return [(f["code"], f["severity"], f.get("path"), f.get("pointer")) for f in wire.get("findings", [])]


def profile_answers(questions: dict[str, Any]) -> dict[str, Any]:
    """`project.record_profile`'s arguments: the default accepted for every field `project.questions` says
    applies, nested by the field's path as the input contract nests them."""
    answers: dict[str, Any] = {}
    for question in questions["questions"]:
        for field in question["fields"]:
            if question["applies"] and field["applies"]:
                *groups, leaf = field["field"].split("/")
                node = answers
                for group in groups:
                    node = node.setdefault(group, {})
                node[leaf] = {"accepted_default": True}
    return {"answers": answers}


def copy_project(source: Path, root: Path) -> Path:
    shutil.copytree(source, root, symlinks=True)
    return root


@pytest.fixture(scope="module")
def venv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh venv holding every workspace wheel: the release's, or ones built from this checkout."""
    return install_wheels(tmp_path_factory.mktemp("rc4"))


@pytest.fixture(scope="module")
def converted(venv: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The lamp-arm record as design/ of a project root, converted once by the installed wheels."""
    root = tmp_path_factory.mktemp("rc4-record")
    ok(root, venv / "bin" / "python", "-c", CONVERT, CORE_TESTS, LAMP_ARM_HW, root, ROOT, STORAGE_RUN)
    assert (root / PRODUCT).is_file()
    return root


@pytest.fixture
def project(converted: Path, tmp_path: Path) -> Path:
    """A copy of the converted record that a test may change."""
    root = tmp_path / "lamp-arm"
    shutil.copytree(converted / "design", root / "design")
    return root


@pytest.fixture
def calls(venv: Path, tmp_path: Path) -> Calls:
    return Calls(venv, tmp_path / "envelopes")


@pytest.fixture
def sealed(venv: Path, project: Path, calls: Calls, tmp_path: Path) -> dict[str, Any]:
    """The project with its profile recorded through the tools, then a build staged and sealed as v1."""
    recorded = calls(
        project, "project.record_profile", profile_answers(calls(project, "project.questions")["payload"])
    )
    assert recorded["status"] == "ok", codes(recorded)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    return json.loads(ok(project, venv / "bin" / "python", "-c", STAGE_AND_SEAL, ROOT, project, scratch))


def test_the_record_reads_and_validates(project: Path, calls: Calls) -> None:
    read = calls(project, "record.read", {"path": PRODUCT})
    assert (read["status"], codes(read)) == ("ok", []), read
    data = (project / PRODUCT).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    assert read["payload"] == {"path": PRODUCT, "text": data.decode("utf-8"), "sha256": digest}
    assert [entry["path"] for entry in read["provenance"]["inputs"]] == [PRODUCT]

    validated = calls(project, "record.validate")
    assert (validated["status"], validated["verdict"], codes(validated)) == ("ok", "pass", [])

    (project / PRODUCT).write_text("product: [unclosed\n", encoding="utf-8")
    broken = calls(project, "record.validate")
    assert broken["verdict"] == "fail"
    assert "record.unreadable" in {code for code, *_ in codes(broken)}, codes(broken)
    assert calls.audit(project) == [
        ["record.read", "ok"],
        ["record.validate", "ok"],
        ["record.validate", "ok"],
    ]


def test_the_assembly_structure_and_steps_validate(
    venv: Path, project: Path, calls: Calls, tmp_path: Path
) -> None:
    shape = json.loads(ok(project, venv / "bin" / "python", "-c", ASSEMBLY_SHAPE, project))
    assert (shape["occurrences"], shape["subassemblies"], shape["joints"]) == (3, 2, 12), shape
    assert len(shape["operations"]) == 9 and shape["operations"][4] == "ring_base", shape
    clean = calls(project, "record.validate")
    assert (clean["verdict"], codes(clean)) == ("pass", [])

    # The structure: a joint whose child is no part of the record. The steps: the base ring retained on the elbow
    # pin, which isn't installed in the base yet.
    edits = {
        "joint": (
            "    parent: LMP-0001\n    child: LMP-0002\n",
            "    parent: LMP-0001\n    child: LMP-0099\n",
        ),
        "step": (
            '    part: "@ring-base"\n    into: LMP-0005\n',
            '    part: "@ring-base"\n    into: LMP-0006\n',
        ),
    }
    broken = {}
    for name, (before, after) in edits.items():
        copy = tmp_path / name
        shutil.copytree(project / "design", copy / "design")
        text = (copy / ASSEMBLY).read_text(encoding="utf-8")
        assert text.count(before) == 1, name
        (copy / ASSEMBLY).write_text(text.replace(before, after), encoding="utf-8")
        broken[name] = calls(copy, "record.validate")
    assert codes(broken["joint"]) == [("assembly.joint_reference", "error", ASSEMBLY, "/joints/0/child")]
    assert codes(broken["step"]) == [("assembly.into_absent", "error", ASSEMBLY, "/operations/4")]
    assert {wire["verdict"] for wire in broken.values()} == {"fail"}
    assert len(calls.audit(project, *(tmp_path / name for name in edits))) == 3


def test_the_profile_tools_run_through_the_chain(project: Path, calls: Calls) -> None:
    questions = calls(project, "project.questions")
    assert (questions["status"], codes(questions)) == ("ok", [])
    asked = questions["payload"]["questions"]
    assert [question["number"] for question in asked] == list(range(1, 9))
    storage = {field["field"]: field for question in asked for field in question["fields"]}[
        "storage/sealed_binaries"
    ]
    assert (storage["applies"], storage["default"]) == (True, "ignored")

    before = calls(project, "project.check_profile")
    assert (before["status"], before["verdict"], before["payload"]["verdict"]) == ("ok", "fail", "fail")
    assert ("profile.not_asked", "error", PRODUCT, "/flow/profile/asked/storage~1sealed_binaries") in codes(
        before
    )

    arguments = profile_answers(questions["payload"])
    recorded = calls(project, "project.record_profile", arguments)
    assert (recorded["status"], codes(recorded)) == ("ok", []), codes(recorded)
    decision = recorded["payload"]["decision"]
    assert decision == "DR-011"
    assert set(recorded["payload"]["asked"].values()) == {"asked-accepted-default"}
    assert "storage/sealed_binaries" in recorded["payload"]["asked"]
    assert [path.name for path in (project / "design" / "decisions").glob(f"{decision}-*.md")], decision

    after = calls(project, "project.check_profile")
    assert (after["status"], after["verdict"], codes(after)) == ("ok", "pass", [])
    assert after["payload"] == {"verdict": "pass", "findings": []}
    validated = calls(project, "record.validate")
    assert (validated["verdict"], codes(validated)) == ("pass", [])
    assert [tool for tool, _status in calls.audit(project)] == [
        "project.questions",
        "project.check_profile",
        "project.record_profile",
        "project.check_profile",
        "record.validate",
    ]


def test_a_build_is_staged_and_sealed_through_the_seal_service(
    sealed: dict[str, Any], project: Path, calls: Calls
) -> None:
    assert sealed["staged"] == {"carried": True, "findings": []}
    assert (sealed["version"], sealed["path"], sealed["same_build"]) == ("v1", SEALED, True)
    assert (sealed["carried"], sealed["not_carried"]) == (["rc4-check"], [])
    assert sealed["staging_removed"] == ["rc4-build"]
    assert sealed["findings"] == []
    assert sealed["record_snapshot_is_design"] is True
    # The fixture's two tool calls, their envelopes and audit lines against the contracts in the installed wheels.
    assert calls.audit(project) == [["project.questions", "ok"], ["project.record_profile", "ok"]]


def test_version_verify_passes_on_the_sealed_version(
    sealed: dict[str, Any], project: Path, calls: Calls, tmp_path: Path
) -> None:
    verified = calls(project, "version.verify", {"version": sealed["version"]})
    assert (verified["status"], verified["verdict"], codes(verified)) == ("ok", "pass", [])
    assert verified["payload"] == {
        "bundles": [{"path": SEALED, "verdict": "pass"}, {"path": CHECK_BUNDLE, "verdict": "pass"}],
        "findings": [],
    }

    changed = copy_project(project, tmp_path / "changed")
    with (changed / SEALED / "record" / "product.yaml").open("a", encoding="utf-8") as handle:
        handle.write("# changed after the seal\n")
    refused = calls(changed, "version.verify", {"version": sealed["version"]})
    assert (refused["status"], refused["verdict"]) == ("ok", "fail")
    assert codes(refused) == [("version.file_changed", "error", f"{SEALED}/record/product.yaml", None)]
    assert [bundle["verdict"] for bundle in refused["payload"]["bundles"]] == ["fail", "pass"]
    # `changed` is a copy of `project` made after the first verify, so its audit starts with the same three lines.
    assert calls.audit(project, changed) == [
        ["project.questions", "ok"],
        ["project.record_profile", "ok"],
        ["version.verify", "ok"],
        ["project.questions", "ok"],
        ["project.record_profile", "ok"],
        ["version.verify", "ok"],
        ["version.verify", "ok"],
    ]
