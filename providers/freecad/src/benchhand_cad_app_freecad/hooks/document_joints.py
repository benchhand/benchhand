# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The joints of a ``cad-app/document-export`` document, as the export job writes them (design-v8.7 §22, O26; M4.19).

The Assembly holds one ``Assembly::JointGroup`` labelled ``Joints``, with one joint for each joint of the scene,
labelled ``<joint id> <type>``, and one grounded joint, labelled ``<occurrence id> grounded``, for each occurrence
that no joint names as its ``child``. A joint's ``JointType`` is FreeCAD 1.1's name of the record's type, its
references name its ``parent`` and ``child`` instances, and its limits are its ``range`` less its ``nominal``: angles
for a revolute joint, lengths for a prismatic one, none for a fixed one.

A reference names the App::Link of the first occurrence of its instance path, FreeCAD's moving part. Each later
occurrence sits in the subassembly that the occurrence before it places, perhaps in Assemblies of subassemblies that
no occurrence places, and the reference's subname names those Assemblies and that link. This module imports nothing
of FreeCAD, so the hook checks a scene's joints with it before any job starts, and the export job builds them with
it under ``freecadcmd``.
"""

from __future__ import annotations

import math
from typing import Any, NamedTuple

JOINTS_LABEL = "Joints"
JOINT_GROUP_TYPE = "Assembly::JointGroup"
JOINT_OBJECT_TYPE = "App::FeaturePython"
FREECAD_JOINT_TYPES = {"revolute": "Revolute", "prismatic": "Slider", "fixed": "Fixed"}
"""The FreeCAD 1.1 Assembly joint type of each record joint type."""
ENABLE_FLAGS = ("EnableAngleMin", "EnableAngleMax", "EnableLengthMin", "EnableLengthMax")
LIMIT_UNITS = {"AngleMin": "deg", "AngleMax": "deg", "LengthMin": "mm", "LengthMax": "mm"}
"""A joint's limits and the unit FreeCAD holds each in."""


class Step(NamedTuple):
    """One object a reference names: an occurrence's App::Link, or an unplaced subassembly's Assembly."""

    kind: str
    ident: str


def joint_label(joint: dict[str, Any]) -> str:
    return f"{joint['id']} {joint['type']}"


def grounded_label(occurrence: str) -> str:
    return f"{occurrence} grounded"


def grounded(scene: dict[str, Any]) -> list[str]:
    """The occurrences that no joint names as its ``child``, in the scene's order."""
    children = {joint["child"].rsplit("/", 1)[-1] for joint in scene["joints"]}
    return [each["id"] for each in scene["occurrences"] if each["id"] not in children]


def limits(joint: dict[str, Any]) -> dict[str, bool | float]:
    """The eight limit properties of ``joint`` by FreeCAD's names: its ``range`` less its ``nominal``, enabled as
    angles for a revolute joint and as lengths for a prismatic one, and nothing enabled for a fixed one."""
    low, high = (float(each) - float(joint["nominal"]) for each in joint["range"])
    angle, length = joint["type"] == "revolute", joint["type"] == "prismatic"
    return {
        "EnableAngleMin": angle,
        "EnableAngleMax": angle,
        "EnableLengthMin": length,
        "EnableLengthMax": length,
        "AngleMin": low if angle else 0.0,
        "AngleMax": high if angle else 0.0,
        "LengthMin": low if length else 0.0,
        "LengthMax": high if length else 0.0,
    }


class Paths:
    """The scene's instance paths, resolved to the objects a reference names."""

    def __init__(self, scene: dict[str, Any]) -> None:
        self.occurrences = {each["id"]: each for each in scene["occurrences"]}
        self.subs = {each["id"]: each for each in scene["subassemblies"]}
        self.placed = {each["sub"] for each in scene["occurrences"] if "sub" in each}

    def steps(self, path: str) -> list[Step] | None:
        """The objects the reference to ``path`` names, its first occurrence's link first, or None when ``path``
        isn't an instance of the scene."""
        found: list[Step] = []
        container: str | None = None
        for index, ident in enumerate(path.split("/")):
            occurrence = self.occurrences.get(ident)
            between = None if occurrence is None else self.between(container, occurrence.get("parent"))
            if occurrence is None or between is None or (index > 0 and container is None):
                return None
            if index > 0:
                found += [Step("subassembly", sub) for sub in between]
            found.append(Step("occurrence", ident))
            container = occurrence.get("sub")
        return found

    def between(self, container: str | None, holder: str | None) -> list[str] | None:
        """The subassemblies that no occurrence places from ``container`` down to ``holder``, outermost first, or
        None when ``holder`` isn't in ``container`` through such subassemblies alone."""
        found: list[str] = []
        current = holder
        for _ in range(len(self.subs) + 1):
            if current == container:
                return found[::-1]
            if current is None or current in self.placed or current not in self.subs:
                return None
            found.append(current)
            current = self.subs[current].get("parent")
        return None


def joints_problem(scene: dict[str, Any]) -> str | None:
    """Why the scene's joints can't be written, or None: two joints of one id, an axis of no length, or an instance
    path that the scene doesn't hold."""
    paths = Paths(scene)
    seen: set[str] = set()
    for joint in scene["joints"]:
        if joint["id"] in seen:
            return f"the scene names the joint {joint['id']} twice, so its objects would share a Label"
        seen.add(joint["id"])
        length = math.hypot(*joint["axis"])
        if not (math.isfinite(length) and length > 0):
            return f"the axis of the joint {joint['id']} has no length"
        for end in ("parent", "child"):
            if paths.steps(joint[end]) is None:
                return f"the joint {joint['id']} names {joint[end]}, which isn't an instance of the scene"
    return None
