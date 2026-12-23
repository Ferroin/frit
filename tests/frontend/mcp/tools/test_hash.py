# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the file hash MCP tools.'''

from typing import TYPE_CHECKING

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from frit.config import Config
lazy from frit.frontend.mcp.tools import create_tools

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('local_files', (False, True))
def test_hash_file(tmp_path: Path, local_files: bool) -> None:
    '''Accept uploads and honor local-file policy for server paths.'''
    config = Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')},
        'mcp': {'local_files': local_files},
    })
    hash_crc32 = create_tools(config)['hash_crc32']
    path = tmp_path / 'sample.zip'
    path.write_bytes(b'abc')

    assert hash_crc32(data='YWJj', filename=path.name) == {'result': '352441c2'}
    with pytest.raises(ToolError, match='both data and filename'):
        hash_crc32(data='YWJj')

    if local_files:
        assert hash_crc32(file_path=str(path)) == {'result': '352441c2'}
    else:
        with pytest.raises(ToolError, match='Local file submissions are disabled'):
            hash_crc32(file_path=str(path))
