# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the file hash CLI commands.'''

from typing import TYPE_CHECKING, Final
lazy import hashlib
lazy import subprocess
lazy import sys

import pytest

lazy from click.testing import CliRunner

lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('algorithm', ('crc32', 'md5', 'sha256'))
def test_hash_file(tmp_path: Path, algorithm: str) -> None:
    '''Hash the input file bytes and print the lowercase digest on its own line.'''
    data = b'abc'
    path = tmp_path / 'sample.zip'
    path.write_bytes(data)
    expected = '352441c2' if algorithm == 'crc32' else hashlib.new(algorithm, data, usedforsecurity=False).hexdigest()

    result = CliRunner().invoke(CLI, ['--output-format', 'json', 'hash', algorithm, str(path)])

    assert result.exit_code == 0, result.output
    assert result.stdout == expected + '\n'


def test_hash_read_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Report file read errors on stderr and leave stdout empty.'''
    from frit.frontend.cli import hash as hash_module

    def unreadable(path: Path, algorithm: str) -> str:
        raise PermissionError('File cannot be read')

    path = tmp_path / 'sample.bin'
    path.touch()
    monkeypatch.setattr(hash_module, 'hash_file', unreadable)

    result = CliRunner().invoke(CLI, ['hash', 'sha256', str(path)])

    assert result.exit_code == 1
    assert result.stdout == ''
    assert 'File cannot be read' in result.stderr


_WITHOUT_OPTIONAL_HASHES: Final = '''
import sys

sys.modules['blake3'] = None
sys.modules['xxhash'] = None

from frit.core.rom.hash import HASH_SELECTORS
from frit.frontend.cli.hash import HASH
from frit.frontend.mcp.server import create_server

expected = set(HASH_SELECTORS) - {'ra_hash', 'lr_crc', 'libretro_derived_id', 'blake3', 'xxh3_64', 'xxh3_128'}
assert set(HASH.commands) == expected
tools = create_server()._tool_manager.list_tools()
assert {tool.name for tool in tools if tool.name.startswith('hash_')} == {f'hash_{name}' for name in expected}
'''


def test_missing_optional_hashes() -> None:
    '''Omit unavailable algorithms from both frontends when the optional modules cannot load.'''
    result = subprocess.run([sys.executable, '-c', _WITHOUT_OPTIONAL_HASHES], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
