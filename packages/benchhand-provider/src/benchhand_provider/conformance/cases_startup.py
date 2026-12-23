# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The start-up cases: message limits, the order around ``initialize``, the version range, the declaration and
features, and unknown methods."""

from __future__ import annotations

from typing import Any

from .. import contract, framing
from . import messages
from .kit import ALL_FEATURES, PROPOSED_LIMIT, SMALLEST_LIMIT, Case, Kit, registrar
from .session import CaseFailure, CaseIncomplete, Session, expect_error

CASES: list[Case] = []
case = registrar(CASES)


def _padded(request_id: int, method: str, size: int) -> bytes:
    params = messages.cancel_params(request_id)
    params["x-conformance-pad"] = ""
    message = messages.request(request_id, method, params)
    params["x-conformance-pad"] = "x" * (size - len(framing.dumps(message)))
    body = framing.dumps(message)
    assert len(body) == size
    return body


def _limit_holds(session: Session, limit: int, method: str, code: str, what: str) -> None:
    """A body of exactly ``limit`` bytes is read; a header announcing one byte more ends the provider."""
    request_id = session.next_id()
    session.expect(request_id, method)
    session.send_bytes(framing.encode_frame(_padded(request_id, method, limit)))
    expect_error(
        session.require(request_id, session.timers.cancel_grace, what), code, f"a {limit}-byte {what}"
    )
    session.send_bytes(b"Content-Length: %d\r\n\r\n" % (limit + 1))
    status = session.drain_to_eof(session.timers.exit, f"a body over {limit} bytes", silent=True)
    if status != 1:
        raise CaseFailure(f"a body over {limit} bytes must end the provider with status 1, not {status}")


@case("message-limits", "1 MiB binds before initialize, and a lowered maxMessageBytes binds after it")
def message_limits(kit: Kit) -> str:
    with kit.session() as session:
        # The 1 MiB frame overfills the pipe, so its write waits for the provider to read. A provider still
        # starting isn't reading yet: an answer first keeps that out of the write's deadline.
        _not_initialized_first(kit, session)
        _limit_holds(
            session, framing.PRE_INITIALIZE_LIMIT, "shutdown", "not-initialized", "request before initialize"
        )
    with kit.ready(limit=SMALLEST_LIMIT) as (session, result):
        stated = result["limits"].get("maxMessageBytes", SMALLEST_LIMIT)
        if stated > SMALLEST_LIMIT:
            raise CaseFailure(
                f"the reply raised maxMessageBytes to {stated} over the proposed {SMALLEST_LIMIT}"
            )
        _limit_holds(
            session, min(stated, SMALLEST_LIMIT), "x-conformance/limit", "method-not-found", "request"
        )
    return f"pre-initialize {framing.PRE_INITIALIZE_LIMIT}, negotiated {min(stated, SMALLEST_LIMIT)}"


def _not_initialized_first(kit: Kit, session: Session) -> None:
    """A fresh session's first request, `shutdown` before initialize, gets not-initialized. Its answer waits on the
    provider's start as well, as initialize's does, so the startup timer bounds it, not the shutdown timer."""
    what = "shutdown before initialize"
    expect_error(
        session.require(session.request("shutdown"), kit.timers.initialize, what), "not-initialized", what
    )


@case("before-initialize", "a request before initialize gets not-initialized, and initialize still works")
def before_initialize(kit: Kit) -> None:
    with kit.session() as session:
        _not_initialized_first(kit, session)
        method = sorted(contract.HOOK_METHODS)[0]
        reply = session.require(
            session.request(method, kit.hook_params(session, method)), kit.timers.cancel_grace, method
        )
        expect_error(reply, "not-initialized", f"{method} before initialize")
        kit.initialize(session)


@case(
    "version-range",
    "no overlap gets protocol-version-unsupported and the range; a partial one, the highest common",
)
def version_range(kit: Kit) -> str:
    ours = contract.protocol_version()
    supported = kit.refused_range()
    if kit.manifest is not None and supported != kit.manifest["protocol"]:
        raise CaseFailure(
            f"data.supported {supported} isn't the manifest's protocol {kit.manifest['protocol']}"
        )
    lowest = supported["min"]
    # A wider offer, then just the provider's lowest: each initialize checks the version it chose.
    for offer in ((1, ours + 5), (lowest, lowest)):
        with kit.session() as session:
            kit.initialize(session, versions=offer)
    return f"provider range {supported['min']}..{supported['max']}"


@case(
    "initialize",
    "the reply states hooks, features and limits, agrees with the manifest, and nothing comes early",
)
def initialize(kit: Kit) -> str:
    with kit.session() as session:
        result = kit.initialize(session)
        _check_declaration(result)
        if kit.manifest is not None:
            _check_manifest(kit.manifest, result)
        # The controlled interval before initialized: a hook call answered then is followed on the wire by
        # any notification the provider sent before it, which therefore arrives early and fails the case.
        method = contract.hook_method(result["hooks"][0]["kind"], result["hooks"][0]["id"])
        kit.checked_call(session, method, kit.hook_params(session, method))
        session.initialized()
        session.sentinel()
    if kit.manifest is None:
        raise CaseIncomplete("no --manifest given, so manifest agreement (section 3) is unchecked")
    hooks = ", ".join(contract.hook_method(h["kind"], h["id"]) for h in result["hooks"])
    return f"hooks {hooks}; manifest agrees"


def _check_declaration(result: dict[str, Any]) -> None:
    methods = [contract.hook_method(h["kind"], h["id"]) for h in result["hooks"]]
    unknown = [m for m in methods if m not in contract.HOOK_METHODS]
    if unknown:
        raise CaseFailure(f"declared hooks with no protocol method: {unknown} (section 4: <kind>/<hook>)")
    if len(set(methods)) != len(methods):
        raise CaseFailure(f"a hook is declared twice: {methods}")
    if "maxInFlight" not in result["limits"]:
        raise CaseFailure("the initialize reply must state maxInFlight (section 8)")
    if result["limits"].get("maxMessageBytes", PROPOSED_LIMIT) > PROPOSED_LIMIT:
        raise CaseFailure(f"maxMessageBytes was raised above the proposed {PROPOSED_LIMIT}")


def _check_manifest(manifest: dict[str, Any], result: dict[str, Any]) -> None:
    """Protocol section 3, manifest agreement: the same kinds, no unlisted hooks, the same needs."""
    kinds = {h["kind"] for h in result["hooks"]}
    if kinds != set(manifest["kinds"]):
        raise CaseFailure(
            f"provider-declaration-mismatch: kinds {sorted(kinds)}, manifest {sorted(manifest['kinds'])}"
        )
    listed = {(h["kind"], h["id"]) for h in manifest["hooks"]}
    extra = [h for h in result["hooks"] if (h["kind"], h["id"]) not in listed]
    if extra:
        raise CaseFailure(f"provider-declaration-mismatch: hooks the manifest doesn't list: {extra}")
    if result["needs"] != manifest["needs"]:
        raise CaseFailure(
            f"provider-declaration-mismatch: needs {result['needs']}, manifest {manifest['needs']}"
        )
    if not manifest["protocol"]["min"] <= result["protocolVersion"] <= manifest["protocol"]["max"]:
        raise CaseFailure(f"version {result['protocolVersion']} is outside the manifest's protocol range")


def _feature_subsets() -> list[tuple[str, ...]]:
    return [(), *(tuple(f for f in ALL_FEATURES if f != left) for left in ALL_FEATURES)]


@case(
    "features",
    "without each feature in turn: required-feature-missing if required, else calls that respect it",
)
def features(kit: Kit) -> str:
    required = kit.first_result()["features"]["required"]
    hooks = kit.declared_hooks()
    for subset in _feature_subsets():
        with kit.session() as session:
            reply = kit.initialize_reply(session, features=subset)
            missing = [f for f in required if f not in subset]
            if missing:
                expect_error(reply, "required-feature-missing", f"a host without {missing}")
                continue
            if "error" in reply:
                raise CaseFailure(f"a host offering {list(subset)} got {reply['error']['data']['code']}")
            session.initialized()
            for method in hooks:
                kit.checked_call(session, method, kit.hook_params(session, method))
    return f"{len(_feature_subsets())} feature sets; requires {required or 'none'}"


@case(
    "unknown-method",
    "an unknown or undeclared method gets method-not-found; an unknown notification, silence",
)
def unknown_method(kit: Kit) -> str:
    hooks = kit.declared_hooks()
    undeclared = [m for m in sorted(contract.HOOK_METHODS) if m not in hooks][:1]
    with kit.ready() as (session, _):
        reply = session.require(
            session.request("x-conformance/unknown", check=False),
            kit.timers.cancel_grace,
            "an unknown method",
        )
        expect_error(reply, "method-not-found", "an unknown method")
        for method in undeclared:
            reply = kit.checked_call(session, method, kit.hook_params(session, method))
            expect_error(reply.message, "method-not-found", f"the undeclared hook {method}")
        session.notify("x-conformance/unknown", check=False)
        session.sentinel()
    return f"undeclared hook {undeclared[0]}" if undeclared else "every hook method is declared"
