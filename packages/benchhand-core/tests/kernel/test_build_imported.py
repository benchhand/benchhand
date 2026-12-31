# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version whose parts are imported STEP files is built and attached like one whose parts are modelled
(design-v8.7 §§1, 2, 5 Build, 9 Part cache; bead bhn-jathi).

A part whose ``part.toml`` names ``step = "part.step"`` and no ``model`` is sent to its kernel with its STEP file as
its model and ``modelFormat`` ``step``, the file among its ``sources`` by the sha256 the saved version lists. The
kernel reads, writes back, measures and depicts it as a built part (``providers/kernel`` ``test_imported.py``), so
its STEP is published as ``step/<PN>.step``, the product and the viewer place it, its process plugin's checks and
print files run on it, and its part-cache key holds its STEP's digest. The lamp is saved with every part, or two of
them, imported: each part's ``model.py`` is replaced by a STEP file and its ``[parameters]`` and ``[inputs]`` are
dropped. The kernel is the in-process stand-in of ``kernel/test_attach.py``, whose STEP is a digest of the file it
was sent, so the bytes a build publishes are the bytes its kernel read."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Collection
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import KernelPartRequest
from benchhand_core.kernel import build_job
from benchhand_core.kernel.attach import ATTACHED, Attached, AttachedBuild, attach, attached_build
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from project.save_support import LAMP_FDM, World, saved, world

from kernel.test_build_job import MADE
from kernel.test_build_lock import Launching
from kernel.test_build_process import FDM_CHECKS
from kernel.test_build_reuse import LAMP_PARTS, Accessor

STEP = "part.step"


def _step_bytes(pn: str, revision: str = "a") -> bytes:
    return f"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n/* {pn}, imported, revision {revision} */\nENDSEC;\n".encode()


def _imported_part_toml(text: str) -> str:
    """``text``, a lamp ``part.toml``, with ``step = "part.step"`` for its ``model`` and no ``[parameters]`` or
    ``[inputs]`` table: an imported part has no model to read them."""
    kept: list[str] = []
    skipping = False
    for line in text.splitlines():
        header = line.strip()
        if header.startswith("["):
            skipping = header in ("[parameters]", "[inputs]")
        if skipping:
            continue
        kept.append(f'step = "{STEP}"' if header.startswith("model = ") else line)
    return "\n".join(kept) + "\n"


def imported_lamp(tmp_path: Path, imported: Collection[str]) -> World:
    """The lamp with each part of ``imported`` imported as STEP, committed in its repository."""
    source = tmp_path / "source"
    shutil.copytree(LAMP_FDM, source, ignore=shutil.ignore_patterns("__pycache__"))
    for pn in imported:
        folder = source / "parts" / pn
        (folder / "model.py").unlink()
        (folder / STEP).write_bytes(_step_bytes(pn))
        toml = folder / "part.toml"
        toml.write_text(_imported_part_toml(toml.read_text(encoding="utf-8")), encoding="utf-8")
    return world(tmp_path, source=source)


def _build(project: World, version: str, kernel: Launching | None = None) -> tuple[BuildDone, Launching]:
    kernel = Launching() if kernel is None else kernel
    call = BuildCall(version, new_ulid(), processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel))
    done = build_version(project.open(), kernel, call, Accessor())
    assert isinstance(done, BuildDone), done
    return done, kernel


def _sent(kernel: Launching) -> dict[str, KernelPartRequest]:
    return {part.pn: part for stage in kernel.sent for part in stage.parts}


def _json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _checks(done: BuildDone) -> dict[tuple[str, str], dict[str, Any]]:
    found = _json(done.job.folder / "checks.json")["checks"]
    return {(each["check"], each["subject"]): each for each in found}


def _attached(project: World, done: BuildDone, commit: pygit2.Oid) -> dict[str, str]:
    """The roles of the build ``done`` of the version commit ``commit``, which attach makes its version's build, with
    their sha256."""
    outcome = attach(project.open(), done)
    assert isinstance(outcome, Attached), outcome
    assert outcome.outcome == ATTACHED
    store = find_store(project.folder)
    assert isinstance(store, Store)
    whole = attached_build(store, project.open().project_id, commit)
    assert isinstance(whole, AttachedBuild), whole
    return dict(whole.outputs)


def _assert_imported(sent: KernelPartRequest, done: BuildDone, pn: str) -> None:
    """``pn`` was sent as an imported part: its staged STEP is its model, listed among its sources by the sha256 of
    the bytes the version saved."""
    assert sent.model_format is not None and sent.model_format.value == "step"
    assert Path(sent.model) == (done.job.source / "parts" / pn / STEP).resolve()
    assert sent.sources is not None
    digest = hashlib.sha256(_step_bytes(pn)).hexdigest()
    assert sent.sources.files == {f"parts/{pn}/{STEP}": digest}


def test_a_version_whose_parts_are_all_imported_as_step_builds_and_attaches_with_their_step_files(
    tmp_path: Path,
) -> None:
    """PR-justified: design-v8.7 §2 lets a part be a STEP file, and the M3 gate's record holds only such parts; it is
    the one test that a STEP-only version is built at all, and not refused with build.request_invalid."""
    project = imported_lamp(tmp_path, LAMP_PARTS)
    version = saved(project.save("the imported lamp"))

    done, kernel = _build(project, version.version)

    assert not done.failed, done.errors
    assert [row["state"] for row in done.payload()["parts"]] == ["built"] * len(LAMP_PARTS)
    sent = _sent(kernel)
    assert sorted(sent) == LAMP_PARTS
    for pn in LAMP_PARTS:
        _assert_imported(sent[pn], done, pn)
    _assert_placed(kernel, LAMP_PARTS)
    outputs = _attached(project, done, version.version_commit)
    _assert_published(done, outputs, MADE)
    checks = _checks(done)
    assert checks[("outputs_present", "project")]["status"] == "pass"
    for pn in MADE:
        assert {("readback", pn), *((check, pn) for check in FDM_CHECKS)} <= set(checks)


def _assert_placed(kernel: Launching, parts: Collection[str]) -> None:
    """The assemble stage was sent the geometry of each part of ``parts``, each STEP the build verified."""
    ((_, _, assembled),) = kernel.assembles
    assert {each.pn for each in assembled.geometry} == set(parts)


def _assert_published(done: BuildDone, outputs: dict[str, str], made: Collection[str]) -> None:
    """The attached build holds the STEP of each part of ``made``, the one its kernel wrote from the imported file,
    its print files, and the product and viewer."""
    for pn in made:
        assert outputs[f"step/{pn}.step"] == _published(done, pn)
        assert {f"print/{pn}.3mf", f"print/{pn}.stl"} <= set(outputs)
    assert {"step/product.step", "viewer/product.glb", "viewer/index.html"} <= set(outputs)


def _published(done: BuildDone, pn: str) -> str:
    return hashlib.sha256((done.job.folder / "step" / f"{pn}.step").read_bytes()).hexdigest()


MIXED = ("LMP-0004", "LMP-0009")
"""The parts of the mixed lamp imported as STEP: a made FDM part and a bought one; the others keep their model."""


def test_a_version_that_mixes_imported_and_modelled_parts_builds_each_from_its_own_file_and_attaches(
    tmp_path: Path,
) -> None:
    """PR-justified: design-v8.7 §2, a project may mix modelled and imported parts; it is the one test that each kind
    is sent as itself in one build, and a model part sent as STEP would build nothing."""
    project = imported_lamp(tmp_path, MIXED)
    version = saved(project.save("the mixed lamp"))

    done, kernel = _build(project, version.version)

    assert not done.failed, done.errors
    sent = _sent(kernel)
    assert sorted(sent) == LAMP_PARTS
    for pn in LAMP_PARTS:
        if pn in MIXED:
            _assert_imported(sent[pn], done, pn)
        else:
            assert sent[pn].model_format is None
            assert Path(sent[pn].model).name == "model.py"
    _assert_placed(kernel, LAMP_PARTS)
    _assert_published(done, _attached(project, done, version.version_commit), MADE)


def test_an_imported_part_is_reused_while_its_step_file_holds_and_built_again_once_it_changes(
    tmp_path: Path,
) -> None:
    """PR-justified: design-v8.7 §9 Part cache, the key covers the part's `step` and its bytes; it is the one test
    that an edited STEP file misses, and a hit on stale bytes is false credit."""
    project = imported_lamp(tmp_path, MIXED)
    first = saved(project.save("the mixed lamp", version="0.1.0")).version
    _build(project, first)
    again, _ = _build(project, first)
    assert {row["state"] for row in again.payload()["parts"]} == {"reused"}
    (project.folder / "parts" / "LMP-0004" / STEP).write_bytes(_step_bytes("LMP-0004", "b"))
    second = saved(project.save("a new head shell", version="0.2.0")).version

    done, kernel = _build(project, second)

    assert [pn for stage in kernel.sent for pn in (each.pn for each in stage.parts)] == ["LMP-0004"]
    states = {row["pn"]: row["state"] for row in done.payload()["parts"]}
    assert states == {pn: "built" if pn == "LMP-0004" else "reused" for pn in LAMP_PARTS}
    rows = {row["pn"]: row for row in _json(done.job.folder / "receipt.json")["parts"]}
    assert rows["LMP-0004"]["key_document"]["files"] == {
        f"parts/LMP-0004/{STEP}": hashlib.sha256(_step_bytes("LMP-0004", "b")).hexdigest()
    }
    assert rows["LMP-0004"]["key_document"]["part"]["step"] == STEP


def test_an_imported_part_its_kernel_couldn_t_read_passes_no_check_on_a_measurement_nobody_made(
    tmp_path: Path,
) -> None:
    """PR-justified: constitution V, a check never passes without its evidence; it is the one test that an imported
    part's checks wait on its kernel's read-back, as a modelled part's do."""
    project = imported_lamp(tmp_path, LAMP_PARTS)
    version = saved(project.save("the imported lamp")).version

    done, _ = _build(project, version, Launching(failing=("LMP-0004",)))

    assert done.failed
    assert {row["pn"]: row["state"] for row in done.payload()["parts"]}["LMP-0004"] == "failed"
    judged = {check: each for (check, subject), each in _checks(done).items() if subject == "LMP-0004"}
    assert {"readback", "mass_target", *FDM_CHECKS} <= set(judged)
    assert {check: each["status"] for check, each in judged.items() if each["status"] == "pass"} == {}
    assert not (done.job.folder / "step" / "LMP-0004.step").exists()


def test_a_version_with_neither_a_model_nor_a_step_file_is_still_refused_before_dispatch(
    tmp_path: Path,
) -> None:
    """The refusal of a version with nothing to build names both kinds of geometry it looked for."""
    project = imported_lamp(tmp_path, LAMP_PARTS)
    for pn in LAMP_PARTS:
        toml = project.folder / "parts" / pn / "part.toml"
        toml.write_text(toml.read_text(encoding="utf-8").replace(f'step = "{STEP}"\n', ""), encoding="utf-8")
        (project.folder / "parts" / pn / STEP).unlink()
    version = saved(project.save("no geometry")).version
    kernel = Launching()

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid()), Accessor())

    assert isinstance(done, Finding), done
    assert (done.code, kernel.asked) == ("build.request_invalid", [])
    assert done.message == f"the version {version} holds no part with a model or a STEP file to build"


ALTERNATE = "alternate.step"
"""A second saved STEP file beside an imported part's declared one, holding another solid."""


def _linked_while_planned(monkeypatch: pytest.MonkeyPatch, pn: str) -> None:
    """Make ``pn``'s declared STEP in the job's staged source a link to its sibling :data:`ALTERNATE` while the build
    plans its stages, and put its own bytes back before any stage is sent, as an editor that swaps a file and swaps
    it back would."""
    planned = build_job.part_stages

    def linked(source: Path, *args: Any, **kwargs: Any) -> Any:
        declared = source / "parts" / pn / STEP
        kept = declared.read_bytes()
        declared.unlink()
        declared.symlink_to(ALTERNATE)
        try:
            return planned(source, *args, **kwargs)
        finally:
            declared.unlink()
            declared.write_bytes(kept)

    monkeypatch.setattr(build_job, "part_stages", linked)


def test_an_imported_part_whose_step_is_a_link_while_it_is_planned_never_publishes_the_file_it_links_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1412 review r1, P0: the declared manifest path is the part's identity. Planning once resolved the link and
    sent its sibling, which the saved version also lists, so the kernel verified and built the other solid and the
    build published it. The link refuses the part with build.path_refused, and nothing of the sibling is sent,
    published or credited."""
    pn = "LMP-0004"
    project = imported_lamp(tmp_path, MIXED)
    (project.folder / "parts" / pn / ALTERNATE).write_bytes(_step_bytes(pn, "alternate"))
    version = saved(project.save("a shell with a spare STEP")).version
    _linked_while_planned(monkeypatch, pn)

    done, kernel = _build(project, version)

    assert all(Path(each.model).name != ALTERNATE for each in _sent(kernel).values())
    assert pn not in _sent(kernel)
    rows = {row["pn"]: row for row in done.payload()["parts"]}
    assert (rows[pn]["state"], rows[pn]["error"]["code"]) == ("failed", "build.path_refused"), rows[pn]
    assert done.failed
    assert not (done.job.folder / "step" / f"{pn}.step").exists()
    assert not (done.job.folder / "receipt.json").exists()


FEATURES_TABLE = """
[features.end_face]
kind = "plane_face"
patches = [{ support_type = "plane", point_mm = [0.0, 0.0, 0.5], normal = [0.0, 0.0, 1.0] }]

[features.bore]
kind = "bore"
patches = [
  { support_type = "cylinder", point_mm = [0.0, 2.0, 0.0], normal = [0.0, -1.0, 0.0] },
  { support_type = "cone", point_mm = [0.0, 2.25, 0.25], normal = [0.0, -0.7071067811865476, -0.7071067811865476], region = "lead_in" },
]
"""
"""A ``[features]`` table of an imported part (bead bhn-4umo9): an end face, and a bore with its lead-in chamfer."""


def test_an_imported_part_s_features_table_is_sent_to_its_kernel_as_its_record_features(
    tmp_path: Path,
) -> None:
    """The kernel checks the table against the STEP it reads back and writes it as the part's features, so the build
    sends it whole, with the part's STEP; an imported part without one is sent none."""
    project = imported_lamp(tmp_path, LAMP_PARTS)
    first, *others = LAMP_PARTS
    toml = project.folder / "parts" / first / "part.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + FEATURES_TABLE, encoding="utf-8")
    version = saved(project.save("an imported part with its features"))

    _done, kernel = _build(project, version.version)

    sent = _sent(kernel)
    stated = sent[first].record_features
    assert stated is not None
    assert stated.model_dump(mode="json", exclude_none=True) == {
        "end_face": {
            "kind": "plane_face",
            "patches": [{"support_type": "plane", "point_mm": [0.0, 0.0, 0.5], "normal": [0.0, 0.0, 1.0]}],
        },
        "bore": {
            "kind": "bore",
            "patches": [
                {"support_type": "cylinder", "point_mm": [0.0, 2.0, 0.0], "normal": [0.0, -1.0, 0.0]},
                {
                    "support_type": "cone",
                    "point_mm": [0.0, 2.25, 0.25],
                    "normal": [0.0, -0.7071067811865476, -0.7071067811865476],
                    "region": "lead_in",
                },
            ],
        },
    }
    assert [sent[pn].record_features for pn in others] == [None] * len(others)


@pytest.mark.parametrize(
    ("table", "says"),
    [
        (FEATURES_TABLE, "dependentRequired"),
        ('\n[features.end]\nkind = "hole"\npatches = [{ support_type = "plane", point_mm = [0, 0, 0], normal = [0, 0, 1] }]\n',
         "RecordFeatureKind"),
    ],
    ids=["beside a model", "an unchecked kind"],
)  # fmt: skip
def test_a_features_table_beside_a_model_or_of_a_kind_the_kernel_doesn_t_check_is_refused(
    tmp_path: Path, table: str, says: str
) -> None:
    """A part with a model takes its features from its drawing_features hook, so its part.toml states no table; and
    a kind the kernel has no geometry check for would be credited unchecked, so the schema refuses it."""
    from benchhand_core.project.load import load_part

    project = imported_lamp(tmp_path, [] if "hole" not in table else LAMP_PARTS)
    pn = LAMP_PARTS[0]
    toml = project.folder / "parts" / pn / "part.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + table, encoding="utf-8")

    loaded = load_part(project.folder, pn)

    assert loaded.model is None
    assert [each.code for each in loaded.findings] == ["record.schema"], loaded.findings
    assert says in loaded.findings[0].message
