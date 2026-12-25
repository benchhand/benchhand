// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// dynamics/hold: what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

/**
 * What a `dynamics/hold` request carries in `input` (design-v8.8 M6.9a; O29 (c)): one motion case of the record,
 * as the host reads it from the version's snapshot, with the built scene's `bodies`. The scene starts with each joint at
 * its `start`, and every joint but the held ones stays there. Gravity and the payloads act for `duration_s`, and the
 * provider measures how far each held joint drifts from its start. The provider reads no project file. The host sends
 * a case only when every held joint has a friction figure and every part occurrence has a mass, and it checks `input`
 * against this definition before it sends it
 */
model DynamicsHoldInput {
  /** The motion case's id, as the record has it */
  case: KernelSlug;

  /** Every joint of the scene, a fixed one included, because a fixed joint's child rides on its parent */
  @minItems(1)
  @maxItems(5000)
  joints: DynamicsJoint[];

  /** Gravity [x, y, z] in m/s^2, in the frame of the top assembly */
  @minItems(3)
  @maxItems(3)
  gravity_m_s2: float64[];

  @minValueExclusive(0)
  @maxValue(3600)
  duration_s: float64;

  @maxItems(64)
  payloads: DynamicsPayload[];

  /** Every part occurrence of the built scene, with its mass and inertia (provider protocol 2.18.0, M6.9b). Optional in the schema only so that a 2.15.0 request still validates: the core always sends it, and a provider refuses a request without it, since it can't run a case without the masses */
  @minItems(1)
  @maxItems(5000)
  bodies?: DynamicsBody[];
}

/** One part occurrence of the built scene: its world `placement` with every joint at `nominal`, a 4×4 row-major matrix in mm, its mass in grams at `centre_mm`, in the occurrence's frame, and its inertia tensor about that centre, as the kernel's `mass_props` gives them from the part's verified STEP and its density, its own or its material's. A part whose `part.toml` declares its `mass` is sent at that mass instead, its inertia scaled by the declared mass over the kernel's and its centre kept (project/part.schema.json 0.6.0, M6.9c). A joint's `parent` and `child` each name one, and so does a payload's `occurrence` */
model DynamicsBody {
  occurrence: KernelInstancePath;

  @minItems(16)
  @maxItems(16)
  placement: float64[];

  @minValueExclusive(0)
  mass_g: float64;

  @minItems(3)
  @maxItems(3)
  centre_mm: float64[];

  /** The inertia tensor about `centre_mm`, in the occurrence's frame, in g mm^2: its entries `[xx, yy, zz, xy, xz, yz]`, an off-diagonal one the negated product of inertia, as the kernel's `mass_props` gives it, or scaled with a declared mass. Optional in the schema only so that a body without it still validates: the core always sends it, and a provider refuses a body without it, since a body's own inertia sets how fast it turns (provider protocol 2.18.0) */
  @minItems(6)
  @maxItems(6)
  inertia_g_mm2?: float64[];
}

/** One joint of the scene, as the record's joint table has it, with the case's figures for it: its `start` pose, in the joint's unit, whether the case holds it, and its friction and damping when the case gives them. A held joint has `friction_nm`: the schema refuses one without it */
@extension("if", #{ properties: #{ held: #{ `const`: true } } })
@extension("then", #{ required: #["friction_nm"] })
model DynamicsJoint {
  ...KernelSweepJoint;
  start: float64;
  held: boolean;

  /** A torque in N m for a revolute joint, a force in N for a prismatic one */
  @minValue(0)
  friction_nm?: float64;

  /** N m s/rad for a revolute joint, N s/m for a prismatic one */
  @minValue(0)
  damping?: float64;
}

/** A point mass in grams, at `at` in the frame of the occurrence `occurrence`, in mm */
model DynamicsPayload {
  occurrence: KernelInstancePath;

  @minValueExclusive(0)
  mass_g: float64;

  @minItems(3)
  @maxItems(3)
  at: float64[];
}

/** What a `dynamics/hold` result carries in `output`: the case it ran and one drift for each held joint, in the request's joint order. A drift is a measurement and never a verdict: the host judges it against the requirement's limit */
model DynamicsHoldOutput {
  case: KernelSlug;

  @minItems(1)
  @maxItems(64)
  drift: DynamicsDrift[];
}

/** How far a held joint moved from its start over the case: the largest distance from `start` it reached, in degrees for a revolute joint and mm for a prismatic one */
model DynamicsDrift {
  joint: KernelSlug;
  unit: KernelSweepUnit;

  @minValue(0)
  value: float64;
}

@@example(
  DynamicsJoint,
  #{
    joint: "j-001",
    type: "revolute",
    parent: "fixed",
    child: "moving",
    axis: #[1, 0, 0],
    origin: #[0, 0, 0],
    nominal: 0,
    range: #[-45, 90],
    start: 0,
    held: false,
  }
);

@@example(
  DynamicsPayload,
  #{ occurrence: "moving", mass_g: 50, at: #[0, 0, 20] }
);

@@example(DynamicsDrift, #{ joint: "j-001", unit: "deg", value: 0.5 });

@@example(
  DynamicsBody,
  #{
    occurrence: "moving",
    placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    mass_g: 12.5,
    centre_mm: #[0, 0, 10],
    inertia_g_mm2: #[400, 400, 300, 0, 0, 0],
  }
);

@@example(
  DynamicsHoldInput,
  #{
    case: "hold-open",
    joints: #[
      #{
        joint: "j-001",
        type: "revolute",
        parent: "fixed",
        child: "moving",
        axis: #[1, 0, 0],
        origin: #[0, 0, 0],
        nominal: 0,
        range: #[-45, 90],
        start: 90,
        held: true,
        friction_nm: 0.2,
        damping: 0.01,
      }
    ],
    gravity_m_s2: #[0, 0, -9.81],
    duration_s: 1,
    payloads: #[#{ occurrence: "moving", mass_g: 50, at: #[0, 0, 20] }],
    bodies: #[
      #{
        occurrence: "fixed",
        placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        mass_g: 25,
        centre_mm: #[0, 0, -2],
        inertia_g_mm2: #[900, 900, 1500, 0, 0, 0],
      },
      #{
        occurrence: "moving",
        placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        mass_g: 12.5,
        centre_mm: #[0, 0, 10],
        inertia_g_mm2: #[400, 400, 300, 0, 0, 0],
      }
    ],
  }
);

@@example(
  DynamicsHoldOutput,
  #{ case: "hold-open", drift: #[#{ joint: "j-001", unit: "deg", value: 0.5 }] }
);
