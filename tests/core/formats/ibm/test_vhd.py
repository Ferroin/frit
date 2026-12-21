# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Microsoft Virtual Hard Disk images.'''

import struct

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.ibm.pc import QCOW2, VHD, RawHardDisk
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_PARENT: Final = bytes(range(16))


def _footer(size: int, kind: int, identifier: bytes = _PARENT) -> bytearray:
    footer = bytearray(512)
    struct.pack_into('>8sIIQ', footer, 0, b'conectix', 2, 0x10000, 0xffff_ffff_ffff_ffff if kind == 2 else 512)
    struct.pack_into('>QQ2HII16s', footer, 0x28, size, size, 1, 0x0111, kind, 0, identifier)
    struct.pack_into('>I', footer, 0x40, ~sum(footer) & 0xffff_ffff)
    return footer


def _sparse(*, parent: str | None = None) -> bytearray:
    image = bytearray(4608)
    footer = _footer(2048, 4 if parent else 3, b'C' * 16)
    image[:512] = image[-512:] = footer
    header = bytearray(1024)
    struct.pack_into('>8sQQIIII16s', header, 0, b'cxsparse', 0xffff_ffff_ffff_ffff, 1536, 0x10000, 2, 1024, 0, _PARENT)
    if parent:
        locator = parent.encode('utf-16-le')
        struct.pack_into('>4sIIIQ', header, 0x240, b'W2ru', 1, len(locator), 0, 2048)
        image[2048:2048 + len(locator)] = locator
    struct.pack_into('>I', header, 0x24, ~sum(header) & 0xffff_ffff)
    image[512:1536] = header
    struct.pack_into('>II', image, 1536, 5, 0xffff_ffff)
    image[2560] = 0x80
    image[3072:4096] = b'C' * 512 + b'X' * 512
    return image


@pytest.mark.parametrize('legacy', (False, True))
def test_vhd_fixed_payload_and_checksum(tmp_path: Path, legacy: bool) -> None:
    path = tmp_path / 'fixed.vhd'
    data = b'A' * 1024
    footer = _footer(len(data), 2)
    path.write_bytes(data + (footer[:-1] if legacy else footer))
    assert VHD.file_match(path) is FormatMatch.FULL_MATCH
    assert VHD.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    rom = VHD(path)
    assert rom.info['disk_type'] == 'fixed'
    assert rom['disk'].read() == data

    bad = tmp_path / 'bad.vhd'
    footer[0x40] ^= 1
    bad.write_bytes(data + footer)
    assert VHD.file_match(bad) is FormatMatch.BAD_STRUCTURE


def test_vhd_dynamic_bitmap_and_unallocated_block(tmp_path: Path) -> None:
    path = tmp_path / 'dynamic.vhd'
    path.write_bytes(_sparse())
    assert VHD.file_match(path) is FormatMatch.FULL_MATCH
    rom = VHD(path)
    assert rom.info['disk_type'] == 'dynamic'
    rom['disk'].seek(500)
    assert rom['disk'].read() == b'C' * 12 + bytes(1536)


def test_vhd_differencing_parent_locator(tmp_path: Path) -> None:
    path = tmp_path / 'child.vhd'
    path.write_bytes(_sparse(parent='bases\\parent.vhd'))
    assert VHD.file_match(path) is FormatMatch.FULL_MATCH
    with pytest.raises(BadHeader, match='Cannot find a VHD parent'):
        VHD(path)
    folder = tmp_path / 'bases'
    folder.mkdir()
    parent = folder / 'parent.vhd'
    parent.write_bytes(b'P' * 2048 + _footer(2048, 2))
    rom = VHD(path)
    assert rom.info['disk_type'] == 'differencing'
    assert rom['disk'].read() == b'C' * 512 + b'P' * 1536


@pytest.mark.parametrize('layout', ('fixed', 'dynamic', 'differencing'))
def test_vhd_converts_to_raw_and_qcow2(tmp_path: Path, layout: str) -> None:
    source = tmp_path / 'source.vhd'
    raw = tmp_path / 'target.raw'
    target = tmp_path / 'target.qcow2'
    base = b'P' * 2048
    if layout == 'fixed':
        source.write_bytes(base + _footer(2048, 2))
        expected = base
    elif layout == 'dynamic':
        source.write_bytes(_sparse())
        expected = b'C' * 512 + bytes(1536)
    else:
        (tmp_path / 'parent.vhd').write_bytes(base + _footer(2048, 2))
        source.write_bytes(_sparse(parent='parent.vhd'))
        expected = b'C' * 512 + base[512:]

    rom = VHD(source)
    assert RawHardDisk.convert(rom, raw) is None
    assert QCOW2.convert(rom, target) is None
    assert raw.read_bytes() == expected
    assert QCOW2(target)['disk'].read() == expected
