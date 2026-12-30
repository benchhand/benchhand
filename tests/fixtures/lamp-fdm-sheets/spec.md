# Lamp arm

A table lamp arm with three revolute joints: a base pivot, an elbow and a head tilt. The base is a printed PETG
puck, the links are machined 6061-T6 aluminium and the head is a printed PETG housing.

This brief is written for the fixture from the reference lamp's requirements (`requirements.toml`) and its
layout decision (DR-001 of the reference). The reference has no spec of its own.

- The head tilts at least 45 degrees each way, the elbow folds to 0 and extends to -120 degrees, and the base
  pivot covers -10 to 80 degrees.
- The structure carries a 0.8 kg head at full horizontal reach.
- The base mounts on a work surface with two M6 fasteners.
- The PETG parts are printed on the maker's own Bambu Lab H2D.

`lamp-fdm` holds the base, the head, their bushings and insert, and the upper link. The upper link is a part that
is there already. `README.md` says what is left out.
