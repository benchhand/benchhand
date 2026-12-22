# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The in-package registry of process plugins (design-v8.7 §6 Contract, §2 Expected set and Requirements).

A plugin is registered by its ``id``, the ``process`` a part names. The registry gives the check registry its
process checks, so ``fdm.*`` expands per FDM part into the checks the plugin expects of that part, and a part whose
process has no plugin keeps its ``process.unsupported`` pair. It answers which quantities a process check
establishes, and the ``{id: version}`` of the plugins a build's made parts use, which the receipt records under
``recipe.runtime.processes`` (§3). Registering a plugin needs no other change to the core."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from benchhand_contracts.models.project.part_schema import PartFile

from benchhand_core.checks.expected import CORE, DEFERRED, CheckRegistry, Parts, ProcessChecks, made_parts
from benchhand_core.process.plugin import Part, ProcessPlugin

__all__ = ["ProcessRegistry"]


def _family(plugin: ProcessPlugin, check: str) -> str:
    """``check``, when it is of the plugin's family; a check id of another family would collide with a core check or
    another plugin's, and no ``<id>.*`` entry would name it."""
    if not check.startswith(f"{plugin.id}.") or check == f"{plugin.id}.":
        raise ValueError(
            f"process plugin {plugin.id} names the check {check!r}, which isn't of its family {plugin.id}.*"
        )
    return check


def _expects(plugin: ProcessPlugin) -> ProcessChecks:
    def expects(pn: str, part: PartFile) -> list[str]:
        return [_family(plugin, check) for check in plugin.expected(Part(pn, part))]

    return expects


@dataclass(frozen=True)
class ProcessRegistry:
    """The process plugins, by id."""

    plugins: Mapping[str, ProcessPlugin] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for key, plugin in self.plugins.items():
            if key != plugin.id:
                raise ValueError(f"process plugin {plugin.id} is registered as {key}")
            for check in plugin.establishes:
                _family(plugin, check)

    @classmethod
    def of(cls, *plugins: ProcessPlugin) -> ProcessRegistry:
        """The registry of ``plugins``; two with one id are refused."""
        ids = [plugin.id for plugin in plugins]
        twice = sorted({each for each in ids if ids.count(each) > 1})
        if twice:
            raise ValueError(f"process plugins registered twice: {', '.join(twice)}")
        return cls({plugin.id: plugin for plugin in plugins})

    def plugin(self, part: PartFile) -> ProcessPlugin | None:
        """The plugin of ``part``'s process, None when it names none or one with no plugin."""
        return self.plugins.get(part.process or "")

    def served(self, parts: Parts) -> Iterator[tuple[ProcessPlugin, Part]]:
        """Each made part whose process has a plugin, with that plugin, by part number."""
        for pn, part in made_parts(parts):
            plugin = self.plugin(part)
            if plugin is not None:
                yield plugin, Part(pn, part)

    def check_registry(self) -> CheckRegistry:
        """The check registry with the core's checks, the deferred checks and each plugin's process checks."""
        return CheckRegistry(CORE, {key: _expects(plugin) for key, plugin in self.plugins.items()}, DEFERRED)

    def establishes(self, check: str) -> Sequence[str]:
        """The quantities the process check ``check`` establishes, as its plugin declares them; none for a check no
        plugin declares."""
        plugin = self.plugins.get(check.split(".", 1)[0])
        return tuple(plugin.establishes.get(check, ())) if plugin is not None else ()

    def versions(self, parts: Parts) -> dict[str, str]:
        """The ``{id: version}`` of each plugin a made part of ``parts`` uses: the receipt's
        ``recipe.runtime.processes``."""
        return {plugin.id: plugin.version for plugin, _ in self.served(parts)}
