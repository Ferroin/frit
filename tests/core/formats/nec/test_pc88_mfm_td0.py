# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for NEC PC-8000 / PC-8800 HxC MFM and TeleDisk (TD0) formats.'''

from typing import TYPE_CHECKING
lazy from struct import pack

from frit.core.formats.nec.pc88 import PC88MFM, PC88TD0, PC88MFMHeader, PC88TD0Header
from frit.core.rom.base import ROMFSFile
from frit.core.rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFM_HEADER_STRUCT, MFM_TRACK_ENTRY_STRUCT
from frit.core.rom.magnetic.disk.td0 import td0_crc
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.fallback import GenericMFM, GenericTD0
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _mfm_encode(data: bytes) -> bytes:
    out = bytearray()
    for byte in data:
        hi = byte >> 4
        lo = byte & 0x0f
        out.append(((hi & 8) << 3) | ((hi & 4) << 2) | ((hi & 2) << 1) | (hi & 1))
        out.append(((lo & 8) << 3) | ((lo & 4) << 2) | ((lo & 2) << 1) | (lo & 1))
    return bytes(out)


def _mfm_track(cyl: int, head: int, sectors: list[tuple[int, bytes]]) -> bytes:
    sync = b'\x44\x89\x44\x89\x44\x89'
    out = bytearray()
    for sec_id, payload in sectors:
        size_code = (len(payload) >> 7).bit_length() - 1
        out.extend(sync)
        out.extend(_mfm_encode(bytes((0xfe, cyl, head, sec_id, size_code, 0, 0))))
        out.extend(sync)
        out.extend(_mfm_encode(bytes((0xfb,)) + payload + b'\x00\x00'))
    return bytes(out)


def _n88_2d_tracks(file_payload: bytes) -> dict[tuple[int, int], list[tuple[int, bytes]]]:
    # 2D disk: 40 cylinders, 2 sides, 16x256B sectors/track; dir on logical track 37 (cyl 18, side 1).
    fat = bytearray(b'\xff' * 0x100)
    fat[0x4a] = 0xfe  # dir track cluster 74
    fat[0x4b] = 0xfe  # dir track cluster 75
    fat[0x00] = 0xc1  # cluster 0: 1 sector used
    entry = b'HELLO TXT' + bytes((0x80, 0)) + bytes(5)
    dir_sec1 = entry + b'\xff' + bytes(0x100 - len(entry) - 1)
    dir_sectors = [(1, dir_sec1)] + [(s, bytes(0x100)) for s in range(2, 14)] + [(s, bytes(fat)) for s in (14, 15, 16)]
    data_sectors = [(1, file_payload.ljust(0x100, b'\0'))] + [(s, bytes(0x100)) for s in range(2, 17)]
    return {(0, 0): data_sectors, (18, 1): dir_sectors}


def _mfm_image(num_tracks: int, sides: int, track_map: dict[tuple[int, int], list[tuple[int, bytes]]]) -> bytes:
    table_offset = MFM_HEADER_SIZE
    header = MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', num_tracks, sides, 300, 250, 0x07, table_offset)
    data_offset = table_offset + num_tracks * sides * MFM_TRACK_ENTRY_STRUCT.size
    table = bytearray()
    blobs = bytearray()
    for cyl in range(num_tracks):
        for side in range(sides):
            secs = track_map.get((cyl, side))
            blob = _mfm_track(cyl, side, secs) if secs is not None else b''
            table.extend(MFM_TRACK_ENTRY_STRUCT.pack(cyl, side, len(blob), data_offset + len(blobs)))
            blobs.extend(blob)
    return header + bytes(table) + bytes(blobs)


def test_pc88_mfm(tmp_path: Path) -> None:
    data = _mfm_image(40, 2, _n88_2d_tracks(b'HELLO PC88 MFM'))
    path = tmp_path / 'disk.mfm'
    path.write_bytes(data)
    assert GenericMFM.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(PC88MFM, FormatMatch.FULL_MATCH)]
    rom = PC88MFM(path)
    check_ids(rom, data)
    header = rom.headers[PC88MFMHeader.META.name]
    assert header['Tracks'].value == 40
    assert header['Sides'].value == 2
    assert rom.filesystem is not None
    assert rom.info['filesystem'] == 'N88-BASIC'
    assert rom.info['files'] == ('HELLO.TXT',)
    assert rom['fs0'] is rom.filesystem
    node = rom.filesystem.children['HELLO.TXT']
    assert isinstance(node, ROMFSFile)
    assert node.read().startswith(b'HELLO PC88 MFM')

    renamed = tmp_path / 'disk.dump'
    renamed.write_bytes(data)
    assert PC88MFM.file_match(renamed) is FormatMatch.STRUCTURE_MATCH

    other = tmp_path / 'other.mfm'
    other.write_bytes(_mfm_image(40, 2, {(0, 0): [(1, bytes(0x200))]}))
    assert PC88MFM.file_match(other) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(other) == [(GenericMFM, FormatMatch.FULL_MATCH)]


def _td0_image(track_map: dict[tuple[int, int], list[tuple[int, bytes]]], *, sig: bytes = b'TD', sides: int = 2) -> bytes:
    body = pack('<2sBBBBBBBB', sig, 0, 0, 21, 0, 3, 0, 0, sides)
    out = bytearray(body + pack('<H', td0_crc(body)))
    if sig == b'td':
        out.extend(b'\x01\x02\x03')
        return bytes(out)
    for (cyl, head), sectors in sorted(track_map.items()):
        out.extend(bytes((len(sectors), cyl, head, 0)))
        for sec_id, sec_data in sectors:
            size_code = (len(sec_data) >> 7).bit_length() - 1
            out.extend(bytes((cyl, head, sec_id, size_code, 0, 0)))
            block = b'\x00' + sec_data
            out.extend(pack('<H', len(block)) + block)
    out.append(0xff)
    return bytes(out)


def test_pc88_td0(tmp_path: Path) -> None:
    data = _td0_image(_n88_2d_tracks(b'HELLO PC88 TD0'))
    path = tmp_path / 'disk.td0'
    path.write_bytes(data)
    assert GenericTD0.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(PC88TD0, FormatMatch.FULL_MATCH)]
    rom = PC88TD0(path)
    check_ids(rom, data)
    header = rom.headers[PC88TD0Header.META.name]
    assert header['Version'].value == '2.1'
    assert header['Sides'].value == 2
    assert rom.filesystem is not None
    assert rom.info['filesystem'] == 'N88-BASIC'
    assert rom.info['files'] == ('HELLO.TXT',)
    assert rom['fs0'] is rom.filesystem
    node = rom.filesystem.children['HELLO.TXT']
    assert isinstance(node, ROMFSFile)
    assert node.read().startswith(b'HELLO PC88 TD0')

    renamed = tmp_path / 'disk.dump'
    renamed.write_bytes(data)
    assert PC88TD0.file_match(renamed) is FormatMatch.STRUCTURE_MATCH

    other = tmp_path / 'other.td0'
    other.write_bytes(_td0_image({(0, 0): [(1, bytes(0x200))]}))
    assert PC88TD0.file_match(other) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(other) == [(GenericTD0, FormatMatch.FULL_MATCH)]

    adv = tmp_path / 'adv.td0'
    adv.write_bytes(_td0_image({}, sig=b'td'))
    assert PC88TD0.file_match(adv) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(adv) == [(GenericTD0, FormatMatch.FULL_MATCH)]
