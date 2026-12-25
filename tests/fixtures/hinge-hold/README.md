# hinge-hold

hinge-sweep-clear with one motion case (design-v8.8 M6.9a). `hold-open` holds the hinge `j-001` open at 90 degrees,
the end of its range, under gravity for 1 s. A 50 g load sits on the moving plate's edge, and the hinge's friction is
0.2 N m. REQ-001 asks that the plate drift at most 1 degree, and `motion.hold` on `hold-open/j-001` verifies it.

Until the MuJoCo provider lands (M6.9b), the core's tests run the case on a stub `dynamics` provider that reports a
fixed drift.
