# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parts of a guide fragment that are made, not written (beads bhn-kycoq, bhn-fbxmp and bhn-ic2be; ADR-0017).

A guide never holds a hand-written copy of a shape or of a value the code owns. ``fill`` makes them when the fragment
is rendered:

- An empty fenced block whose info string is a language and a contract ``$id``, such as
  ``toml <the contract's $id>``, gets that contract's first example,
  or the one a third word numbers from 0, written in the language: ``toml`` for a file the user's project holds, ``json`` for a tool's arguments.
- An empty fenced block whose info string is a language and ``example:<name>``, such as ``python
  example:part/model.py``, gets the shipped example file ``examples/<name>`` beside the flow, less a leading
  SPDX comment block, which is the package's and not the user's.
- ``{{default_kernel}}`` is the kernel a part builds on when neither its ``part.toml`` nor ``[build] kernel``
  names one, and ``{{kernels}}`` the kernels a part may name, from the kernel contract.
- ``{{checks}}`` is the list of the checks that measure a quantity, each with that quantity and the subject it takes,
  from the table the save's requirement rules judge ``verified_by`` by (bead bhn-mkq8o).
- A tool in backticks that a feature flag the run has off leaves out (``GuideReader.off``) is marked ``(off)``, and
  a paragraph at the end names each such tool, its flag and how to turn it on, so a guide never sends an agent to a
  tool ``tools/list`` doesn't give without saying so (bead bhn-nipd6). :func:`off_action` is the same for a flow
  condition's next action.

A fence of another form is left as written. An ``$id`` no contract has, an example number past the contract's last,
a language that can't hold the example, or an example file that can't be read raises ``FragmentInvalid``."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable, Mapping

import tomlkit
from benchhand_contracts import UnknownSchemaError, schema_at
from benchhand_contracts.models.provider.protocol_schema import KernelName

from benchhand_core.guide.fragments import FragmentInvalid, GuideReader

__all__ = ["fill", "mark_off", "off_action"]

_EMPTY_FENCE = re.compile(
    r"^```(?P<language>[a-z]+) (?P<source>\S+)(?: (?P<index>[0-9]+))?\n```$", re.MULTILINE
)
_EXAMPLE = "example:"
_SPDX_HEADER = re.compile(r"\A(?:#[^\n]*SPDX[^\n]*\n|#\n)+\n?")
_SUBJECT = "guide example"
_NO_EXAMPLE = "A guide example names a contract or an example that gives none."
_NO_LANGUAGE = "A guide example names a language no example can be written in."
_CODE_TOOL = re.compile(r"`(?P<tool>[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)(?:\([^`\n]*\))?`")
"""A tool in backticks, such as `model.build` or `record.edit(requirements.toml)`."""
_OFF_MARK = " (off)"
_TURN_ON = (
    "the feature flag `{flag}` is off in this run, so the server lists no tool behind it; to turn the flag on, set "
    'its `defaultVariant` to "on" in the flags.json of the installed benchhand package, then restart the server'
)


def _toml(value: object) -> str:
    if not isinstance(value, dict):
        raise FragmentInvalid(_SUBJECT, _NO_LANGUAGE)
    return tomlkit.dumps(value)


def _json(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


_WRITERS: dict[str, Callable[[object], str]] = {"toml": _toml, "json": _json}


def _default_kernel() -> str:
    # The build owns the default; read here so the guide never holds a second copy of it.
    from benchhand_core.kernel.part_plan import DEFAULT_KERNEL  # noqa: PLC0415 - the kernel package is heavy

    return DEFAULT_KERNEL.value


def _checks() -> str:
    # The save's requirement rules own the table; read here so the guide never holds a second copy of it.
    from benchhand_core.project.checks.requirements import measured_lines  # noqa: PLC0415 - heavy, like the kernel

    return measured_lines()


def _contract_example(language: str, schema_id: str, index: int) -> str:
    writer = _WRITERS.get(language)
    if writer is None:
        raise FragmentInvalid(_SUBJECT, _NO_LANGUAGE)
    try:
        examples = schema_at(schema_id).get("examples") or []
    except UnknownSchemaError:
        raise FragmentInvalid(_SUBJECT, _NO_EXAMPLE) from None
    if index >= len(examples):
        raise FragmentInvalid(_SUBJECT, _NO_EXAMPLE)
    return writer(examples[index])


def _block(reader: GuideReader, match: re.Match[str]) -> str:
    language, source = match["language"], match["source"]
    if source.startswith(_EXAMPLE):
        body = _SPDX_HEADER.sub("", reader.example(source.removeprefix(_EXAMPLE)), count=1)
    else:
        body = _contract_example(language, source, int(match["index"] or 0))
    return f"```{language} {source}\n{body.rstrip()}\n```"


def fill(reader: GuideReader, text: str) -> str:
    """``text`` with each made part filled in, as the module says."""
    text = text.replace("{{default_kernel}}", f"`{_default_kernel()}`")
    if "{{checks}}" in text:
        text = text.replace("{{checks}}", _checks())
    text = text.replace("{{kernels}}", " and ".join(f"`{each.value}`" for each in KernelName))
    return mark_off(reader.off, _EMPTY_FENCE.sub(lambda match: _block(reader, match), text))


def mark_off(off: Mapping[str, str], text: str) -> str:
    """``text`` with each tool of ``off`` it names in backticks marked ``(off)``, and a paragraph at its end naming
    them by flag, each flag with how to turn it on; ``text`` itself when it names none."""
    named: dict[str, set[str]] = defaultdict(set)

    def mark(match: re.Match[str]) -> str:
        flag = off.get(match["tool"])
        if flag is None:
            return match[0]
        named[flag].add(match["tool"])
        return match[0] + _OFF_MARK

    marked = _CODE_TOOL.sub(mark, text) if off else text
    if not named:
        return text
    notes = [
        f"Off: {' and '.join(f'`{tool}`' for tool in sorted(tools))}: {_TURN_ON.format(flag=flag)}."
        for flag, tools in sorted(named.items())
    ]
    return marked.rstrip("\n") + "\n\n" + "\n\n".join(notes) + "\n"


def off_action(off: Mapping[str, str], action: str) -> str:
    """A next action ``action``, such as a flow condition's ``model.build``, with the way to turn its tool on when
    ``off`` holds it; ``action`` itself otherwise."""
    tool = re.match(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", action)
    flag = None if tool is None else off.get(tool[0])
    return action if flag is None else f"{action}{_OFF_MARK}: {_TURN_ON.format(flag=flag)}"
