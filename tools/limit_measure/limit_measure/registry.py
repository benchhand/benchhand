# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry's entries and the fixed constants that no entry holds, as the table the measurement page quotes."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module

from benchhand_core.config.limits import REGISTRY


@dataclass(frozen=True)
class Fixed:
    """A bound that is a constant, not a setting (ADR-0026), read from the code that holds it. `source` is
    `module:ATTRIBUTE`, the module below `benchhand_core` and a dotted attribute of it."""

    name: str
    source: str
    owner: str
    unit: str

    @property
    def value(self) -> int:
        module, _, attribute = self.source.partition(":")
        found: object = import_module(f"benchhand_core.{module}")
        for part in attribute.split("."):
            found = getattr(found, part)
        return int(found)  # type: ignore[call-overload]


FIXED: tuple[Fixed, ...] = (
    Fixed("record.MAX_TEXT_BYTES", "record.formats:MAX_TEXT_BYTES", "007", "bytes"),
    Fixed("record.MAX_YAML_DEPTH", "record.formats:MAX_YAML_DEPTH", "007", "levels"),
    Fixed("record.MAX_YAML_ALIASES", "record.formats:MAX_YAML_ALIASES", "007", "aliases"),
    Fixed("record.MAX_CSV_ROWS", "record.formats:MAX_CSV_ROWS", "007", "rows"),
    Fixed("assembly.MAX_OCCURRENCES", "record.rules.assembly:MAX_OCCURRENCES", "006", "entries"),
    Fixed("assembly.MAX_SUBASSEMBLIES", "record.rules.assembly:MAX_SUBASSEMBLIES", "006", "entries"),
    Fixed("assembly.MAX_STEPS", "record.rules.assembly:MAX_STEPS", "006", "entries"),
    Fixed("assembly.MAX_RETAINED_BY_IDS", "record.rules.assembly:MAX_RETAINED_BY_IDS", "006", "entries"),
    Fixed("impact.IMPACT_MAX_ENTRIES", "record.impact.limits:IMPACT_MAX_ENTRIES", "013", "entries"),
    Fixed("recheck.MAX_CHANGED_INPUTS", "recheck.limits:RECHECK_MAX_CHANGED_INPUTS", "013", "paths"),
    Fixed("recheck.MAX_MANIFEST_ENTRIES", "recheck.limits:RECHECK_MAX_MANIFEST_ENTRIES", "013", "entries"),
    Fixed("recheck.MAX_FILE_BYTES", "recheck.limits:RECHECK_MAX_FILE_BYTES", "013", "bytes"),
    Fixed("recheck.MAX_READ_BYTES", "recheck.limits:RECHECK_MAX_READ_BYTES", "013", "bytes"),
    Fixed("recheck.DEADLINE_S", "recheck.limits:RECHECK_DEADLINE_S", "013", "seconds"),
    Fixed("envelope.QUOTE_MAX_CHARS", "envelope.builder:QUOTE_MAX_CHARS", "008", "chars"),
    Fixed("jobs.RESULT_MAX_BYTES", "jobs.limits:RESULT_MAX_BYTES", "004", "bytes"),
    Fixed("jobs.JOB_HANDLE_MAX_BYTES", "jobs.limits:JOB_HANDLE_MAX_BYTES", "004", "bytes"),
    Fixed("storage.LOCK_WAIT_SECONDS", "storage.lock:LOCK_WAIT_SECONDS", "003", "seconds"),
    Fixed("storage.busy_timeout_s", "storage.state:StateLimits.busy_timeout_s", "003", "seconds"),
    Fixed("storage.quick_check_s", "storage.state:StateLimits.quick_check_s", "003", "seconds"),
    Fixed("storage.quick_check_max_pages", "storage.state:StateLimits.quick_check_max_pages", "003", "pages"),
    Fixed("storage.MARKER_MAX_BYTES", "storage.state:_MARKER_MAX_BYTES", "003", "bytes"),
    Fixed("cel.COMPILE_TIMEOUT_SECONDS", "cel.limits:COMPILE_TIMEOUT_SECONDS", "002", "seconds"),
    Fixed("cel.MAX_ARTIFACT_BYTES", "cel.limits:MAX_ARTIFACT_BYTES", "002", "bytes"),
    Fixed("cel.MAX_JSON_DEPTH", "cel.limits:MAX_JSON_DEPTH", "002", "levels"),
    Fixed("cel.MAX_EXPRESSION_DEPTH", "cel.limits:MAX_EXPRESSION_DEPTH", "002", "levels"),
    Fixed("cel.MAX_OUTPUT_BYTES", "cel.limits:MAX_OUTPUT_BYTES", "002", "bytes"),
    Fixed("cel.MAX_ERROR_BYTES", "cel.limits:MAX_ERROR_BYTES", "002", "bytes"),
    Fixed("cel.MAX_AUTHORED_TEXT_BYTES", "cel.limits:MAX_AUTHORED_TEXT_BYTES", "002", "bytes"),
    Fixed("env.PROBE_TIMEOUT_S", "env.limits:PROBE_TIMEOUT_S", "009", "seconds"),
    Fixed("env.PROBE_MAX_OUTPUT_BYTES", "env.limits:PROBE_MAX_OUTPUT_BYTES", "009", "bytes"),
    Fixed("env.DOWNLOAD_TIMEOUT_S", "env.limits:DOWNLOAD_TIMEOUT_S", "009", "seconds"),
    Fixed("env.DOWNLOAD_MAX_BYTES", "env.limits:DOWNLOAD_MAX_BYTES", "009", "bytes"),
    Fixed("env.EXTRACT_MAX_BYTES", "env.limits:EXTRACT_MAX_BYTES", "009", "bytes"),
    Fixed("env.EXTRACT_MAX_ENTRIES", "env.limits:EXTRACT_MAX_ENTRIES", "009", "entries"),
    Fixed("freecad.ADDON_FETCH_MAX_BYTES", "freecad.limits:ADDON_FETCH_MAX_BYTES", "015", "bytes"),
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
