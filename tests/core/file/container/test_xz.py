# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for xz streams produced independently by the standard library.

   Stream operations follow https://docs.python.org/3/library/lzma.html
'''

import lzma

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

lazy from frit.core.file.container.xz import XZ

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('payload', (b'', b'compressed payload\0\xff' * 100))
def test_read_create_write(payload: bytes, tmp_path: Path) -> None:
    '''Streams MUST read independent fixtures and write independently decodable output.'''
    source = tmp_path / 'source.xz'
    source.write_bytes(lzma.compress(payload))
    node = XZ(source)
    with node.open('r') as stream:
        assert stream.read() == payload
    assert XZ._structure_match(source)
    target = tmp_path / 'target.xz'
    result = XZ._create_from_stream(BytesIO(payload), target)
    assert isinstance(result, XZ)
    assert lzma.decompress(target.read_bytes()) == payload
    writable = tmp_path / 'writable.xz'
    with XZ(writable).open('w') as stream:
        stream.write(payload)
    assert lzma.decompress(writable.read_bytes()) == payload


def test_missing_source(tmp_path: Path) -> None:
    '''A nonexistent path MUST fail the structure check.'''
    assert not XZ._structure_match(tmp_path / 'missing.xz')


def test_invalid_compressed_stream(tmp_path: Path) -> None:
    '''A filename alone MUST NOT identify an invalid compressed stream.'''
    source = tmp_path / 'invalid.xz'
    source.write_bytes(b'invalid compressed data')
    assert not XZ._structure_match(source)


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
            XZ._create_from_stream(BytesIO(b'payload'), target)
        else:
            XZ(target).open('w').close()

    if kind == 'file':
        assert target.read_bytes() == b'existing'
    else:
        assert target.is_symlink()
        assert not linked.exists()


def test_name() -> None:
    '''The container MUST be named for the formats it handles.'''
    assert XZ.META.name == 'XZ/LZMA compressed file'


@pytest.mark.parametrize('suffix', ('.xz', '.lzma', '.LZMA'))
@pytest.mark.parametrize('method', ('create', 'open'))
def test_write_format(suffix: str, method: str, tmp_path: Path) -> None:
    '''Writers MUST produce the XZ format whatever the extension of the target.'''
    target = tmp_path / f'target{suffix}'
    if method == 'create':
        XZ._create_from_stream(BytesIO(b'payload'), target)
    else:
        with XZ(target).open('w') as stream:
            stream.write(b'payload')
    assert lzma.decompress(target.read_bytes(), format=lzma.FORMAT_XZ) == b'payload'


def test_read_legacy_lzma(tmp_path: Path) -> None:
    '''Legacy LZMA files MUST still be detected and read.'''
    source = tmp_path / 'source.lzma'
    source.write_bytes(lzma.compress(b'payload', format=lzma.FORMAT_ALONE))
    assert XZ._structure_match(source)
    with XZ(source).open('r') as stream:
        assert stream.read() == b'payload'
