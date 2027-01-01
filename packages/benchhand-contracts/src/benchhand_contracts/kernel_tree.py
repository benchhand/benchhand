# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two bounds of a kernel export tree, which JSON Schema can't count across a recursive tree (spec 016,
data-model.md, `ExportTree`). The bounds are the `x-max-depth` and `x-max-nodes` annotations on
`provider/protocol.schema.json#/$defs/ExportTreeNode`, read from the packaged schema, so Python holds no copy.

The host calls `kernel_tree_bounds` on each tree before it dispatches an `assemble` request, and the provider on
each tree it receives, both before they validate the tree against the schema.
"""

from __future__ import annotations

import functools
from typing import Any

from .schema_ids import contract_id
from .validation import schema_at

_NODE = contract_id("provider/protocol.schema.json#/$defs/ExportTreeNode")


@functools.cache
def _bounds() -> tuple[int, int]:
    node = schema_at(_NODE)
    return int(node["x-max-depth"]), int(node["x-max-nodes"])


def kernel_tree_limits() -> tuple[int, int]:
    """The two bounds ``kernel_tree_bounds`` checks, ``(max_depth, max_nodes)``, for a builder that counts a tree
    before it makes one."""
    return _bounds()


def kernel_tree_bounds(tree: Any) -> str | None:
    """Why ``tree``, an ``ExportTreeNode`` root, breaks a bound, or None when it keeps both.

    The root is at depth 0 and counts as a node. Any child that is an object with a ``children`` list counts as a
    node whose children are walked; any other child counts as a leaf. The walk is iterative and stops at the first
    broken bound: it counts a node's children before it queues them, so it queues at most the node limit whatever
    the input holds. The tree's shape is the
    schema's to judge, after this check.
    """
    max_depth, max_nodes = _bounds()
    stack: list[tuple[Any, int]] = [(tree, 0)]
    nodes = 0
    while stack:
        node, depth = stack.pop()
        nodes += 1
        if depth > max_depth:
            return f"the tree nests deeper than {max_depth} levels"
        children = node.get("children") if isinstance(node, dict) else None
        if not isinstance(children, list):
            continue
        if nodes + len(stack) + len(children) > max_nodes:
            return f"the tree holds more than {max_nodes:,} nodes and leaves"
        stack.extend((child, depth + 1) for child in children)
    return None
