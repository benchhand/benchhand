# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release tag ``refs/tags/release/<pfx><semver>``: its message, its signing and its lookup (design-v8.7 §§3, 5
Release, step 4; §12 Bounded system git; bead bhn-hdcaj.6, M4.6).

The tag object targets the build commit. Its message is one line, the RFC 8785 bytes of a ``store/release-tag``
``ReleaseTagMessage``: the stored ``approval.json`` and the zip's name and sha256. The approval in it is the very
object of ``approval.json``, so its canonical bytes are that file's.

- **Signed** when system git and ``user.signingkey`` are there. The ``user.*`` and ``gpg.*`` settings git reads for
  this repository are read once, within :data:`CONFIG_LIMITS`. Git then signs in a scratch repository whose objects
  fall back to this one's, given those settings as ``-c``: ``git tag -s --cleanup=verbatim -F <message> <name>
  <build>``, through the one bounded runner, within :data:`SIGN_LIMITS`. The signing git never has this repository's
  refs, so a git that outlives a killed compose can't tag a release (PR #1426 review r1, P0). On any outcome the
  scratch tag is looked up. One that holds this message and targets the build is copied to this object database,
  and compose, under the project lock, creates the release ref create-only: B1, the ref, B2. With no such tag the
  call is :class:`SignFailed`, and nothing falls back to an unsigned tag.
- **Unsigned**, with the warning ``release.unsigned``, only when git isn't installed or ``user.signingkey`` isn't
  set: the tag object is written to the object database, then B1, the create-only ref and B2.

A configuration read that git can't answer, such as one past its time, is :class:`SignFailed` too: it can't tell a
key from none, so it never reads as unsigned."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts.models.store.release_tag_schema import ReleaseTagMessage
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations

from benchhand_core.env.probe import ProbeLimits
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.refs import (
    RELEASE_TAG_MESSAGE_CAP,
    create_ref,
    native_write,
    sync_ref,
    write_release_tag,
)
from benchhand_core.project.store import Store
from benchhand_core.project.system_git import (
    SystemGitError,
    SystemGitFailed,
    SystemGitUnavailable,
    UnavailableReason,
    run_system_git,
)
from benchhand_core.project.versions import object_header

__all__ = [
    "SIGN_LIMITS",
    "TAG_FORMAT",
    "SignFailed",
    "Tagged",
    "held_message",
    "tag_message",
    "tag_release",
]

TAG_FORMAT = "benchhand.release-tag/1"
_TAG_SCHEMA = contract_id("store/release-tag.schema.json")
SIGN_LIMITS = ProbeLimits(timeout_s=120.0, max_output_bytes=64 * 1024)
"""``git tag -s``: 120 s, because gpg may ask for a passphrase, and 64 KiB of output (design-v8.7 §12)."""
CONFIG_LIMITS = ProbeLimits(timeout_s=5.0, max_output_bytes=64 * 1024)
"""``git config -z --get-regexp`` of the signing settings, a read of git's configuration."""
_SIGNING_SETTINGS = r"^(user|gpg)\."
_SIGNING_KEY = "user.signingkey"
MESSAGE_CAP = RELEASE_TAG_MESSAGE_CAP
"""The most a release tag object's message holds: its approval lists every payload entry and waiver."""
_TAGGER = ("benchhand", "benchhand@localhost")
_NO_VALUE = 1  # git config's status when no setting matches


class SignFailed(Exception):
    """Git was asked to sign the release tag and no tag is there, or it couldn't say whether a signing key is set:
    ``reason`` is the runner's fixed text."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Tagged:
    """The release tag in place: its ref, its object and whether git signed it."""

    ref: str
    tag_object: pygit2.Oid
    signed: bool


def tag_message(approval: dict[str, Any], zip_name: str, zip_sha256: str) -> bytes:
    """The release tag's message: one line of RFC 8785 bytes, validated as a ``ReleaseTagMessage``."""
    document = {"format": TAG_FORMAT, "approval": approval, "zip": {"name": zip_name, "sha256": zip_sha256}}
    ReleaseTagMessage.model_validate(document)
    return canonical_json(document) + b"\n"


def held_message(
    repo: pygit2.Repository, ref: str, build: pygit2.Oid | None = None, *, strict: bool = False
) -> dict[str, Any] | None:
    """The message document of the release tag ``ref`` when it is a tag object, within :data:`MESSAGE_CAP`, whose
    first line is a ``ReleaseTagMessage`` (and which targets ``build`` when given), else None. The document is held
    to its published schema before the model reads it, so a value the model would coerce, such as a quoted size,
    isn't one. A signature after that line is left out. A ``strict`` read raises a :class:`pygit2.GitError` of
    libgit2's header read instead of reading the tag as absent; a tag read and found malformed is None either way."""
    first = _first_line(repo, ref, build, strict=strict)
    if first is None:
        return None
    try:
        document = json.loads(first)
        if violations(_TAG_SCHEMA, document):
            return None
        ReleaseTagMessage.model_validate(document)
    except ValueError:
        return None
    return document if isinstance(document, dict) else None


def _first_line(
    repo: pygit2.Repository, ref: str, build: pygit2.Oid | None, *, strict: bool = False
) -> str | None:
    reference = repo.references.get(ref)
    target = None if reference is None else reference.target
    if not isinstance(target, pygit2.Oid):
        return None
    kind, size = object_header(repo, target, strict=strict)
    if kind != pygit2.enums.ObjectType.TAG or size > MESSAGE_CAP:
        return None
    tag = repo.get(target)
    if not isinstance(tag, pygit2.Tag) or (build is not None and tag.target != build):
        return None
    return tag.message.split("\n", 1)[0]


Setting = tuple[str, str | None]


def _signing_settings(store: Store) -> list[Setting] | None:
    """Each ``user.*`` and ``gpg.*`` setting git reads for this repository, in its order, a setting with no value
    as None; None with no git installed."""
    try:
        found = run_system_git(store, ["config", "-z", "--get-regexp", _SIGNING_SETTINGS], CONFIG_LIMITS)
    except SystemGitUnavailable as unavailable:
        if unavailable.reason is UnavailableReason.not_installed:
            return None
        raise SignFailed(unavailable.reason.value) from None
    except SystemGitFailed as failed:
        if failed.status == _NO_VALUE:
            return []
        raise SignFailed(str(failed)) from None
    settings: list[Setting] = []
    for record in found.decode("utf-8", "surrogateescape").split("\0"):
        if record:
            key, newline, value = record.partition("\n")
            settings.append((key, value if newline else None))
    return settings


def _has_key(settings: Sequence[Setting]) -> bool:
    """Whether the last ``user.signingkey`` of ``settings`` names a key."""
    keys = [value for key, value in settings if key == _SIGNING_KEY]
    return bool(keys and keys[-1] and keys[-1].strip())


def _overrides(settings: Sequence[Setting]) -> list[str]:
    return [arg for key, value in settings for arg in ("-c", key if value is None else f"{key}={value}")]


def _ours(repo: pygit2.Repository, ref: str, build: pygit2.Oid, message: bytes) -> pygit2.Oid | None:
    first = _first_line(repo, ref, build)
    if first is None or (first + "\n").encode() != message:
        return None
    target = repo.references[ref].target
    return target if isinstance(target, pygit2.Oid) else None


@dataclass(frozen=True)
class _Scratch:
    """The signing git's repository: bare, with no refs but the tag it writes, and objects that fall back to the
    store's, so the build commit resolves. Its work tree is the store's, so a relative signing key path resolves as it
    does for the owner's own git."""

    git_dir: Path
    workdir: Path


def _scratch(store: Store, folder: Path) -> _Scratch:
    git_dir = folder / "signer.git"
    pygit2.init_repository(str(git_dir), bare=True)
    (git_dir / "objects" / "info" / "alternates").write_text(f"{store.common_dir / 'objects'}\n")
    return _Scratch(git_dir, store.workdir)


def _prepared(
    store: Store, scratch: _Scratch, name: str, build: pygit2.Oid, message: bytes
) -> pygit2.Oid | None:
    """The scratch tag ``name`` when it holds ``message`` and targets ``build``, copied byte for byte to the store's
    object database; None with no such tag."""
    try:
        repo = pygit2.Repository(str(scratch.git_dir))
    except pygit2.GitError:
        return None
    found = _ours(repo, f"refs/tags/{name}", build, message)
    if found is None:
        return None
    kind, data = repo.odb.read(found)
    with native_write(f"the signed tag object {name}"):
        copied = store.repo.odb.write(kind, data)
    return copied if copied == found else None


def _signed(store: Store, ref: str, build: pygit2.Oid, message: bytes, settings: Sequence[Setting]) -> Tagged:
    name = ref.removeprefix("refs/tags/")
    failure: SystemGitError | None = None
    with tempfile.TemporaryDirectory(prefix="benchhand-release-tag-") as folder:
        scratch = _scratch(store, Path(folder))
        path = Path(folder) / "message"
        path.write_bytes(message)
        args = [*_overrides(settings), "tag", "-s", "--cleanup=verbatim", "-F", str(path), name, str(build)]
        try:
            run_system_git(scratch, args, SIGN_LIMITS)
        except SystemGitError as error:
            failure = error
        # git may have written the tag before it ended
        prepared = _prepared(store, scratch, name, build, message)
    if prepared is None:
        reason = "git wrote no release tag" if failure is None else str(failure)
        raise SignFailed(reason)
    create_ref(store, ref, prepared, publishes=True)
    return Tagged(ref, prepared, signed=True)


def _unsigned(store: Store, ref: str, build: pygit2.Oid, message: bytes) -> Tagged:
    tagger = pygit2.Signature(*_TAGGER)
    name = ref.removeprefix("refs/tags/")
    oid = write_release_tag(store, name=name, target=build, tagger=tagger, message=message.decode())
    create_ref(store, ref, oid, publishes=True)
    return Tagged(ref, oid, signed=False)


def tag_release(store: Store, ref: str, build: pygit2.Oid, message: bytes) -> Tagged:
    """Create the release tag ``ref`` on the build commit ``build`` with ``message`` (the module's rules). A tag
    there already that holds this message is taken as it is, after B2. Raises :class:`SignFailed`, and
    ``pygit2.AlreadyExistsError`` when the ref holds another tag."""
    found = _ours(store.repo, ref, build, message)
    if found is not None:
        sync_ref(store, ref, published=True)
        kind = store.repo.get(found)
        signed = isinstance(kind, pygit2.Tag) and "\n-----BEGIN " in kind.message
        return Tagged(ref, found, signed=signed)
    if store.repo.references.get(ref) is not None:
        raise pygit2.AlreadyExistsError(f"{ref} holds another release")
    settings = _signing_settings(store)
    if settings is not None and _has_key(settings):
        return _signed(store, ref, build, message, settings)
    return _unsigned(store, ref, build, message)
