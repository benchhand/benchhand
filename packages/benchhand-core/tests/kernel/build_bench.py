# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bench of the build coordinator's tests: two fake kernel providers over spec 010's real host, spec 004's real
job service and the coordinator with its own chain (spec 016, research R16).

``preflight`` is the ``Preflight`` of a record whose made parts are ``pns``, with each part's header built the way
``build.prepare`` reads it and the input hashes of the bench project's record, ``INPUTS``; ``Bench.start`` gives a
preflight with no snapshot the private copy of the bench project's ``design/`` that ``build.prepare`` would have
taken (``with_snapshot``); ``RECORD`` is the made parts of the record a bench's calls build unless a test names
its own. ``Bench`` runs the fake providers of ``fixtures/fake_kernel_provider.py``, one process per lease, so each request
has a connection of its own and the log of each request names the process that served it. ``order`` is a two-part
``BuildOrder``, one part per kernel, assembled into one model; ``Bench.release`` ends the requests the providers
hold. The parent's finaliser is ``RAW_OUTPUT``: the parent's kept result is the build's own output, which the
``model.build`` body's chain finaliser would put in its envelope (T024)."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_contracts.models.provider.protocol_schema import ExportTree
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core.jobs import JobService
from benchhand_core.jobs.finalise import FINISHED_STATUSES, FinishedJob
from benchhand_core.kernel import header
from benchhand_core.kernel import keys as kernel_keys
from benchhand_core.kernel.build import Plan, Snapshot
from benchhand_core.kernel.coordinator import (
    BuildCoordinator,
    BuildOrder,
    ChildChain,
    PartOrder,
    Preflight,
    WorkerBound,
)
from benchhand_core.kernel.staging import BuiltPart
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.providers import Connection, ManagedProvider, ProviderFailure
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.deadlines import Deadlines
from benchhand_core.providers.process import Cancellation, ProviderProcess
from job_support import wait_until
from middleware.test_build import SHIPPED_FLAGS

FAKE = Path(__file__).resolve().parent.parent / "fixtures" / "fake_kernel_provider.py"
WAIT_SECONDS = 60.0
BUILD_CALL: dict[str, Any] = {"parts": ["LMP-0001", "LMP-0002"], "idempotency_key": "build:2026-12-18:01"}
"""The arguments of a model.build call, as the agent sent them."""
ASSEMBLY = b"assembly"
"""The bytes of the bench project's ``design/assembly.yaml``, written when the project has none."""
RECORD = tuple(f"LMP-{n:04d}" for n in range(1, 9))
"""The made parts of the record a bench's calls build, unless a test names its own."""


def model_source(pn: str) -> bytes:
    """The bytes of ``pn``'s ``model.py`` in the bench project's record."""
    return f"model {pn}".encode()


INPUTS = {
    "assembly.yaml": hashlib.sha256(ASSEMBLY).hexdigest(),
    **{f"parts/{pn}/model.py": hashlib.sha256(model_source(pn)).hexdigest() for pn in RECORD},
}
"""The input hashes of the bench project's record, ``storage.hashing.snapshot`` of its ``design/``: its
``assembly.yaml`` and the ``model.py`` of each part of ``RECORD``, which the fake providers read as they build."""
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
KERNELS = {"kernel-cadquery": "cadquery", "kernel-build123d": "build123d"}


class RawOutput:
    """The parent's finaliser in these tests: its kept result is the build's output as the build wrote it."""

    def finalise(self, finished: FinishedJob) -> bytes:
        return canonical_json(json.loads(finished.output or b"{}"))


RAW_OUTPUT = RawOutput()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest(name: str) -> ProviderManifest:
    return ProviderManifest.model_validate(
        {
            "name": name,
            "version": "1.0.0",
            "protocol": {"min": 1, "max": 1},
            "kinds": ["kernel"],
            "hooks": [{"kind": "kernel", "id": "build"}],
            "resident": False,
            "command": ["python", "fake_kernel_provider.py"],
            "environment": {"kind": "system"},
            "needs": {"freecad": False, "chromium": False, "network": False},
        }
    )


@dataclass
class FakeKernel:
    """What a `ManagedProvider` starts a fake kernel provider with, and the processes it started."""

    folder: Path
    declared: ProviderManifest
    config: dict[str, Any]
    processes: list[ProviderProcess] = field(default_factory=list)

    def __call__(
        self, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None] | None = None
    ) -> Connection | ProviderFailure:
        config = {"log": str(self.folder / "requests.log"), "release": str(self.folder), **self.config}
        process = ProviderProcess(
            [sys.executable, str(FAKE), json.dumps(config)], project_root=self.folder, on_spawn=on_spawn
        )
        self.processes.append(process)
        connection = Connection(process, self.declared, project_root=self.folder, deadlines=deadlines)
        try:
            connection.start()
        except ProviderFailure as failure:
            connection.close()
            return failure
        return connection

    def log(self) -> list[dict[str, Any]]:
        path = self.folder / "requests.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def requests(self) -> list[dict[str, Any]]:
        return [entry for entry in self.log() if "request" in entry]


def part(pn: str, provider: str, root: Path) -> PartOrder:
    path = f"design/parts/{pn}/model.py"
    request = {"pn": pn, "model": str(root / path), "kernel": KERNELS[provider], "expectedSolids": 1}
    return PartOrder(pn, provider, request, path, sha(model_source(pn)), "A")


def tree(model: str, pns: list[str]) -> ExportTree:
    leaves = [{"occurrence": pn.lower(), "pn": pn, "placement": IDENTITY} for pn in pns]
    node = {"label": model, "hidden": False, "children": leaves}
    return ExportTree.model_validate(
        {"model": model, "product": {"key": "product", **node}, "scene": {"key": "scene", **node}}
    )


def order(root: Path, *parts: tuple[str, str], workers: int = 4, trees: bool = True) -> BuildOrder:
    """A build of ``parts``, each a part number and its provider, assembled into the model ``lamp``."""
    chosen = parts or (("LMP-0001", "kernel-cadquery"), ("LMP-0002", "kernel-build123d"))
    orders = tuple(part(pn, provider, root) for pn, provider in chosen)
    built = [pn for pn, _ in chosen]
    return BuildOrder(
        requested=tuple(built),
        parts=orders,
        trees=(tree("lamp", built),) if trees else (),
        inputs=INPUTS,
        workers=workers,
    )


def preflight(
    pns: tuple[str, ...] = RECORD,
    inputs: dict[str, str] | None = None,
    build123d: tuple[str, ...] = ("LMP-0002",),
) -> Preflight:
    """The preflight of a record whose made parts are ``pns``: the headers of ``build123d`` name build123d, every
    other part's cadquery. ``inputs`` are the plan's input hashes, ``INPUTS`` unless given."""
    parts = []
    for pn in pns:
        kernel = "build123d" if pn in build123d else "cadquery"
        path = f"design/parts/{pn}/model.py"
        text = f'# /// script\n# requires-python = ">=3.12"\n# dependencies = ["{kernel}"]\n# ///\n'
        parts.append(header.PartHeader(pn, path, header.parse_header(text, path)))
    return Preflight(Plan(tuple(parts), header.group_by_kernel(parts), INPUTS if inputs is None else inputs))


def with_snapshot(checked: Preflight, project: Path, scratch: Path) -> Preflight:
    """``checked``, with the private copy of ``project``'s ``design/``, below ``scratch``, as its plan's snapshot when
    it holds none: the copy a real ``build.prepare`` keeps. A snapshot of another state than the plan's inputs holds the plan's
    inputs all the same, so the case is judged on the record, not on the stand-in."""
    if checked.plan.snapshot is not None:
        return checked
    taken = Snapshot.take(project, scratch)
    taken.inputs = dict(checked.plan.inputs)
    return Preflight(replace(checked.plan, snapshot=taken))


def artifact(name: str, role: str, data: bytes) -> VerifiedArtifact:
    return VerifiedArtifact(name, "application/octet-stream", role, len(data), sha(data), data)


def part_key(pn: str) -> str:
    """The current part key of ``pn`` in these tests."""
    return sha(f"key {pn}".encode())


def stored_part(
    pn: str, kernel: str = "cadquery", keys: tuple[str | None, str | None] | None = None
) -> BuiltPart:
    """A part a stored build stands in for, with its STEP, GLB and record, built with ``kernel`` in a build of the
    bench record's ``INPUTS``. ``keys`` is the part key its record carries and the current one, both
    ``part_key(pn)`` unless given; None is no key."""
    stored, current = keys or (part_key(pn), part_key(pn))
    step, glb = f"ISO-10303-21; stored {pn}".encode(), f"glTF stored {pn}".encode()
    record: dict[str, Any] = {
        "pn": pn,
        "kernel": {"name": kernel, "version": "1.0.0"},
        "outputs": [
            {"path": f"parts/{pn}.step", "sha256": sha(step), "step_data_sha256": sha(b"data of " + step)},
            {"path": f"parts/{pn}.glb", "sha256": sha(glb)},
        ],
        "metrics": {
            "volume_mm3": 1200.0,
            "solids": 1,
            "faces": 6,
            "bounds_mm": {"min": [0.0, 0.0, 0.0], "max": [20.0, 10.0, 6.0]},
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree"},
        "glb": {"faces": 6, "edges_node": 1},
        "warnings": [],
    }
    if stored is not None:
        record["part_key"] = stored
    record["inputs_digest"] = kernel_keys.inputs_digest(INPUTS)
    artifacts = {
        "step": artifact(f"parts/{pn}/part.step", "step", step),
        "glb": artifact(f"parts/{pn}/part.glb", "glb", glb),
        "part-build": artifact(f"parts/{pn}/build.json", "part-build", json.dumps(record).encode()),
    }
    return BuiltPart(pn, sha(f"model {pn}".encode()), artifacts, current, "A")


def context(project: Path) -> CallContext:
    return CallContext(
        project_root=project, session_id="s", call_id="c1", benchhand_version="0.3.0", surface=Surface.mcp
    )


class Bench:
    """The two fake kernel providers, a job service and its coordinator, for one project."""

    def __init__(
        self, project: Path, folder: Path, *, service: JobService, bound: int = 16, **configs: dict[str, Any]
    ) -> None:
        (project / "design").mkdir(exist_ok=True)
        if not (project / "design" / "assembly.yaml").exists():  # the bench's own record, not a real one
            (project / "design" / "assembly.yaml").write_bytes(ASSEMBLY)
            for pn in RECORD:
                (project / "design" / "parts" / pn).mkdir(parents=True, exist_ok=True)
                (project / "design" / "parts" / pn / "model.py").write_bytes(model_source(pn))
        self.project = project
        self.folder = folder
        self.service = service
        self.fakes: dict[str, FakeKernel] = {}
        self.providers: dict[str, ManagedProvider] = {}
        for name, kernel in KERNELS.items():
            place = folder / name
            place.mkdir(parents=True, exist_ok=True)
            config = {"kernel": kernel, **configs.get(kernel, {})}
            self.fakes[name] = FakeKernel(place, manifest(name), config)
            self.providers[name] = ManagedProvider(self.fakes[name].declared, self.fakes[name])
        self.coordinator = BuildCoordinator(
            service,
            self.providers,
            folder / "scratch",
            ChildChain(SHIPPED_FLAGS, SHIPPED_FLAGS),
            WorkerBound(bound),
        )

    def start(
        self,
        built: BuildOrder | None = None,
        call: dict[str, Any] | None = None,
        checked: Preflight | None = None,
    ) -> Any:
        """Start a build of the record ``checked``, ``preflight()`` unless given, with a snapshot of the bench
        project's record when it holds none."""
        return self.coordinator.start(
            call or BUILD_CALL,
            built or order(self.project),
            context(self.project),
            RAW_OUTPUT,
            preflight=with_snapshot(checked or preflight(), self.project, self.folder),
        )

    def start_in_thread(
        self,
        built: BuildOrder | None = None,
        call: dict[str, Any] | None = None,
        checked: Preflight | None = None,
    ) -> list[Any]:
        """Start a build on a thread of its own, for a call that waits; the list gets its answer."""
        answers: list[Any] = []
        threading.Thread(target=lambda: answers.append(self.start(built, call, checked)), daemon=True).start()
        return answers

    def release(self, *providers: str) -> None:
        """End the requests the providers hold, of every provider or of ``providers``."""
        for name in providers or tuple(self.fakes):
            (self.fakes[name].folder / "go").touch()

    def requests(self) -> list[dict[str, Any]]:
        return [entry for fake in self.fakes.values() for entry in fake.requests()]

    def held(self, count: int) -> bool:
        """Wait until the providers received ``count`` requests."""
        return wait_until(lambda: len(self.requests()) >= count, WAIT_SECONDS)

    def parent(self) -> str:
        """The id of the one build's parent job."""
        assert wait_until(lambda: self._parents(), WAIT_SECONDS), "no parent build started"
        return self._parents()[0]

    def _parents(self) -> list[str]:
        return [handle.job_id for handle in self.service.list_jobs() if handle.kind == "model/build"]

    def children(self) -> list[JobHandle]:
        return [handle for handle in self.service.list_jobs() if handle.kind != "model/build"]

    def ended(self, job_id: str) -> JobHandle:
        def finished() -> bool:
            return self.service.status(job_id).status in (*FINISHED_STATUSES, JobStatus.interrupted)

        assert wait_until(finished, WAIT_SECONDS), f"the job {job_id} never ended"
        return self.service.status(job_id)

    def output(self, job_id: str) -> dict[str, Any]:
        """The build's kept result: its own output, through ``RAW_OUTPUT``."""
        kept = self.service.kept_result(job_id).result
        assert isinstance(kept, dict)
        return kept

    def staging(self, job_id: str) -> Path:
        return self.project / ".benchhand" / "staging" / job_id

    def close(self) -> None:
        for provider in self.providers.values():
            provider.close()
        for fake in self.fakes.values():
            for process in fake.processes:
                process.close()
