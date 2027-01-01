# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's reuse after the host took changed settings while it ran (bead bhn-krsec): the host's input check passes
once it took a valid change, so a provider restarted under changed start-time settings since the build began is
told by its generation, and a later stage reuses nothing under the key preflight gave at the start."""

from __future__ import annotations

from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_core.kernel.reuse import PartReuse
from benchhand_core.providers.diagnostics import ProviderFailure

CADQUERY = KernelName.cadquery


class _Host:
    """The host's input check, which passes, and its generation of each provider."""

    def __init__(self) -> None:
        self.generation = 0

    def check_inputs(self) -> ProviderFailure | None:
        return None

    def provider_generation(self, name: str) -> int:
        assert name == "kernel-cadquery"
        return self.generation


def _reuse(host: _Host) -> PartReuse:
    return PartReuse(
        object(),  # type: ignore[arg-type] - the cache isn't read here
        {},
        "0.0.0",
        inputs=host,
        generations=host,
        started={CADQUERY: host.provider_generation("kernel-cadquery")},
    )


def test_a_stage_reuses_while_its_provider_runs_as_the_build_began() -> None:
    host = _Host()
    assert _reuse(host).inputs_changed(CADQUERY) is None


def test_a_stage_reuses_nothing_once_its_provider_was_restarted_since_the_build_began() -> None:
    host = _Host()
    reuse = _reuse(host)
    host.generation += 1

    refused = reuse.inputs_changed(CADQUERY)

    assert refused is not None
    assert refused.code == "infra.provider.manifest_changed"
    assert "while the build ran" in refused.message
