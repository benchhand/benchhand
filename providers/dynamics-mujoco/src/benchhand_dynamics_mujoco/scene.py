# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

# pyright: reportAttributeAccessIssue=false
# mujoco's names come from its C extension by star import, with no type stubs, so pyright can't see them.

"""The MuJoCo model of one ``dynamics/hold`` case, built from its joints and bodies (design-v8.8 M6.9b).

The joints are the record's joint table as the kernel's Pinocchio model reads it (``benchhand_kernel.kinematics``):

- **What moves with a joint.** An occurrence rides on the nearest joint whose ``child`` is the occurrence or holds it
  (``arm`` holds ``arm/ring``). A fixed joint's child rides on whatever its parent rides on. An occurrence that no
  joint's child covers stays in the world, and its mass holds nothing up.
- **Frames.** A joint's ``origin`` and ``axis`` are in its parent occurrence's frame, whose world placement at
  nominal the parent's body gives. A revolute joint's values are degrees and a prismatic one's mm.

Each moving joint is one MuJoCo body, nested under the body of the joint its parent rides on. Every body's frame is
the world frame of the scene at nominal, so each position below is the world position at nominal, in metres. A held
joint is a hinge or a slide at its world pivot and axis, its reference the joint's ``nominal``, with its
``friction_nm`` as MuJoCo's dry friction (``frictionloss``) and its ``damping``, and no limit: a joint's ``range`` is
its travel, not a stop, so nothing but the declared friction holds it. Every other moving joint is welded at its
``start``: its body is placed by its motion from ``nominal`` to ``start``.

A body's mass is the masses of the occurrences and payloads that ride it. Each occurrence brings its mass at its centre
of mass and its own inertia tensor about that centre, as the core sends them (the kernel's, from the solid and its
density); each payload is a point mass. The body's inertia is the sum of each occurrence's own tensor, turned into the
world's axes, and each mass's parallel-axis term about the body's centre, with :data:`INERTIA_FLOOR` on its diagonal,
since MuJoCo refuses a moving body with none. A solid's own inertia matters: two links on one axis that weigh the same
at the same lever turn apart when their inertias differ, so a point-mass model can show a joint still that moves.
Whether the masses are known or only estimated is the host's to judge: the drift is a measurement of the model sent.

:class:`SceneError` refuses a case the model can't be built from: a body or a joint named twice, a joint whose
``parent`` or ``child`` names no body, a child two joints share, a loop through the joints, an axis of zero length, a
placement that isn't rigid, an inertia that no solid has, a body that moves with a principal moment of inertia that
isn't above 0 (a solid that moves turns as a solid, never as a point), a payload on an occurrence that is no body, or
a model MuJoCo won't compile. Nothing is guessed, and no later row overrides an earlier one. A payload stays a point
mass: the record models it as one."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import mujoco
import numpy as np
from numpy.typing import NDArray

__all__ = [
    "INERTIA_FLOOR",
    "INTEGRATOR",
    "NOSLIP_ITERATIONS",
    "TIMESTEP_S",
    "Held",
    "Scene",
    "SceneError",
    "scene_of",
]

TIMESTEP_S: Final = 0.0005
"""The fixed timestep, 0.5 ms: a 1 kg point at 0.1 m on a horizontal hinge drifts within 0.03 % of its closed form."""
INTEGRATOR: Final = mujoco.mjtIntegrator.mjINT_RK4
NOSLIP_ITERATIONS: Final = 20
"""MuJoCo's dry friction is a soft constraint, which lets a joint creep under a load it holds. The no-slip pass after
each step removes that creep, so a joint whose friction exceeds its load holds still."""
INERTIA_FLOOR: Final = 1e-12
"""kg m^2 on each diagonal entry of a body's inertia: far below the inertia of 1 g at 1 mm, 1e-9 kg m^2."""
MOVING: Final = frozenset({"revolute", "prismatic"})
_RIGID: Final = 1e-6
_KG_M2_PER_G_MM2: Final = 1e-9


class SceneError(ValueError):
    """A case the model can't be built from."""


@dataclass(frozen=True)
class Held:
    """A held joint of the model: its id, its type, its address in ``qpos`` and its start, in radians or metres."""

    joint: str
    type: str
    address: int
    start: float


@dataclass(frozen=True)
class Scene:
    """The compiled ``model`` and its ``held`` joints, in the request's joint order."""

    model: Any
    held: tuple[Held, ...]


@dataclass(frozen=True)
class _Body:
    rotation: NDArray[np.float64]
    translation: NDArray[np.float64]
    """In metres."""
    mass: float
    """In kg."""
    centre: NDArray[np.float64]
    """The centre of mass in the world at nominal, in metres."""
    inertia: NDArray[np.float64]
    """The occurrence's own inertia tensor about its centre, in the world's axes, in kg m^2."""

    def world(self, point_mm: Sequence[float]) -> NDArray[np.float64]:
        return self.rotation @ (np.asarray(point_mm, dtype=float) / 1000.0) + self.translation


def _body(entry: Mapping[str, Any]) -> _Body:
    matrix = np.asarray(entry["placement"], dtype=float).reshape(4, 4)
    rotation, translation = matrix[:3, :3], matrix[:3, 3] / 1000.0
    rigid = (
        np.allclose(rotation @ rotation.T, np.eye(3), atol=_RIGID)
        and abs(np.linalg.det(rotation) - 1) < _RIGID
    )
    if not np.isfinite(matrix).all() or not rigid or not np.allclose(matrix[3], [0, 0, 0, 1]):
        raise SceneError(f"the placement of body {entry['occurrence']} isn't a rigid transform")
    mass = float(entry["mass_g"]) / 1000.0
    centre = rotation @ (np.asarray(entry["centre_mm"], dtype=float) / 1000.0) + translation
    own = _tensor(entry["inertia_g_mm2"], entry["occurrence"])
    return _Body(rotation, translation, mass, centre, rotation @ own @ rotation.T)


def _tensor(entries: Sequence[float], occurrence: str) -> NDArray[np.float64]:
    """The 3 x 3 tensor in kg m^2 of ``[xx, yy, zz, xy, xz, yz]`` in g mm^2, or :class:`SceneError` when no body has
    it: an entry that is no finite number, or principal moments below 0 or breaking the triangle inequality, which
    every distribution of mass keeps."""
    xx, yy, zz, xy, xz, yz = (float(each) * _KG_M2_PER_G_MM2 for each in entries)
    tensor = np.array([[xx, xy, xz], [xy, yy, yz], [xz, yz, zz]])
    if not np.isfinite(tensor).all():
        raise SceneError(f"the inertia of body {occurrence} isn't finite")
    moments = np.linalg.eigvalsh(tensor)
    slack = _slack(float(moments.sum()))
    if moments[0] < -slack or moments[0] + moments[1] < moments[2] - slack:
        raise SceneError(
            f"the inertia of body {occurrence} is no solid's: its principal moments are {moments}"
        )
    return tensor


def _slack(total: float) -> float:
    """The rounding the principal moments of a tensor whose moments sum to ``total`` kg m^2 may carry."""
    return 1e-9 * max(total, 0.0) + 1e-18


def _turns_as_a_solid(tree: _Tree) -> None:
    """:class:`SceneError` unless every body that rides a moving joint has each principal moment above 0. A zero
    tensor would make a solid a point, and two links that weigh the same at one lever would fall alike."""
    for path, body in sorted(tree.bodies.items()):
        if tree.carrier[path] is None:
            continue
        moments = np.linalg.eigvalsh(body.inertia)
        if not moments[0] > _slack(float(moments.sum())):
            raise SceneError(
                f"the inertia of body {path}, which moves, has a principal moment of {moments[0]:g} kg m^2: "
                "a solid that moves needs each above 0"
            )


def _unique(rows: Sequence[Mapping[str, Any]], key: str, what: str) -> dict[str, Mapping[str, Any]]:
    """``rows`` by ``key``, or :class:`SceneError` when two share one: no row silently replaces another."""
    found: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        if row[key] in found:
            raise SceneError(f"the {what} {row[key]} is named twice")
        found[row[key]] = row
    return found


def _covers(child: str, path: str) -> bool:
    return path == child or path.startswith(f"{child}/")


class _Tree:
    """The joint table over the bodies: what each occurrence rides on and the moving joints in order."""

    def __init__(self, joints: Mapping[str, Mapping[str, Any]], bodies: Mapping[str, _Body]) -> None:
        self.joints = joints
        self.bodies = bodies
        children: dict[str, str] = {}
        for ident, joint in joints.items():
            for side in ("parent", "child"):
                if joint[side] not in bodies:
                    raise SceneError(f"the {side} of joint {ident}, {joint[side]}, names no body")
            if joint["child"] in children:
                raise SceneError(
                    f"joints {children[joint['child']]} and {ident} share the child {joint['child']}"
                )
            children[joint["child"]] = ident
        self.carrier = {path: self._ride(path, set()) for path in sorted(bodies)}
        self.order = self._order()

    def _covering(self, path: str) -> str | None:
        found = [
            (len(each["child"]), ident) for ident, each in self.joints.items() if _covers(each["child"], path)
        ]
        return max(found)[1] if found else None

    def _ride(self, path: str, seen: set[str]) -> str | None:
        ident = self._covering(path)
        if ident is None:
            return None
        if ident in seen:
            raise SceneError(f"the joints loop through joint {ident}")
        joint = self.joints[ident]
        if joint["type"] in MOVING:
            return ident
        return self._ride(joint["parent"], {*seen, ident})

    def _order(self) -> list[str]:
        """The moving joints, each after the joint its parent rides on."""
        done: list[str] = []

        def visit(ident: str, path: tuple[str, ...]) -> None:
            if ident in done:
                return
            if ident in path:
                raise SceneError(f"the joints loop through joint {ident}")
            above = self.carrier[self.joints[ident]["parent"]]
            if above is not None:
                visit(above, (*path, ident))
            done.append(ident)

        for ident in sorted(i for i, each in self.joints.items() if each["type"] in MOVING):
            visit(ident, ())
        return done


def _axis(joint: Mapping[str, Any], ident: str, parent: _Body) -> NDArray[np.float64]:
    axis = parent.rotation @ np.asarray(joint["axis"], dtype=float)
    length = float(np.linalg.norm(axis))
    if not math.isfinite(length) or length == 0.0:
        raise SceneError(f"the axis of joint {ident} has no length")
    return axis / length


def _value(joint: Mapping[str, Any], degrees_or_mm: float) -> float:
    """A joint value in MuJoCo's units: radians for a revolute joint, metres for a prismatic one."""
    return math.radians(degrees_or_mm) if joint["type"] == "revolute" else degrees_or_mm / 1000.0


def _weld(joint: Mapping[str, Any], pivot: NDArray[np.float64], axis: NDArray[np.float64]) -> tuple[Any, Any]:
    """The body offset of a joint welded at its ``start``: its motion from ``nominal``, as a position and a quat."""
    delta = _value(joint, joint["start"] - joint["nominal"])
    if joint["type"] == "prismatic":
        return axis * delta, np.array([1.0, 0.0, 0.0, 0.0])
    quat = np.zeros(4)
    mujoco.mju_axisAngle2Quat(quat, axis, delta)
    rotation = np.zeros(9)
    mujoco.mju_quat2Mat(rotation, quat)
    return pivot - rotation.reshape(3, 3) @ pivot, quat


Mass = tuple[float, NDArray[np.float64], NDArray[np.float64]]
"""A mass in kg, its centre in the world in metres, and its own inertia about that centre in the world's axes."""


def _inertial(masses: Sequence[Mass]) -> tuple[float, Any, list[float]]:
    """The total mass, its centre and the full inertia about it of ``masses``: each one's own tensor plus its
    parallel-axis term about the common centre."""
    mass = sum(m for m, _, _ in masses)
    centre = sum((m * x for m, x, _ in masses), np.zeros(3)) / mass
    tensor = np.eye(3) * INERTIA_FLOOR
    for m, x, own in masses:
        r = x - centre
        tensor += own + m * (float(r @ r) * np.eye(3) - np.outer(r, r))
    full = [tensor[0, 0], tensor[1, 1], tensor[2, 2], tensor[0, 1], tensor[0, 2], tensor[1, 2]]
    return mass, centre, [float(each) for each in full]


def _points(request: Mapping[str, Any], tree: _Tree) -> dict[str, list[Mass]]:
    """The masses that ride each moving joint: its occurrences', with their own inertia, and their payloads', each a
    point."""
    found: dict[str, list[Mass]] = {ident: [] for ident in tree.order}
    for path, body in tree.bodies.items():
        carrier = tree.carrier[path]
        if carrier is not None:
            found[carrier].append((body.mass, body.centre, body.inertia))
    for payload in request["payloads"]:
        body = tree.bodies.get(payload["occurrence"])
        if body is None:
            raise SceneError(f"a payload sits on {payload['occurrence']}, which is no body")
        carrier = tree.carrier[payload["occurrence"]]
        if carrier is not None:
            point = (float(payload["mass_g"]) / 1000.0, body.world(payload["at"]), np.zeros((3, 3)))
            found[carrier].append(point)
    return found


def _spec(request: Mapping[str, Any]) -> Any:
    spec = mujoco.MjSpec()
    spec.compiler.degree = False
    spec.option.timestep = TIMESTEP_S
    spec.option.gravity = [float(each) for each in request["gravity_m_s2"]]
    spec.option.integrator = INTEGRATOR
    spec.option.noslip_iterations = NOSLIP_ITERATIONS
    spec.option.disableflags |= mujoco.mjtDisableBit.mjDSBL_CONTACT
    return spec


def scene_of(request: Mapping[str, Any]) -> Scene:
    """The compiled model of ``request``, a ``DynamicsHoldInput`` that names its ``bodies``, each with its
    ``inertia_g_mm2``, and its held joints."""
    bodies = {path: _body(entry) for path, entry in _unique(request["bodies"], "occurrence", "body").items()}
    joints = _unique(request["joints"], "joint", "joint")
    tree = _Tree(joints, bodies)
    _turns_as_a_solid(tree)
    points = _points(request, tree)
    spec = _spec(request)
    made: dict[str | None, Any] = {None: spec.worldbody}
    for ident in tree.order:
        joint = joints[ident]
        parent = bodies[joint["parent"]]
        pivot, axis = parent.world(joint["origin"]), _axis(joint, ident, parent)
        pos, quat = (np.zeros(3), np.array([1.0, 0, 0, 0])) if joint["held"] else _weld(joint, pivot, axis)
        body = made[tree.carrier[joint["parent"]]].add_body(name=ident, pos=pos, quat=quat)
        body.explicitinertial = True
        body.mass, body.ipos, body.fullinertia = _inertial(points[ident])
        if joint["held"]:
            kind = mujoco.mjtJoint.mjJNT_HINGE if joint["type"] == "revolute" else mujoco.mjtJoint.mjJNT_SLIDE
            added = body.add_joint(
                name=ident, type=kind, axis=axis, pos=pivot, ref=_value(joint, joint["nominal"])
            )
            added.frictionloss = float(joint["friction_nm"])
            added.damping = [
                float(joint.get("damping", 0.0)),
                0.0,
                0.0,
            ]  # linear, then MuJoCo's higher orders
            added.limited = mujoco.mjtLimited.mjLIMITED_FALSE
        made[ident] = body
    try:
        model = spec.compile()
    except ValueError as error:
        raise SceneError(f"MuJoCo won't compile the model: {error}") from None
    held = tuple(
        Held(
            each["joint"],
            each["type"],
            int(model.jnt_qposadr[model.joint(each["joint"]).id]),
            _value(each, each["start"]),
        )
        for each in request["joints"]
        if each["held"]
    )
    return Scene(model, held)
