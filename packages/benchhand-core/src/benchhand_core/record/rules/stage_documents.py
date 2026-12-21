# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Stage documents: a missing record document is a finding only from the stage that produces it (FR-014).

The stage that produces each document is a named input, the stage-output map built from the loaded flow's
`FlowStage.outputs`; this module keeps no table of its own. The part-records rule is the map's `parts/` entry and
keeps `record.no_parts` (FR-015). With no map, or a map that doesn't name a document, that document is reported at
every stage.
"""

from __future__ import annotations

from collections.abc import Mapping
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

from benchhand_contracts import violations
from benchhand_contracts.models.flow.flow_schema import FlowStage
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.product_schema import FlowDefinition
from pydantic import ValidationError

from benchhand_core.flow.definition import Flow
from benchhand_core.flow.findings import CONTRACT, NOT_YAML
from benchhand_core.flow.limits import file_bound
from benchhand_core.flow.loader import FLOW_FILE, FLOW_SCHEMA
from benchhand_core.flow.migration import HYBRID
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordMissingError
from benchhand_core.record.finding import Finding, error, info
from benchhand_core.record.formats import FormatError, parse_yaml
from benchhand_core.record.store import RecordRead
from benchhand_core.storage.observed import note_packaged

StageOutputs = Mapping[str, Stage]
"""Each record document, named relative to design/ as `FlowStage.outputs` names it (a directory ends in /), to the
stage that produces it."""

STAGES = list(Stage)


def stage_outputs(flow: Flow) -> StageOutputs:
    """The stage-output map of `flow`: each document a stage lists in `FlowStage.outputs`, to that stage (FR-014).

    The one function the flow engine's pre-activation validation and `record.validate` both call. It reads the
    loaded definition and evaluates nothing."""
    return {
        document: Stage(name)
        for name, stage in flow.stages
        for document in (stage.outputs if isinstance(stage, FlowStage) and stage.outputs else [])
    }


class FlowUnreadableError(Exception):
    """The packaged flow doesn't read; `code` is spec 001's flow-load code for why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    def finding(self) -> Finding:
        """The refusal, which names no host path and carries no parser text (FR-040)."""
        return error(self.code, FLOW_FILE, "the packaged flow does not read")


def _packaged_flow(name: str = FLOW_FILE) -> Traversable:
    return files("benchhand_core.flow") / "data" / name


def _packaged_flow_bytes(name: str = FLOW_FILE) -> bytes:
    """The packaged flow's bytes, told to the packaged-read observer before anything parses them (FR-045)."""
    resource = _packaged_flow(name)
    raw = resource.read_bytes()
    note_packaged(Path(str(resource)), raw)
    return raw


# Hybrid revision 2, data/hybrid-2.yaml: hybrid revision 1 with layout_freeze's selection-currency requirement and
# each stage's recheck_domains (spec 013, FR-074 and FR-078). No migration moves a record to it.
HYBRID_2 = FlowDefinition(id="hybrid", revision=2)

# The packaged file of each known flow profile, by its product.yaml pin: None, no pin, runs the legacy flow.yaml,
# hybrid revision 1 runs data/hybrid.yaml and hybrid revision 2 data/hybrid-2.yaml.
_PROFILE_FILES: Mapping[tuple[str, int] | None, str] = {
    None: FLOW_FILE,
    (HYBRID.id, HYBRID.revision): "hybrid.yaml",
    (HYBRID_2.id, HYBRID_2.revision): "hybrid-2.yaml",
}


def known_profile(pin: FlowDefinition | None) -> bool:
    """Whether `pin`, a product.yaml flow profile pin or None for none, names a packaged flow (`shipped_flow`)."""
    return _profile_key(pin) in _PROFILE_FILES


def _profile_key(pin: FlowDefinition | None) -> tuple[str, int] | None:
    return None if pin is None else (pin.id, pin.revision)


def shipped_stage_outputs() -> StageOutputs:
    """The stage-output map of the shipped legacy flow (`shipped_flow`)."""
    return stage_outputs(shipped_flow())


def shipped_flow(pin: FlowDefinition | None = None) -> Flow:
    """The packaged flow of the known profile `pin`: `flow/data/flow.yaml` for None, the legacy flow,
    `flow/data/hybrid.yaml` for hybrid revision 1 and `flow/data/hybrid-2.yaml` for hybrid revision 2. ValueError
    for any other pin (`known_profile`).

    The packaged file is parsed and checked against the published flow schema, then built into the generated
    flow model; it isn't run through `load_flow`, which needs the flow's CEL host adapter of spec 002
    (`bhn-fl87`). A test shows the loader gives the same map. FlowUnreadableError when it is missing,
    isn't YAML (`flow.load.not_yaml`), uses an alias to a collection or nests too deep (the loader's
    `flow.load.alias_not_allowed` or `flow.load.limit_exceeded`), or breaks the schema or the model (`flow.load.contract`)."""
    name = _PROFILE_FILES.get(_profile_key(pin))
    if name is None:
        raise ValueError("no packaged flow for this profile pin")
    # STUB(bhn-vcmi): direct read of the packaged flow; moves to load_flow once bhn-fl87 lands.
    try:
        raw = _packaged_flow_bytes(name)
    except OSError as failure:
        raise FlowUnreadableError(CONTRACT) from failure
    over = file_bound(name, raw)
    if over is not None:  # the loader's bounds: an alias to a collection (maybe a cycle), or nesting too deep
        raise FlowUnreadableError(over.code)
    try:
        source = raw.decode("utf-8")
    except UnicodeDecodeError as failure:
        raise FlowUnreadableError(CONTRACT) from failure
    try:
        data = parse_yaml(source)
    except FormatError as failure:
        raise FlowUnreadableError(NOT_YAML) from failure
    if not isinstance(data, dict) or violations(FLOW_SCHEMA, data):
        raise FlowUnreadableError(CONTRACT)
    try:
        return Flow.model_validate(data)
    except ValidationError as failure:
        raise FlowUnreadableError(CONTRACT) from failure


def _reached(stage: Stage, producer: Stage) -> bool:
    return STAGES.index(stage) >= STAGES.index(producer)


def _producer(path: str, outputs: StageOutputs) -> Stage | None:
    """The stage that produces `path`, or None when the map doesn't name it. A file under a directory output
    (`parts/<PN>/part.yaml` under `parts/`) is produced by the stage that produces the directory, the nearest one."""
    name = path.removeprefix(f"{documents.DESIGN}/")
    folders = [f"{folder.as_posix()}/" for folder in (Path(name), *Path(name).parents) if folder.name]
    return next((outputs[key] for key in (name, *folders) if key in outputs), None)


def _reported(found: RecordError, stage: Stage, stage_outputs: StageOutputs) -> bool:
    """Whether `found` is a finding at `stage`: every error but a missing document whose producing stage the
    record hasn't reached. A missing document the map doesn't name is reported, as with no map."""
    if not isinstance(found, RecordMissingError):
        return True
    producer = _producer(found.path, stage_outputs)
    return producer is None or _reached(stage, producer)


def _no_parts(read: RecordRead, stage: Stage, stage_outputs: StageOutputs | None) -> list[Finding]:
    """`record.no_parts` when parts/ reads but holds no part record, from the stage that produces parts/ on."""
    parts_unread = any(found.path.startswith(documents.PARTS_DIR) for found in read.errors)
    if read.parts or parts_unread:
        return []
    producer = _producer(documents.PARTS_DIR, stage_outputs) if stage_outputs is not None else None
    if producer is not None and not _reached(stage, producer):
        return []
    message = f"no part records found; the {stage.value} stage needs {documents.PARTS_DIR}/<PN>/part.yaml"
    return [error("record.no_parts", documents.PARTS_DIR, message)]


def _stage_unknown(read: RecordRead) -> list[Finding]:
    """With a map but no readable product.yaml, the record's stage is unknown: product.yaml keeps its own finding,
    no other document is reported missing, and the check is named as skipped (FR-027, FR-043)."""
    own = [
        found
        for found in read.errors
        if not isinstance(found, RecordMissingError) or found.path == documents.PRODUCT.path
    ]
    findings = [finding for found in own for finding in found.findings()]
    message = f"stage-document check skipped: {documents.PRODUCT.path} doesn't read, so the record's stage is unknown"
    return [*findings, info("record.check_skipped", documents.PRODUCT.path, message)]


def check(read: RecordRead, stage_outputs: StageOutputs | None) -> list[Finding]:
    """The findings of every error `read` met that holds at the record's stage, then `record.no_parts` (FR-014,
    FR-015). With a map, a record whose product.yaml doesn't read has no known stage: only product.yaml's own
    findings and `record.check_skipped` are given. With no map, every error is a finding at every stage, and
    `record.no_parts` is reported at every stage the record has."""
    if stage_outputs is not None and read.product is None:
        return _stage_unknown(read)
    stage = read.product.flow.stage if read.product is not None else None
    reported = [
        found
        for found in read.errors
        if stage is None or stage_outputs is None or _reported(found, stage, stage_outputs)
    ]
    findings = [finding for found in reported for finding in found.findings()]
    return findings if stage is None else findings + _no_parts(read, stage, stage_outputs)
