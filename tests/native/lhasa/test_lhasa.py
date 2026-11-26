# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test the public lhasa binding with synthetic level 0 LHA headers.'''

from typing import TYPE_CHECKING
lazy import struct

lazy from io import BytesIO

import pytest

lazy from frit.native.lhasa import ArchiveError, extract, is_archive, members

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('method', (b'-lh0-', b'-lz4-', b'-pm0-'))
def test_read_archive(tmp_path: Path, method: bytes) -> None:
    path = tmp_path / 'archive.bin'
    payload = b'123456789'
    # CRC-16/ARC's standard check value for these nine bytes is 0xBB3D.
    body = struct.pack('<5sIIIBBBcH', method, 9, 9, 0, 0x20, 0, 1, b'a', 0xBB3D)
    header = bytes((len(body), sum(body) % 256)) + body
    path.write_bytes(header + payload + b'\0')
    assert is_archive(path)
    assert members(path) == ('a',)
    with BytesIO() as output:
        extract(path, 0, output)
        assert output.getvalue() == payload
        with pytest.raises(IndexError):
            extract(path, 1, output)

    path.write_bytes(header + b'012345678' + b'\0')
    with BytesIO() as output, pytest.raises(ArchiveError, match='integrity'):
        extract(path, 0, output)


def test_unrecognized(tmp_path: Path) -> None:
    path = tmp_path / 'file.bin'
    assert not is_archive(path)
    path.write_bytes(b'Some text')
    assert not is_archive(path)
    with pytest.raises(ArchiveError, match='header'):
        members(path)
