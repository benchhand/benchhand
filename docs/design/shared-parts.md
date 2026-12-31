<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Shared parts across projects

A product variant is its own project (RULE-06), so sibling projects need a way to use the same part.
This note records how they do it. It is built in Phase 4, with part sourcing.

## Owner decision, 2026-11-28

Library projects, references that always carry a copy, and forks for local changes, in Phase 4
with part sourcing (IR-228). The owner asked what happens when a source project is deleted. The
design answers that the using project keeps its own copy.

## Library projects

A library project is a benchhand project that releases parts and subassemblies at revisions and
has no product of its own. Any project can use its released parts. Only released revisions are
shared; a part without a release is not.

## A borrowed part

When a project uses a library part at a revision, benchhand copies that release's sealed files
into the project's object store (`.benchhand/objects/sha256/`, ADR-0023):

- the STEP files, the part record, the drawing and the docs;
- the sha256 of each file, and the provenance: the library, the part number, the revision and the
  release digest.

The record holds the reference and the digest. Builds, checks and releases read the copy and never
the library.

| Event | Result |
|---|---|
| The library is deleted or moved | The project works unchanged. A check reports, as information only, that the source is unreachable. |
| The library releases a newer revision | A check reports the newer revision. The project updates only when the user chooses, through change impact and re-approval. |
| Someone edits the copy in the project | The sha256 differs from the recorded digest, and the check fails. |

## A fork

To change a borrowed part for one project, the user forks it. The fork becomes the project's own
part, with its own part number. It records its origin (library, part number, revision, release
digest) and does not follow the library.

## Record changes

The record gains a borrowed-part reference (library, part number, revision, release digest) and a
fork origin field. Both are contract additions, specified with part sourcing.

## Supplier STEP files

**Warning: don't commit a supplier's STEP file to a public repository unless the supplier's terms allow redistribution.** Many supplier sites forbid it, and many state no terms at all. A file of the project folder is in git, so committing it republishes it. A restricted vendor file stays out of a public repository.

**Ignoring the file is not enough.** A save captures every path the project names, a part's STEP file included, whatever `.gitignore` says, and warns with `save.source_ignored` (`project/capture.py`). The version commit then holds the file. So a `*.step` line in `.gitignore` followed by a save still publishes the file. For a restricted or unverified file:

- keep its bytes outside the project folder and out of commits;
- record its URL, access date and sha256 without an `artifact` (`contracts/record/part.tsp`, `bought_step`);
- don't publish a snapshot that already contains the file.

The policy is the owner's decision of 2026-11-27 ([CAD-libraries](cad-libraries-2026-11-27.md) D-6 and D-7, RULE-41 and RULE-42 of the issue register):

- **Record the sha256 always.** Every supplier STEP the project uses is recorded with its sha256, whether or not its bytes are committed.
- **Commit the bytes only where the terms allow it.** Where they don't, or where they are unread, the project keeps the sha256, the reference, the URL and the access date, and the file stays outside `design/` and out of git.
- **A run fails only for required evidence.** `run` fails when a STEP frozen as required evidence is missing or changed. A missing optional STEP never fails it.
- **The user approves each download** from a site whose terms are unread or restrictive. The agent downloads the file on the user's behalf. benchhand never asks a supplier for permission; that is the user's call.

**Source a part from a library first.** A supplier STEP is the last choice. For a standard ISO or DIN part the agent takes the geometry in this order (RULE-36):

1. the bd_warehouse data tables, recording the package version and the table row;
2. the FreeCAD Fasteners workbench, run out of process as a generator, recording its version, the table and row, and the sha256 of the generated STEP;
3. open tables such as the Onshape hole tables and BOSL2;
4. a supplier datasheet or STEP for that exact designation, frozen with its reference, date, sha256 and URL. The two rules above apply to it.

When no source covers the designation, that is a named finding, and it doesn't block.
