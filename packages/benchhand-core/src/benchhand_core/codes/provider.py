# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of provider: the provider host (spec 010, FR-065). `infra.provider.<name>` is a start or transport failure and `provider.<name>` a provider's own error or a host reason; the name is a protocol section 10 name with its hyphens written as underscores.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "infra.provider.busy": "the host can't start a call, because the provider is busy with another",
    "infra.provider.declaration_mismatch": "the provider's declaration of its hooks differs from its manifest's",
    "infra.provider.environment_failed": "the provider's environment can't be made ready, so it isn't started",
    "infra.provider.exited": "the provider's process ended, or its connection closed, before the call finished",
    "infra.provider.inputs_unopened": "the call didn't open the provider's settings and manifest files through the step interface, so the provider isn't started",
    "infra.provider.manifest_changed": "a changed settings or manifest file can't be taken: it no longer validates, it changed again as the call opened it, or a change to how a provider starts waits for the running build to end",
    "infra.provider.manifest_invalid": "a provider's manifest breaks the manifest schema, so the provider stays out of use",
    "infra.provider.out_dir_refused": "the folder that would hold a provider call's outDir lies outside the cache or inside the project, so no provider is started",
    "infra.provider.output_invalid": "a provider's output, such as an artifact it lists, fails the host's checks",
    "infra.provider.outside_root": "a provider's manifest lies outside the root it may be read from, so it isn't read or started",
    "infra.provider.platform_unsupported": "providers don't run natively on this platform, so none is started; the fix is the container",
    "infra.provider.protocol_version_unsupported": "the provider and the host have no protocol version in common",
    "infra.provider.protocol_violation": "a message of the provider breaks the protocol or its schema",
    "infra.provider.required_feature_missing": "the provider requires a protocol feature the host lacks",
    "infra.provider.spawn_failed": "the provider's process can't be started",
    "infra.provider.timeout": "the provider didn't answer in time",
    "infra.provider.unauthorized": "no runnable provider serves the hook, and a project's file names provider locations that stay unstarted",
    "provider.cli_access_mismatch": "a provider's cli entry declares an access other than the tool it was run under allows",
    "provider.cli_admin_shared_env": "an admin cli entry of a provider whose environment the host builds isn't run: environment-changing admin commands aren't supported yet",
    "provider.cli_name_taken": "two cli entries of one provider manifest share a name, so neither is mounted",
    "provider.cli_out_dir_kept": "part of a provider call's outDir couldn't be removed after the call, so it stays in the cache",
    "provider.external_missing": "the provider needs something outside it that is missing, and says how to fix it",
    "provider.freecad_unlisted": "the FreeCAD a provider runs under isn't known to be supported or deprecated, so its verdicts are UNKNOWN",
    "provider.hook_missing": "no provider declares the hook a call names, so its outcome is UNKNOWN",
    "provider.input_unsupported": "the provider can't process this input, so its outcome is UNKNOWN",
    "provider.internal_error": "the provider, or the host reading its message, failed unexpectedly",
    "provider.invalid_params": "the params of a request break the hook's schema",
    "provider.invalid_request": "the provider received a request that is not valid",
    "provider.message_too_large": "a message is over the limit of message bytes the connection agreed",
    "provider.method_not_found": "the provider has no method of the name a request gives",
    "provider.name_collision": "two providers share a name, so the one of lower precedence, or every tied one, is refused",
    "provider.not_initialized": "a request reached the provider before its initialize completed",
    "provider.parse_error": "the provider couldn't parse a message as JSON",
    "provider.protocol_version_unsupported": "the provider answered that it supports no protocol version the host offers",
    "provider.request_cancelled": "a request was cancelled before the provider answered it",
    "provider.required_feature_missing": "the provider answered that the host lacks a feature it requires",
    "provider.unavailable": "a resident provider crashed twice in the session, so its hooks are UNKNOWN",
    "provider.unselected": "no runnable provider serves the hook, and a provider that does isn't named in providers.select",
}

UNEMITTED: frozenset[str] = frozenset(
    {
        "provider.input_unsupported",
        "provider.invalid_request",
        "provider.method_not_found",
        "provider.not_initialized",
        "provider.parse_error",
        "provider.protocol_version_unsupported",
        "provider.required_feature_missing",
    }
)
