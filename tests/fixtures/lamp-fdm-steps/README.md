# lamp-fdm-steps

A copy of `lamp-fdm` whose `assembly.toml` gives the three heat-set steps of
`reference/examples/lamp-arm/hw/assembly.yaml:177-197` a sequence that the order rules accept (design-v8.7 §14,
M4.8 [C-56]). `flow.toml` lists `assembly_operations` and `assembly_order` under `[save]`. Everything else is
`lamp-fdm`'s, and its README describes it.

The main build's base is LMP-0001, the first part the steps name. LMP-0003 is existing, so it is in place from the
start. A `place` of the head LMP-0004 onto the upper link at IF-006 installs the one other product part. It goes
after the base bushing and before the two head steps, which need the head in place. That makes four steps. A
sub-build per printed part would need more: a `bench` step for each unit, then the step that installs it. The head
pin and the rings that hold the head aren't in this fixture, so the place's `retained_by` is an open fact with
its reason. `assembly_order` passes the product and three of the steps, and `place_head` is `unknown` with that
reason, since no step is known to hold the head. Each step carries `instructions`, which the build guide prints
(M4.10).

That order can't be assembled, though `assembly_order` passes it, since it judges which parts are in place and no
geometry (bead bhn-i1lhf). The head's bushing goes in along 0 -1 0, from the side the upper link's clevis cheek covers
once the head is seated, and the cheek's 5 mm bore doesn't pass the bushing's 9.5 mm head. A build that lists
`assembly.insertion_access` fails `heat_set_head_bushing` with `insertion.blocked`, naming the upper link. The
fixture keeps the order as that public case. `lamp-fdm-full` has the order that can be assembled: the head is a bench
unit of `arm_sub`, its bushing and insert heat-set on the bench, then placed onto the upper link.

`lamp-fdm-steps-raw` holds the same steps without the place, the negative case.
