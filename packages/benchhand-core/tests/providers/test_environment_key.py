# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment key and the resolved set it covers (spec 010 B8, FR-030; security review S4 and its analyze fix
pass 2). The expected digest is the sha256 of the RFC 8785 bytes written out here, so a change to what the key
covers fails this file."""

from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest
from benchhand_core.providers.environments.builder import configured_index
from benchhand_core.providers.environments.key import (
    DirectSource,
    EnvironmentKey,
    IndexSource,
    PinnedFileRef,
    ResolvedDistribution,
    environment_key,
)
from benchhand_core.providers.environments.lock import ResolvedSetError, parse_resolved_set

A = "a" * 64
B = "b" * 64
C = "c" * 64
D = "d" * 64

INDEX = IndexSource("https://index.test/simple")
CONFIGURED = "https://configured.test/simple"
NUMPY = ResolvedDistribution("numpy", "2.1.0", (A,), INDEX)
MESHIO = ResolvedDistribution("meshio", "5.3.5", (B,), INDEX)
FILE = PinnedFileRef("ccx.tar.bz2", C)


def key(**changes: object) -> EnvironmentKey:
    parts: dict[str, object] = {
        "interpreter_version": "3.12.3",
        "platform_tag": "linux-x86_64",
        "resolved": (NUMPY, MESHIO),
        "files": (FILE,),
    }
    parts.update(changes)
    return environment_key(**parts)  # type: ignore[arg-type]


SOURCE_JSON = (
    '{"default_index":"https://index.test/simple","extra_indexes":[],"find_links":[],"type":"index"}'
)


def test_key_is_the_sha256_of_the_canonical_json_of_every_input() -> None:
    expected_json = (
        '{"files":[{"name":"ccx.tar.bz2","sha256":"' + C + '"}],'
        '"interpreter":"3.12.3",'
        '"platform":"linux-x86_64",'
        '"resolved":['
        '{"extras":[],"marker":"","name":"meshio","sha256":["'
        + B
        + '"],"source":'
        + SOURCE_JSON
        + ',"version":"5.3.5"},'
        '{"extras":[],"marker":"","name":"numpy","sha256":["'
        + A
        + '"],"source":'
        + SOURCE_JSON
        + ',"version":"2.1.0"}'
        "]}"
    )
    assert key().digest == hashlib.sha256(expected_json.encode()).hexdigest()


def test_key_holds_each_source_as_typed_ordered_fields() -> None:
    mirrored = IndexSource(
        "https://index.test/simple", ("https://b.test/simple", "https://a.test/simple"), ("/w",)
    )
    direct = DirectSource("https://files.test/numpy-2.1.0-py3-none-any.whl")
    resolved = (replace(MESHIO, source=mirrored), replace(NUMPY, source=direct))
    expected_json = (
        '{"files":[],"interpreter":"3.12.3","platform":"linux-x86_64","resolved":['
        '{"extras":[],"marker":"","name":"meshio","sha256":["'
        + B
        + '"],"source":{"default_index":"https://index.test/simple",'
        '"extra_indexes":["https://b.test/simple","https://a.test/simple"],"find_links":["/w"],"type":"index"},'
        '"version":"5.3.5"},'
        '{"extras":[],"marker":"","name":"numpy","sha256":["' + A + '"],"source":{"type":"url",'
        '"url":"https://files.test/numpy-2.1.0-py3-none-any.whl"},"version":"2.1.0"}]}'
    )
    assert key(resolved=resolved, files=()).digest == hashlib.sha256(expected_json.encode()).hexdigest()


def test_key_tells_an_index_from_a_direct_url_of_the_same_text() -> None:
    url = "https://index.test/simple"
    assert key(resolved=(replace(NUMPY, source=DirectSource(url)),)) != key(
        resolved=(replace(NUMPY, source=IndexSource(url)),)
    )


def test_key_changes_with_the_interpreter_version() -> None:
    assert key(interpreter_version="3.12.4") != key()


def test_key_changes_with_the_platform_tag() -> None:
    assert key(platform_tag="macosx-14.0-arm64") != key()


def test_key_changes_with_the_resolved_set() -> None:
    newer = replace(NUMPY, version="2.1.1")
    assert key(resolved=(newer, MESHIO)) != key()
    assert key(resolved=(NUMPY,)) != key()


def test_key_changes_with_a_distributions_wheel_sha256_under_equal_versions() -> None:
    other_wheel = replace(NUMPY, sha256=(D,))
    assert key(resolved=(other_wheel, MESHIO)) != key()


def test_key_changes_with_a_distributions_source() -> None:
    elsewhere = replace(NUMPY, source=IndexSource("https://mirror.test/simple"))
    assert key(resolved=(elsewhere, MESHIO)) != key()


def test_key_changes_with_a_pinned_files_name() -> None:
    assert key(files=(PinnedFileRef("ccx-2.tar.bz2", C),)) != key()


def test_key_changes_with_a_pinned_files_sha256() -> None:
    assert key(files=(PinnedFileRef(FILE.name, D),)) != key()


def test_key_changes_when_a_pinned_file_is_added() -> None:
    assert key(files=(FILE, PinnedFileRef("second.bin", D))) != key()


def test_key_is_stable_under_reordering() -> None:
    assert key(resolved=(MESHIO, NUMPY)) == key()
    two = (FILE, PinnedFileRef("second.bin", D))
    assert key(files=two[::-1]) == key(files=two)


def test_key_is_stable_when_a_distributions_wheel_hashes_come_in_another_order() -> None:
    both = replace(NUMPY, sha256=(A, D))
    assert key(resolved=(replace(both, sha256=(D, A)), MESHIO)) == key(resolved=(both, MESHIO))


def test_a_distribution_without_a_wheel_hash_is_not_keyed() -> None:
    with pytest.raises(ValueError, match="numpy has no wheel sha256"):
        key(resolved=(replace(NUMPY, sha256=()),))


def test_a_distribution_named_twice_is_not_keyed() -> None:
    with pytest.raises(ValueError, match="appears twice"):
        key(resolved=(NUMPY, replace(NUMPY, version="2.0.0")))


LOCK = f"""\
# This file was autogenerated by uv via the following command:
#    uv pip compile pyproject.toml --generate-hashes
--index-url https://index.test/simple

meshio==5.3.5 \\
    --hash=sha256:{B}
    # via benchhand-provider
Numpy==2.1.0 \\
    --hash=sha256:{A} \\
    --hash=sha256:{D}
    # via meshio
"""


def parse(text: str, default_index: str = CONFIGURED) -> tuple[ResolvedDistribution, ...]:
    return parse_resolved_set(text, default_index=default_index)


def lock_key(text: str, default_index: str = CONFIGURED) -> EnvironmentKey:
    return environment_key("3.12.3", "linux-x86_64", parse(text, default_index))


def test_a_lock_gives_the_resolved_set_with_wheel_hashes_and_the_index() -> None:
    assert parse(LOCK) == (
        ResolvedDistribution("meshio", "5.3.5", (B,), INDEX),
        ResolvedDistribution("numpy", "2.1.0", (A, D), INDEX),
    )


def test_the_same_lock_in_another_order_gives_one_key() -> None:
    lines = LOCK.split("\n")
    reordered = "\n".join([*lines[:3], *lines[7:], *lines[3:7]])
    assert parse(reordered) == parse(LOCK)


def test_two_locks_with_equal_versions_and_one_other_wheel_hash_give_two_keys() -> None:
    assert lock_key(LOCK) != lock_key(LOCK.replace(B, C))


def test_a_lock_without_an_index_names_the_configured_one_as_the_source() -> None:
    [only] = parse(f"meshio==5.3.5 --hash=sha256:{B}\n")
    assert only.source == IndexSource(CONFIGURED)


def test_a_lock_with_its_own_index_url_ignores_the_configured_one() -> None:
    assert lock_key(LOCK, "https://one.test/simple") == lock_key(LOCK, "https://two.test/simple")


PIN = f"meshio==5.3.5 --hash=sha256:{B}\n"


@pytest.mark.parametrize(
    "header",
    [
        "--extra-index-url https://extra.test/simple\n",
        "--find-links /wheels\n",
        "-f /wheels\n--extra-index-url https://extra.test/simple\n",
    ],
    ids=["extra-index", "find-links", "both"],
)
def test_two_configured_default_indexes_give_two_keys_when_the_lock_names_only_other_sources(
    header: str,
) -> None:
    assert lock_key(header + PIN, "https://one.test/simple") != lock_key(
        header + PIN, "https://two.test/simple"
    )


def test_the_effective_default_index_is_part_of_the_source_beside_the_extra_indexes_and_find_links() -> None:
    [only] = parse(f"--find-links /wheels\n--extra-index-url https://b.test\n-f /more\n{PIN}")
    assert only.source == IndexSource(CONFIGURED, ("https://b.test",), ("/wheels", "/more"))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        # Each pair gave one key when the source was the space-joined, sorted text of its parts.
        ("--extra-index-url find-links:/wheels\n", "--find-links /wheels\n"),
        (
            "--extra-index-url https://a.test\n--extra-index-url https://b.test\n",
            "--extra-index-url https://b.test\n--extra-index-url https://a.test\n",
        ),
        ("-f /a\n-f /b\n", "-f /b\n-f /a\n"),
    ],
    ids=["extra-index-named-like-find-links", "extra-index-order", "find-links-order"],
)
def test_two_different_source_headers_give_two_keys(first: str, second: str) -> None:
    assert lock_key(first + PIN) != lock_key(second + PIN)


def test_a_direct_url_is_its_own_source() -> None:
    [only] = parse(f"meshio @ https://files.test/meshio-5.3.5-py3-none-any.whl --hash=sha256:{B}\n")
    assert (only.name, only.version, only.source) == (
        "meshio",
        "",
        DirectSource("https://files.test/meshio-5.3.5-py3-none-any.whl"),
    )


def test_a_lock_line_with_a_pep_508_marker_keeps_it() -> None:
    marker = 'python_version >= "3.12" and (sys_platform == "linux" or platform_machine not in "arm64")'
    [only] = parse(f"meshio==5.3.5 ; {marker} \\\n    --hash=sha256:{B}\n")
    assert (only.version, only.marker) == ("5.3.5", marker)


def test_an_exact_pin_with_a_local_version_and_extras_is_kept() -> None:
    [only] = parse(f"torch[cuda] == 2.4.0+cpu --hash=sha256:{B}\n")
    assert (only.name, only.version) == ("torch", "2.4.0+cpu")


HASH = f"--hash=sha256:{B}"
NOT_A_PIN = "a lock line isn't an exact pin or a direct URL: "
BAD_MARKER = "a lock line has a marker the key can't cover: "


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("meshio==5.3.5\n", "the lock pins meshio without a sha256 hash"),
        (f"meshio>=5 {HASH}\n", NOT_A_PIN + "meshio>=5"),
        (f"-r other.txt\nmeshio==5.3.5 {HASH}\n", "a lock line has an option the key can't cover: -r"),
        (
            f"meshio==5.3.5 --hash=md5:{B[:32]}\n",
            "a lock line has an option that isn't a sha256 hash: --hash=md5:" + B[:29],
        ),
        (f"meshio==5.3.5 {HASH}\nMeshIO==5.3.5 --hash=sha256:{A}\n", "the lock names meshio twice"),
        # An exact pin is `==` and one whole version: no wildcard, no `===`, no range after it.
        (f"meshio==5.* {HASH}\n", NOT_A_PIN + "meshio==5.*"),
        (f"meshio==5.3.* {HASH}\n", NOT_A_PIN + "meshio==5.3.*"),
        (f"meshio===5.3.5 {HASH}\n", NOT_A_PIN + "meshio===5.3.5"),
        (f"meshio==5.3.5,<6 {HASH}\n", NOT_A_PIN + "meshio==5.3.5,<6"),
        # A marker is one whole PEP 508 expression.
        (f"meshio==5.3.5 ; {HASH}\n", BAD_MARKER + "the marker is empty"),
        (f"meshio==5.3.5 ;   {HASH}\n", BAD_MARKER + "the marker is empty"),
        (f"meshio==5.3.5 ; python_version >= {HASH}\n", BAD_MARKER + "the marker ends where it needs more"),
        (
            f'meshio==5.3.5 ; python_version >= "3.12" and {HASH}\n',
            BAD_MARKER + "the marker ends where it needs more",
        ),
        (
            f'meshio==5.3.5 ; (python_version >= "3.12" "x") {HASH}\n',
            BAD_MARKER + "the marker has an unclosed parenthesis",
        ),
        (
            f'meshio==5.3.5 ; python >= "3.12" {HASH}\n',
            BAD_MARKER + "the marker compares something that is neither a PEP 508 variable nor a string",
        ),
        (
            f'meshio==5.3.5 ; python_version "3.12" {HASH}\n',
            BAD_MARKER + "the marker has no comparison where it needs one",
        ),
        (
            f'meshio==5.3.5 ; python_version >= "3.12" "x" {HASH}\n',
            BAD_MARKER + "the marker has more after its expression",
        ),
        (
            f'meshio==5.3.5 ; python_version >= "3.12 {HASH}\n',
            BAD_MARKER + "the marker has a character PEP 508 doesn't allow",
        ),
        # `--hash` starts a new token: glued to the version it is no option.
        (f"meshio==5.3.5{HASH}\n", "a lock line has --hash with no space before it"),
        (
            f'meshio==5.3.5 ; python_version >= "3.12"{HASH}\n',
            "a lock line has --hash with no space before it",
        ),
        # A continued line must go on.
        (f"meshio==5.3.5 \\\n    {HASH} \\\n", "the lock ends inside a continued line"),
        (f"meshio==5.3.5 \\\n    {HASH} \\", "the lock ends inside a continued line"),
        (f"meshio==5.3.5 \\\n\n    {HASH}\n", "a lock line continues into a blank or comment-only line"),
        (
            f"meshio==5.3.5 \\\n    # via x\n    {HASH}\n",
            "a lock line continues into a blank or comment-only line",
        ),
        # One effective default index.
        (
            f"--index-url https://a.test\n-i https://b.test\n{PIN}",
            "the lock names --index-url more than once",
        ),
    ],
)
def test_a_lock_the_key_cannot_cover_is_refused(text: str, message: str) -> None:
    with pytest.raises(ResolvedSetError) as refusal:
        parse(text)
    assert str(refusal.value) == message


def test_a_lock_without_an_index_url_and_without_a_configured_default_index_is_refused() -> None:
    with pytest.raises(ResolvedSetError) as refusal:
        parse(f"--extra-index-url https://extra.test/simple\n{PIN}", default_index="")
    assert str(refusal.value) == "the lock names no index and no configured default index was given"


RELATIVE = "a lock names a relative {directive}: use an absolute path or a URL"


@pytest.mark.parametrize(
    ("line", "directive"),
    [
        ("--find-links ./wheels", "--find-links"),
        ("--find-links wheels", "--find-links"),
        ("-f ../wheels", "--find-links"),
        ("--find-links file:wheels", "--find-links"),
        ("--index-url ./index", "--index-url"),
        ("-i index/simple", "--index-url"),
        ("--extra-index-url ./extra", "--extra-index-url"),
        ("--extra-index-url file:extra", "--extra-index-url"),
    ],
)
def test_a_relative_source_directive_is_refused_and_names_the_directive(line: str, directive: str) -> None:
    with pytest.raises(ResolvedSetError) as refusal:
        parse(f"--index-url https://index.test/simple\n{line}\n{PIN}")
    assert str(refusal.value) == RELATIVE.format(directive=directive)


@pytest.mark.parametrize(
    "url", ["file:wheels/meshio.whl", "file://./wheels/meshio.whl", "file://wheels/m.whl"]
)
def test_a_relative_direct_file_url_is_refused(url: str) -> None:
    with pytest.raises(ResolvedSetError) as refusal:
        parse(f"meshio @ {url} --hash=sha256:{B}\n")
    assert str(refusal.value) == "a lock names a relative direct file: URL: use an absolute path"


@pytest.mark.parametrize("default_index", ["./simple", "simple", "../simple", "file:simple"])
def test_a_relative_configured_default_index_is_refused(default_index: str) -> None:
    with pytest.raises(ResolvedSetError) as refusal:
        parse(PIN, default_index=default_index)
    assert str(refusal.value) == "the configured default index is relative: use an absolute path or a URL"


def test_an_absolute_configured_default_index_is_the_source() -> None:
    [only] = parse(PIN, default_index="/srv/simple")
    assert only.source == IndexSource("/srv/simple", (), ())


def test_absolute_paths_and_urls_stay_accepted_as_sources() -> None:
    [only] = parse(
        "--index-url https://index.test/simple\n--extra-index-url file:///extra\n"
        f"--find-links /wheels\n-f https://links.test/\n{PIN}"
    )
    assert only.source == IndexSource(
        "https://index.test/simple", ("file:///extra",), ("/wheels", "https://links.test/")
    )
    [direct] = parse(f"meshio @ file:///wheels/meshio.whl --hash=sha256:{B}\n")
    assert direct.source == DirectSource("file:///wheels/meshio.whl")


def test_extras_that_are_not_pep_508_extras_are_refused() -> None:
    with pytest.raises(ResolvedSetError) as refusal:
        parse(f"pkg[?]==1 --hash=sha256:{B}\n")
    assert str(refusal.value) == "a lock line has extras PEP 508 doesn't allow: ?"


@pytest.mark.parametrize("extras", ["a,,b", ",a", "a b", "-a"])
def test_malformed_extras_lists_are_refused(extras: str) -> None:
    with pytest.raises(ResolvedSetError):
        parse(f"pkg[{extras}]==1 --hash=sha256:{B}\n")


def test_a_requirement_with_extras_keys_differently_from_the_same_pin_without() -> None:
    with_extras = f"pkg[a]==1 --hash=sha256:{B}\n"
    without = f"pkg==1 --hash=sha256:{B}\n"
    assert lock_key(with_extras) != lock_key(without)


def test_extras_are_normalised_and_sorted_in_the_key() -> None:
    spelled = f"pkg[B_x, a.y]==1 --hash=sha256:{B}\n"
    plain = f"pkg[a-y,b-x,a-y]==1 --hash=sha256:{B}\n"
    assert lock_key(spelled) == lock_key(plain)
    assert lock_key(spelled) != lock_key(f"pkg[a-y]==1 --hash=sha256:{B}\n")


def test_a_direct_wheel_url_with_a_literal_semicolon_and_no_marker_keeps_the_semicolon() -> None:
    url = "https://files.test/dl;v=1/pkg-1-py3-none-any.whl"
    [only] = parse(f"pkg @ {url} --hash=sha256:{B}\n")
    assert (only.source, only.marker) == (DirectSource(url), "")


def test_a_direct_url_marker_starts_at_the_first_semicolon_after_whitespace() -> None:
    url = "https://files.test/dl;v=1/pkg-1-py3-none-any.whl"
    [only] = parse(f'pkg @ {url} ; python_version >= "3.12" --hash=sha256:{B}\n')
    assert (only.source, only.marker) == (DirectSource(url), 'python_version >= "3.12"')


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({}, "https://pypi.org/simple"),
        ({"UV_INDEX_URL": "https://mirror.test/simple"}, "https://mirror.test/simple"),
        (
            {"UV_INDEX_URL": "https://old.test/simple", "UV_DEFAULT_INDEX": "https://new.test/simple"},
            "https://new.test/simple",
        ),
        ({"UV_DEFAULT_INDEX": "  "}, "https://pypi.org/simple"),
        ({"UV_INDEX_URL": "https://user:s3cret@mirror.test:8443/simple"}, "https://mirror.test:8443/simple"),
        ({"UV_INDEX_URL": "https://token@mirror.test/simple"}, "https://mirror.test/simple"),
        ({"UV_INDEX_URL": "https://a:p@w@mirror.test/simple"}, "https://mirror.test/simple"),
        ({"UV_INDEX_URL": "https://mirror.test/simple?next=a@b"}, "https://mirror.test/simple?next=a@b"),
        ({"UV_INDEX_URL": "http://u:p@[::1/simple"}, "http://[::1/simple"),
        ({"UV_INDEX_URL": "/srv/index"}, "/srv/index"),
    ],
    ids=[
        "none",
        "index-url",
        "default-index-wins",
        "blank",
        "password-cut",
        "token-cut",
        "at-in-password",
        "at-in-query",
        "unparseable-host",
        "path",
    ],
)
def test_the_configured_index_is_the_one_uvs_environment_names_without_its_credentials(
    environ: dict[str, str], expected: str
) -> None:
    assert configured_index(environ) == expected


def test_a_lock_with_no_index_is_keyed_by_the_index_uv_is_configured_with() -> None:
    """A mirror holds other bytes than PyPI's only by mistake, but the key says where each distribution came from
    (FR-030): the same lock text under two configured indexes gives two keys, and a credential changes neither."""
    lock = f"numpy==2.1.0 --hash=sha256:{A}\n"

    def keyed(environ: dict[str, str]) -> str:
        resolved = parse_resolved_set(lock, default_index=configured_index(environ))
        return environment_key("3.12.3", "linux-x86_64", resolved, ()).digest

    pypi = keyed({})
    mirror = keyed({"UV_INDEX_URL": "https://mirror.test/simple"})
    assert pypi != mirror
    assert keyed({"UV_INDEX_URL": "https://user:s3cret@mirror.test/simple"}) == mirror
