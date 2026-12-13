# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conformance cases. Each starts fresh provider processes and fails on the first breach.

The example cases come from the packaged fixtures, which ``tools/gen`` generates from the ``examples`` in
the schema (protocol section 11). Every valid example of a message the host sends must be accepted. Of the
generated invalid mutations, ``add-unknown-property`` must be accepted too, because a receiver ignores
unknown fields (section 9; the schemas describe what a sender may send), and every other one refused with
the matching protocol error.

Every session ends gracefully (``Session.finish``): shutdown, exit, every frame judged up to the end of
output, and the provider's writes checked against the requests it answered.
"""

from __future__ import annotations

import contextlib
import copy
import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import contract, framing
from . import messages, watch
from .messages import ROOT, Invalid
from .session import (
    CaseFailure,
    CaseIncomplete,
    CaseNotApplicable,
    Reply,
    Session,
    Timers,
    expect_error,
)

ALL_FEATURES = ("progress", "artifacts", "project-root", "cancel")
PROPOSED_LIMIT = framing.DEFAULT_MAX_MESSAGE_BYTES
SMALLEST_LIMIT = 65536
"""The lowest ``maxMessageBytes`` the contract allows, which the message-limits case proposes."""
REFUSALS = ("invalid-request", "invalid-params", "method-not-found", "internal-error")
UNTESTABLE_INPUT = ("input-unsupported", "external-missing")


@dataclass(frozen=True)
class Case:
    name: str
    summary: str
    run: Callable[[Kit], str | None]


CASES: list[Case] = []


def case(name: str, summary: str) -> Callable[[Callable[[Kit], str | None]], Callable[[Kit], str | None]]:
    def register(fn: Callable[[Kit], str | None]) -> Callable[[Kit], str | None]:
        CASES.append(Case(name, summary, fn))
        return fn

    return register


@dataclass
class Kit:
    """What every case gets: the command, the kit inputs and a scratch directory for project roots."""

    command: list[str]
    scratch: Path
    env: dict[str, str]
    timers: Timers = field(default_factory=Timers)
    manifest: dict[str, Any] | None = None
    inputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    probe_deadline: float = 0.5
    _sessions: int = 0
    _first: dict[str, Any] | None = None

    @contextlib.contextmanager
    def session(self) -> Iterator[Session]:
        """A fresh provider in a fresh project root with a ``TMPDIR`` of its own, ended by ``finish``."""
        self._sessions += 1
        root = self.scratch / f"project-{self._sessions}"
        tmp = self.scratch / f"tmp-{self._sessions}"
        _seed(root)
        tmp.mkdir(parents=True)
        env = {**self.env, "TMPDIR": str(tmp)}
        session = Session(self.command, project_root=root, tmp_dir=tmp, env=env, timers=self.timers)
        try:
            yield session
            session.finish()
        except CaseFailure as exc:
            tail = session.stderr_tail()
            if tail:
                raise CaseFailure(f"{exc}\nstderr tail:\n{tail}") from exc
            raise
        finally:
            session.close()

    def initialize_params(
        self,
        session: Session,
        *,
        features: tuple[str, ...] = ALL_FEATURES,
        versions: tuple[int, int] | None = None,
        limit: int = PROPOSED_LIMIT,
    ) -> dict[str, Any]:
        low, high = versions or (1, contract.protocol_version())
        return messages.initialize_params(
            features=features,
            versions=(low, high),
            limit=limit,
            project_root=str(session.project_root) if "project-root" in features else None,
        )

    def initialize_reply(self, session: Session, params: Any = None, **options: Any) -> dict[str, Any]:
        """Send initialize and return the reply, result or error. ``initialized`` isn't sent yet."""
        if params is None:
            params = self.initialize_params(session, **options)
        if isinstance(params, dict):
            capabilities = params.get("capabilities")
            features = capabilities.get("features", []) if isinstance(capabilities, dict) else []
            session.features = frozenset(f for f in features if isinstance(f, str))
            limits = params.get("limits")
            stated = limits.get("maxMessageBytes") if isinstance(limits, dict) else None
            session.proposed_limit = stated if isinstance(stated, int) else PROPOSED_LIMIT
        request_id = session.request("initialize", params, check=False)
        reply = session.require(request_id, self.timers.initialize, "initialize")
        session.initialized_ok = "result" in reply
        return reply

    def initialize(self, session: Session, **options: Any) -> dict[str, Any]:
        """Run initialize; the reply must be a result."""
        reply = self.initialize_reply(session, **options)
        if "error" in reply:
            raise CaseFailure(
                f"initialize failed: {reply['error']['data']['code']}: {reply['error']['message']}"
            )
        return reply["result"]

    @contextlib.contextmanager
    def ready(self, **options: Any) -> Iterator[tuple[Session, dict[str, Any]]]:
        """A provider after initialize and initialized (protocol section 2, steps 2 and 3)."""
        with self.session() as session:
            result = self.initialize(session, **options)
            session.initialized()
            yield session, result

    def first_result(self) -> dict[str, Any]:
        """The provider's reply to a plain initialize, from one session."""
        if self._first is None:
            with self.ready() as (_, result):
                self._first = result
        return self._first

    def declared_hooks(self) -> list[str]:
        return [contract.hook_method(h["kind"], h["id"]) for h in self.first_result()["hooks"]]

    def hook_params(self, session: Session, method: str, which: str = "call") -> messages.Message:
        """Params for one call, in a fresh empty ``outDir`` under the session's project root."""
        out_dir = session.project_root / "out" / f"{session.next_id()}"
        out_dir.mkdir(parents=True)
        session.kit_paths.update({out_dir.parent, out_dir})
        return messages.hook_params(
            method, str(session.project_root), str(out_dir), self.input_for(method, which)
        )

    def input_for(self, method: str, which: str) -> dict[str, Any] | None:
        return self.inputs.get(method, {}).get(which)

    def need_input(self, method: str, which: str) -> None:
        if self.input_for(method, which) is None:
            raise CaseIncomplete(f"no `{which}` input given for {method} (--inputs)")

    def checked_call(self, session: Session, method: str, params: Any, *, check: bool = True) -> Reply:
        """A hook call under its deadline that may write only in its own ``outDir`` (protocol section 4).
        The reply is reconciled with that directory as it is read (``Session._record_reply``)."""
        before = watch.snapshot(session.watch_roots)
        request_id = session.request(method, params, check=check)
        reply = session.await_call(request_id, time.monotonic() + self.timers.hook_seconds(method))
        session.judge_call(request_id, before)
        return reply


def _seed(root: Path) -> None:
    """A project root with files of its own, so an edit or deletion of one shows up."""
    (root / "hw").mkdir(parents=True)
    (root / "hw" / "product.yaml").write_text("name: conformance\n", encoding="utf-8")
    (root / "benchhand.toml").write_text("", encoding="utf-8")


def _onto_scratch(kit: Kit, session: Session, method: str, params: Any) -> Any:
    """``params`` with its string ``projectRoot`` and ``outDir`` moved onto the session's project root."""
    if not isinstance(params, dict):
        return params
    fresh = kit.hook_params(session, method)
    moved = messages.Message(copy.deepcopy(params))  # the example's own params, moved
    moved.source = params.source if isinstance(params, messages.Message) else fresh.source
    for key in ("projectRoot", "outDir"):
        if isinstance(moved.get(key), str):
            moved[key] = fresh[key]
    return moved


def _normalized(reply: Reply, params: dict[str, Any]) -> str:
    body = {key: value for key, value in reply.message.items() if key != "id"}
    return json.dumps(body, sort_keys=True).replace(params["outDir"], "<outDir>")


def _nondeterministic(reply: Reply) -> bool:
    result = reply.message.get("result")
    return isinstance(result, dict) and bool(result.get("nondeterministic"))


def _outcome(reply: Reply) -> str:
    if "error" in reply.message:
        return f"error {reply.code}"
    result = reply.message["result"]
    return f"coverage {result['coverage']['status']}, {len(result['artifacts'])} artifacts"


# Examples ------------------------------------------------------------------------

LIVE = frozenset({"Request", "Notification", "InitializeParams", "HookParamsBase", "CancelParams"})
"""The definitions whose invalid examples the kit puts to the provider, as messages a host sends. The root
schema's own invalid examples are live when they mutate a request. Every other invalid example is a message a
provider sends, or a part of one, and the kit's own validator refuses it (``schema-refusals``)."""


def live(invalid: Invalid) -> bool:
    """Whether a case sends ``invalid`` to the provider."""
    if invalid.definition == ROOT:
        return isinstance(invalid.source, dict) and {"id", "method"} <= set(invalid.source)
    return invalid.definition in LIVE


def _live(definition: str) -> list[Invalid]:
    return [i for i in messages.invalid_examples() if i.definition == definition]


def refusals() -> list[tuple[Invalid, str]]:
    """Each invalid example of the schema with the schema path the kit's validator refuses it at (SC-012).

    Every one is refused, and refused with a schema path. A receiver drops the unknown fields of a closed
    object first (protocol section 9), so what is left of the generated unknown-property mutation is valid,
    and every other mutation stays invalid. Raises :class:`CaseFailure` for an example that isn't."""
    found = []
    for invalid in messages.invalid_examples():
        definition = "" if invalid.definition == ROOT else invalid.definition
        if not contract.check(definition, invalid.instance):
            raise CaseFailure(f"{invalid.describe()} isn't refused")
        variant = _variant(invalid)
        violations = contract.check(variant, invalid.instance)
        if not violations or not violations[0].schema_path:
            raise CaseFailure(f"{invalid.describe()} isn't refused with a schema path")
        _, left = contract.receive(variant, invalid.instance)
        if invalid.tolerated == bool(left):
            what = "accepted once its unknown field is dropped" if invalid.tolerated else "still invalid"
            raise CaseFailure(f"{invalid.describe()} must be {what}")
        found.append((invalid, violations[0].schema_path))
    return found


def _variant(invalid: Invalid) -> str:
    """The definition a receiver reads ``invalid`` as. The root schema is a choice between the four
    envelopes, which can't drop an unknown field of one of them, so a root example is read as its own."""
    if invalid.definition != ROOT:
        return invalid.definition
    source = invalid.source
    if "method" in source:
        return "Request" if "id" in source else "Notification"
    return "SuccessResponse" if "result" in source else "ErrorResponse"


@case("schema-refusals", "every invalid example of the schema is refused with its schema path")
def schema_refusals(kit: Kit) -> str:
    found = refusals()
    sent = sum(live(invalid) for invalid, _ in found)
    return f"{len(found)} invalid examples refused, {sent} of them also sent to the provider"


def _transplant(invalid: Invalid, onto: dict[str, Any]) -> dict[str, Any]:
    """``onto`` with the one top-level field ``invalid`` mutates set to its mutated value, or removed."""
    key = invalid.pointer.removeprefix("/")
    moved = copy.deepcopy(onto)
    if key in invalid.instance:
        moved[key] = copy.deepcopy(invalid.instance[key])
    else:
        moved.pop(key, None)
    return moved


def _answer(kit: Kit, session: Session, message: Any) -> str:
    """Send a request example on a fresh id, with its paths on scratch; the reply's code. A message
    without an integer id can only be answered with a null id."""
    message = copy.deepcopy(message)
    method = message.get("method") if isinstance(message, dict) else None
    request_id = None
    if isinstance(message, dict) and framing.is_integer(message.get("id")):
        request_id = message["id"] = session.next_id()
        if method in contract.HOOK_METHODS and isinstance(message.get("params"), dict):
            message["params"] = _onto_scratch(kit, session, str(method), message["params"])
        session.expect(
            request_id, method if isinstance(method, str) else "x-conformance/invalid", message.get("params")
        )
    else:
        session.expect_null_id()
    session.send(message, check=False)
    seconds = (
        kit.timers.hook_seconds(str(method)) if method in contract.HOOK_METHODS else kit.timers.cancel_grace
    )
    if request_id is None:
        return session.take_null_id_error(f"a request without an integer id: {message!r:.80}")["error"][
            "data"
        ]["code"]
    reply = session.response(request_id, time.monotonic() + seconds)
    if reply is None:
        raise CaseFailure(f"provider-timeout: no answer to {method} within {seconds:g} s")
    return reply.code


@case(
    "request-examples", "each Request example's mutations: unknown fields ignored, the rest invalid-request"
)
def request_examples(kit: Kit) -> str:
    sent = [i for i in messages.invalid_examples() if i.definition in (ROOT, "Request") and live(i)]
    notifications = _live("Notification")
    with kit.ready() as (session, _):
        for invalid in sent:
            expected = _answer(kit, session, invalid.source)
            got = _answer(kit, session, invalid.instance)
            if invalid.tolerated and got != expected:
                raise CaseFailure(
                    f"a {invalid.describe()} got {got}, the example {expected}: "
                    "unknown fields are ignored (section 9)"
                )
            if not invalid.tolerated and got != "invalid-request":
                raise CaseFailure(f"a {invalid.describe()} must get invalid-request, not {got}")
        for invalid in notifications:
            notification = copy.deepcopy(invalid.instance)
            if isinstance(notification.get("params"), dict) and "id" in notification["params"]:
                notification["params"]["id"] = session.next_id()  # an id never sent: the cancel is ignored
            session.send(notification, check=False)
        session.sentinel()
    return f"{len(sent)} requests, {len(notifications)} notifications"


def _initialize_code(kit: Kit, params: Any) -> str:
    with kit.session() as session:
        return Reply(kit.initialize_reply(session, params), 0.0, 0).code


def _accepted_code(kit: Kit, params: Any) -> str:
    """What an acceptable InitializeParams must get: a result, or ``required-feature-missing`` when it
    doesn't offer a feature the provider requires (protocol section 3)."""
    required = kit.first_result()["features"]["required"]
    capabilities = params.get("capabilities") if isinstance(params, dict) else None
    offered = capabilities.get("features", []) if isinstance(capabilities, dict) else []
    return "required-feature-missing" if any(f not in offered for f in required) else "result"


@case(
    "initialize-examples",
    "InitializeParams examples and unknown fields are accepted; other mutations invalid-params",
)
def initialize_examples(kit: Kit) -> str:
    valid = messages.valid_examples("InitializeParams")
    invalid = _live("InitializeParams")
    for example in valid:
        code, expected = _initialize_code(kit, example), _accepted_code(kit, example)
        if code != expected:
            raise CaseFailure(f"the InitializeParams example must get {expected}, not {code}")
    for mutation in invalid:
        code = _initialize_code(kit, mutation.instance)
        expected = _accepted_code(kit, mutation.instance) if mutation.tolerated else "invalid-params"
        if code != expected:
            raise CaseFailure(f"{mutation.describe()} must get {expected}, not {code}")
    with kit.session() as session:
        params = kit.initialize_params(session)
        for key in ("host", "capabilities", "limits"):
            params[key]["x-conformance-unknown"] = True
        reply = kit.initialize_reply(session, params)
        if "error" in reply:
            raise CaseFailure(
                f"unknown fields in host, capabilities and limits got {reply['error']['data']['code']}"
            )
    return f"{len(valid)} valid, {len(invalid)} mutations, nested unknown fields"


@case(
    "hook-examples",
    "each hook accepts its example params and unknown fields, and refuses other mutations",
)
def hook_examples(kit: Kit) -> str:
    invalid = _live("HookParamsBase")
    hooks = kit.declared_hooks()
    with kit.ready() as (session, _):
        for method in hooks:
            reply = kit.checked_call(session, method, kit.hook_params(session, method))
            if reply.code in REFUSALS:
                raise CaseFailure(f"{method} refused its example params with {reply.code}")
            for mutation in invalid:
                params = _transplant(mutation, kit.hook_params(session, method))
                reply = kit.checked_call(session, method, params, check=False)
                what = f"{method} with {mutation.mutation} {mutation.pointer}"
                if mutation.tolerated and reply.code in REFUSALS:
                    raise CaseFailure(f"{what} got {reply.code}: unknown fields are ignored (section 9)")
                if not mutation.tolerated:
                    expect_error(reply.message, "invalid-params", what)
    return f"{len(hooks)} hooks, 1 valid and {len(invalid)} mutations each"


@case("cancel-examples", "a $/cancelRequest with invalid params, or for an id not in flight, gets no answer")
def cancel_examples(kit: Kit) -> str:
    invalid = _live("CancelParams")
    with kit.ready() as (session, _):
        for mutation in invalid:
            params = copy.deepcopy(mutation.instance)
            if framing.is_integer(params.get("id")):
                params["id"] = session.next_id()
            session.notify("$/cancelRequest", params, check=False)
        session.notify("$/cancelRequest", messages.cancel_params(session.next_id()))
        session.sentinel()
    return f"1 valid, {len(invalid)} mutations"


# Framing -------------------------------------------------------------------------------


def _deep(depth: int) -> list[Any]:
    """A value whose nesting depth is ``depth``."""
    value: list[Any] = []
    for _ in range(depth - 1):
        value = [value]
    return value


def _ping(request_id: Any, method: str = "x-conformance/frame", params: Any = None) -> dict[str, Any]:
    """A request for a method nobody serves, so its only right answer is ``method-not-found``."""
    return (
        messages.request(request_id, method)
        if params is None
        else messages.request(request_id, method, params)
    )


def _nested(depth: int) -> bytes:
    """A notification whose nesting depth is ``depth`` (the message object itself is 1)."""
    return framing.dumps(messages.notification("x-conformance/deep", _deep(depth - 1)))


def _null_id_frames() -> list[tuple[str, bytes, str]]:
    ping = framing.dumps(_ping(1))
    no_result = messages.notification("x-conformance/neither")
    del no_result["method"]
    return [
        ("a body that isn't JSON", ping[:-1], "parse-error"),
        (
            "a body with a byte order mark",
            b"\xef\xbb\xbf" + framing.dumps(messages.notification("x")),
            "parse-error",
        ),
        ("a batch", framing.dumps([_ping(1)]), "invalid-request"),
        ("a JSON value that isn't an object", framing.dumps("x-conformance"), "invalid-request"),
        ("an object with neither method nor result", framing.dumps(no_result), "invalid-request"),
        ("an id above 2^53-1", framing.dumps(_ping(2**53)), "invalid-request"),
        ("an id of 1.0", framing.dumps(_ping(1.0)), "invalid-request"),
    ]


def _accepted_frames(request_id: int) -> list[tuple[str, bytes]]:
    """Frames the provider must read like any other: each asks for an unknown method on ``request_id``."""
    body = framing.dumps(_ping(request_id))
    length = b"Content-Length: %d\r\n" % len(body)
    pad = b"X-Conformance-Pad: "
    full_line = pad + b"x" * (framing.MAX_HEADER_LINE - len(pad)) + b"\r\n"
    utf8 = json.dumps(_ping(request_id, "x-conformance/\u00fcn\u00efc\u00f8d\u00e9"), ensure_ascii=False)
    deep = framing.dumps(_ping(request_id, "x-conformance/deep", _deep(framing.MAX_DEPTH - 1)))
    return [
        ("an ignored header", b"Content-Type: application/json\r\n" + length + b"\r\n" + body),
        ("a 1024-byte header line", full_line + length + b"\r\n" + body),
        ("8 header lines", full_line * (framing.MAX_HEADER_LINES - 1) + length + b"\r\n" + body),
        ("a UTF-8 body", framing.encode_frame(utf8.encode("utf-8"))),
        ("nesting 64 deep", framing.encode_frame(deep)),
    ]


@case(
    "framing-recoverable",
    "bad JSON, batches, bad ids and objects get errors; headers, UTF-8 and depth 64 are read",
)
def framing_recoverable(kit: Kit) -> str:
    with kit.ready() as (session, _):
        for what, body, code in _null_id_frames():
            session.expect_null_id()
            session.send_bytes(framing.encode_frame(body))
            expect_error(session.take_null_id_error(what), code, what)
        id_errors = _id_errors(session)
        for what, message in id_errors:
            session.send(message, check=False)
            if "method" in message and "id" in message:  # the id is usable: the error carries it
                reply = session.require(message["id"], kit.timers.cancel_grace, what)
            else:  # not a request or a response: it claims no id, and the error carries none
                reply = session.take_null_id_error(what)
            expect_error(reply, "invalid-request", what)
        session.send(messages.success(session.next_id()), check=False)  # dropped
        accepted = _accepted_frames(0)
        for what, _ in accepted:
            request_id = session.next_id()
            raw = dict(_accepted_frames(request_id))[what]
            session.expect(request_id, "x-conformance/frame")
            session.send_bytes(raw)
            expect_error(session.require(request_id, kit.timers.cancel_grace, what), "method-not-found", what)
        session.sentinel()
    return f"{len(_null_id_frames()) + len(id_errors)} refused, {len(accepted)} read, a response dropped"


def _id_errors(session: Session) -> list[tuple[str, dict[str, Any]]]:
    no_method, nested, no_jsonrpc = session.next_id(), session.next_id(), session.next_id()
    session.expect(nested, "x-conformance/unsafe")
    session.expect_null_id()  # an object with an id and no method is neither a request nor a response
    session.expect_null_id()  # a response without jsonrpc is not a valid response
    without_method = _ping(no_method)
    del without_method["method"]
    without_jsonrpc = messages.success(no_jsonrpc)
    del without_jsonrpc["jsonrpc"]
    return [
        ("an object with an id and no method", without_method),
        (
            "an integer above 2^53-1 in params",
            _ping(nested, "x-conformance/unsafe", messages.cancel_params(framing.MAX_SAFE_INT + 1)),
        ),
        ("a response without jsonrpc", without_jsonrpc),
    ]


def _with_first_key_twice(body: bytes) -> bytes:
    first = body[1 : body.index(b",") + 1]
    return b"{" + first + body[1:]


def _fatal_frames(limit: int) -> dict[str, bytes]:
    pad = b"X-Conformance-Pad: x\r\n"
    return {
        "a missing Content-Length": b"Content-Type: application/json\r\n\r\n{}",
        "a duplicate Content-Length": b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
        "a body over maxMessageBytes": b"Content-Length: %d\r\n\r\n" % (limit + 1),
        "a header line over 1024 bytes": b"X-Conformance-Pad: " + b"x" * framing.MAX_HEADER_LINE + b"\r\n",
        "9 header lines": pad * framing.MAX_HEADER_LINES + b"Content-Length: 2\r\n\r\n{}",
        "a header line ending in a bare LF": b"Content-Length: 2\n\r\n{}",
        "a duplicate key": framing.encode_frame(
            _with_first_key_twice(framing.dumps(messages.notification("exit")))
        ),
        "nesting 65 deep": framing.encode_frame(_nested(framing.MAX_DEPTH + 1)),
    }


@case("framing-fatal", "a framing error from the host ends the provider with status 1 and no more output")
def framing_fatal(kit: Kit) -> str:
    frames = _fatal_frames(PROPOSED_LIMIT)
    for what in frames:
        with kit.ready() as (session, result):
            limit = result["limits"].get("maxMessageBytes", PROPOSED_LIMIT)
            session.send_bytes(_fatal_frames(limit)[what])
            status = session.drain_to_eof(kit.timers.exit, what, silent=True)
            if status != 1:
                raise CaseFailure(f"{what} must end the provider with status 1, not {status}")
    return f"{len(frames)} fatal frames"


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


# Initialize ------------------------------------------------------------------------


@case("before-initialize", "a request before initialize gets not-initialized, and initialize still works")
def before_initialize(kit: Kit) -> None:
    with kit.session() as session:
        reply = session.require(session.request("shutdown"), kit.timers.shutdown, "shutdown")
        expect_error(reply, "not-initialized", "shutdown before initialize")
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
    beyond = ours + 1000
    with kit.session() as session:
        reply = kit.initialize_reply(session, versions=(beyond, beyond))
        error = expect_error(reply, "protocol-version-unsupported", f"the version range {beyond}..{beyond}")
        supported = error["data"].get("supported")
        if supported is None:
            raise CaseFailure("protocol-version-unsupported must carry data.supported")
        if supported["min"] <= beyond <= supported["max"]:
            raise CaseFailure(f"data.supported {supported} includes the refused version {beyond}")
        if kit.manifest is not None and supported != kit.manifest["protocol"]:
            raise CaseFailure(
                f"data.supported {supported} isn't the manifest's protocol {kit.manifest['protocol']}"
            )
    with kit.session() as session:
        result = kit.initialize(session, versions=(1, ours + 5))
        expected = min(ours + 5, supported["max"])
        if result["protocolVersion"] != expected:
            raise CaseFailure(
                f"the highest common version of 1..{ours + 5} is {expected}, not {result['protocolVersion']}"
            )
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


# Calls -------------------------------------------------------------------------------


@case(
    "call",
    "each hook answers its call input with a result in time, writes only what it lists, and repeats it",
)
def call(kit: Kit) -> str:
    notes, untested = [], []
    with kit.ready() as (session, _):
        for method in kit.declared_hooks():
            first_params = kit.hook_params(session, method)
            first = kit.checked_call(session, method, first_params)
            if first.code in UNTESTABLE_INPUT:
                untested.append(f"{method}: {first.code}")
                continue
            if first.code != "result":
                raise CaseFailure(f"{method} failed: {first.code}: {first.message['error']['message']}")
            second_params = kit.hook_params(session, method)
            second = kit.checked_call(session, method, second_params)
            if not _nondeterministic(first) and _normalized(first, first_params) != _normalized(
                second, second_params
            ):
                raise CaseFailure(
                    f"{method} gave different results for the same request (section 4, reproducible)"
                )
            notes.append(f"{method}: {_outcome(first)}")
    if untested:
        raise CaseIncomplete(f"the call input couldn't be tested: {'; '.join(untested)} (--inputs)")
    return "; ".join(notes)


@case(
    "coverage",
    "a hook given an input outside its coverage returns unknown with a reason, or input-unsupported",
)
def coverage(kit: Kit) -> str:
    hooks = kit.declared_hooks()
    tested = [m for m in hooks if kit.input_for(m, "outside") is not None]
    with kit.ready() as (session, _):
        for method in tested:
            reply = kit.checked_call(session, method, kit.hook_params(session, method, "outside"))
            if "error" in reply.message:
                expect_error(reply.message, "input-unsupported", f"{method} outside its coverage")
            elif reply.message["result"]["coverage"]["status"] != "unknown":
                raise CaseFailure(
                    f"{method} outside its coverage returned {reply.message['result']['coverage']['status']}"
                )
    missing = [m for m in hooks if m not in tested]
    if missing:
        raise CaseIncomplete(f"no `outside` input given for {', '.join(missing)} (--inputs)")
    return ", ".join(tested)


@case(
    "concurrent",
    "maxInFlight calls (up to the host's cap) all in flight at once, each answered in its own outDir",
)
def concurrent(kit: Kit) -> str:
    declared = kit.first_result()["limits"]["maxInFlight"]
    count = min(declared, messages.max_in_flight())
    if count < 2:
        raise CaseNotApplicable("maxInFlight is 1")
    method = kit.declared_hooks()[0]
    kit.need_input(method, "overlap")
    with kit.ready() as (session, _):
        all_params = [kit.hook_params(session, method, "overlap") for _ in range(count)]
        before = watch.snapshot(session.watch_roots)
        deadline = time.monotonic() + kit.timers.hook_seconds(method)
        ids = [session.request(method, params) for params in all_params]
        replies = _overlapping_replies(session, method, ids, deadline)
        session.judge_writes(before, watch.snapshot(session.watch_roots), [session.records[i] for i in ids])
    if (
        not _nondeterministic(replies[ids[0]])
        and len({_normalized(replies[i], p) for i, p in zip(ids, all_params, strict=True)}) > 1
    ):
        raise CaseFailure(f"concurrent {method} calls with the same input gave different results")
    return f"{count} overlapping {method} calls (declared {declared})"


def _overlapping_replies(session: Session, method: str, ids: list[int], deadline: float) -> dict[int, Reply]:
    """Each reply as it arrives. The ``overlap`` input returns only once all ``ids`` are in flight
    together, so a result proves they overlapped, and any other reply fails at once."""
    replies: dict[int, Reply] = {}
    while len(replies) < len(ids):
        found = session.next_reply(set(ids) - set(replies), deadline)
        if found is None:
            raise CaseFailure(
                f"provider-timeout: {len(ids) - len(replies)} of {len(ids)} overlapping {method} calls "
                "got no answer by their deadline, so the declared maxInFlight wasn't reached"
            )
        request_id, reply = found
        if reply.code != "result":
            position = ids.index(request_id) + 1
            raise CaseFailure(f"concurrent {method} call {position} of {len(ids)} got {reply.code}")
        replies[request_id] = reply
    return replies


# Cancel, timeout, end of input --------------------------------------------------------------


@case(
    "cancel",
    "a cancelled call is answered within the cancel grace; then the provider serves the next request",
)
def cancel(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    kit.need_input(method, "slow")
    with kit.ready() as (session, _):
        before = watch.snapshot(session.watch_roots)
        request_id = session.request(method, kit.hook_params(session, method, "slow"))
        # An unknown field on a live cancel is ignored like any other (protocol section 9).
        reply = session.cancel_and_wait(
            request_id, f"a cancelled {method}", extra={"x-conformance-unknown": True}
        )
        session.judge_call(request_id, before)
        session.sentinel()
    return f"{method}: {_outcome(reply)}"


@case("timeout", "a call past its deadline gets $/cancelRequest and is answered within the grace")
def timeout(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    kit.need_input(method, "slow")
    with kit.ready() as (session, _):
        before = watch.snapshot(session.watch_roots)
        request_id = session.request(method, kit.hook_params(session, method, "slow"))
        if session.response(request_id, time.monotonic() + kit.probe_deadline) is not None:
            raise CaseIncomplete(
                f"the slow {method} finished within the {kit.probe_deadline:g} s probe deadline"
            )
        reply = session.cancel_and_wait(request_id, f"{method} past a {kit.probe_deadline:g} s deadline")
        session.judge_call(request_id, before)
        session.sentinel()
    return f"{method}: {_outcome(reply)}"


def _slow_or_call(kit: Kit, method: str) -> str:
    return "slow" if kit.input_for(method, "slow") is not None else "call"


@case("crash", "when the host goes away mid-request (end of input), the provider exits within the exit timer")
def crash(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    with kit.ready() as (session, _):
        session.request(method, kit.hook_params(session, method, _slow_or_call(kit, method)))
        session.close_stdin()
        status = session.drain_to_eof(kit.timers.exit, "its input closed mid-request")
    return f"exit status {status}"


@case("exit-in-flight", "exit with a request in flight ends the provider within the exit timer")
def exit_in_flight(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    with kit.ready() as (session, _):
        session.request(method, kit.hook_params(session, method, _slow_or_call(kit, method)))
        session.notify("exit")
        status = session.drain_to_eof(kit.timers.exit, "exit mid-request")
    return f"exit status {status}"


@case(
    "shutdown", "shutdown answers null and a later request invalid-request; exit or end of input then gives 0"
)
def shutdown(kit: Kit) -> None:
    with kit.ready() as (session, _):
        session.require(session.request("shutdown"), kit.timers.shutdown, "shutdown")
        reply = session.require(session.request("shutdown"), kit.timers.shutdown, "a second shutdown")
        expect_error(reply, "invalid-request", "a request after shutdown")
    with kit.ready() as (session, _):
        session.require(session.request("shutdown"), kit.timers.shutdown, "shutdown")
        session.close_stdin()
    with kit.ready() as (session, _):
        session.notify("exit")


@case(
    "shutdown-in-flight",
    "shutdown with a request in flight: null within the shutdown timer, after any reply to it",
)
def shutdown_in_flight(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    kit.need_input(method, "slow")
    with kit.ready() as (session, _):
        request_id = session.request(method, kit.hook_params(session, method, "slow"))
        reply = session.require(
            session.request("shutdown"), kit.timers.shutdown, "shutdown with a call in flight"
        )
        if "error" in reply:
            raise CaseFailure(f"shutdown with a call in flight got {reply['error']['data']['code']}")
        answered = session.answered.get(request_id)
    return f"{method}: {'answered ' + answered.code if answered else 'abandoned'} before the null"
