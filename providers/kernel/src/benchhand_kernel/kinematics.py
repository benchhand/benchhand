# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kinematic model of a scene: one Pinocchio model from the joint table (design-v8.7 §6 Motion sweeps,
Kinematics and collision model; §14 M3.19; OA-18).

The model holds a revolute or prismatic joint for each moving ``joint`` of the table, at its ``origin`` and along
its ``axis``, both in the parent occurrence's frame, and a frame for each occurrence. Its forward kinematics gives
each occurrence's world placement at a joint value; at every joint's ``nominal`` that placement is §2's composed
transform, the one the scene is built in.

- **What moves with a joint.** An occurrence rides on the nearest joint whose ``child`` is the occurrence or holds it
  (``arm`` holds ``arm/ring``). A fixed joint's child rides on whatever its parent rides on, so a bushing fixed to a
  turning head turns with it. An occurrence that no joint's child covers stays in the world.
- **Units.** A revolute joint's value is in degrees and a prismatic one's in mm, as the record has them; Pinocchio's
  configuration holds radians and mm.
- **Refusals.** A joint whose ``parent`` or ``child`` names no occurrence, a child two joints share, a loop through
  the joints, an axis of zero length and a value for a joint the model doesn't move are each a
  :class:`KinematicsError`. Nothing is guessed.

``pin`` is in the build123d lock only (design-v8.7 §13, Libraries), so only the build123d provider imports this
module."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pinocchio as pin
from benchhand_contracts.models.project.assembly_schema import ProjectJoint, ProjectJointType

from benchhand_kernel import placement

MOVING = frozenset({ProjectJointType.revolute, ProjectJointType.prismatic})

Matrix = tuple[float, ...]


class KinematicsError(ValueError):
    """A joint table the model can't be built from, or a pose it can't take."""


def _se3(matrix: Sequence[float], who: str) -> Any:
    try:
        rotation, translation = placement.rigid(matrix, who)
    except placement.PlacementError as failure:
        raise KinematicsError(str(failure)) from None
    return pin.SE3(np.array(rotation, dtype=float), np.array(translation, dtype=float))


def _matrix(pose: Any) -> Matrix:
    return tuple(float(value) for value in pose.homogeneous.flatten())


def _axis(joint: ProjectJoint, ident: str) -> Any:
    axis = np.array(joint.axis, dtype=float)
    length = float(np.linalg.norm(axis))
    if not math.isfinite(length) or length == 0.0:
        raise KinematicsError(f"the axis of joint {ident} has no length")
    return axis / length


def _covers(child: str, path: str) -> bool:
    return path == child or path.startswith(f"{child}/")


def _motion(joint: ProjectJoint, axis: Any, value: float) -> Any:
    """The child's motion relative to the joint's frame at ``value``: degrees about the axis, or mm along it."""
    if joint.type is ProjectJointType.revolute:
        return pin.SE3(pin.AngleAxis(math.radians(value), axis).matrix(), np.zeros(3))
    return pin.SE3(np.eye(3), axis * value)


class Kinematics:
    """The Pinocchio model of ``joints``, the joint table by id, over ``frames``, each occurrence's world placement
    at nominal by instance path, as a 4x4 row-major matrix in mm. Every joint's ``parent`` and ``child`` must be in
    ``frames``."""

    def __init__(self, joints: Mapping[str, ProjectJoint], frames: Mapping[str, Sequence[float]]) -> None:
        self._joints = dict(joints)
        self._world = {path: _se3(matrix, f"occurrence {path}") for path, matrix in frames.items()}
        self._check_ends()
        self._axes = {
            ident: _axis(each, ident) for ident, each in self._joints.items() if each.type in MOVING
        }
        self._carrier = {path: self._ride(path, set()) for path in sorted(self._world)}
        self.model = pin.Model()
        self._index: dict[str, int] = {}
        self._nominal_pose: dict[int, Any] = {0: pin.SE3.Identity()}
        for ident in self._order():
            self._add_joint(ident)
        self._frame: dict[str, int] = {}
        for path, carrier in self._carrier.items():
            index = self._index.get(carrier, 0) if carrier else 0
            local = self._nominal_pose[index].inverse() * self._world[path]
            self._frame[path] = self.model.addFrame(pin.Frame(path, index, local, pin.FrameType.OP_FRAME))
        self._data = self.model.createData()

    def _check_ends(self) -> None:
        children: dict[str, str] = {}
        for ident, joint in sorted(self._joints.items()):
            for side, path in (("parent", joint.parent), ("child", joint.child)):
                if path not in self._world:
                    raise KinematicsError(f"the {side} of joint {ident}, {path}, names no occurrence")
            if joint.child in children:
                raise KinematicsError(
                    f"joints {children[joint.child]} and {ident} share the child {joint.child}"
                )
            children[joint.child] = ident

    def _covering(self, path: str) -> str | None:
        """The joint whose child is ``path`` or its nearest ancestor."""
        found = [
            (len(each.child), ident) for ident, each in self._joints.items() if _covers(each.child, path)
        ]
        return max(found)[1] if found else None

    def _ride(self, path: str, seen: set[str]) -> str | None:
        """The moving joint that ``path`` rides on, or None for the world."""
        ident = self._covering(path)
        if ident is None:
            return None
        if ident in seen:
            raise KinematicsError(f"the joints loop through joint {ident}")
        joint = self._joints[ident]
        if joint.type in MOVING:
            return ident
        return self._ride(joint.parent, {*seen, ident})

    def _order(self) -> list[str]:
        """The moving joints, each after the joint its parent rides on."""
        done: list[str] = []

        def visit(ident: str, path: tuple[str, ...]) -> None:
            if ident in done:
                return
            if ident in path:
                raise KinematicsError(f"the joints loop through joint {ident}")
            above = self._carrier[self._joints[ident].parent]
            if above is not None:
                visit(above, (*path, ident))
            done.append(ident)

        for ident in sorted(self._axes):
            visit(ident, ())
        return done

    def _add_joint(self, ident: str) -> None:
        joint, axis = self._joints[ident], self._axes[ident]
        above = self._carrier[joint.parent]
        parent = self._index[above] if above is not None else 0
        frame = self._world[joint.parent] * pin.SE3(np.eye(3), np.array(joint.origin, dtype=float))
        model = (
            pin.JointModelRevoluteUnaligned(axis)
            if joint.type is ProjectJointType.revolute
            else pin.JointModelPrismaticUnaligned(axis)
        )
        index = self.model.addJoint(parent, model, self._nominal_pose[parent].inverse() * frame, ident)
        self._index[ident] = index
        self._nominal_pose[index] = frame * _motion(joint, axis, joint.nominal)

    def _configuration(self, values: Mapping[str, float]) -> Any:
        unknown = sorted(set(values) - set(self._index))
        if unknown:
            raise KinematicsError(f"the model moves no joint {', '.join(unknown)}")
        q = np.zeros(self.model.nq)
        for ident, index in self._index.items():
            joint = self._joints[ident]
            value = float(values.get(ident, joint.nominal))
            q[self.model.joints[index].idx_q] = (
                math.radians(value) if joint.type is ProjectJointType.revolute else value
            )
        return q

    def placements(self, values: Mapping[str, float] | None = None) -> dict[str, Matrix]:
        """Each occurrence's world placement, a 4x4 row-major matrix in mm, with each joint of ``values`` at its
        value (degrees or mm) and every other joint at ``nominal``."""
        pin.framesForwardKinematics(self.model, self._data, self._configuration(values or {}))
        return {path: _matrix(self._data.oMf[index]) for path, index in self._frame.items()}

    def moving(self, joint: str) -> frozenset[str]:
        """The occurrences that move when ``joint`` does: those that ride on it or on a joint below it."""
        if joint not in self._index:
            raise KinematicsError(f"the model moves no joint {joint}")
        index = self._index[joint]
        support = {
            path: self.model.supports[self._index[carrier]]
            for path, carrier in self._carrier.items()
            if carrier
        }
        return frozenset(path for path, chain in support.items() if index in chain)
