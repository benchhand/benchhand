# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""SPN-0001 of ``turned-spindle``, a hollow turned spindle with domed ends, in build123d (M6.4b, bead
bhn-bn3w.9.12).

The spindle turns about the model's x axis. Its body is a cylinder of radius 10 from x = 0 to x = 60, closed at each
end by a hemisphere of the same radius, so its outside has no planar face. A bore of radius 3 runs from the left
dome to x = 30, a cone opens it to radius 5 over 2 mm, and a bore of radius 5 runs on through the right dome, so
every face of the part is a cylinder, a sphere or a cone. ``drawing_features`` names the two bores by a witness
point on each.
"""

import build123d as bd

KERNEL = "build123d"


def _along_x(radius: float, start: float, end: float) -> bd.Solid:
    """A cylinder of ``radius`` about the x axis from x = ``start`` to x = ``end``."""
    return bd.Solid.make_cylinder(radius, end - start, bd.Plane.YZ.offset(start))


def build(params: dict) -> bd.Part:
    body, length = params["body_radius"], params["body_length"]
    small, large = params["small_bore_radius"], params["large_bore_radius"]
    step, flare = params["bore_step_x"], params["bore_flare"]
    reach = body + 1.0  # past either dome's crown
    outside = _along_x(body, 0.0, length)
    outside = outside.fuse(
        bd.Solid.make_sphere(body), bd.Solid.make_sphere(body).moved(bd.Location((length, 0, 0)))
    )
    cone = bd.Solid.make_cone(small, large, flare, bd.Plane.YZ.offset(step))
    bores = _along_x(small, -reach, step).fuse(cone, _along_x(large, step + flare, length + reach))
    with bd.BuildPart() as part:
        bd.add(outside.cut(bores).clean())
    return part.part


def _bore(point: tuple, normal: tuple) -> dict:
    return {
        "kind": "bore",
        "frame": "assembly_zero",
        "patches": [{"support_type": "cylinder", "point_mm": list(point), "normal": list(normal)}],
    }


def drawing_features(params: dict, shape: bd.Part) -> dict:
    """The two bores by the ids the ``[drawing]`` table names, each by a witness point on its top, clear of the
    cone, whose outward normal points down into the bore."""
    step, flare = params["bore_step_x"], params["bore_flare"]
    small, large = params["small_bore_radius"], params["large_bore_radius"]
    return {
        "small_bore": _bore((step / 2, 0.0, small), (0.0, 0.0, -1.0)),
        "large_bore": _bore(((step + flare + params["body_length"]) / 2, 0.0, large), (0.0, 0.0, -1.0)),
    }
