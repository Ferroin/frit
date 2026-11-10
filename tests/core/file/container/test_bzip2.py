# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for bzip2 streams produced independently by the standard library.

   Stream operations follow https://docs.python.org/3/library/bz2.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bz2',
    'frit.core.file.container.bzip2',
    'io',
    'pytest',
    'typing',
)

import bz2

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.file.container.bzip2 import Bzip2

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('payload', (b'', b'compressed payload\0\xff' * 100))
def test_read_create_write(payload: bytes, tmp_path: Path) -> None:
    '''Streams MUST read independent fixtures and write independently decodable output.'''
    source = tmp_path / 'source.bz2'
    source.write_bytes(bz2.compress(payload))
    node = Bzip2(source)
    with node.open('r') as stream:
        assert stream.read() == payload
    assert Bzip2._structure_match(source)
    target = tmp_path / 'target.bz2'
    result = Bzip2._create_from_stream(BytesIO(payload), target)
    assert isinstance(result, Bzip2)
    assert bz2.decompress(target.read_bytes()) == payload
    writable = tmp_path / 'writable.bz2'
    with Bzip2(writable).open('w') as stream:
        stream.write(payload)
    assert bz2.decompress(writable.read_bytes()) == payload


def test_missing_source(tmp_path: Path) -> None:
    '''A nonexistent path MUST fail the structure check.'''
    assert not Bzip2._structure_match(tmp_path / 'missing.bz2')


def test_invalid_compressed_stream(tmp_path: Path) -> None:
    '''A filename alone MUST NOT identify an invalid compressed stream.'''
    source = tmp_path / 'invalid.bzip2'
    source.write_bytes(b'invalid compressed data')
    assert not Bzip2._structure_match(source)


@pytest.mark.parametrize('kind', ('file', 'dangling'))
@pytest.mark.parametrize('method', ('create', 'open'))
def test_write_existing_destination(kind: str, method: str, tmp_path: Path) -> None:
    '''Writing MUST NOT replace an existing path or follow a dangling symbolic link.'''
    target = tmp_path / 'target'
    linked = tmp_path / 'linked'
    if kind == 'file':
        target.write_bytes(b'existing')
    else:
        target.symlink_to(linked)

    with pytest.raises(FileExistsError):
        if method == 'create':
            Bzip2._create_from_stream(BytesIO(b'payload'), target)
        else:
            Bzip2(target).open('w').close()

    if kind == 'file':
        assert target.read_bytes() == b'existing'
    else:
        assert target.is_symlink()
        assert not linked.exists()
