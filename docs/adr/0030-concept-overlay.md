Status: proposed 2026-12-17, for the owner's review. Source: bead `bhn-c9e` (prototype bead `benchhand-jlj8`, test-project tool-issues #42, register entry IR-213). The owner's rule of 2026-11-28 (RULE-47) already fixes what an overlay may do. This record decides where it lives.

## Context

The render tool and the viewer show built versions only. Every layout question in the test project ("what if the pump sat 20 mm left?") was answered with a one-off script that nothing checked. RULE-47 asks for a supported what-if view: load a built version, apply named edits, and show the result. An overlay may move or hide an occurrence and add a simple solid or a STEP part. It never stretches a real part. It is stamped as a concept overlay and never counts as record geometry or evidence.

Two places could own it, and the bead asks which:

- **The render path** (`render-output`, a provider, ADR-0006) makes PNGs for the agent and for documents.
- **The viewer** (`viewer`, the preview host's page) shows a scene to the owner. It reads a per-face GLB and parses no STEP (CAD D-21).

Both read the version's `scene.glb`, which has every occurrence, `context` and `tooling` ones included (plan section 12a).

## Decision

1. **The overlay lives in `packages/benchhand-core`, as a scene transform. Neither the renderer nor the viewer applies edits.** Core reads the version's `scene.glb` and occurrence tree, applies the named edits, and writes one derived overlay scene. Render and viewer each take that scene where they take a version's scene, and show it. The renderer provider stays a pure "GLB in, PNG out" and needs no edit logic. The viewer stays a thin page.
2. **An overlay is a named list of edits over one base version.** The edit kinds are:
   - `move`: a rigid transform of one occurrence;
   - `hide`: one occurrence is left out;
   - `add_primitive`: a box, cylinder or sphere with its pose and size;
   - `add_step`: a STEP solid, meshed by the server like any other STEP file.

   An edit that scales, offsets a face of, or otherwise reshapes an existing part is refused with the finding `overlay.stretch_refused`, and nothing is written. An edit that names an occurrence the version doesn't have is refused with `overlay.unknown_occurrence`. Both names are proposed and settle in the spec.
3. **Nothing is rebuilt and nothing is sealed.** The overlay needs no kernel call, so it comes back at the speed of a mesh edit. It is not a version, it writes nothing under `design/` or `hw/`, and the record is unchanged.
4. **Files and caches.**
   - The overlay description and its derived scene sit under `.benchhand/overlay/`. That is scratch: the evidence reader accepts only `.benchhand/sealed/**` (ADR-0023, Consequences), so a gate cannot read these files by accident.
   - The render cache key adds the overlay's digest, so an overlay render never reuses a version render.
5. **Every output is stamped.** A render carries the stamp burned into the image and a metadata field naming the base version, the overlay digest and the edits. The viewer shows the same stamp as a banner. This is RULE-47, in one place.
6. **Evidence refuses an overlay.** The evidence assessment refuses an artifact whose metadata carries the overlay stamp (spec 001, FR-023). The path rule in decision 4 is the first barrier and the stamp the second.
7. **The surface is an optional `overlay` argument,** on `render.product`, `viewer.show` and `viewer.compare` (the overlay against its base). Overlay needs no tool family of its own. Its shape is a contract under `contracts/` (ADR-0017), designed in the spec. Nothing is hand-written before then.
8. **Phase and owner.** Phase 5, with the viewer, as IR-213 says. The owner is Spec 48 (parallel work units and design alternatives), which already owns the "show an alternative" question. The capability is `concept-overlay`, proposed and deferred.

## Alternatives considered

- **Edits inside the render provider.** Every renderer would repeat the stretch rule, the stamp and the STEP meshing, and the viewer would still need its own copy. Rejected.
- **Edits only in the viewer.** The agent sees PNGs and has no access to the page, so the agent's layout questions would still need a script. Rejected.
- **A kernel rebuild with the edits in `model.py`.** It is slow, writes build outputs that look like a version, and invites the stand-in scripts this bead replaces. Rejected.
- **Reuse the concept scene tools** (`concept.add_variant`, `concept.set_primitive`). A concept scene is primitives only and has no built version under it. The overlay's point is to put an alternative on real geometry. The two may share the primitive shapes, which the spec decides.

## Consequences

- `render-output` and `viewer` gain a scene input that is a version or an overlay. They gain no edit code.
- A moved part is not checked. An overlay runs no interference, clearance or sweep check, and the stamp says so. Promoting an alternative into the record goes through the normal edit, build and check path, and that is Spec 48's question.
- Open for the spec: the contract shape of an overlay, whether a name is stored beyond the scratch directory, and which primitive shapes it shares with concept scenes.
- Acceptance for the build follows IR-213: a render test on a synthetic version with one moved, one hidden and one added occurrence whose image and metadata carry the stamp, a refused stretch, and an evidence assessment that refuses an overlay.
