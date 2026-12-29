# turned-spindle

A hollow turned spindle with domed ends, for an axis datum on a part sheet (M6.4b, bead bhn-bn3w.9.12). SPN-0001
turns about the model's x axis: a body of radius 10, 60 long, closed at each end by a hemisphere, with a bore of
radius 3 from the left dome to x = 30 and, past a cone 2 long, a bore of radius 5 through the right dome. Every face is
a cylinder, a sphere or a cone, so no plane can be a datum.

SPN-0001's `[drawing]` table makes the small bore's axis datum A (`role = "axis"`) and holds the large bore to a
circular runout of 0.05 about A. The sheet has one view, looking along A from the large bore's end: through the large
bore it sees the rims of both bores, so each diameter goes on a leader to its own rim. Datum A's indicator hangs from
the shoulder of the small bore's diameter, and the runout frame stands above the large bore's diameter.
