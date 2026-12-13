# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry's entries and the fixed constants that no entry holds, as the table the measurement page quotes."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_core.cel import limits as cel
from benchhand_core.config.limits import REGISTRY
from benchhand_core.env import limits as env
from benchhand_core.jobs.limits import JOB_HANDLE_MAX_BYTES, RESULT_MAX_BYTES
from benchhand_core.recheck import limits as recheck
from benchhand_core.record import formats
from benchhand_core.storage import state
from benchhand_core.storage.lock import LOCK_WAIT_SECONDS


@dataclass(frozen=True)
class Fixed:
    """A bound that is a constant, not a setting (ADR-0026), with the module that holds it."""

    name: str
    value: int
    owner: str
    unit: str


FIXED: tuple[Fixed, ...] = (
    Fixed("record.MAX_TEXT_BYTES", formats.MAX_TEXT_BYTES, "007", "bytes"),
    Fixed("record.MAX_YAML_DEPTH", formats.MAX_YAML_DEPTH, "007", "levels"),
    Fixed("record.MAX_YAML_ALIASES", formats.MAX_YAML_ALIASES, "007", "aliases"),
    Fixed("record.MAX_CSV_ROWS", formats.MAX_CSV_ROWS, "007", "rows"),
    Fixed("recheck.MAX_MANIFEST_ENTRIES", recheck.RECHECK_MAX_MANIFEST_ENTRIES, "013", "entries"),
    Fixed("recheck.MAX_FILE_BYTES", recheck.RECHECK_MAX_FILE_BYTES, "013", "bytes"),
    Fixed("recheck.MAX_READ_BYTES", recheck.RECHECK_MAX_READ_BYTES, "013", "bytes"),
    Fixed("jobs.RESULT_MAX_BYTES", RESULT_MAX_BYTES, "004", "bytes"),
    Fixed("jobs.JOB_HANDLE_MAX_BYTES", JOB_HANDLE_MAX_BYTES, "004", "bytes"),
    Fixed("storage.LOCK_WAIT_SECONDS", int(LOCK_WAIT_SECONDS), "003", "seconds"),
    Fixed("storage.busy_timeout_s", int(state.StateLimits.busy_timeout_s), "003", "seconds"),
    Fixed("storage.quick_check_s", int(state.StateLimits.quick_check_s), "003", "seconds"),
    Fixed("storage.quick_check_max_pages", state.StateLimits.quick_check_max_pages, "003", "pages"),
    Fixed("cel.COMPILE_TIMEOUT_SECONDS", cel.COMPILE_TIMEOUT_SECONDS, "002", "seconds"),
    Fixed("cel.MAX_ARTIFACT_BYTES", cel.MAX_ARTIFACT_BYTES, "002", "bytes"),
    Fixed("cel.MAX_JSON_DEPTH", cel.MAX_JSON_DEPTH, "002", "levels"),
    Fixed("cel.MAX_EXPRESSION_DEPTH", cel.MAX_EXPRESSION_DEPTH, "002", "levels"),
    Fixed("cel.MAX_OUTPUT_BYTES", cel.MAX_OUTPUT_BYTES, "002", "bytes"),
    Fixed("cel.MAX_ERROR_BYTES", cel.MAX_ERROR_BYTES, "002", "bytes"),
    Fixed("cel.MAX_AUTHORED_TEXT_BYTES", cel.MAX_AUTHORED_TEXT_BYTES, "002", "bytes"),
    Fixed("env.PROBE_TIMEOUT_S", int(env.PROBE_TIMEOUT_S), "009", "seconds"),
    Fixed("env.PROBE_MAX_OUTPUT_BYTES", env.PROBE_MAX_OUTPUT_BYTES, "009", "bytes"),
    Fixed("env.DOWNLOAD_TIMEOUT_S", env.DOWNLOAD_TIMEOUT_S, "009", "seconds"),
    Fixed("env.DOWNLOAD_MAX_BYTES", env.DOWNLOAD_MAX_BYTES, "009", "bytes"),
    Fixed("env.EXTRACT_MAX_BYTES", env.EXTRACT_MAX_BYTES, "009", "bytes"),
    Fixed("env.EXTRACT_MAX_ENTRIES", env.EXTRACT_MAX_ENTRIES, "009", "entries"),
)


def registry_table() -> str:
    """The markdown table of every registry entry: name, owner, default, minimum, ceiling and unit."""
    lines = [
        "| Name | Owner | Default | Minimum | Ceiling | Unit |",
        "|---|---|---|---|---|---|",
    ]
    for entry in sorted(REGISTRY.entries(), key=lambda item: item.name):
        cells = (entry.name, entry.owner, entry.default, entry.minimum, entry.ceiling, entry.unit.value)
        lines.append(
            "| " + " | ".join(f"{cell:,}" if isinstance(cell, int) else str(cell) for cell in cells) + " |"
        )
    return "\n".join(lines)


def fixed_table() -> str:
    """The markdown table of every fixed constant: name, owner, value and unit."""
    lines = ["| Constant | Owner | Value | Unit |", "|---|---|---|---|"]
    lines += [f"| {item.name} | {item.owner} | {item.value:,} | {item.unit} |" for item in FIXED]
    return "\n".join(lines)
