# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand_contracts.SchemaCheckedModel, the base of every schema-checked wrapper: a refusal holds no input
value or input-defined key on either failure path, the published schema judges the raw wire-form input before
pydantic coerces it, an instance passed back in is checked again, and ``to_wire`` gives back what was given,
with no null for an unset optional."""

from __future__ import annotations

import copy
import json
import traceback
from datetime import UTC, datetime, timedelta, timezone
from typing import Annotated, Any, cast

import benchhand_contracts
import pytest
from benchhand_contracts import (
    AuditEntry,
    ContractRefusal,
    Envelope,
    Finding,
    ProvenanceStamp,
    ProviderManifest,
    SchemaCheckedModel,
    schema_at,
    violations,
)
from benchhand_contracts.models.common import finding_schema
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.provider.manifest_schema import Manifest
from pydantic import Field, field_validator

PLACEHOLDER = "example-value"
WRAPPERS = [
    wrapper
    for wrapper in (getattr(benchhand_contracts, name) for name in benchhand_contracts.__all__)
    if isinstance(wrapper, type)
    and issubclass(wrapper, SchemaCheckedModel)
    and wrapper is not SchemaCheckedModel
]
FINDING: dict[str, Any] = {
    "code": "record.schema",
    "severity": "error",
    "message": "bad",
    "path": "hw/x.yaml",
}


def _manifest() -> dict[str, Any]:
    (example,) = (
        example
        for example in schema_at(ProviderManifest.published_schema_id)["examples"]
        if example["environment"]["kind"] == "freecad"
    )
    return copy.deepcopy(example)


def _assert_unquoted(refusal: ContractRefusal) -> None:
    """``PLACEHOLDER`` shows nowhere in the refusal, and no exception the caller handled shows through it."""
    shown = (
        str(refusal),
        repr(refusal),
        repr(refusal.errors()),
        refusal.json(),
        "".join(traceback.format_exception(refusal)),
    )
    for text in shown:
        assert PLACEHOLDER not in text
    assert refusal.__cause__ is None
    assert refusal.__suppress_context__ is True


def test_a_lone_surrogate_is_refused_by_the_i_json_rule_without_its_value() -> None:
    """A string that isn't I-JSON has no schema keyword; the refusal names the rule i-json and the pointer."""
    (example,) = [e for e in schema_at(Envelope.published_schema_id)["examples"] if "job" in e]
    broken = copy.deepcopy(example)
    broken["job"]["error"] = PLACEHOLDER + "\ud800"
    with pytest.raises(ContractRefusal) as refused:
        Envelope.model_validate(broken)
    assert [(error["pointer"], error["rule"]) for error in refused.value.errors()] == [
        ("/job/error", "i-json")
    ]
    _assert_unquoted(refused.value)


def _cyclic_timeouts(cycle: Any) -> dict[str, Any]:
    return _manifest() | {"timeouts": cycle}


def test_a_dict_that_holds_itself_is_refused_with_the_i_json_rule_not_recursion() -> None:
    loop: dict[str, Any] = {}
    loop["again"] = loop
    with pytest.raises(ContractRefusal) as refused:
        ProviderManifest.model_validate(_cyclic_timeouts(loop))
    assert {error["rule"] for error in refused.value.errors()} == {"i-json"}


def test_a_list_that_holds_itself_is_refused_with_the_i_json_rule_not_recursion() -> None:
    loop: list[Any] = []
    loop.append(loop)
    with pytest.raises(ContractRefusal) as refused:
        ProviderManifest.model_validate(_cyclic_timeouts([loop]))
    assert {error["rule"] for error in refused.value.errors()} == {"i-json"}


def test_the_cycle_refusal_points_at_the_back_edge_not_at_a_value_the_copy_fixed() -> None:
    """A tuple beside the back-edge becomes a list in the copy. The refusal names the back-edge, not the raw
    tuple that the copy has already made valid."""
    loop: dict[str, Any] = {"ok": (1,)}
    loop["again"] = loop
    with pytest.raises(ContractRefusal) as refused:
        ProviderManifest.model_validate(_cyclic_timeouts(loop))
    errors = refused.value.errors()
    assert [(error["rule"], error["quote"]) for error in errors] == [("i-json", None)]
    pointer = errors[0]["pointer"]
    assert isinstance(pointer, str) and pointer.endswith("/again"), errors


def test_a_cycle_through_a_tuple_is_refused_not_recursed() -> None:
    loop: list[Any] = []
    loop.append((loop,))
    with pytest.raises(ContractRefusal) as refused:
        ProviderManifest.model_validate(_cyclic_timeouts({"k": loop}))
    assert "i-json" in {error["rule"] for error in refused.value.errors()}


def test_a_container_reached_twice_without_a_cycle_still_validates() -> None:
    quantity = {"value": 3, "units": "mm"}
    built = Finding.model_validate(FINDING | {"measured": quantity, "limit": quantity})
    assert built.to_wire() == FINDING | {"measured": quantity, "limit": quantity}


def test_every_wrapper_is_checked_hides_its_input_and_revalidates() -> None:
    assert {wrapper.__name__ for wrapper in WRAPPERS} >= {
        "Envelope",
        "Finding",
        "ProvenanceStamp",
        "ProviderManifest",
        "SealIntent",
        "VerificationRow",
    }
    for wrapper in WRAPPERS:
        assert wrapper.model_config.get("hide_input_in_errors") is True, wrapper
        assert wrapper.model_config.get("revalidate_instances") == "always", wrapper


def test_a_schema_refusal_names_the_real_pointer_and_quotes_a_rejected_scalar() -> None:
    manifest: dict[str, Any] = _manifest() | {"timeouts": {"example-key": -1}}
    with pytest.raises(ContractRefusal) as refused:
        ProviderManifest.model_validate(manifest)
    assert [(error["pointer"], error["rule"], error["quote"]) for error in refused.value.errors()] == [
        ("/timeouts/example-key", "minimum: -1", "-1"),
    ]


def test_a_url_field_is_refused_at_its_pointer_without_quoting_the_value() -> None:
    """The shared URL type refuses userinfo, so a refused URL is never quoted, whatever it holds."""
    manifest: dict[str, Any] = _manifest()
    manifest["environment"]["addons"][0]["url"] = "https://user:example@host.invalid/"
    with pytest.raises(ContractRefusal) as refused:
        ProviderManifest.model_validate(manifest)
    assert [(error["pointer"], error["rule"], error["quote"]) for error in refused.value.errors()] == [
        ("/environment/addons/0/url", "pattern", None)
    ]
    shown = (str(refused.value), repr(refused.value.errors()), refused.value.json())
    assert not any("user:example" in text or "host.invalid" in text for text in shown)


def test_a_schema_refusal_never_quotes_a_rejected_object_or_array() -> None:
    manifest: dict[str, Any] = _manifest() | {"timeouts": [PLACEHOLDER], "summary": {"k": PLACEHOLDER}}
    with pytest.raises(ContractRefusal) as refused:
        ProviderManifest.model_validate(manifest)
    assert sorted((error["pointer"], error["rule"], error["quote"]) for error in refused.value.errors()) == [
        ("/summary", "type", None),
        ("/timeouts", "type", None),
    ]
    _assert_unquoted(refused.value)


def test_a_refusal_raised_while_the_caller_handles_an_exception_shows_none_of_its_input() -> None:
    manifest = _manifest()
    manifest["environment"]["addons"][0]["url"] = "http://github.com/shaise/FreeCAD_SheetMetal"
    try:
        try:
            raise ValueError(f"the caller's own error, quoting {PLACEHOLDER}")
        except ValueError:
            ProviderManifest.model_validate(manifest)
    except ContractRefusal as refusal:
        assert isinstance(refusal.__context__, ValueError)  # Python keeps it; from None hides it
        _assert_unquoted(refusal)
    else:
        pytest.fail("the manifest was accepted")


def test_a_schema_refusal_from_json_text_or_keywords_quotes_the_rejected_scalar() -> None:
    manifest = _manifest() | {"timeouts": {"example-key": -1}}
    with pytest.raises(ContractRefusal) as from_json:
        ProviderManifest.model_validate_json(json.dumps(manifest))
    assert [error["quote"] for error in from_json.value.errors()] == ["-1"]
    with pytest.raises(ContractRefusal) as from_keywords:
        Finding(code="record.schema", severity=Severity.error, message="bad", path=f"../{PLACEHOLDER}")
    assert [(error["pointer"], error["quote"]) for error in from_keywords.value.errors()] == [
        ("/path", f'"../{PLACEHOLDER}"')
    ]


class _PydanticRefuses(ProviderManifest):
    """A wrapper whose own pydantic rules refuse a summary and a timeout that the schema accepts, to reach
    pydantic's failure path."""

    timeouts: dict[str, Annotated[int, Field(lt=0)]] | None = None

    @field_validator("summary")
    @classmethod
    def _no_summary(cls, value: str | None) -> str | None:
        raise ValueError(f"no summary such as {value}")


def test_a_pydantic_refusal_names_the_real_pointer_and_quotes_its_scalar_input() -> None:
    manifest = _manifest() | {"summary": PLACEHOLDER, "timeouts": {"example-key": 60}}
    assert violations(ProviderManifest.published_schema_id, manifest) == []
    with pytest.raises(ContractRefusal) as refused:
        _PydanticRefuses.model_validate(manifest)
    assert [(error["pointer"], error["rule"], error["quote"]) for error in refused.value.errors()] == [
        ("/summary", "value_error", f'"{PLACEHOLDER}"'),
        ("/timeouts/example-key", "less_than", "60"),
    ]
    assert "no summary such as" not in refused.value.json()  # the validator's own message stays out


def test_a_refusal_of_a_missing_field_names_it() -> None:
    with pytest.raises(ContractRefusal) as refused:
        Finding.model_validate({"code": "record.schema", "severity": "error", "subject": "LMP-0001"})
    assert refused.value.errors() == [
        {
            "pointer": "",
            "schema_path": f"{Finding.published_schema_id}#/required",
            "rule": "required message",
            "missing": "message",
            "quote": None,
        }
    ]


def test_a_string_for_an_integer_is_refused_before_pydantic_coerces_it() -> None:
    manifest = _manifest()
    manifest["protocol"]["min"] = "1"
    assert Manifest.model_validate(manifest).protocol.min == 1  # pydantic alone coerces it
    with pytest.raises(ContractRefusal, match="/protocol/min: type"):
        ProviderManifest.model_validate(manifest)
    finding = FINDING | {"line": "3"}
    assert finding_schema.Finding.model_validate(finding).line == 3
    with pytest.raises(ContractRefusal, match="/line: type"):
        Finding.model_validate(finding)


def test_a_copy_updated_to_break_the_schema_is_refused_when_validated_again() -> None:
    valid = Finding.model_validate(FINDING)
    broken = valid.model_copy(update={"path": f"../{PLACEHOLDER}"})  # model_copy runs no validation
    with pytest.raises(ContractRefusal, match="/path: not"):
        Finding.model_validate(broken)
    assert Finding.model_validate(valid).to_wire() == FINDING


def test_a_nested_dict_keyed_by_python_names_is_refused() -> None:
    """The wrappers take the wire form only: requires_python is the generated model's Python name for the
    contract's requires-python."""
    manifest = _manifest()
    manifest["environment"] = {
        "kind": "uv",
        "requires_python": ">=3.12",
        "dependencies": [f"{PLACEHOLDER}==1.0"],
    }
    Manifest.model_validate(manifest)  # the generated model alone accepts either name
    with pytest.raises(ContractRefusal, match="/environment: required requires-python") as refused:
        ProviderManifest.model_validate(manifest)
    _assert_unquoted(refused.value)


def _examples() -> list[tuple[type[SchemaCheckedModel], Any]]:
    return [
        (wrapper, example)
        for wrapper in WRAPPERS
        for example in schema_at(wrapper.published_schema_id).get("examples", [])
    ]


@pytest.mark.parametrize(
    ("wrapper", "example"), _examples(), ids=lambda value: value.__name__ if isinstance(value, type) else ""
)
def test_an_example_round_trips_through_the_wire_form(
    wrapper: type[SchemaCheckedModel], example: Any
) -> None:
    built = wrapper.model_validate(example)
    assert built.to_wire() == example
    assert json.loads(built.to_wire_json()) == example
    assert violations(wrapper.published_schema_id, built.to_wire()) == []
    assert wrapper.model_validate(built).to_wire() == example  # a built instance validates as its wire form


def test_every_wrapper_has_an_example() -> None:
    assert {wrapper for wrapper, _ in _examples()} == set(WRAPPERS)


def test_a_root_model_wrapper_takes_its_wire_form_positionally() -> None:
    """ProvenanceStamp wraps a RootModel, which is built as ProvenanceStamp(wire_dict)."""
    examples = schema_at(ProvenanceStamp.published_schema_id)["examples"]
    for example in examples:
        assert ProvenanceStamp(example).to_wire() == example
    broken = copy.deepcopy(examples[0]) | {"call_id": PLACEHOLDER}
    with pytest.raises(ContractRefusal) as refused:
        ProvenanceStamp(broken)
    _assert_unquoted(refused.value)


def _with_timestamp(wrapper: type[SchemaCheckedModel], stamp: str) -> dict[str, Any]:
    """The wrapper's first example with a timestamp, with that timestamp set to ``stamp``: an audit entry's
    time, or an envelope job's createdAt."""
    examples = schema_at(wrapper.published_schema_id)["examples"]
    if wrapper is AuditEntry:
        return copy.deepcopy(examples[0]) | {"time": stamp}
    example = copy.deepcopy(next(example for example in examples if "job" in example))
    example["job"]["createdAt"] = stamp
    return example


TIMESTAMPS = [
    "2026-03-02T09:14:07Z",
    "2026-03-02T09:14:07.4Z",
    "2026-03-02T09:14:07.412Z",
    "2026-03-02T09:14:07.41200Z",
    "2026-03-02T09:14:07.412345+02:00",
]
# An envelope's job is a JobHandle, whose times are UTC with at most three fractional digits (spec 004 FR-058).
HANDLE_TIMESTAMPS = TIMESTAMPS[:3]


@pytest.mark.parametrize(
    ("wrapper", "stamp"),
    [(AuditEntry, stamp) for stamp in TIMESTAMPS] + [(Envelope, stamp) for stamp in HANDLE_TIMESTAMPS],
    ids=lambda value: value if isinstance(value, str) else value.__name__,
)
def test_a_timestamp_keeps_its_exact_string_on_the_wire(
    wrapper: type[SchemaCheckedModel], stamp: str
) -> None:
    # Fractional precisions 0, 1, 3, 5 and 6; pydantic alone would write each but the first as six digits.
    given = _with_timestamp(wrapper, stamp)
    built = [
        wrapper.model_validate(given),
        wrapper(cast(Any, given)) if wrapper is AuditEntry else wrapper(**given),
        wrapper.model_validate_json(json.dumps(given)),
    ]
    for instance in built:
        assert instance.to_wire() == given
        assert instance.to_wire_json() == json.dumps(given, separators=(",", ":"))
        assert wrapper.model_validate(instance).to_wire() == given
        assert wrapper.model_validate(instance.model_copy()).to_wire() == given


def test_a_timestamp_a_copy_changed_is_written_in_pydantics_form() -> None:
    entry = AuditEntry.model_validate(_with_timestamp(AuditEntry, "2026-03-02T09:14:07.412Z"))
    later = datetime(2026, 3, 2, 9, 14, 8, 412000, tzinfo=UTC)
    # Same instant, another offset: the accepted string no longer says what the field holds.
    elsewhere = datetime(2026, 3, 2, 11, 14, 7, 412000, tzinfo=timezone(timedelta(hours=2)))
    for changed, written in [
        (later, "2026-03-02T09:14:08.412000Z"),
        (elsewhere, "2026-03-02T11:14:07.412000+02:00"),
    ]:
        copied = entry.model_copy(update={"root": entry.root.model_copy(update={"time": changed})})
        assert copied.to_wire()["time"] == written
        assert AuditEntry.model_validate(copied).to_wire()["time"] == written


@pytest.mark.parametrize("stamp", ["2026-02-30T09:14:07Z", "2026-12-31T23:59:60Z"])
def test_a_timestamp_the_calendar_lacks_is_refused_at_its_real_pointer(stamp: str) -> None:
    """The stated limit: the schema's pattern checks the form, not the calendar, so the schema and Ajv accept
    this timestamp, and only the Python path refuses it, because no datetime exists for it."""
    given = _with_timestamp(AuditEntry, stamp)
    assert violations(AuditEntry.published_schema_id, given) == []
    with pytest.raises(ContractRefusal) as refused:
        AuditEntry.model_validate(given)
    # Pydantic tries each branch of the entry's union and writes the branch's label into the location; the
    # pointer leaves the label out, so it is the timestamp's place in the entry.
    errors = refused.value.errors()
    assert ("/time", "datetime_from_date_parsing", f'"{stamp}"') in {
        (error["pointer"], error["rule"], error["quote"]) for error in errors
    }
    assert not any("Benchhand" in str(error["pointer"]) for error in errors)


def test_a_built_stamp_is_a_valid_nested_provenance() -> None:
    entry = next(
        example
        for example in schema_at(AuditEntry.published_schema_id)["examples"]
        if "tool" in example.get("provenance", {})
    )
    stamp = ProvenanceStamp(entry["provenance"])
    for built in (
        AuditEntry.model_validate(entry | {"provenance": stamp}),
        AuditEntry(cast(Any, entry | {"provenance": stamp})),
    ):
        assert built.to_wire() == entry
    broken = ProvenanceStamp(entry["provenance"]).model_copy()
    broken.root.unknown_tool = True  # both identities: the stamp's oneOf refuses it inside the entry
    with pytest.raises(ContractRefusal, match="oneOf"):
        AuditEntry.model_validate(entry | {"provenance": broken})
