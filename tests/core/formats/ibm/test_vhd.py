# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Microsoft Virtual Hard Disk images.'''

import struct

from typing import TYPE_CHECKING
lazy from gzip import compress as gzip_compress
lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.ibm import pc
from frit.core.formats.ibm.pc import QCOW2, VHD, RawHardDisk
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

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


def test_vhd_archive_parent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An image in an archive MUST ignore absolute paths of its parent, and use the other paths.'''
    host = tmp_path / 'host.vhd'
    host.write_bytes(b'H' * 2048 + _footer(2048, 2))
    path = tmp_path / 'disks.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('child.vhd', _sparse(parent='parent.vhd'))
        archive.writestr('parent.vhd', b'P' * 2048 + _footer(2048, 2))

    monkeypatch.setattr(pc, '_parent_paths', lambda *_: (str(host), 'parent.vhd', '../parent.vhd'))
    rom = VHD(path / 'child.vhd')
    assert rom.secondary_paths == (path / 'parent.vhd',)
    assert rom['disk'].read() == b'C' * 512 + b'P' * 1536

    monkeypatch.setattr(pc, '_parent_paths', lambda *_: (str(host),))
    with pytest.raises(BadHeader, match='Cannot find a VHD parent'):
        VHD(path / 'child.vhd')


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


def _set_vhd_checksum(record: bytearray, offset: int) -> None:
    record[offset:offset + 4] = bytes(4)
    struct.pack_into('>I', record, offset, ~sum(record) & 0xffff_ffff)


@pytest.mark.parametrize(('offset', 'replacement', 'reason'), (
    (0xc, bytes(4), 'version'),
    (0x30, (1024).to_bytes(8, 'big'), 'fixed disk size'),
))
def test_vhd_invalid_footer_fields(offset: int, replacement: bytes, reason: str) -> None:
    footer = _footer(512, 2)
    footer[offset:offset + len(replacement)] = replacement
    _set_vhd_checksum(footer, 0x40)
    with pytest.raises(ValueError, match=reason):
        pc.read_vhd(BytesIO(bytes(512) + footer))


@pytest.mark.parametrize(('offset', 'replacement', 'reason'), (
    (0, b'not-vhd!', 'dynamic header$'),
    (0x20, (513).to_bytes(4, 'big'), 'block allocation geometry'),
))
def test_vhd_invalid_dynamic_header_fields(offset: int, replacement: bytes, reason: str) -> None:
    image = _sparse()
    header = image[512:1536]
    header[offset:offset + len(replacement)] = replacement
    _set_vhd_checksum(header, 0x24)
    image[512:1536] = header
    with pytest.raises(ValueError, match=reason):
        pc.read_vhd(BytesIO(image))


def test_vhd_unaligned_dynamic_header_offset() -> None:
    image = _sparse()
    footer = image[-512:]
    struct.pack_into('>Q', footer, 0x10, 513)
    _set_vhd_checksum(footer, 0x40)
    image[-512:] = footer
    with pytest.raises(ValueError, match='dynamic header offset'):
        pc.read_vhd(BytesIO(image))


def test_vhd_parent_locator_priority_and_invalid_locations() -> None:
    image = _sparse(parent='first.vhd')
    header = image[512:1536]
    cases = (
        (0x258, b'W2ku', b'a', 512),
        (0x270, b'MacX', b'https://example.invalid/parent.vhd', 1024),
        (0x288, b'MacX', b'file://localhost/old/parent%20disk.vhd', 2560),
        (0x2a0, b'W2ku', b'a\0', 257),
        (0x2b8, b'W2ku', 'last.vhd'.encode('utf-16-le'), 3072),
        (0x2e8, b'W2ku', bytes(2), 3584),
    )
    for slot, platform, data, location in cases:
        struct.pack_into('>4sIIIQ', header, slot, platform, 1, len(data), 0, location)
        if location >= 512:
            image[location:location + len(data)] = data
    assert pc._parent_paths(BytesIO(image), bytes(header), len(image) - 512) == ('first.vhd', '/old/parent disk.vhd', 'last.vhd')


def test_vhd_parent_fallback_and_cycle(tmp_path: Path) -> None:
    child = tmp_path / 'child.vhd'
    image = _sparse(parent='wrong.vhd')
    header = image[512:1536]
    fallback = 'correct.vhd'.encode('utf-16-be')
    header[0x40:0x40 + len(fallback)] = fallback
    _set_vhd_checksum(header, 0x24)
    image[512:1536] = header
    child.write_bytes(image)
    payload = b'P' * 2048
    (tmp_path / 'wrong.vhd').write_bytes(payload + _footer(2048, 2, b'X' * 16))
    parent = tmp_path / 'correct.vhd'
    parent.write_bytes(payload + _footer(2048, 2))
    assert pc._open_backing(parent, None, frozenset(), references=[]).read() == payload
    rom = VHD(child)
    assert rom['disk'].read() == b'C' * 512 + payload[512:]
    assert rom.secondary_paths == (parent,)
    with pytest.raises(ValueError, match='cyclic or too deep'):
        pc.open_vhd(BytesIO(image), pc.read_vhd(BytesIO(image)), child, ancestors=frozenset({child.resolve()}), references=[])


@pytest.mark.parametrize(('fallback', 'absolute'), (('', True), ('other.vhd', True), ('parent.vhd', False)))
def test_vhd_unmovable_paths(fallback: str, absolute: bool, tmp_path: Path) -> None:
    '''A parent given by an absolute path MUST be marked, unless the image would also find it by another name beside it.'''
    parent = tmp_path / 'parent.vhd'
    parent.write_bytes(b'P' * 2048 + _footer(2048, 2))
    image = _sparse(parent=parent.as_posix())
    header = image[512:1536]
    header[0x240:0x244] = b'W2ku'
    name = fallback.encode('utf-16-be')
    header[0x40:0x40 + len(name)] = name
    _set_vhd_checksum(header, 0x24)
    image[512:1536] = header
    child = tmp_path / 'child.vhd'
    child.write_bytes(image)
    rom = VHD(child)

    assert rom.secondary_paths == (parent,)
    assert rom.unmovable_paths == ({parent} if absolute else set())


def test_vhd_reads_adjacent_allocated_sectors_and_rejects_overlap(tmp_path: Path) -> None:
    image = _sparse()
    image[2560] = 0xc0
    path = tmp_path / 'contiguous.vhd'
    path.write_bytes(image)
    assert VHD(path)['disk'].read(1024) == b'C' * 512 + b'X' * 512
    struct.pack_into('>I', image, 1536, 2)
    overlap = tmp_path / 'overlap.vhd'
    overlap.write_bytes(image)
    with pytest.raises(ValueError, match='Invalid VHD block extent'):
        VHD(overlap)['disk'].read(1)


def test_vhd_parent_honors_excluded_container_formats(tmp_path: Path) -> None:
    child = tmp_path / 'disk.vhd'
    child.write_bytes(_sparse(parent='parent.vhd.gz'))
    parent = tmp_path / 'parent.vhd.gz'
    parent.write_bytes(gzip_compress(b'P' * 2048 + _footer(2048, 2), mtime=0))
    assert VHD(child)['disk'].read() == b'C' * 512 + b'P' * 1536
    with pytest.raises(BadHeader, match='Cannot find a VHD parent'):
        VHD(child, skip_container_formats={'gzip'})


@pytest.mark.parametrize('layout', ('fixed', 'dynamic', 'differencing'))
def test_vhd_libretro_id(tmp_path: Path, layout: str) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list `.vhd` in extension_to_file_type().'''
    parent = b'P' * 2048 + _footer(2048, 2)
    (tmp_path / 'parent.vhd').write_bytes(parent)
    data = parent if layout == 'fixed' else bytes(_sparse(parent='parent.vhd' if layout == 'differencing' else None))
    path = tmp_path / 'disk.vhd'
    path.write_bytes(data)
    rom = VHD(path)
    assert rom.info['disk_type'] == layout
    check_ids(rom, data)
