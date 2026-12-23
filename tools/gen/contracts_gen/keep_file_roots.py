# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Run datamodel-code-generator with every contract file's own root model kept.

The preset turns on ``collapse_root_models``: each field that names a root model takes the model's root type
instead, and a root model that no field names any more is dropped from its module. That is right for a
``$defs`` entry such as ``Sha256``, whose fields then hold a plain constrained ``str``. A contract file's own
root model, such as ``tool/provenance``'s union of its ``oneOf`` branches, is the model of the whole contract:
the package wraps it (``benchhand_contracts.ProvenanceStamp``), so it must stay written even once another
contract, such as ``tool/audit``, references the file. This runner keeps exactly those: a holder still takes
the inlined root type, and every ``$defs`` root model still collapses away.

datamodel-code-generator has no option for this, so the runner wraps its collapse pass. The wrapped name is
looked up when this module loads: a release that renames it fails generation here instead of dropping a root
silently, and ``tests/test_contracts_gen.py`` fails if a referenced file root goes missing.

Run as a script, with datamodel-code-generator's own arguments: ``python keep_file_roots.py --input ...``.

The runner also reads the input directory in path order. The generator sorts its input files by file name only
and leaves files of one name, such as ``project/drawing.schema.json`` and ``record/drawing.schema.json``, in the
order ``Path.rglob`` yields them: the order the file system lists a directory in, which differs between file
systems and between two directories with the same files. Which of those files is parsed first decides the
numbers of the classes that two files both name (``Origin1`` or ``Origin7``) and which module holds a shared
model, so without the sort the models would depend on where the scratch directory lies.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from datamodel_code_generator import _paths
from datamodel_code_generator.__main__ import main
from datamodel_code_generator.parser._passes import modules

_collapse_root_models_in_scope = modules.collapse_root_models_in_scope
_iter_input_files = _paths.iter_input_files


def is_file_root(reference_path: str) -> bool:
    """``tool/provenance.schema.json#`` names a file's root; ``tool/provenance.schema.json#/$defs/X`` doesn't."""
    document, marker, pointer = reference_path.partition("#")
    return bool(marker) and not pointer and document.endswith(".json")


def _collapse_keeping_file_roots(parser: Any, models: Any, unused_models: list[Any], module: Any) -> None:
    start = len(unused_models)
    _collapse_root_models_in_scope(parser, models, unused_models, module)
    unused_models[start:] = [
        model for model in unused_models[start:] if not is_file_root(model.reference.path)
    ]


def _input_files_in_path_order(
    directory: Path, pattern: str = "*", encoding: str = "utf-8"
) -> Iterator[Path]:
    """The generator's input files of ``directory``, sorted by path instead of in the file system's order."""
    return iter(sorted(_iter_input_files(directory, pattern, encoding)))


if __name__ == "__main__":
    modules.collapse_root_models_in_scope = _collapse_keeping_file_roots
    _paths.iter_input_files = _input_files_in_path_order
    sys.exit(main(sys.argv[1:]))
