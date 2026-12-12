<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Security requirements checklist

**Reviewed**: 2026-11-28 · [Spec](../spec.md) · [Plan](../plan.md)

`[x]` means the requirement passes review; `[ ]` means it fails. Neither measures implementation progress.

- [x] CHK009 Pass (FR-040, FR-041): Do the requirements put provider libraries, kernels and GPL tools outside the host process? They prohibit in-process loading and require an import check.
- [x] CHK010 Pass (FR-074, FR-045): Do the requirements say who may give a provider execution authority? Analyze: discovery and inspection are inert; built-in and package-registered providers are authorized, and a manifest location only through the user's file (spec 009 FR-061), resolved again at launch (S1). Fix pass 2: spec 009 hands over a read-only list of the locations it did not authorize, with reasons. Discovery only reports them, and the UNKNOWN finding names them; `bhn-gicu` tests through the real loader that nothing at them is read, built or started.
- [x] CHK011 Pass (FR-014, FR-015): Do the requirements define artifact containment and ensure that consumers receive the bytes the host verified? Analyze: a regular file opened beneath `outDir` through no link, verified while copied, and the caller gets the copy (S2). *Superseded in part by ADR-0026; see FR-014: the artifact resolves under `outDir` and must be a regular file, and its size and sha256 are checked when listed.*
- [x] CHK012 Pass (FR-003, FR-010): Are incoming frame size, structure and concurrent requests bounded? The requirements name the protocol limits and cap pending requests at 16 per provider.
- [x] CHK013 Pass (FR-073): Do the requirements say which provider and build messages are safe to log, return to the client or print? Analyze: one filter and a byte cap for every sink, no raw output on client or persistent surfaces, and a seeded-secret test for each source (S3). *Superseded by ADR-0026; see FR-073: there is no filter and no seeded-secret test. Text is capped at each sink and kept as written.*
- [x] CHK014 Pass (FR-030, FR-039, FR-076): Do two providers share an environment only when their executable inputs match, and is the shared copy protected from command mutations? Analyze: the key covers the pinned files, reuse needs the complete key and rechecked digests, and an `admin` entry can't run on a shared or prebuilt environment (S4). Fix pass 2: the key holds each distribution's wheel sha256 and source, so equal versions with different wheels don't share.
- [x] CHK015 Pass (FR-075): Do download, build and lock-wait requirements bound resource use and duration? Analyze: one build, the lock wait, each download's time and size and the warm-up pool are bounded, and a passed bound cleans up and reads `stopped` (S6). Fix pass 2: the pool's queue holds one entry per key, each provider's waiting requests are capped and the excess gets `provider-busy`, and a cancelled waiter leaves the queue.
- [x] CHK016 Pass (FR-071): Does the spec name an independent check for the contents of each pinned upstream file and say what happens on failure? The manifest supplies the expected digest and the file must not be used on mismatch or download failure. This does not cover reuse of a shared copy.
