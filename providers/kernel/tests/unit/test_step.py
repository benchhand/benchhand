# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The STEP data-section hash (spec 016, FR-019; research R5), which needs no kernel: the part record's
``step_data_sha256`` and the diff's fast path hash the lines between ``DATA;`` and the first ``ENDSEC;`` after it, so a
header change never reads as a geometry change. The writer itself runs against a real kernel
(``tests/kernel/test_build.py``)."""

from __future__ import annotations

import hashlib

import pytest
from benchhand_kernel.step import data_section, data_section_sha256

HEADER = (
    b"ISO-10303-21;\nHEADER;\nFILE_NAME('part.step','{stamp}',(''),(''),'{system}','{system}','');\nENDSEC;\n"
)
DATA = b"DATA;\n#1 = PRODUCT('A','A','',(#2));\n#2 = PRODUCT_CONTEXT('',#3,'mechanical');\nENDSEC;\nEND-ISO-10303-21;\n"


def _file(stamp: str = "1980-01-01T00:00:00", system: str = "benchhand 0.0.0", data: bytes = DATA) -> bytes:
    return HEADER.replace(b"{stamp}", stamp.encode()).replace(b"{system}", system.encode()) + data


def test_the_data_section_is_the_lines_between_data_and_the_first_endsec() -> None:
    assert (
        data_section(_file())
        == b"#1 = PRODUCT('A','A','',(#2));\n#2 = PRODUCT_CONTEXT('',#3,'mechanical');\n"
    )
    assert data_section_sha256(_file()) == hashlib.sha256(data_section(_file())).hexdigest()


def test_a_header_change_leaves_the_hash_and_a_data_change_moves_it() -> None:
    base = data_section_sha256(_file())

    assert data_section_sha256(_file(stamp="2026-12-18T10:00:00", system="benchhand 9.9.9")) == base
    assert data_section_sha256(_file(data=DATA.replace(b"'A'", b"'B'"))) != base


def test_a_second_endsec_after_the_first_is_not_part_of_the_section() -> None:
    extra = DATA.replace(b"END-ISO-10303-21;", b"ENDSEC;\nDATA;\n#9 = X();\nENDSEC;\nEND-ISO-10303-21;")

    assert data_section(_file(data=extra)) == data_section(_file())


def test_a_quoted_endsec_inside_a_line_does_not_end_the_section() -> None:
    data = b"DATA;\n#1 = PRODUCT('ENDSEC;','ENDSEC;','',(#2));\nENDSEC;\nEND-ISO-10303-21;\n"

    assert data_section(_file(data=data)) == b"#1 = PRODUCT('ENDSEC;','ENDSEC;','',(#2));\n"


@pytest.mark.parametrize("data", [b"", b"ISO-10303-21;\nHEADER;\nENDSEC;\n", b"DATA;\n#1 = X();\n"])
def test_a_file_without_a_closed_data_section_is_refused(data: bytes) -> None:
    with pytest.raises(ValueError, match="no DATA; section ended by ENDSEC;"):
        data_section(data)
