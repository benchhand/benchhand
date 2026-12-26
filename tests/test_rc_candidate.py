# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The wheelhouse of a release's wheels that ``BENCHHAND_RC_DIST`` supplies (tests/_rc_candidate.py): an installed host
refuses a wheelhouse without ``SHA256SUMS``, so a local run of the rc.9 smoke over downloaded wheels needs one, and a
release's own is never replaced."""

from __future__ import annotations

import hashlib
from pathlib import Path

from _rc_candidate import supplied_wheelhouse


def test_a_supplied_folder_without_sha256sums_is_copied_with_the_sums_of_its_files(tmp_path: Path) -> None:
    given = tmp_path / "dist"
    given.mkdir()
    (given / "a-1-py3-none-any.whl").write_bytes(b"wheel a")
    (given / "b-1.tar.gz").write_bytes(b"sdist b")

    house = supplied_wheelhouse(given, tmp_path / "base")

    assert house != given
    assert sorted(path.name for path in given.iterdir()) == ["a-1-py3-none-any.whl", "b-1.tar.gz"]
    rows = [line.split("  ") for line in (house / "SHA256SUMS").read_text().splitlines()]
    listed = {name: digest for digest, name in rows}
    assert listed == {
        "a-1-py3-none-any.whl": hashlib.sha256(b"wheel a").hexdigest(),
        "b-1.tar.gz": hashlib.sha256(b"sdist b").hexdigest(),
    }


def test_a_supplied_folder_with_its_own_sha256sums_is_used_as_it_is(tmp_path: Path) -> None:
    given = tmp_path / "dist"
    given.mkdir()
    (given / "a-1-py3-none-any.whl").write_bytes(b"wheel a")
    (given / "SHA256SUMS").write_text("kept\n", encoding="utf-8")

    assert supplied_wheelhouse(given, tmp_path / "base") == given
    assert (given / "SHA256SUMS").read_text(encoding="utf-8") == "kept\n"
