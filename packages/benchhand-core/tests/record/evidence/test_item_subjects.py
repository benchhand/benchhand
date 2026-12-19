# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The concept, envelope and joint subjects of spec 012's approval scope (its FR-048), and the fingerprints of
every existing subject pinned byte for byte (its FR-024 and FR-025): each through the shared `digest`, on the
lamp-arm record as the evidence assessment reads it."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.view import view
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

from .conftest import write_yaml

Fingerprints = dict[str, dict[str, str]]

# Each existing subject's per-domain fingerprints on the lamp-arm record, as `digest` of the {domain: sha256} map
# that `subject_fingerprints` gives, computed on main at 120aea6b before the item subjects were added. Each step's
# own (op:) changed once since, by design: its order values hold the whole sequence (bhn-mol-592.13).
GOLDEN = {
    "product": "5e50875825c3b644cf762f021f780c481c255a54290dda3b4abaf9e11fa29cd9",
    "LMP-0001": "d826b93e29b67a43ab24b64d841fcf6bbfb56ee1255492d792c8e993f29b8b49",
    "LMP-0002": "366a1b993eb21a7ba5b0d9ead79830806270545490aae223bd0356eb385d828c",
    "LMP-0003": "51d4e38824d627307f2ce1d6eba1dfbeed2768826ac1e53ebba526d3d98b7ef1",
    "LMP-0004": "07959f1a9fb3acceba3ea55a11a5f1e808cbd6b0cd89e0448636f4148b20b0ff",
    "LMP-0005": "92abe1977e8cd6be892939f63491842589fa885bba930827bcc041f9b0c91ae7",
    "LMP-0006": "092d96977b928f9bec56b6fd129866305bccc0c939fdff7a958e87dec320967f",
    "LMP-0007": "188828f693ea9725fae3fdf45743577b1e70b0426edd70febd08a448262de15c",
    "LMP-0008": "c00502456e2092154cc86fdb1df22ced30a3726c2fc2e67f070989aaa017cf4c",
    "LMP-0009": "a27f021fa74865269b72a40407644ffd7fecd7975579b570b10d5c9328338050",
    "LMP-0010": "909446217f677ec08af708f98c6e2a1b3750bd3a47d57b515073f7dee34320e8",
    "LMP-0011": "02be6af3ac92e1cc9bb0d0f524012f1ac4c2f9d78501c5deff6fabb328c58698",
    "IF-001": "d7bd14fc6ab8228f648f27d0cd49e15ef573084018cccd964f7f674da7220ab6",
    "IF-002": "178388493b098d7b88bbba1cea3c0a5afa32a8d96c579e8e15e29d58fca3c751",
    "IF-003": "10fdc7fec556d57503416d95f7d7bb120110f8484b781529a8411f7dded11bc3",
    "IF-004": "ce26bdf220b04e8664c1755c534f73c88b8a6b8d3f223c7dba2e81ab87262326",
    "IF-005": "8254ae2b1db9e3b21932428a21282e05d7d012a177a43f1db18aad8b3e648248",
    "op:heat_set_base_bushing": "14073d926473f96a0c9f8bec9401135f56cf34b66286768acf239edb6c4f75ce",
    "op:heat_set_head_bushing": "edae66d1672680ffb6e2787fb6a3e23f29933df2ec8f4d759d836af09d15cb60",
    "op:heat_set_socket_insert": "e207b880542d48d2cfd9c9d39dbf3a72d938217c308316bcd2b33606d1d58b95",
    "op:press_base_pin": "2eed33586127206724b055aaad6127d869e035e0fa18478a6ffc80ae16be38f7",
    "op:ring_base": "e4fd5f56f9b879900a7c59001b5834125f46e30f8f8ca096db828f8a108bd6c9",
    "op:press_elbow_pin": "6e8198ea892e9575b76fb3e60cbda74db9b37a9cbd03e5c3d60ad10dd2c62e98",
    "op:ring_elbow": "9221e29547c46b5fa760d07e3ba3ebbc0fbf27f8585c5e2b73099612a55eb264",
    "op:press_head_pin": "76969ae23dcd1f812ee2a8029204d832f54235c4ac9d265cf67aa16fab1792d6",
    "op:ring_head": "fcfeee02a5dcae5589a0878e4933055ebd97c0e08bb3b5b196c8665e7cbab393",
    "REQ-001": "949fa6129e276d707488fe2a1ccfacfcc159ee1a782a8cd9530324c1abaca153",
    "REQ-002": "dc75a0336afae2aa8d1ef378dd758c97a2c527dc1df797251970917c567c9d73",
    "REQ-003": "73055a1e73d4e7e7dc5edcd892f58dbbb2a5d9c4b049124748f7e8b9aa8cb551",
    "REQ-004": "c8c81f465fcf416c25f26d9ab76614c32c68036a4fcc36aeccbc06c08f075f45",
    "REQ-005": "340e919cfa0d26e86e6bce3caf6257844a874d0045f890693f6344e2593e5a1c",
    "REQ-006": "2cfd6cb994a87710f33072c7b57bdba8bee9d0d96257c46ad1897ed043f80a86",
    "REQ-007": "a0451968d79357b8779d1d70018f84b7f934b4065868e4d2faf05a8204fc0068",
}
# The geometry domain the lamp-arm record holds for LMP-0001, as one literal per-domain value.
LMP_0001_GEOMETRY = "d5db0088d166d5432f95e81eb719ebc2f6882ab04d47a136f86b1fd5f8195c56"


def _current(root: Path, item_subjects: bool) -> Fingerprints:
    """The fingerprints of the record at `root`, read as the evidence assessment reads the current record
    (assess.py `assess`): its guideline sets and cited files, with each part's model source as its geometry."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    record_view = fp.with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    placed, _ = inventory(record.assembly, record.parts)
    found = fp.item_subject_fingerprints if item_subjects else fp.subject_fingerprints
    return found(record_view, placed, built.current_geometry)


def _edit(root: Path, rel: str, change: Any) -> None:
    path = root / "design" / rel
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    write_yaml(path, data)


def _set_text(data: Any) -> None:
    data["requirements"][0]["text"] = (
        "The lamp head shall pivot through at least 50 degrees in each direction."
    )


def _move_ring(data: Any) -> None:
    data["occurrences"][0]["placement"]["translation_mm"] = [0, 0, 22.0]


def _widen_elbow(data: Any) -> None:
    data["joints"][1]["max"] = 5


def test_every_existing_subject_keeps_its_fingerprints(built: tuple[Path, str]) -> None:
    root, _ = built
    found = _current(root, item_subjects=False)
    assert {key: fp.digest(domains) for key, domains in found.items()} == GOLDEN
    assert found["LMP-0001"]["geometry"] == LMP_0001_GEOMETRY


def test_the_concept_subject_has_stable_fingerprints(built: tuple[Path, str]) -> None:
    root, _ = built
    key = "concept"
    assert fp.item_subject_key(ApprovedItemKind.concept, "concept") == key
    concept = _current(root, item_subjects=True)[key]
    assert concept == {
        "use_case": "6870640420413b8c96a65106baf041cea73e6d095b4cad7664cb5c583508aead",
        "process": "df899b8abe1fb1871ff94319c811b1d6bdd346a9f5e6885c1271836a7745f49c",
        "criterion": "ac16e179917e4d8926ef7e3506424b79618f96c1b33bcdc8d9bd58e1844955d6",
        "source": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
    }
    assert _current(root, item_subjects=True)[key] == concept
    _edit(root, "requirements.yaml", _set_text)
    after = _current(root, item_subjects=True)
    assert [domain for domain in fp.DOMAINS if after[key].get(domain) != concept.get(domain)] == ["criterion"]


def test_the_envelope_subject_has_stable_fingerprints(built: tuple[Path, str]) -> None:
    root, _ = built
    key = "envelope"
    assert fp.item_subject_key(ApprovedItemKind.envelope, "envelope") == key
    envelope = _current(root, item_subjects=True)[key]
    assert envelope == {
        "geometry": "322aa2c8d92988f6605fc5f2b4c1c4825c593bed4cb93e851f9b9461ef228fef",
        "occurrences": "632b5bf70354f05b6eb37adb90f1a3efd7560ef6ebcf188ff9426518ced486fa",
    }
    _edit(root, "assembly.yaml", _move_ring)
    after = _current(root, item_subjects=True)
    assert [domain for domain in fp.DOMAINS if after[key].get(domain) != envelope.get(domain)] == [
        "occurrences"
    ]


def test_each_joint_subject_has_stable_fingerprints(built: tuple[Path, str]) -> None:
    root, _ = built
    key = "joint:J-002"
    assert fp.item_subject_key(ApprovedItemKind.joint, "J-002") == key
    before = _current(root, item_subjects=True)
    assert {name: fp.digest(domains) for name, domains in before.items() if name.startswith("joint:")} == {
        "joint:J-001": "2bccc842cd1f41c289198f53ee62dbf52c531856b38cf7cc0e4a7e148fbb0e67",
        "joint:J-002": "dcfc703e93d5be0a1d2ccc596d4f47b85a02c93568339294894399329f1ee993",
        "joint:J-003": "7d94d78a45be24488033e4c9dc9784d628db87c11aa1a562a95cdfcdba441c38",
        "joint:J-004": "ba6de575f20e5dcbf54669afbbfa4fb87ee8cf043e5e62e8f937c6ebfe56a176",
        "joint:J-005": "4c33dcdf5ba96be4a5297ead8caef73cfd04151f2069c5576e32f5d53f26eb92",
        "joint:J-006": "b00199145873ac507baffae92c0ecdf4e8c7c1015e9705edac22cefd22c09285",
        "joint:J-007": "8ed84167717c9a0d299031f3f554a02ba6f84a4d78b84fb305518843f3206e0b",
        "joint:J-008": "e718618134844fa0494ec91e294de4ebbec7cc767b4d474078e7e99e6bfac101",
        "joint:J-009": "f93ad5e188f902e8ba06714a4ff28d7b3feb4f5a868800167d7b7361109c974f",
        "joint:J-010": "3263fd639ab56527dbe3fb3c1de114b98b590515b6ba17a8142d2af373a97f27",
        "joint:J-011": "34a837244739d08a3ae004de4b249908dbd317d48dfb97cab1e31f5429217344",
        "joint:J-012": "d64feb7518e3bd8f910cb6922ff60726c1cdbbda44140dccb5b2d8f1970746da",
    }
    _edit(root, "assembly.yaml", _widen_elbow)
    after = _current(root, item_subjects=True)
    assert [domain for domain in fp.DOMAINS if after[key].get(domain) != before[key].get(domain)] == [
        "interface"
    ]
    assert after["joint:J-001"] == before["joint:J-001"]
    assert after["joint:J-003"] == before["joint:J-003"]


def test_an_item_with_no_subject_resolves_to_none() -> None:
    assert fp.item_subject_key(ApprovedItemKind.concept, "chosen") is None
    assert fp.item_subject_key(ApprovedItemKind.variant, "chosen") is None
    assert fp.item_subject_key(ApprovedItemKind.part, "LMP-0001") == "LMP-0001"


def _write_bytes(root: Path, rel: str, data: bytes) -> str:
    path = root / "design" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _changed(before: Fingerprints, after: Fingerprints, key: str) -> list[str]:
    return [domain for domain in fp.DOMAINS if after[key].get(domain) != before[key].get(domain)]


TRAVEL = "manufacturing/sources/head-travel.md"


def test_a_file_a_requirement_cites_changes_only_the_concept_source(built: tuple[Path, str]) -> None:
    root, _ = built
    sha = _write_bytes(root, TRAVEL, b"Head travel: 45 degrees each way.\n")
    criterion = {
        "property": "head_travel",
        "operator": ">=",
        "value": 45,
        "units": "deg",
        "source": {"kind": "test", "reference": "Head travel sweep", "artifact": TRAVEL, "sha256": sha},
    }
    _edit(root, "requirements.yaml", lambda data: data["requirements"][0].update(acceptance=[criterion]))
    before = _current(root, item_subjects=True)
    assert before["concept"]["source"] == "3d6557c04d36bd3288757168cf44ff4162300435a0e76998248b15b463d5e552"
    _write_bytes(root, TRAVEL, b"Head travel: 40 degrees each way.\n")
    after = _current(root, item_subjects=True)
    assert _changed(before, after, "concept") == ["source"]
    assert after["concept"]["source"] == "aa1603432640974d8d719255fd2a99bcea1d0702d5bb6316bcfa72772c2f726c"


STEP = "parts/LMP-0010/sources/lampholder.step"


def _give_step(root: Path, sha: str) -> None:
    step = {"origin": "supplier", "sha256": sha, "artifact": STEP}
    _edit(root, "parts/LMP-0010/part.yaml", lambda data: data.update(bought_geometry={"step": step}))


# The envelope's geometry with LMP-0010 given a STEP; its bytes changed; then its declared sha256 changed as well.
ENVELOPE_GEOMETRY = (
    "d5bd46b0e354ca222adc03ca48ccc412277f5d3d9b8c6f579a7e4d8cc90a4da3",
    "e1a9869f2ffc6600c12873c65b158117cd430d095ca711bf731ffc7fcf181661",
    "3f80510d5e964b7dcf975b0bd15ca613b605da6c2d01148d14efdf695afb193d",
)


def test_a_bought_parts_step_is_in_the_envelope_geometry(built: tuple[Path, str]) -> None:
    root, _ = built
    _give_step(root, _write_bytes(root, STEP, b"ISO-10303-21; lampholder A\n"))
    before = _current(root, item_subjects=True)
    _write_bytes(root, STEP, b"ISO-10303-21; lampholder B\n")
    after_bytes = _current(root, item_subjects=True)
    _give_step(root, "0" * 64)
    after_sha = _current(root, item_subjects=True)
    found = [before, after_bytes, after_sha]
    assert tuple(f["envelope"]["geometry"] for f in found) == ENVELOPE_GEOMETRY
    assert _changed(before, after_bytes, "envelope") == ["geometry"]
    assert _changed(after_bytes, after_sha, "envelope") == ["geometry"]


def _couple_head(data: Any) -> None:
    """J-003 follows the elbow J-002 through the profile `nod`; `spare` is a profile no joint names."""
    head = data["joints"][2]
    del head["nominal"]
    head["coupling"] = {"type": "periodic_table", "driver": "J-002", "profile": "nod"}
    table = {"input_unit": "deg", "output_unit": "deg", "period_deg": 360, "interpolation": "linear"}
    data["profiles"] = {
        "nod": {**table, "samples": [[0, 0], [360, 0]]},
        "spare": {**table, "samples": [[0, 0], [360, 0]]},
    }


def test_a_coupled_joint_depends_on_its_driver_chain_only(built: tuple[Path, str]) -> None:
    root, _ = built
    key = "joint:J-003"
    _edit(root, "assembly.yaml", _couple_head)
    before = _current(root, item_subjects=True)
    assert fp.digest(before[key]) == "66153bd81464ec7d39a0f6ac33fbf49b24ac6ffc306501935dd279552af007d3"
    steps = (
        ("unrelated joint", lambda data: data["joints"][0].update(max=70), []),
        ("unnamed profile", lambda data: data["profiles"]["spare"].update(samples=[[0, 1], [360, 1]]), []),
        ("driver joint", lambda data: data["joints"][1].update(max=5), ["interface"]),
        (
            "named profile",
            lambda data: data["profiles"]["nod"].update(samples=[[0, 2], [360, 2]]),
            ["interface"],
        ),
    )
    for name, change, expected in steps:
        _edit(root, "assembly.yaml", change)
        after = _current(root, item_subjects=True)
        assert (name, _changed(before, after, key)) == (name, expected)
        before = after
