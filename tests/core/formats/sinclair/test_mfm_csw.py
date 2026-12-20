# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Sinclair ZX Spectrum HxC MFM and ZX80/ZX81 CSW formats.'''

from typing import TYPE_CHECKING

from frit.core.formats._helpers.mfm import MFM_HEADER_SIZE, MFM_HEADER_STRUCT, MFM_TRACK_ENTRY_STRUCT
from frit.core.formats.sinclair.zx_spectrum import MFM
from frit.core.rom.base import ROMFSFile, ROMFSImage
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.fallback import GenericMFM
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


def _trdos_mfm(payload: bytes) -> bytes:
    # TR-DOS 40-track single-sided disk: 16x256B sectors/track, track 0 sector 9 = disk info (0x16),
    # track 0 sector 1 = directory entry, track 1 sector 1 = file data.
    dir_entry = b'HELLO   B' + bytes((0, 0, len(payload), 0, 1, 0, 1))
    sec1 = dir_entry + bytes(0x100 - len(dir_entry))
    sec9 = bytearray(0x100)
    sec9[0xe1] = 1  # first free sector
    sec9[0xe2] = 1  # first free track
    sec9[0xe3] = 0x16  # 80T DS TR-DOS disk type
    sec9[0xe4] = 1  # file count
    sec9[0xe5:0xe7] = (2544).to_bytes(2, 'little')
    sec9[0xe7] = 0x10  # TR-DOS signature byte
    sec9[0xf5:0xfd] = b'TESTDISK'

    track0 = [(1, sec1)] + [(s, bytes(0x100)) for s in range(2, 9)] + [(9, bytes(sec9))] + [(s, bytes(0x100)) for s in range(10, 17)]
    track1 = [(1, payload.ljust(0x100, b'\0'))] + [(s, bytes(0x100)) for s in range(2, 17)]

    num_tracks = 80
    sides = 2
    table_offset = MFM_HEADER_SIZE
    header = MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', num_tracks, sides, 300, 250, 0x07, table_offset)
    data_offset = table_offset + num_tracks * sides * MFM_TRACK_ENTRY_STRUCT.size
    table = bytearray()
    blobs = bytearray()
    for cyl in range(num_tracks):
        for side in range(sides):
            if (cyl, side) == (0, 0):
                blob = _mfm_track(cyl, side, track0)
            elif (cyl, side) == (0, 1):
                blob = _mfm_track(cyl, side, track1)
            else:
                blob = b''
            table.extend(MFM_TRACK_ENTRY_STRUCT.pack(cyl, side, len(blob), data_offset + len(blobs)))
            blobs.extend(blob)
    return header + bytes(table) + bytes(blobs)


def test_zx_spectrum_mfm(tmp_path: Path) -> None:
    payload = b'HELLO SPECTRUM MFM!'
    data = _trdos_mfm(payload)
    path = tmp_path / 'disk.mfm'
    path.write_bytes(data)
    assert GenericMFM.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(MFM, FormatMatch.FULL_MATCH)]
    rom = MFM(path)
    check_ids(rom, data)
    assert rom.info['tracks'] == 80
    assert rom.info['sides'] == 2
    assert rom.info['rpm'] == 300
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    node = fs.children['HELLO.B']
    assert isinstance(node, ROMFSFile)
    assert node.read()[:len(payload)] == payload

    renamed = tmp_path / 'disk.dump'
    renamed.write_bytes(data)
    assert MFM.file_match(renamed) is FormatMatch.STRUCTURE_MATCH

    # Non-Spectrum MFM falls back to GenericMFM
    other = tmp_path / 'other.mfm'
    blob = _mfm_track(0, 0, [(1, bytes(0x200))])
    hdr = MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', 1, 1, 300, 250, 0x07, MFM_HEADER_SIZE)
    tbl = MFM_TRACK_ENTRY_STRUCT.pack(0, 0, len(blob), MFM_HEADER_SIZE + MFM_TRACK_ENTRY_STRUCT.size)
    other.write_bytes(hdr + tbl + blob)
    assert MFM.file_match(other) is FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(other) == [(GenericMFM, FormatMatch.FULL_MATCH)]
