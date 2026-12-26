# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The base of a build's drift: the attached build of the version's ``previous`` (design-v8.7 §3 Build tree, §11;
M4.4, bead bhn-hdcaj.4).

:func:`drift_of` gives the :class:`~benchhand_core.kernel.drift.Drift` a ``model.build`` job judges drift with. Its
baseline reads the job's version manifest from the version commit in the folder its tag records, as the job did,
and the previous version's manifest in the folder that version's own tag records, so a project folder renamed
between the two saves keeps its base (:func:`~benchhand_core.project.committed.committed_version`).
A manifest with no ``previous`` is a first build. Otherwise the base is ``<P>/builds/<previous commit>``, read whole
(:func:`~benchhand_core.kernel.attach.attached_build`): a ref that is missing or names anything but a whole build of
that version leaves the base unavailable, with why. An output of the base build is read by its role, held to the
sha256 its receipt lists (:func:`~benchhand_core.kernel.attach.attached_output`). Nothing is written.

The resolution lives apart from :mod:`~benchhand_core.kernel.drift` because attach reads the build job's types:
the build reaches this module only through the ``Drift`` its caller gives it."""

from __future__ import annotations

from collections.abc import Callable

import pygit2
from benchhand_contracts import Finding

from benchhand_core.kernel.attach import AttachedBuild, attached_build, attached_output
from benchhand_core.kernel.drift import STEP_CAP, Baseline, Drift, Inspecting
from benchhand_core.project.committed import committed_version
from benchhand_core.project.job import Job
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.versions import read_manifest

__all__ = ["baseline_of", "drift_of"]


def drift_of(opened: Opened, kernel: Inspecting, cancelled: Callable[[], bool]) -> Drift:
    """The drift a build of the project ``opened`` judges, measuring on ``kernel`` until ``cancelled``."""
    return Drift(lambda job: baseline_of(opened, job), kernel, cancelled)


def baseline_of(opened: Opened, job: Job) -> Baseline:
    """The base of ``job``'s version: none for a first build, else its previous version's attached build."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return Baseline(("", ""), why=site.message)
    store = site.store
    manifest = read_manifest(store.repo, job.version_commit, job.project_path)
    if manifest is None:
        return Baseline(("", ""), why=f"the version commit of {job.version} holds no manifest")
    if manifest.previous is None:
        return Baseline(None)
    previous = (manifest.previous.version, str(manifest.previous.version_commit))
    base = committed_version(opened.folder, previous[1])
    if base is None:
        return Baseline(
            previous,
            why=f"the version commit of {previous[0]} holds no manifest in the folder its tag records",
        )
    sources = {pn: part.source_sha256 for pn, part in base.manifest.parts.items()}
    found = attached_build(store, job.project_id, pygit2.Oid(hex=previous[1]))
    if not isinstance(found, AttachedBuild):
        return Baseline(previous, sources, why=found.message)

    def read(role: str) -> bytes | None:
        data = attached_output(store, job.project_id, found, role, STEP_CAP)
        return data if isinstance(data, bytes) else None

    return Baseline(previous, sources, str(found.commit), found.receipt, read=read)
