# lamp-fdm-steps-raw

A copy of `lamp-fdm` whose `assembly.toml` gains the three heat-set steps of
`reference/examples/lamp-arm/hw/assembly.yaml:177-197`, as the reference states them, with no `instructions`
(design-v8.7 §14, M4.8). `flow.toml` lists `assembly_operations` and `assembly_order` under `[save]`. Everything
else is `lamp-fdm`'s, and its README describes it.

Each step has the fields its kind needs, so `assembly_operations` passes. The sequence is not possible as it
stands. The main build's base is LMP-0001, the first part the steps name, and LMP-0003 is existing, in place from
the start. No step installs the head LMP-0004, which the second and third steps heat-set into, so it floats. This
is M4.9's negative case: `assembly_order` fails the product result and names LMP-0004. `lamp-fdm-steps` gives the
same steps a sequence that works.
