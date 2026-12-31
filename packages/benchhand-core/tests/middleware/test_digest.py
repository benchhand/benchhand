# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The digests of spec 011 (research R5, FR-049): the RFC 8785 test vectors, the arguments digest that leaves
out the idempotency key field, the streamed file sha256 and the sorted-key JSON digest of the kernel's keys."""

from __future__ import annotations

import hashlib
import io
import json
import struct
from pathlib import Path, PurePosixPath
from typing import BinaryIO

import pytest
from benchhand_core.middleware.digest import (
    arguments_digest,
    canonical_json,
    canonical_sha256,
    file_sha256,
    sorted_json_sha256,
)
from pydantic import JsonValue
from rfc8785 import CanonicalizationError

SHA256_OF_ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class BoundedReads(io.RawIOBase):
    """A binary stream over ``inner`` that fails a read to the end with no size, as ``stream.read()`` makes."""

    def __init__(self, inner: BinaryIO) -> None:
        super().__init__()
        self._inner = inner

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        return self._inner.readinto(buffer)  # type: ignore[attr-defined, no-any-return]

    def read(self, size: int | None = -1) -> bytes | None:
        if size is None or size < 0:
            raise AssertionError("read the stream to its end with no size")
        return self._inner.read(size)

    def close(self) -> None:
        self._inner.close()
        super().close()


class TestRfc8785Vectors:
    def test_the_rfc_section_3_2_4_example_gives_the_rfc_bytes(self) -> None:
        # RFC 8785 section 3.2.4 ("UTF-8 Generation"), input and output verbatim.
        source = (
            '{"numbers": [333333333.33333329, 1E30, 4.50, 2e-3, 0.000000000000000000000000001],'
            ' "string": "\\u20ac$\\u000F\\u000aA\'\\u0042\\u0022\\u005c\\\\\\"\\/",'
            ' "literals": [null, true, false]}'
        )
        expected = (
            '{"literals":[null,true,false],"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],'
            '"string":"€$\\u000f\\nA\'B\\"\\\\\\\\\\"/"}'
        ).encode()
        assert canonical_json(json.loads(source)) == expected

    def test_keys_sort_by_utf16_code_unit_not_by_code_point(self) -> None:
        # RFC 8785 section 3.2.3: U+1F600 is the surrogate pair D83D DE00, so it sorts before U+FB33 and
        # after U+20AC. A sort by code point would put it last.
        unsorted: dict[str, JsonValue] = {
            "\u20ac": "Euro Sign",
            "\r": "Carriage Return",
            "\ufb33": "Hebrew Letter Dalet With Dagesh",
            "1": "One",
            "\U0001f600": "Emoji: Grinning Face",
            "\x80": "Control",
            "\u00f6": "Latin Small Letter O With Diaeresis",
        }
        keys = list(json.loads(canonical_json(unsorted)))
        assert keys == ["\r", "1", "\x80", "\u00f6", "\u20ac", "\U0001f600", "\ufb33"]

    @pytest.mark.parametrize(
        ("bits", "expected"),
        [
            (0x0000000000000000, "0"),
            (0x8000000000000000, "0"),
            (0x0000000000000001, "5e-324"),
            (0x7FEFFFFFFFFFFFFF, "1.7976931348623157e+308"),
            (0x4340000000000000, "9007199254740992"),
            (0x4430000000000000, "295147905179352830000"),
            (0x44B52D02C7E14AF5, "9.999999999999997e+22"),
            (0x44B52D02C7E14AF6, "1e+23"),
            (0x44B52D02C7E14AF7, "1.0000000000000001e+23"),
            (0x444B1AE4D6E2EF4E, "999999999999999700000"),
            (0x444B1AE4D6E2EF4F, "999999999999999900000"),
            (0x444B1AE4D6E2EF50, "1e+21"),
            (0x3EB0C6F7A0B5ED8C, "9.999999999999997e-7"),
            (0x3EB0C6F7A0B5ED8D, "0.000001"),
        ],
    )
    def test_the_rfc_appendix_b_numbers_serialise_as_the_rfc_says(self, bits: int, expected: str) -> None:
        (number,) = struct.unpack(">d", struct.pack(">Q", bits))
        assert canonical_json([number]) == f"[{expected}]".encode()

    def test_no_whitespace_and_non_ascii_text_stays_utf8(self) -> None:
        assert (
            canonical_json({"b": [1, {"d": "é", "c": None}], "a": True})
            == '{"a":true,"b":[1,{"c":null,"d":"é"}]}'.encode()
        )

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), 2**53, -(2**53), 2**60])
    def test_a_value_outside_the_i_json_domain_is_refused(self, value: float) -> None:
        with pytest.raises(CanonicalizationError):
            canonical_json([value])


class TestCanonicalSha256:
    def test_it_is_the_sha256_of_the_canonical_bytes(self) -> None:
        value: JsonValue = {"kind": "part", "inputs": {"model.py": "ab" * 32}, "format": 2}
        assert canonical_sha256(value) == sha256_hex(
            b'{"format":2,"inputs":{"model.py":"' + b"ab" * 32 + b'"},"kind":"part"}'
        )

    def test_key_order_does_not_change_the_digest_at_any_depth(self) -> None:
        first: JsonValue = {"a": 1, "b": {"x": [1, 2], "y": "z"}, "c": None}
        second: JsonValue = {"c": None, "b": {"y": "z", "x": [1, 2]}, "a": 1}
        assert canonical_sha256(first) == canonical_sha256(second)

    def test_list_order_does_change_the_digest(self) -> None:
        assert canonical_sha256({"x": [1, 2]}) != canonical_sha256({"x": [2, 1]})

    def test_one_changed_value_changes_the_digest(self) -> None:
        material: dict[str, JsonValue] = {"format": 2, "kind": "part", "inputs": {"model.py": "ab" * 32}}
        changed: dict[str, JsonValue] = {**material, "inputs": {"model.py": "ac" + "ab" * 31}}
        assert canonical_sha256(material) != canonical_sha256(changed)

    def test_a_number_and_its_text_digest_apart(self) -> None:
        assert canonical_sha256({"n": 1}) != canonical_sha256({"n": "1"})

    def test_equal_numbers_in_either_notation_digest_alike(self) -> None:
        assert canonical_sha256(json.loads('{"n": 1.0}')) == canonical_sha256(json.loads('{"n": 1}'))

    def test_it_is_lowercase_hex_of_64_digits(self) -> None:
        digest = canonical_sha256({})
        assert digest == sha256_hex(b"{}")
        assert len(digest) == 64
        assert digest == digest.lower()


class TestArgumentsDigest:
    def test_two_argument_sets_differing_only_in_the_idempotency_key_digest_alike(self) -> None:
        first = {"part": "bracket", "quantity": 2, "idempotency_key": "key-1"}
        second = {"part": "bracket", "quantity": 2, "idempotency_key": "key-2"}
        assert arguments_digest(first, "idempotency_key") == arguments_digest(second, "idempotency_key")

    def test_a_call_without_the_key_digests_like_one_with_it(self) -> None:
        keyed = {"part": "bracket", "idempotency_key": "key-1"}
        assert arguments_digest(keyed, "idempotency_key") == arguments_digest(
            {"part": "bracket"}, "idempotency_key"
        )

    def test_the_digest_is_of_the_canonical_bytes_less_the_field(self) -> None:
        digest = arguments_digest({"b": 1, "a": "x", "request_id": "r"}, "request_id")
        assert digest == sha256_hex(b'{"a":"x","b":1}')

    def test_a_changed_value_of_another_field_changes_the_digest(self) -> None:
        first = {"part": "bracket", "quantity": 2, "idempotency_key": "key-1"}
        second = {"part": "bracket", "quantity": 3, "idempotency_key": "key-1"}
        assert arguments_digest(first, "idempotency_key") != arguments_digest(second, "idempotency_key")

    def test_key_order_does_not_change_the_digest(self) -> None:
        first = {"a": 1, "b": 2, "idempotency_key": "k"}
        second = {"idempotency_key": "k", "b": 2, "a": 1}
        assert arguments_digest(first, "idempotency_key") == arguments_digest(second, "idempotency_key")

    def test_only_the_top_level_field_is_left_out(self) -> None:
        nested_one: dict[str, JsonValue] = {"options": {"idempotency_key": "one"}, "idempotency_key": "k"}
        nested_two: dict[str, JsonValue] = {"options": {"idempotency_key": "two"}, "idempotency_key": "k"}
        assert arguments_digest(nested_one, "idempotency_key") != arguments_digest(
            nested_two, "idempotency_key"
        )

    def test_a_descriptor_without_a_key_field_digests_every_field(self) -> None:
        arguments = {"a": 1, "idempotency_key": "k"}
        assert arguments_digest(arguments, None) == canonical_sha256(arguments)
        assert arguments_digest(arguments, None) != arguments_digest(arguments, "idempotency_key")

    def test_the_arguments_are_not_changed(self) -> None:
        arguments = {"a": 1, "idempotency_key": "k"}
        arguments_digest(arguments, "idempotency_key")
        assert arguments == {"a": 1, "idempotency_key": "k"}


class TestFileSha256:
    def test_it_is_the_sha256_of_the_bytes(self, tmp_path: Path) -> None:
        path = tmp_path / "abc.bin"
        path.write_bytes(b"abc")
        assert file_sha256(path) == SHA256_OF_ABC

    def test_an_empty_file_has_the_sha256_of_no_bytes(self, tmp_path: Path) -> None:
        path = tmp_path / "empty.bin"
        path.write_bytes(b"")
        assert file_sha256(path) == sha256_hex(b"")

    def test_a_file_of_many_chunks_matches_the_one_shot_digest(self, tmp_path: Path) -> None:
        data = b"".join(hashlib.sha256(str(index).encode()).digest() for index in range(150_000))
        path = tmp_path / "large.bin"
        path.write_bytes(data)
        assert len(data) > 4 * 1024 * 1024
        assert file_sha256(path) == sha256_hex(data)

    def test_a_changed_byte_changes_the_digest(self, tmp_path: Path) -> None:
        path = tmp_path / "part.bin"
        path.write_bytes(b"abc")
        before = file_sha256(path)
        path.write_bytes(b"abx")
        assert file_sha256(path) != before

    def test_a_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            file_sha256(tmp_path / "missing.bin")

    def test_it_does_not_read_the_whole_file_at_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "abc.bin"
        path.write_bytes(b"abc")

        def refuse(self: Path) -> bytes:
            raise AssertionError("read the whole file")

        monkeypatch.setattr(Path, "read_bytes", refuse)
        assert file_sha256(path) == SHA256_OF_ABC

    def test_it_does_not_read_the_stream_to_its_end_without_a_size(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "abc.bin"
        path.write_bytes(b"abc")
        opened = Path.open

        def open_bounded(self: Path, mode: str = "r", *arguments: object, **keywords: object) -> BoundedReads:
            return BoundedReads(opened(self, mode, *arguments, **keywords))  # type: ignore[arg-type]

        monkeypatch.setattr(Path, "open", open_bounded)
        assert file_sha256(path) == SHA256_OF_ABC


class TestFileSha256OfAHandle:
    def test_an_open_handle_gives_the_sha256_of_its_bytes_and_stays_open(self, tmp_path: Path) -> None:
        path = tmp_path / "abc.bin"
        path.write_bytes(b"abc")
        with path.open("rb") as handle:
            assert file_sha256(handle) == SHA256_OF_ABC
            assert not handle.closed

    def test_it_does_not_read_a_handle_to_its_end_without_a_size(self, tmp_path: Path) -> None:
        path = tmp_path / "abc.bin"
        path.write_bytes(b"abc")
        with path.open("rb") as inner:
            assert file_sha256(BoundedReads(inner)) == SHA256_OF_ABC

    def test_it_hashes_from_the_handle_position_without_seeking_back(self, tmp_path: Path) -> None:
        path = tmp_path / "abcdef.bin"
        path.write_bytes(b"abcdef")
        with path.open("rb") as handle:
            handle.read(3)
            assert file_sha256(handle) == sha256_hex(b"def")
            assert handle.tell() == 6

    def test_it_hashes_the_opened_file_after_the_path_is_replaced(self, tmp_path: Path) -> None:
        path = tmp_path / "part.bin"
        path.write_bytes(b"abc")
        with path.open("rb") as handle:
            path.unlink()
            path.write_bytes(b"other")
            assert file_sha256(handle) == SHA256_OF_ABC

    def test_a_large_handle_matches_the_one_shot_digest_and_is_read_in_chunks(self, tmp_path: Path) -> None:
        data = b"".join(hashlib.sha256(str(index).encode()).digest() for index in range(150_000))
        path = tmp_path / "large.bin"
        path.write_bytes(data)
        with path.open("rb", buffering=0) as handle:
            sizes: list[int] = []
            original = handle.read

            def spy(size: int = -1) -> bytes:
                chunk = original(size)
                sizes.append(len(chunk))
                return chunk

            handle.read = spy  # type: ignore[method-assign]
            assert file_sha256(handle) == sha256_hex(data)
        assert len(sizes) > 2
        assert max(sizes) < len(data)

    def test_a_bytes_io_past_the_start_hashes_only_the_rest_and_ends_at_eof(self) -> None:
        handle = io.BytesIO(b"abcdef")
        handle.seek(3)
        assert file_sha256(handle) == sha256_hex(b"def")
        assert handle.tell() == 6
        assert not handle.closed


def test_the_sorted_json_digest_keeps_the_value_the_record_evidence_digest_gave() -> None:
    # Recorded with record.evidence.fingerprints.digest before M5.7 slice (e) deleted it: sorted keys, raw UTF-8,
    # -0.0 and a big integer as json writes them, and a path written as its str.
    value = {"key": "part", "b": [1, 2.5, True, None], "a": {"z": "é—ü", "y": PurePosixPath("build/p.step")}}
    value |= {"n": -0.0, "big": 10**20}
    assert sorted_json_sha256(value) == "ce587f2baba60560682f3cd3881c44ce48a2bce115a6c59f66ece29a78cb55d0"
    with pytest.raises(ValueError):
        sorted_json_sha256({"x": float("nan")})
