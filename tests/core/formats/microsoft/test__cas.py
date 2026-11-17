# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for reading files from MSX CAS images, using the structures documented in helpers.py.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.microsoft._cas',
    'io',
    'pytest',
    'tests.core.formats.microsoft.helpers',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.microsoft._cas import CASFile, CASImage

from .helpers import CAS_HEADER, cas_block, cas_file

if TYPE_CHECKING:
    from typing import Final


def _cas(data: bytes) -> CASImage:
    return CASImage(BytesIO(data))


def _file(image: CASImage, name: str) -> CASFile:
    node = image.children[name]
    assert isinstance(node, CASFile)
    return node


def _read(file: CASFile) -> bytes:
    file.seek(0)
    return file.read()


def test_file_types() -> None:
    '''Binary, BASIC, and ASCII files MUST be exposed under their names with their types.'''
    binary = (0x9000).to_bytes(2, 'little') + (0x9003).to_bytes(2, 'little') + (0x9000).to_bytes(2, 'little') + b'\xc9\x00\x00\xc9'
    data = (
        cas_file(0xd0, 'LOADER', binary)
        + cas_file(0xd3, 'GAME', b'\x00\x01\x02')
        + cas_file(0xea, 'TEXT', b'A' * 256, b'B' * 10 + b'\x1a')
    )
    image = _cas(data)
    assert (image.fs_image, image.name) == (image, '')
    assert list(image.children) == ['LOADER', 'GAME', 'TEXT']
    loader = _file(image, 'LOADER')
    assert (loader.file_type, loader.addresses, loader.fs_image) == ('Binary', (0x9000, 0x9003, 0x9000), image)
    assert _read(loader) == binary
    game = _file(image, 'GAME')
    assert (game.file_type, game.addresses) == ('BASIC', None)
    assert _read(game) == b'\x00\x01\x02' + bytes(5)
    assert _read(_file(image, 'TEXT')) == b'A' * 256 + b'B' * 10
    assert len(image.blocks) == 7


def test_binary_length_beyond_block() -> None:
    '''Binary files whose addresses describe more data than their block holds MUST keep the whole block.'''
    data = (0x9000).to_bytes(2, 'little') + (0xa000).to_bytes(2, 'little') + bytes(4)
    assert _read(_file(_cas(cas_file(0xd0, 'BIG', data + b'\x01')), 'BIG')) == data + b'\x01' + bytes(7)


def test_ascii_without_end() -> None:
    '''ASCII files without an end-of-file byte MUST extend to the end of the image.'''
    assert _read(_file(_cas(cas_file(0xea, 'OPEN', b'abc')), 'OPEN')) == b'abc' + bytes(5)


def test_names_and_custom_blocks() -> None:
    '''Repeated or empty names MUST be made unique, and blocks outside files MUST be exposed as BLOCK~N.'''
    data = cas_file(0xd3, 'SAME', b'1') + cas_file(0xd3, 'SAME', b'2') + cas_file(0xd3, '', b'3') + cas_block(b'custom')
    assert list(_cas(data).children) == ['SAME', 'SAME~2', '~3', 'BLOCK~6']


def test_header_without_data_block() -> None:
    '''A file header that is the last block MUST be exposed as a block.'''
    assert list(_cas(cas_block(b'\xd0' * 10 + b'NODATA')).children) == ['BLOCK~0']


def test_unaligned_header_ignored() -> None:
    '''Block headers that are not at a multiple of 8 bytes MUST be treated as data.'''
    data = cas_block(b'abc' + CAS_HEADER + b'x')
    assert len(_cas(data).blocks) == 1


def test_missing_header() -> None:
    '''Images that do not start with a block header MUST be rejected.'''
    with pytest.raises(ValueError):
        _cas(b'\0' * 16)
