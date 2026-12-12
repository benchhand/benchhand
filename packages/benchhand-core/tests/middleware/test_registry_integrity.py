# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry's startup integrity checks (spec 011, FR-070; research R19; CWE-345): an invalid ``registry.json``,
a published contract the install can't supply, a registry folder or bundled schema that lies outside the installed
package, a bundled schema that is missing, unreadable or can reach a non-local reference, and a bundle whose
``$id`` or header differs from its entry each refuse the load with a finding that names the tool and the check.
A finding points at ``registry.json`` and the entry's field, and never quotes a host path or a registry value."""

from __future__ import annotations

import errno
import json
import os
import shutil
from collections.abc import Callable, Iterator
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import validation as contracts_validation
from benchhand_contracts.models.tool.descriptor_schema import Access
from benchhand_core.middleware import CallState, Envelope, RegistryRefused, ToolRegistry
from benchhand_core.middleware import registry as registry_module
from benchhand_core.middleware.registry import (
    CONTRACT_UNAVAILABLE,
    REGISTRY_INVALID,
    SCHEMA_CONTRACT_MISMATCH,
    SCHEMA_ID_FRAGMENT,
    SCHEMA_ID_MISMATCH,
    SCHEMA_MISSING,
    SCHEMA_OUTSIDE_PACKAGE,
    SCHEMA_UNREADABLE,
    SCHEMA_VERSION_MISMATCH,
)
from benchhand_core.record.finding import Finding

from .conftest import tool_descriptor, write_registry

READ = "policy.get"
WRITE = "record.write"
INPUT = f"{READ}.input.schema.json"
OUTPUT = f"{READ}.output.schema.json"
READ_INPUT = "/tools/0/input_schema"
READ_OUTPUT = "/tools/0/output_schema"
FIELDS = {INPUT: READ_INPUT, OUTPUT: READ_OUTPUT}
UNKNOWN_ID = "https://benchhand.github.io/benchhand/contracts/common/absent.schema.json"


def body(call: CallState) -> Envelope:
    raise AssertionError("no body runs at load")


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return write_registry(tmp_path / "tools", tool_descriptor(READ), tool_descriptor(WRITE, Access.write))


def load(folder: Path) -> ToolRegistry:
    return ToolRegistry.load(
        dict.fromkeys([READ, WRITE], body), defined_flags=set(), enabled_flags=set(), folder=folder
    )


def refusals(folder: Path) -> list[Finding]:
    with pytest.raises(RegistryRefused) as refused:
        load(folder)
    for finding in refused.value.findings:
        assert finding.path == "registry.json"
        assert str(folder.parent) not in finding.message
    assert str(folder.parent) not in str(refused.value)
    return refused.value.findings


def found(folder: Path) -> list[tuple[str, str | None, str | None]]:
    return [(finding.code, finding.subject, finding.pointer) for finding in refusals(folder)]


def edit(path: Path, change: dict[str, Any]) -> None:
    path.write_text(json.dumps(json.loads(path.read_text()) | change))


def test_the_written_registry_loads(folder: Path) -> None:
    registry = load(folder)

    assert registry.schemas(READ).input_schema["$id"].endswith(f"tools/{INPUT}")


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"{not json", id="not-json"),
        pytest.param(b'{"tools": [{"descriptor": {}}]}', id="entry-fails-the-model"),
        pytest.param(b'{"tools": [], "extra": 1}', id="unknown-member"),
    ],
)
def test_a_registry_that_is_not_json_or_fails_its_contract_is_refused(folder: Path, content: bytes) -> None:
    (folder / "registry.json").write_bytes(content)

    assert found(folder) == [(REGISTRY_INVALID, "registry.json", None)]


def test_a_registry_the_contract_admits_but_the_model_refuses_is_refused(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The contract and its generated model can drift; the model's refusal is a finding, not a raised error."""
    monkeypatch.setattr(registry_module, "violations", lambda schema_id, document: [])
    (folder / "registry.json").write_bytes(b'{"tools": [{"descriptor": {}}]}')

    assert found(folder) == [(REGISTRY_INVALID, "registry.json", None)]


def test_a_schema_path_the_model_admits_but_the_published_contract_refuses_is_refused(folder: Path) -> None:
    """The generated model keeps the path pattern but drops its ``not``, so only the published JSON refuses ``..``."""
    registry = json.loads((folder / "registry.json").read_text())
    registry["tools"][0]["input_schema"] = f"../tools/{INPUT}"
    (folder / "registry.json").write_text(json.dumps(registry))

    assert found(folder) == [(REGISTRY_INVALID, "registry.json", None)]


def test_a_missing_registry_is_refused_with_the_errno_name(folder: Path) -> None:
    (folder / "registry.json").unlink()

    (finding,) = refusals(folder)

    assert (finding.code, finding.subject) == (REGISTRY_INVALID, "registry.json")
    assert "ENOENT" in finding.message


@pytest.mark.parametrize(
    ("name", "contract"),
    [("REGISTRY_SCHEMA_ID", "tool/registry"), ("ENVELOPE_SCHEMA_ID", "common/envelope")],
)
def test_a_published_contract_missing_from_the_install_is_refused(
    folder: Path, monkeypatch: pytest.MonkeyPatch, name: str, contract: str
) -> None:
    monkeypatch.setattr(registry_module, name, UNKNOWN_ID)

    assert found(folder) == [(CONTRACT_UNAVAILABLE, contract, None)]


@pytest.mark.parametrize(
    ("failure", "detail"),
    [
        pytest.param(json.JSONDecodeError("bad", "{", 0), "decoded", id="not-json"),
        pytest.param(KeyError("$id"), "decoded", id="no-id"),
        pytest.param(PermissionError(errno.EACCES, "denied /host/contracts"), "(EACCES)", id="os-error"),
    ],
)
def test_published_contracts_that_fail_to_load_are_refused_without_their_error_text(
    folder: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception, detail: str
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(registry_module, "violations", broken)

    (finding,) = refusals(folder)

    assert (finding.code, finding.subject) == (CONTRACT_UNAVAILABLE, "tool/registry")
    assert detail in finding.message
    assert "/host" not in finding.message
    assert "bad" not in finding.message


def test_a_missing_bundled_schema_is_refused(folder: Path) -> None:
    (folder / OUTPUT).unlink()

    assert found(folder) == [(SCHEMA_MISSING, READ, READ_OUTPUT)]


Damage = Callable[[str, Callable[[dict[str, Any]], None] | None], None]


def _clear_contract_caches() -> None:
    contracts_validation._registry.cache_clear()
    contracts_validation._validator.cache_clear()
    contracts_validation._schema_locations.cache_clear()


@pytest.fixture
def packaged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Damage]:
    """A copy of the packaged contracts under ``tmp_path``, which the contracts package loads once a test damages
    one: ``damage(contract, change)`` applies ``change`` to that contract's JSON, or removes it for ``None``."""
    package = tmp_path / "benchhand_contracts"
    shutil.copytree(Path(str(files("benchhand_contracts") / "schemas")), package / "schemas")

    def damage(contract: str, change: Callable[[dict[str, Any]], None] | None) -> None:
        path = package / "schemas" / f"{contract}.schema.json"
        if change is None:
            path.unlink()
        else:
            document = json.loads(path.read_text())
            change(document)
            path.write_text(json.dumps(document))
        monkeypatch.setattr(contracts_validation, "files", lambda name: package)
        _clear_contract_caches()

    yield damage
    _clear_contract_caches()


def unavailable(folder: Path, contract: str) -> Finding:
    (finding,) = refusals(folder)
    assert (finding.code, finding.subject, finding.pointer) == (CONTRACT_UNAVAILABLE, contract, None)
    assert "https://" not in finding.message
    assert "example" not in finding.message
    return finding


def test_a_packaged_contract_that_declares_an_unknown_dialect_is_refused(
    folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the registry check reads the damaged copy: the contracts package loads every contract at once, so
    damage it reads would also stop the finding that reports it from being checked against its contract."""
    package = tmp_path / "benchhand_contracts"
    shutil.copytree(Path(str(files("benchhand_contracts") / "schemas")), package / "schemas")
    edit(package / "schemas" / "tool" / "registry.schema.json", {"$schema": "https://example.com/dialect"})

    def damaged(schema_id: str, document: object) -> object:
        with monkeypatch.context() as patched:
            patched.setattr(contracts_validation, "files", lambda name: package)
            registry = contracts_validation._registry.__wrapped__()
        return contracts_validation.violations(schema_id, document, registry=registry)

    monkeypatch.setattr(registry_module, "violations", damaged)

    unavailable(folder, "tool/registry")


def test_a_packaged_contract_whose_dependency_is_missing_is_refused(folder: Path, packaged: Damage) -> None:
    """tool/registry refers to tool/descriptor, which validation follows for each entry's descriptor."""
    packaged("tool/descriptor", None)

    unavailable(folder, "tool/registry")


def test_a_packaged_envelope_contract_with_no_version_is_refused(folder: Path, packaged: Damage) -> None:
    """A missing version must not match a bundle whose header names none either."""
    header = json.loads((folder / OUTPUT).read_text())["x-contract"]
    edit(folder / OUTPUT, {"x-contract": header | {"version": None}})
    packaged("envelope/envelope", lambda document: document.pop("x-version"))

    unavailable(folder, "common/envelope")


def test_a_bundle_path_is_never_quoted(folder: Path) -> None:
    """A path the contract admits can hold control characters; the finding names the entry's field instead."""
    registry = json.loads((folder / "registry.json").read_text())
    registry["tools"][0]["input_schema"] = "policy\u001b[2J.json"
    (folder / "registry.json").write_text(json.dumps(registry))

    with pytest.raises(RegistryRefused) as refused:
        load(folder)

    (finding,) = refused.value.findings
    assert (finding.code, finding.path, finding.pointer) == (SCHEMA_MISSING, "registry.json", READ_INPUT)
    assert "input_schema" in finding.message
    assert "\u001b" not in str(refused.value)


def test_a_bundled_schema_linked_from_outside_the_folder_is_refused(folder: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_bytes((folder / INPUT).read_bytes())
    (folder / INPUT).unlink()
    (folder / INPUT).symlink_to(outside)

    assert found(folder) == [(SCHEMA_OUTSIDE_PACKAGE, READ, READ_INPUT)]


def test_a_registry_folder_that_is_a_link_out_of_the_package_is_refused(tmp_path: Path) -> None:
    """A link on the folder itself would move the bundles and the root they are checked against together."""
    elsewhere = write_registry(
        tmp_path / "elsewhere", tool_descriptor(READ), tool_descriptor(WRITE, Access.write)
    )
    package = tmp_path / "package"
    package.mkdir()
    (package / "tools").symlink_to(elsewhere, target_is_directory=True)

    (finding,) = refusals(package / "tools")

    assert (finding.code, finding.subject) == (REGISTRY_INVALID, "registry.json")
    assert "outside the installed package" in finding.message


def test_a_link_above_the_registry_folder_is_allowed(folder: Path, tmp_path: Path) -> None:
    (tmp_path / "linked").symlink_to(tmp_path, target_is_directory=True)

    load(tmp_path / "linked" / "tools")


def test_a_link_inside_the_folder_is_allowed(folder: Path) -> None:
    (folder / "copy.json").write_bytes((folder / INPUT).read_bytes())
    (folder / INPUT).unlink()
    (folder / INPUT).symlink_to(folder / "copy.json")

    load(folder)


@pytest.mark.parametrize("content", [b"{not json", b"[]"], ids=["not-json", "not-an-object"])
def test_a_bundled_schema_that_is_not_a_json_object_is_refused(folder: Path, content: bytes) -> None:
    (folder / INPUT).write_bytes(content)

    assert found(folder) == [(SCHEMA_UNREADABLE, READ, READ_INPUT)]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_unreadable_bundled_schema_is_refused_with_the_errno_name(folder: Path) -> None:
    (folder / INPUT).chmod(0)

    (finding,) = refusals(folder)

    assert (finding.code, finding.subject, finding.pointer) == (SCHEMA_UNREADABLE, READ, READ_INPUT)
    assert "EACCES" in finding.message


def test_a_bundled_schema_whose_id_differs_from_its_entry_is_refused(folder: Path) -> None:
    edit(
        folder / OUTPUT,
        {"$id": "https://benchhand.github.io/benchhand/contracts/tools/record.write.output.schema.json"},
    )

    assert found(folder) == [(SCHEMA_ID_MISMATCH, READ, READ_OUTPUT)]


def test_a_bundle_whose_file_name_holds_a_fragment_is_refused(folder: Path) -> None:
    """Its ``$id`` matches the file name literally, but the validation step would look the bundle up by the part
    before the ``#`` and read the rest as a fragment."""
    renamed = f"{READ}.output#x.schema.json"
    registry = json.loads((folder / "registry.json").read_text())
    registry["tools"][0]["output_schema"] = renamed
    (folder / "registry.json").write_text(json.dumps(registry))
    (folder / OUTPUT).rename(folder / renamed)
    edit(folder / renamed, {"$id": f"{registry_module.TOOLS_BASE_URI}{renamed}"})

    assert found(folder) == [(SCHEMA_ID_FRAGMENT, READ, READ_OUTPUT)]


@pytest.mark.parametrize("file", [INPUT, OUTPUT])
def test_a_bundled_schema_whose_version_differs_from_its_entry_is_refused(folder: Path, file: str) -> None:
    edit(folder / file, {"x-version": "0.2.0"})

    assert found(folder) == [(SCHEMA_VERSION_MISMATCH, READ, FIELDS[file])]


@pytest.mark.parametrize(
    ("file", "key"), [(INPUT, "x-contract"), (OUTPUT, "x-contract"), (OUTPUT, "x-payload")]
)
def test_a_bundled_schema_whose_contract_differs_from_its_entry_is_refused(
    folder: Path, file: str, key: str
) -> None:
    header = json.loads((folder / file).read_text())[key]
    edit(folder / file, {key: header | {"version": "9.9.9"}})

    (finding,) = refusals(folder)

    assert (finding.code, finding.subject, finding.pointer) == (SCHEMA_CONTRACT_MISMATCH, READ, FIELDS[file])
    assert key in finding.message


def test_a_bundled_schema_with_no_header_is_refused_on_each_check(folder: Path) -> None:
    edit(folder / INPUT, {"x-version": None, "x-contract": None})

    assert found(folder) == [
        (SCHEMA_VERSION_MISMATCH, READ, READ_INPUT),
        (SCHEMA_CONTRACT_MISMATCH, READ, READ_INPUT),
    ]


def test_every_failing_tool_is_named(folder: Path) -> None:
    (folder / INPUT).unlink()
    (folder / f"{WRITE}.output.schema.json").unlink()

    assert found(folder) == [
        (SCHEMA_MISSING, READ, READ_INPUT),
        (SCHEMA_MISSING, WRITE, "/tools/1/output_schema"),
    ]
