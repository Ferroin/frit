# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared fixtures for frit.cli.dat tests.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'hashlib',
    'pathlib',
    'pytest',
    'typing',
    'zlib',
)

import hashlib
import zlib

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

SAMPLE_ROM_DATA: Final = b'FRIT-DAT-CLI-TEST-ROM-DATA'


@pytest.fixture
def sample_rom(tmp_path: Path) -> Path:
    '''Create a small raw ROM file for DAT matching tests.'''
    path = tmp_path / 'sample.bin'
    path.write_bytes(SAMPLE_ROM_DATA)
    return path


@pytest.fixture
def dat_file(tmp_path: Path) -> Path:
    '''Create a Logiqx XML DAT file containing an entry matching `sample_rom`.'''
    crc = f'{zlib.crc32(SAMPLE_ROM_DATA) & 0xFFFF_FFFF:08x}'
    md5 = hashlib.md5(SAMPLE_ROM_DATA).hexdigest()  # nosec B324
    sha1 = hashlib.sha1(SAMPLE_ROM_DATA).hexdigest()  # nosec B324
    sha256 = hashlib.sha256(SAMPLE_ROM_DATA).hexdigest()
    content = (
        '<?xml version="1.0"?>\n'
        '<datafile>\n'
        '  <header>\n'
        '    <name>Test System</name>\n'
        '    <description>Test DAT</description>\n'
        '    <version>2026-01-01</version>\n'
        '  </header>\n'
        '  <game name="Sample Game">\n'
        '    <description>Sample Game (Test)</description>\n'
        f'    <rom name="sample.bin" size="{len(SAMPLE_ROM_DATA)}" crc="{crc}" md5="{md5}" sha1="{sha1}" sha256="{sha256}"/>\n'
        '  </game>\n'
        '</datafile>\n'
    )
    path = tmp_path / 'test.dat'
    path.write_text(content, encoding='utf-8')
    return path
