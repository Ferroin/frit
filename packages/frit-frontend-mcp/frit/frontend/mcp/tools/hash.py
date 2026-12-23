# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools for computing whole-file hashes.'''

from typing import TYPE_CHECKING

lazy from frit.frontend._common.hash import hash_file

from .._dispatch import HASH_TOOL_NAMES

if TYPE_CHECKING:
    from ._context import ToolContext, ToolFunction


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the tools for the supported file hashes.'''
    submitted_file = context.inputs.file

    def make_tool(algorithm: str) -> ToolFunction:
        def hash_tool(
            data: str | None = None, filename: str | None = None, *, file_path: str | None = None,
        ) -> dict[str, str]:
            with submitted_file(data, filename, file_path) as (path, _):
                return {'result': hash_file(path, algorithm)}

        hash_tool.__doc__ = (
            f'Compute the {algorithm} digest of a file as lowercase hexadecimal. '
            'Provide Base64 data and filename, or file_path when features.local_files is true.'
        )
        return hash_tool

    return {name: make_tool(algorithm) for name, algorithm in HASH_TOOL_NAMES.items()}
