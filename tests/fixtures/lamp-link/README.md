# lamp-link

The public lamp's lower link, LMP-0002, from `reference/examples/lamp-arm/hw/parts/LMP-0002/model.py`, for the kernel's
`drawing_features` tests (design-v8.7 §2 Features, bead bhn-ni4ib.29). `lamp-fdm` doesn't copy this part
(`lamp-fdm/MAPPING.md`).

One line differs from the reference: the safe Booleans come from `benchhand_sdk.safe`, because the v8 kernel has no
`cadmodel` package. The model keeps its `PARAMS` and its hook, which names every final face of the link by its role,
and splits the elbow bore into the `head_side_cheek` and `far_cheek` regions.

This is a model and nothing else: no `part.toml`, so no project opens here.
