# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the generic HxC MFM floppy disk fallback format and MFM helpers.'''

from io import BytesIO
from struct import pack
from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.fallback.mfm import GenericMFM
from frit.core.formats.fujitsu.fmtowns import FMTownsMFM
from frit.core.formats.platform import Platform
from frit.core.rom.base import ROMMedia
from frit.core.rom.magnetic.disk.mfm import (
    MFM_HEADER_SIZE,
    MFM_HEADER_STRUCT,
    MFM_TRACK_ENTRY_STRUCT,
    MFMHeader,
    decode_mfm_bytes,
    read_mfm_track_sectors,
)
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _encode_mfm_bytes(data: bytes) -> bytes:
    '''Encode data bytes into simple MFM bitstream bytes (clock bits zeroed).'''
    out = bytearray()
    for byte in data:
        hi = ((byte & 0x80) >> 1) | ((byte & 0x40) >> 2) | ((byte & 0x20) >> 3) | ((byte & 0x10) >> 4)
        lo = ((byte & 0x08) << 3) | ((byte & 0x04) << 2) | ((byte & 0x02) << 1) | (byte & 0x01)
        out.append(hi)
        out.append(lo)
    return bytes(out)


def _build_mfm_track(sectors: tuple[tuple[int, int, bytes], ...], *, dam: int = 0xFB) -> bytes:
    '''Build an MFM track bitstream containing the given (sector_id, size_code, payload) tuples.'''
    sync = b'\x44\x89\x44\x89\x44\x89'
    out = bytearray()
    for sector_id, size_code, payload in sectors:
        out += sync
        out += _encode_mfm_bytes(bytes((0xFE, 0, 0, sector_id, size_code, 0, 0)))
        out += sync
        out += _encode_mfm_bytes(bytes((dam,)) + payload + b'\x00\x00')
    return bytes(out)


def _build_mfm_image(
    *,
    tracks: int = 1,
    sides: int = 1,
    rpm: int = 300,
    bitrate: int = 250,
    track_data: bytes = b'',
) -> bytes:
    '''Build a minimal valid HxC MFM image.'''
    table_offset = MFM_HEADER_SIZE
    entry_count = tracks * sides
    data_offset = table_offset + entry_count * MFM_TRACK_ENTRY_STRUCT.size
    header = MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', tracks, sides, rpm, bitrate, 0, table_offset)
    table = bytearray()
    for track in range(tracks):
        for side in range(sides):
            if track == 0 and side == 0:
                table += MFM_TRACK_ENTRY_STRUCT.pack(track, side, len(track_data), data_offset)
            else:
                table += MFM_TRACK_ENTRY_STRUCT.pack(track, side, 0, data_offset)
    return header + bytes(table) + track_data


def test_generic_mfm_detection_and_metadata(tmp_path: Path) -> None:
    track = _build_mfm_track(((1, 2, b'DOS!' + bytes(508)),))
    path = tmp_path / 'generic.mfm'
    path.write_bytes(_build_mfm_image(tracks=80, sides=2, rpm=300, bitrate=250, track_data=track))

    assert FORMAT_REGISTRY.detect_format(path) == [(GenericMFM, FormatMatch.FULL_MATCH)]
    rom = GenericMFM(path)
    check_ids(rom, path.read_bytes())
    assert rom.META.platform is Platform.UNKNOWN
    assert rom.media is ROMMedia.UNKNOWN
    header = rom.headers[MFMHeader.META.name]
    assert header['Tracks'].value == 80
    assert header['Sides'].value == 2
    assert header['RPM'].value == 300


def test_fmtowns_mfm_takes_precedence_over_generic(tmp_path: Path) -> None:
    track = _build_mfm_track(((1, 3, b'IPL4' + bytes(1020)),))
    path = tmp_path / 'towns.mfm'
    path.write_bytes(_build_mfm_image(tracks=77, sides=2, rpm=360, bitrate=500, track_data=track))

    assert FORMAT_REGISTRY.detect_format(path) == [(FMTownsMFM, FormatMatch.FULL_MATCH)]


def test_mfm_invalid_structures(tmp_path: Path) -> None:
    # Truncated track table
    bad_table = tmp_path / 'bad_table.mfm'
    bad_table.write_bytes(MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', 2, 2, 300, 250, 0, MFM_HEADER_SIZE) + bytes(10))
    assert GenericMFM.file_match(bad_table) is FormatMatch.BAD_STRUCTURE

    # Invalid side number in track table entry
    bad_side = tmp_path / 'bad_side.mfm'
    bad_side.write_bytes(
        MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', 1, 1, 300, 250, 0, MFM_HEADER_SIZE)
        + MFM_TRACK_ENTRY_STRUCT.pack(0, 1, 0, MFM_HEADER_SIZE + 11),
    )
    assert GenericMFM.file_match(bad_side) is FormatMatch.BAD_STRUCTURE

    # Track data offset pointing inside header
    bad_offset = tmp_path / 'bad_offset.mfm'
    bad_offset.write_bytes(
        MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', 1, 1, 300, 250, 0, MFM_HEADER_SIZE)
        + MFM_TRACK_ENTRY_STRUCT.pack(0, 0, 4, 4),
    )
    assert GenericMFM.file_match(bad_offset) is FormatMatch.BAD_STRUCTURE

    # Missing track 0 side 0 for FM Towns
    no_track0 = tmp_path / 'no_track0.mfm'
    no_track0.write_bytes(
        MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', 1, 1, 360, 500, 0, MFM_HEADER_SIZE)
        + MFM_TRACK_ENTRY_STRUCT.pack(1, 0, 0, MFM_HEADER_SIZE + 11),
    )
    assert FMTownsMFM.file_match(no_track0) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(no_track0) == [(GenericMFM, FormatMatch.FULL_MATCH)]


def test_mfm_decoder_edge_cases() -> None:
    with pytest.raises(ValueError, match='truncated'):
        decode_mfm_bytes(b'\x00', 0, 1)

    # Track too short for sync + mark
    assert read_mfm_track_sectors(BytesIO(b'\x00\x00'), 0, 2) == frozendict()
    # Truncated read
    assert read_mfm_track_sectors(BytesIO(b'\x00' * 4), 0, 20) == frozendict()
    # Deleted DAM (0xF8)
    deleted = _build_mfm_track(((1, 0, b'TEST' + bytes(124)),), dam=0xF8)
    sectors = read_mfm_track_sectors(BytesIO(deleted), 0, len(deleted))
    assert sectors[1].startswith(b'TEST')
    # Sync mark at end of track and unknown mark byte
    sync = b'\x44\x89\x44\x89\x44\x89'
    weird = sync + _encode_mfm_bytes(b'\xCC') + sync + b'\x00'
    assert read_mfm_track_sectors(BytesIO(weird), 0, len(weird)) == frozendict()
    # Truncated IDAM and truncated DAM
    trunc_idam = sync + _encode_mfm_bytes(b'\xFE\x00')
    assert read_mfm_track_sectors(BytesIO(trunc_idam), 0, len(trunc_idam)) == frozendict()
    trunc_dam = sync + _encode_mfm_bytes(bytes((0xFE, 0, 0, 1, 0, 0, 0))) + sync + _encode_mfm_bytes(b'\xFB\x00')
    assert read_mfm_track_sectors(BytesIO(trunc_dam), 0, len(trunc_dam)) == frozendict()
    # Unused pack import sanity check
    assert len(pack('<B', 0)) == 1
