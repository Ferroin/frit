# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari ST, STE, TT, and Falcon ROMs and disk images.'''

import re
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import zlib

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMFile, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader
from ...types.format import PRIORITY_HEURISTIC
lazy from ...file.tempfile import SpooledCompressedTempFile
lazy from ...rom.fs.fat import FATImage
lazy from ...rom.magnetic.disk.mfm import read_mfm_track_sectors
lazy from ...util import file_size, new_output, stream_lock

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, BinaryIO, Final, Self

    from ...rom.base import ROM
    from ...types.file import ROBinary, WRBinary
    from ...types.info import InfoDict

# Shared CAPS / SPS container parser for IPF and CTRaw floppy disk images.

#: 12-byte CAPS signature record including its fixed CRC-32 (0x1CD573BA).
CAPS_MAGIC_RECORD: Final = b'CAPS\x00\x00\x00\x0c\x1c\xd5\x73\xba'

#: Header of every CAPS record: 4-byte ASCII ID, big-endian length, big-endian CRC-32.
CAPS_RECORD_HEADER_SIZE: Final = 12
CAPS_RECORD_HEADER_STRUCT: Final = struct.Struct('>4sII')

#: Expected size of an INFO record.
CAPS_INFO_RECORD_SIZE: Final = 96
CAPS_INFO_BODY_STRUCT: Final = struct.Struct('>12I4I5I')

#: Minimum size of a DATA record header (12-byte record header + 16-byte DATA fields).
CAPS_DATA_RECORD_SIZE: Final = 28
CAPS_DATA_BODY_STRUCT: Final = struct.Struct('>IIII')

#: Platform ID for Atari ST in CAPS INFO records.
CAPS_PLATFORM_ATARI_ST: Final = 2

#: Encoder type names in CAPS INFO records.
CAPS_ENCODERS: Final = frozendict({
    1: 'CAPS',
    2: 'SPS',
})


@dataclass(kw_only=True, frozen=True, slots=True)
class CAPSInfo:
    '''Parsed metadata from a CAPS container's records.'''
    media_type: int
    encoder_type: int
    encoder_revision: int
    release: int
    revision: int
    min_cylinder: int
    max_cylinder: int
    min_head: int
    max_head: int
    platforms: tuple[int, ...]
    disk_number: int
    image_count: int
    track_count: int
    data_count: int


def caps_record_crc(record: bytes) -> int:
    '''Compute the CAPS record CRC-32 with bytes 8..11 zeroed.'''
    return zlib.crc32(record[:8] + b'\x00\x00\x00\x00' + record[12:]) & 0xffff_ffff


def parse_caps_container(source: ROBinary) -> CAPSInfo:
    '''Validate and parse a CAPS container stream (IPF or CTRaw).

       Verifies the leading CAPS record, every record header length and CRC-32,
       every DATA record's extra payload CRC-32, and the INFO record.'''
    with stream_lock(source):
        total = file_size(source)
        if total < CAPS_RECORD_HEADER_SIZE:
            raise ValueError('Truncated CAPS container')
        source.seek(0)
        first = source.read(CAPS_RECORD_HEADER_SIZE)
        if first != CAPS_MAGIC_RECORD:
            raise ValueError('Invalid CAPS signature record')

        pos = CAPS_RECORD_HEADER_SIZE
        info_fields: tuple[int, ...] | None = None
        image_count = 0
        track_count = 0
        data_count = 0

        while pos < total:
            if pos + CAPS_RECORD_HEADER_SIZE > total:
                raise ValueError('Truncated CAPS record header')
            source.seek(pos)
            rhdr = source.read(CAPS_RECORD_HEADER_SIZE)
            rec_id, rec_len, rec_crc = CAPS_RECORD_HEADER_STRUCT.unpack(rhdr)
            if rec_len < CAPS_RECORD_HEADER_SIZE or pos + rec_len > total:
                raise ValueError(f'Invalid CAPS record length {rec_len}')
            source.seek(pos)
            rec_bytes = source.read(rec_len)
            if caps_record_crc(rec_bytes) != rec_crc:
                raise ValueError(f'CAPS record CRC mismatch for {rec_id!r}')
            pos += rec_len

            if rec_id == b'INFO':
                if rec_len != CAPS_INFO_RECORD_SIZE:
                    raise ValueError(f'Invalid CAPS INFO record size {rec_len}')
                info_fields = CAPS_INFO_BODY_STRUCT.unpack_from(rec_bytes, CAPS_RECORD_HEADER_SIZE)
            elif rec_id == b'IMGE':
                image_count += 1
            elif rec_id == b'TRCK':
                track_count += 1
            elif rec_id == b'DATA':
                if rec_len < CAPS_DATA_RECORD_SIZE:
                    raise ValueError(f'Invalid CAPS DATA record size {rec_len}')
                extra_size, _bit_size, data_crc, _data_key = CAPS_DATA_BODY_STRUCT.unpack_from(rec_bytes, CAPS_RECORD_HEADER_SIZE)
                if pos + extra_size > total:
                    raise ValueError('Truncated CAPS DATA payload')
                if extra_size > 0:
                    payload = source.read(extra_size)
                    if (zlib.crc32(payload) & 0xffff_ffff) != data_crc:
                        raise ValueError('CAPS DATA payload CRC mismatch')
                    pos += extra_size
                data_count += 1

    if info_fields is None:
        raise ValueError('CAPS container is missing an INFO record')
    media_type, encoder_type, encoder_rev, release, revision, _origin = info_fields[0:6]
    min_cyl, max_cyl, min_head, max_head, _cdate, _ctime = info_fields[6:12]
    platforms = tuple(p for p in info_fields[12:16] if p != 0)
    disk_number = info_fields[16]
    if media_type != 1 or min_cyl > max_cyl or min_head > max_head:
        raise ValueError('Invalid CAPS INFO geometry or media type')
    return CAPSInfo(
        media_type=media_type,
        encoder_type=encoder_type,
        encoder_revision=encoder_rev,
        release=release,
        revision=revision,
        min_cylinder=min_cyl,
        max_cylinder=max_cyl,
        min_head=min_head,
        max_head=max_head,
        platforms=platforms,
        disk_number=disk_number,
        image_count=image_count,
        track_count=track_count,
        data_count=data_count,
    )

# Codecs and disk parsers for Atari ST floppy and hard disk images.

ST_SECTOR_SIZE: Final = 0x200

MSA_HEADER_SIZE: Final = 10
MSA_HEADER_STRUCT: Final = struct.Struct('>HHHHH')
MSA_MAGIC: Final = 0x0e0f
MSA_RLE_MARKER: Final = 0xe5
MSA_MAX_SPT: Final = 56
MSA_MAX_TRACK: Final = 99

DIM_HEADER_SIZE: Final = 32
DIM_HEADER_STRUCT: Final = struct.Struct('>HBBBHHHHB9H')
DIM_MAGIC: Final = 0x4242
DIM_MAX_SPT: Final = 23
DIM_MAX_TRACK: Final = 99

STX_HEADER_SIZE: Final = 16
STX_HEADER_STRUCT: Final = struct.Struct('<4sHHHBB I')
STX_TRACK_HEADER_SIZE: Final = 16
STX_TRACK_HEADER_STRUCT: Final = struct.Struct('<IIHHHBB')
STX_SECTOR_BLOCK_SIZE: Final = 16
STX_SECTOR_BLOCK_STRUCT: Final = struct.Struct('<IHHBBBBHBB')
STX_MAGIC: Final = b'RSY\x00'
STX_VERSION: Final = 3
STX_TRACK_FLAG_SECTORS: Final = 0x01
STX_SECTOR_FLAG_RNF: Final = 0x10

AHDI_PART_STRUCT: Final = struct.Struct('>B3sII')
MBR_PART_STRUCT: Final = struct.Struct('<B3sB3sII')
AHDI_PARTITION_IDS: Final = frozenset({
    b'GEM', b'BGM', b'XGM', b'RAW', b'F32', b'LNX', b'MIX', b'SWP', b'U' b'NX',
})
_MBR_ATARI_FAT_TYPES: Final = frozenset({0x01, 0x04, 0x06, 0x0b, 0x0c, 0x0e})

# Standard Atari ST raw .st image sizes mapped to (sides, sectors_per_track).
_STANDARD_ST_GEOMETRIES: Final = frozendict({
    80 * 1 * 9 * ST_SECTOR_SIZE: (1, 9),
    80 * 1 * 10 * ST_SECTOR_SIZE: (1, 10),
    80 * 2 * 9 * ST_SECTOR_SIZE: (2, 9),
    80 * 2 * 10 * ST_SECTOR_SIZE: (2, 10),
    80 * 2 * 11 * ST_SECTOR_SIZE: (2, 11),
    80 * 2 * 18 * ST_SECTOR_SIZE: (2, 18),
    80 * 2 * 20 * ST_SECTOR_SIZE: (2, 20),
    80 * 2 * 36 * ST_SECTOR_SIZE: (2, 36),
})


def _decompress_msa_track(compressed: bytes, expected_len: int) -> bytes:
    '''Decompress a single MSA 0xE5-RLE track block to *expected_len* bytes.'''
    out = bytearray()
    pos = 0
    length = len(compressed)
    while pos < length:
        byte = compressed[pos]
        pos += 1
        if byte == MSA_RLE_MARKER:
            if pos + 3 > length:
                raise ValueError('Truncated MSA RLE run')
            val = compressed[pos]
            count = (compressed[pos + 1] << 8) | compressed[pos + 2]
            pos += 3
            if count == 0 or len(out) + count > expected_len:
                raise ValueError('Invalid MSA RLE run length')
            out.extend(bytes((val,)) * count)
        else:
            out.append(byte)
    if len(out) != expected_len:
        raise ValueError(f'MSA track expanded to {len(out)} bytes, expected {expected_len}')
    return bytes(out)


def _compress_msa_track(track: bytes) -> bytes:
    '''Compress a single raw track with MSA 0xE5 RLE, or return *track* if not smaller.'''
    out = bytearray()
    pos = 0
    length = len(track)
    while pos < length:
        val = track[pos]
        run = 1
        while pos + run < length and track[pos + run] == val and run < 0xffff:
            run += 1
        if val == MSA_RLE_MARKER or run >= 4:
            out.append(MSA_RLE_MARKER)
            out.append(val)
            out.extend(run.to_bytes(2, 'big'))
        else:
            out.extend(track[pos:pos + run])
        pos += run
    return bytes(out) if len(out) < length else track


def decode_msa(source: ROBinary, output: BinaryIO | WRBinary | None = None) -> tuple[int, int, int, int]:
    '''Validate and optionally decompress an MSA image into *output*.

       Returns `(sectors_per_track, sides, start_track, end_track)`.'''
    with stream_lock(source):
        source.seek(0)
        hdr = source.read(MSA_HEADER_SIZE)
        if len(hdr) < MSA_HEADER_SIZE:
            raise ValueError('Truncated MSA header')
        magic, spt, sides_raw, start_track, end_track = MSA_HEADER_STRUCT.unpack(hdr)
        if magic != MSA_MAGIC:
            raise ValueError('Invalid MSA signature')
        if not (1 <= spt <= MSA_MAX_SPT) or sides_raw not in (0, 1):
            raise ValueError('Invalid MSA geometry')
        if start_track > end_track or end_track > MSA_MAX_TRACK:
            raise ValueError('Invalid MSA track range')
        sides = sides_raw + 1
        track_size = spt * ST_SECTOR_SIZE
        total_tracks = (end_track - start_track + 1) * sides
        for _ in range(total_tracks):
            len_bytes = source.read(2)
            if len(len_bytes) < 2:
                raise ValueError('Truncated MSA track length')
            data_len = (len_bytes[0] << 8) | len_bytes[1]
            if data_len == 0 or data_len > track_size:
                raise ValueError(f'Invalid MSA track block length {data_len}')
            block = source.read(data_len)
            if len(block) < data_len:
                raise ValueError('Truncated MSA track data')
            raw = block if data_len == track_size else _decompress_msa_track(block, track_size)
            if output is not None:
                output.write(raw)
    return spt, sides, start_track, end_track


def infer_st_geometry(source: ROBinary, size: int) -> tuple[int, int, int]:
    '''Infer `(sectors_per_track, sides, tracks)` for a raw .st disk image.'''
    if size < ST_SECTOR_SIZE or size % ST_SECTOR_SIZE != 0:
        raise ValueError('ST image size must be a positive multiple of 512 bytes')
    with stream_lock(source):
        source.seek(0)
        boot = source.read(ST_SECTOR_SIZE)
    bps = int.from_bytes(boot[0x0b:0x0d], 'little')
    spt = int.from_bytes(boot[0x18:0x1a], 'little')
    sides = int.from_bytes(boot[0x1a:0x1c], 'little')
    if bps == ST_SECTOR_SIZE and 1 <= spt <= MSA_MAX_SPT and sides in (1, 2):
        track_bytes = spt * sides * ST_SECTOR_SIZE
        if size % track_bytes == 0 and 1 <= size // track_bytes <= MSA_MAX_TRACK + 1:
            return spt, sides, size // track_bytes
    std = _STANDARD_ST_GEOMETRIES.get(size)
    if std is not None:
        sides, spt = std
        return spt, sides, size // (spt * sides * ST_SECTOR_SIZE)
    raise ValueError(f'Cannot determine floppy geometry for {size}-byte ST image')


def encode_st_to_msa(source: ROBinary, size: int, output: BinaryIO | WRBinary) -> None:
    '''Encode a raw .st disk image stream into an MSA image in *output*.'''
    spt, sides, tracks = infer_st_geometry(source, size)
    track_size = spt * ST_SECTOR_SIZE
    output.write(MSA_HEADER_STRUCT.pack(MSA_MAGIC, spt, sides - 1, 0, tracks - 1))
    with stream_lock(source):
        source.seek(0)
        for _ in range(tracks * sides):
            raw = source.read(track_size)
            encoded = _compress_msa_track(raw)
            output.write(len(encoded).to_bytes(2, 'big'))
            output.write(encoded)


def _fat_cluster_used(fat: bytes, cluster: int, fat16: bool) -> bool:
    '''Return True if *cluster* is marked used in the second FAT of a DIM image.'''
    if fat16:
        pos = cluster * 2
        entry = int.from_bytes(fat[pos:pos + 2], 'little')
        return entry not in (0x0000, 0x0001) and not (0xfff0 <= entry <= 0xfff7)
    pos = (cluster * 3) // 2
    word = int.from_bytes(fat[pos:pos + 2], 'little')
    entry = (word & 0x0fff) if (cluster % 2 == 0) else (word >> 4)
    return entry not in (0x000, 0x001) and not (0xff0 <= entry <= 0xff7)


def decode_dim(source: ROBinary, size: int, output: BinaryIO | WRBinary | None = None) -> tuple[int, int, int, int, bool]:
    '''Validate and optionally expand a FastCopy Pro DIM image into *output*.

       Returns `(sectors_per_track, sides, start_track, end_track, used_only)`.'''
    if size < DIM_HEADER_SIZE:
        raise ValueError('Truncated DIM header')
    with stream_lock(source):
        source.seek(0)
        hdr = source.read(DIM_HEADER_SIZE)
        (
            magic, disk_conf, used_only_flag, reserved, sides_raw, spt, start_track, end_track, density,
            recsiz, clsiz, _clsizb, _rdlen, fsiz, fatrec, datrec, numcl, bflags,
        ) = DIM_HEADER_STRUCT.unpack(hdr)
        if magic != DIM_MAGIC or disk_conf not in (0, 1) or used_only_flag not in (0, 1) or reserved != 0 or density not in (0, 1):
            raise ValueError('Invalid DIM header flags or signature')
        if sides_raw not in (0, 1) or not (1 <= spt <= DIM_MAX_SPT) or start_track > end_track or end_track > DIM_MAX_TRACK:
            raise ValueError('Invalid DIM geometry or track range')
        sides = sides_raw + 1
        total_sectors = (end_track - start_track + 1) * sides * spt
        used_only = disk_conf == 1 and used_only_flag == 1
        if not used_only:
            expected_payload = total_sectors * ST_SECTOR_SIZE
            if size != DIM_HEADER_SIZE + expected_payload:
                raise ValueError(f'DIM payload size mismatch: expected {expected_payload} bytes, got {size - DIM_HEADER_SIZE}')
            if output is not None:
                output.write(source.read(expected_payload))
            return spt, sides, start_track, end_track, False

        fat16 = bool(bflags & 1)
        fat_bytes = fsiz * ST_SECTOR_SIZE
        fat_entries = (fat_bytes // 2) if fat16 else ((fat_bytes * 2) // 3)
        if (
            start_track != 0
            or recsiz != ST_SECTOR_SIZE
            or clsiz == 0
            or fsiz == 0
            or datrec == 0
            or fatrec + fsiz > datrec
            or datrec + numcl * clsiz > total_sectors
            or numcl + 2 > fat_entries
        ):
            raise ValueError('Invalid DIM BPB for used-sectors-only image')
        header_area_bytes = datrec * ST_SECTOR_SIZE
        header_area = source.read(header_area_bytes)
        if len(header_area) < header_area_bytes:
            raise ValueError('Truncated DIM header/FAT area')
        fat2 = header_area[fatrec * ST_SECTOR_SIZE:(fatrec + fsiz) * ST_SECTOR_SIZE]
        cluster_bytes = clsiz * ST_SECTOR_SIZE
        expanded = bytearray(total_sectors * ST_SECTOR_SIZE) if output is not None else None
        if expanded is not None:
            expanded[:header_area_bytes] = header_area
        for cluster in range(2, numcl + 2):
            if not _fat_cluster_used(fat2, cluster, fat16):
                continue
            chunk = source.read(cluster_bytes)
            if len(chunk) < cluster_bytes:
                raise ValueError('Truncated DIM used cluster data')
            if expanded is not None:
                off = (datrec + (cluster - 2) * clsiz) * ST_SECTOR_SIZE
                expanded[off:off + cluster_bytes] = chunk
        if output is not None and expanded is not None:
            output.write(bytes(expanded))
    return spt, sides, start_track, end_track, True


def validate_stx(source: ROBinary, size: int) -> tuple[int, int, bool]:
    '''Validate a Pasti STX header and all track blocks.

       Returns `(track_count, side_count, has_fuzzy_bits)`.'''
    if size < STX_HEADER_SIZE:
        raise ValueError('Truncated STX header')
    with stream_lock(source):
        source.seek(0)
        hdr = source.read(STX_HEADER_SIZE)
        magic, version, _tool, _res1, tracks_count, revision, _res2 = STX_HEADER_STRUCT.unpack(hdr)
        if magic != STX_MAGIC or version != STX_VERSION or revision not in (0, 2) or tracks_count == 0:
            raise ValueError('Invalid STX header')
        pos = STX_HEADER_SIZE
        sides: set[int] = set()
        has_fuzzy = False
        for _ in range(tracks_count):
            if pos + STX_TRACK_HEADER_SIZE > size:
                raise ValueError('Truncated STX track header')
            source.seek(pos)
            thdr = source.read(STX_TRACK_HEADER_SIZE)
            block_size, fuzzy_size, sectors_count, flags, _mfm_size, track_num, _rec_type = STX_TRACK_HEADER_STRUCT.unpack(thdr)
            if block_size < STX_TRACK_HEADER_SIZE or pos + block_size > size:
                raise ValueError('Invalid STX track block size')
            payload_size = block_size - STX_TRACK_HEADER_SIZE
            required_payload = (
                sectors_count * STX_SECTOR_BLOCK_SIZE
                if (flags & STX_TRACK_FLAG_SECTORS)
                else sectors_count * ST_SECTOR_SIZE
            ) + fuzzy_size
            if required_payload > payload_size:
                raise ValueError('STX track block payload too small for track data')
            sides.add((track_num >> 7) & 1)
            if fuzzy_size > 0:
                has_fuzzy = True
            pos += block_size
    return tracks_count, len(sides), has_fuzzy


def extract_stx_sectors(source: ROBinary, output: BinaryIO | WRBinary) -> bool:
    '''Reconstruct linear 512-byte sectors from an STX image into *output*.

       Returns True if a consistent linear sector image starting at track 0 was extracted.'''
    with stream_lock(source):
        source.seek(0)
        hdr = source.read(STX_HEADER_SIZE)
        _magic, _version, _tool, _res1, tracks_count, _revision, _res2 = STX_HEADER_STRUCT.unpack(hdr)
        pos = STX_HEADER_SIZE
        tracks: dict[tuple[int, int], dict[int, bytes]] = {}
        for _ in range(tracks_count):
            source.seek(pos)
            thdr = source.read(STX_TRACK_HEADER_SIZE)
            block_size, fuzzy_size, sectors_count, flags, _mfm_size, track_num, _rec_type = STX_TRACK_HEADER_STRUCT.unpack(thdr)
            cyl = track_num & 0x7f
            side = (track_num >> 7) & 1
            sec_map: dict[int, bytes] = {}
            data_base = pos + STX_TRACK_HEADER_SIZE
            if flags & STX_TRACK_FLAG_SECTORS:
                sec_raw = source.read(sectors_count * STX_SECTOR_BLOCK_SIZE)
                track_data_start = data_base + sectors_count * STX_SECTOR_BLOCK_SIZE + fuzzy_size
                block_end = pos + block_size
                for idx in range(sectors_count):
                    d_off, _bpos, _rtime, _id_t, _id_h, id_s, id_sz, _crc, fdc_st, _res = (
                        STX_SECTOR_BLOCK_STRUCT.unpack_from(sec_raw, idx * STX_SECTOR_BLOCK_SIZE)
                    )
                    if (fdc_st & STX_SECTOR_FLAG_RNF) or id_sz != 2:
                        continue
                    abs_off = track_data_start + d_off
                    if abs_off + ST_SECTOR_SIZE <= block_end and id_s not in sec_map:
                        source.seek(abs_off)
                        sec_map[id_s] = source.read(ST_SECTOR_SIZE)
            else:
                avail_sectors = min(sectors_count, max(0, block_size - STX_TRACK_HEADER_SIZE) // ST_SECTOR_SIZE)
                for sec_id in range(1, avail_sectors + 1):
                    sec_data = source.read(ST_SECTOR_SIZE)
                    if len(sec_data) == ST_SECTOR_SIZE:
                        sec_map[sec_id] = sec_data
            if sec_map:
                tracks[(cyl, side)] = sec_map
            pos += block_size
    if (0, 0) not in tracks or 1 not in tracks[(0, 0)]:
        return False
    boot = tracks[(0, 0)][1]
    spt = int.from_bytes(boot[0x18:0x1a], 'little')
    sides = int.from_bytes(boot[0x1a:0x1c], 'little')
    if not (1 <= spt <= MSA_MAX_SPT) or sides not in (1, 2):
        return False
    max_cyl = max(cyl for cyl, _ in tracks)
    zero_sec = bytes(ST_SECTOR_SIZE)
    for cyl in range(max_cyl + 1):
        for side in range(sides):
            sec_map = tracks.get((cyl, side), {})
            for sec_id in range(1, spt + 1):
                output.write(sec_map.get(sec_id, zero_sec))
    return True


def byteswap_words(data: bytes) -> bytes:
    '''Swap adjacent bytes in every 16-bit word of *data*.'''
    out = bytearray(len(data))
    out[0::2] = data[1::2]
    out[1::2] = data[0::2]
    return bytes(out)


def _has_st_root_checksum(sector: bytes) -> bool:
    '''Return True if the 512-byte sector has the Atari ST 0x1234 big-endian word sum.'''
    return (sum(int.from_bytes(sector[i:i + 2], 'big') for i in range(0, ST_SECTOR_SIZE, 2)) & 0xffff) == _ST_BOOT_CHECKSUM


def _parse_ahdi_entries(root: bytes, offset: int, count: int, total_sectors: int) -> list[tuple[str, int, int]]:
    '''Parse *count* 12-byte AHDI/ICD partition entries starting at *offset*.'''
    parts: list[tuple[str, int, int]] = []
    for idx in range(count):
        flag, pid, start, length = AHDI_PART_STRUCT.unpack_from(root, offset + idx * 12)
        if not (flag & 1):
            continue
        if pid not in AHDI_PARTITION_IDS or start == 0 or length == 0 or start + length > total_sectors:
            return []
        parts.append((pid.decode('ascii'), start * ST_SECTOR_SIZE, length * ST_SECTOR_SIZE))
    return parts


def parse_st_hdd_partitions(root: bytes, image_size: int) -> tuple[str, bool, tuple[tuple[str, int, int], ...]]:
    '''Parse an Atari ST AHDI, ICD, or DOS MBR partition table from a 512-byte root sector.

       Returns `(scheme, byte_swapped, partitions)` where each partition is `(kind, byte_offset, byte_size)`.
       Raises ValueError if no valid partition table is found.'''
    if len(root) < ST_SECTOR_SIZE or image_size < ST_SECTOR_SIZE * 2 or image_size % ST_SECTOR_SIZE != 0:
        raise ValueError('Invalid Atari ST hard disk image size')
    total_sectors = image_size // ST_SECTOR_SIZE

    for swapped, sector in ((False, root), (True, byteswap_words(root))):
        hd_size = int.from_bytes(sector[0x1c2:0x1c6], 'big')
        if 1 <= hd_size <= total_sectors:
            primary = _parse_ahdi_entries(sector, 0x1c6, 4, total_sectors)
            if primary:
                icd = _parse_ahdi_entries(sector, 0x156, 8, total_sectors)
                scheme = 'ICD' if icd else 'AHDI'
                return scheme, swapped, tuple(primary + icd)
        if sector[0x1fe:0x200] == b'\x55\xaa':
            mbr_parts: list[tuple[str, int, int]] = []
            has_fat_type = False
            valid = True
            for idx in range(4):
                status, _chs0, ptype, _chs1, lba_start, lba_count = MBR_PART_STRUCT.unpack_from(sector, 0x1be + idx * 16)
                if status not in (0x00, 0x80):
                    valid = False
                    break
                if ptype == 0:
                    continue
                if lba_start == 0 or lba_count == 0 or lba_start + lba_count > total_sectors:
                    valid = False
                    break
                if ptype in _MBR_ATARI_FAT_TYPES:
                    has_fat_type = True
                mbr_parts.append((f'MBR-0x{ptype:02x}', lba_start * ST_SECTOR_SIZE, lba_count * ST_SECTOR_SIZE))
            has_atari_mbr = _has_st_root_checksum(sector) or (sector[0] == 0x60 and has_fat_type)
            if valid and mbr_parts and has_atari_mbr:
                return 'MBR', swapped, tuple(mbr_parts)
    raise ValueError('No valid AHDI, ICD, or MBR partition table found')


PLATFORM: Final = Platform.ATARI_ST

_CART_MIN_SIZE: Final = 40
_CART_MAX_SIZE: Final = 0x20000
_CART_STC_HEADER_SIZE: Final = 4
_CART_STC_SIZE: Final = _CART_MAX_SIZE + _CART_STC_HEADER_SIZE

_STC_DUMMY_HEADER_REGEX: Final = re.compile(rb'.{4}', re.DOTALL)

_TOS_MIN_SIZE: Final = 0x4000
_TOS_FC_MAX_SIZE: Final = 224 * 1024
_TOS_MAX_SIZE: Final = 1024 * 1024
_TOS_HEADER_REGEX: Final = re.compile(rb'\x60.{7}\x00[\xe0\xfc]\x00\x00.{36}', re.DOTALL)
_TOS_BASE_FC: Final = 0x00fc_0000

_GEMDOS_HEADER_SIZE: Final = 28
_GEMDOS_HEADER_REGEX: Final = re.compile(rb'\x60\x1a.{26}', re.DOTALL)
_JAGR_MAGIC: Final = b'JAGR'

_ST_MIN_SIZE: Final = ST_SECTOR_SIZE * 9
_ST_MAX_SIZE: Final = 4 * 1024 * 1024
_ST_BOOT_CHECKSUM: Final = 0x1234

_MSA_HEADER_REGEX: Final = re.compile(rb'\x0e\x0f.{8}', re.DOTALL)
_DIM_HEADER_REGEX: Final = re.compile(rb'BB.{30}', re.DOTALL)
_STX_HEADER_REGEX: Final = re.compile(rb'RSY\x00.{12}', re.DOTALL)

_STX_TOOLS: Final = frozendict({
    0x01: 'Atari Tool',
    0xcc: 'Discovery Cartridge',
})

_MFM_ATARI_ST_INTERFACES: Final = frozenset({0x02, 0x03})
_CAPS_HEADER_REGEX: Final = re.compile(re.escape(CAPS_MAGIC_RECORD), re.DOTALL)
_HDD_ROOT_REGEX: Final = re.compile(rb'.{512}', re.DOTALL)

_TOS_COUNTRIES: Final = frozendict({
    0: 'USA',
    1: 'Germany',
    2: 'France',
    3: 'United Kingdom',
    4: 'Spain',
    5: 'Italy',
    6: 'Sweden',
    7: 'Switzerland (French)',
    8: 'Switzerland (German)',
    9: 'Turkey',
    10: 'Finland',
    11: 'Norway',
    12: 'Denmark',
    13: 'Saudi Arabia',
    14: 'Netherlands',
    15: 'Czech Republic',
    16: 'Hungary',
    127: 'All',
})

_CART_MAGIC_APP: Final = 0xabcdef42
_CART_MAGIC_DIAG: Final = 0xfa52235f

_CART_HEADER_REGEX: Final = re.compile(rb'''
(?:\xab\xcd\xef\x42|\xfa\x52\x23\x5f)  # Application or diagnostic cartridge magic
''', re.VERBOSE | re.DOTALL)


def _parse_cart_type(header: BaseHeader) -> str:
    '''Return the Atari ST cartridge type from its 32-bit magic word.'''
    magic = header.fields.get_value(int, 'Magic')
    return 'Application' if magic == _CART_MAGIC_APP else 'Diagnostic'


def _validate_tos_entry(entry: int) -> ValidationStatus:
    '''Reject GEMDOS 0x601A executable magic so .tos programs do not match TOS ROMs.'''
    if entry == 0x601a:
        return (False, '0x601A is a GEMDOS executable header, not a TOS ROM')
    return (True, '')


def _parse_tos_version(header: BaseHeader) -> str:
    '''Format the 16-bit BCD TOS version number as major.minor.'''
    ver = header.fields.get_value(int, 'Version Raw')
    return f'{ver >> 8}.{ver & 0xff:02x}'


def _validate_tos_version(version: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate TOS version and base address against image size per Hatari tos.c.'''
    size = file_size(file)
    base = header.fields.get_value(int, 'Base Address')
    if version == 0 and size == _TOS_MIN_SIZE:
        return (True, '')
    if not (0x0100 <= version < 0x0700):
        return (False, f'Unsupported TOS version 0x{version:04x}')
    if base == _TOS_BASE_FC and size > _TOS_FC_MAX_SIZE:
        return (False, f'0xFC0000 TOS image exceeds 224 KiB ({size} bytes)')
    return (True, '')


def _parse_tos_date(header: BaseHeader) -> str:
    '''Format the 32-bit BCD MMDDYYYY build date from the TOS header.'''
    raw = header.fields.get_value(int, 'Date Raw')
    digits = f'{raw:08x}'
    if digits.isdigit():
        month, day, year = int(digits[0:2]), int(digits[2:4]), int(digits[4:8])
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f'{year:04d}-{month:02d}-{day:02d}'
    return f'0x{raw:08x}'


def _parse_tos_country(header: BaseHeader) -> str:
    '''Return the country name encoded in bits 1..15 of os_conf.'''
    code = header.fields.get_value(int, 'Config') >> 1
    return _TOS_COUNTRIES.get(code, f'Unknown ({code})')


def _parse_tos_video(header: BaseHeader) -> str:
    '''Return PAL or NTSC from bit 0 of os_conf.'''
    return 'PAL' if (header.fields.get_value(int, 'Config') & 1) else 'NTSC'


def _parse_tos_emutos(header: BaseHeader) -> bool:
    '''Return True if the TOS header carries the ETOS signature at offset 0x2C.'''
    return header.fields.get_value(bytes, 'Extended Signature') == b'ETOS'


def _parse_gemdos_payload_size(header: BaseHeader) -> int:
    '''Compute the minimum file size implied by a GEMDOS PH header.'''
    return (
        _GEMDOS_HEADER_SIZE
        + header.fields.get_value(int, 'Text Size')
        + header.fields.get_value(int, 'Data Size')
        + header.fields.get_value(int, 'Symbol Table Size')
    )


def _validate_gemdos_payload(sz: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate GEMDOS file size and reject Atari Jaguar Server JAGR binaries.'''
    with stream_lock(file):
        actual = file_size(file)
        if actual >= _GEMDOS_HEADER_SIZE + len(_JAGR_MAGIC):
            file.seek(_GEMDOS_HEADER_SIZE)
            if file.read(len(_JAGR_MAGIC)) == _JAGR_MAGIC:
                return (False, 'File carries an Atari Jaguar Server JAGR header')
    if sz > actual:
        return (False, f'Header indicates at least {sz} bytes, but file is only {actual} bytes')
    return (True, '')


def _parse_gemdos_relocatable(header: BaseHeader) -> bool:
    '''Return True if ph_absflag is zero (relocation table present).'''
    return header.fields.get_value(int, 'Relocation Flag') == 0


def _open_st_fat(source: ROBinary) -> FATImage | None:
    '''Open an Atari ST FAT12/FAT16 filesystem from a seekable binary stream.'''
    try:
        return FATImage(source, require_x86_jump=False)
    except ValueError:
        return None


def _has_st_boot_checksum(boot: bytes) -> bool:
    '''Return True if the 512-byte boot sector has the Atari ST 0x1234 word sum.'''
    total = sum(int.from_bytes(boot[i:i + 2], 'big') for i in range(0, ST_SECTOR_SIZE, 2))
    return (total & 0xffff) == _ST_BOOT_CHECKSUM


def _parse_msa_sides(header: BaseHeader) -> int:
    '''Return the 1-based side count (1 or 2) from an MSA header.'''
    return header.fields.get_value(int, 'Sides Raw') + 1


def _validate_msa_stream(_val: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate MSA header geometry and all track blocks.'''
    spt = header.fields.get_value(int, 'Sectors per Track')
    sides_raw = header.fields.get_value(int, 'Sides Raw')
    start_track = header.fields.get_value(int, 'Starting Track')
    end_track = header.fields.get_value(int, 'Ending Track')
    if not (1 <= spt <= MSA_MAX_SPT) or sides_raw not in (0, 1) or start_track > end_track or end_track > MSA_MAX_TRACK:
        return (False, 'Invalid MSA geometry or track range')
    try:
        decode_msa(file)
    except ValueError as exc:
        return (False, str(exc))
    return (True, '')


def _convert_msa_to_st(rom: ROM, target: Path) -> None:
    '''Decompress a full-disk MSA image starting at track 0 to a raw .st image.'''
    if cast('AtariSTMSA', rom).headers['Atari ST MSA Header']['Starting Track'].value != 0:
        raise ValueError('Partial MSA images starting after track 0 cannot be converted to raw .st')
    with new_output(target) as out:
        decode_msa(rom['patched'], out)


def _convert_dim_to_st(rom: ROM, target: Path) -> None:
    '''Expand a full-disk DIM image starting at track 0 to a raw .st image.'''
    if cast('AtariSTDIM', rom).headers['Atari ST DIM Header']['Starting Track'].value != 0:
        raise ValueError('Partial DIM images starting after track 0 cannot be converted to raw .st')
    src = rom['patched']
    with new_output(target) as out:
        decode_dim(src, file_size(src), out)


def _convert_st_to_msa(rom: ROM, target: Path) -> None:
    '''Compress a raw .st disk image into an MSA image.'''
    src = rom['patched']
    with new_output(target) as out:
        encode_st_to_msa(src, file_size(src), out)


def _parse_dim_sides(header: BaseHeader) -> int:
    '''Return the 1-based side count (1 or 2) from a DIM header.'''
    return header.fields.get_value(int, 'Sides Raw') + 1


def _parse_dim_used_only(header: BaseHeader) -> bool:
    '''Return True if a DIM image stores only used sectors.'''
    return header.fields.get_value(int, 'Disk Config') == 1 and header.fields.get_value(int, 'Used Sectors Flag') == 1


def _parse_dim_density(header: BaseHeader) -> str:
    '''Return the density label for a DIM image.'''
    return 'High Density' if header.fields.get_value(int, 'Density Raw') == 1 else 'Double Density'


def _validate_dim_stream(_val: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the 32-byte DIM header and its sector/cluster payload.'''
    try:
        decode_dim(file, file_size(file))
    except ValueError as exc:
        return (False, str(exc))
    return (True, '')


def _parse_stx_tool(header: BaseHeader) -> str:
    '''Return the imaging tool name from an STX header.'''
    tool = header.fields.get_value(int, 'Imaging Tool Raw')
    return _STX_TOOLS.get(tool, f'Unknown (0x{tool:04x})')


def _validate_stx_stream(_val: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the Pasti STX header and all track blocks.'''
    try:
        validate_stx(file, file_size(file))
    except ValueError as exc:
        return (False, str(exc))
    return (True, '')


class AtariSTCartHeader(
    FixedHeader,
    name='Atari ST Cartridge Header',
    regex=_CART_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_cart_type,
        ),
    ),
):
    '''4-byte signature header at the start of an Atari ST cartridge ROM.'''
    __slots__ = ()


class AtariSTCartRaw(
    FlatROM,
    name='Atari ST Raw Cartridge Dump',
    id='atari-st-cart-raw',
    file_extensions=frozenset({
        '.img',
        '.rom',
    }),
    preferred_extension='.img',
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(AtariSTCartHeader,),
    file_size=FileSizeConstraint(
        minimum=_CART_MIN_SIZE,
        maximum=_CART_MAX_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-st-cart-stc': convert_strip_header,
    }),
):
    '''Class for raw Atari ST cartridge ROM dumps up to 128 KiB.'''
    __slots__ = ()


class AtariSTCartSTCDummyHeader(
    FixedHeader,
    name='Atari ST STC Header',
    regex=_STC_DUMMY_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Dummy Header',
            type=FieldType.FIXED_STRING,
            size=_CART_STC_HEADER_SIZE,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Dummy Header',
            type=bytes,
        ),
    ),
):
    '''4-byte dummy prefix prepended to 128 KiB Atari ST STC cartridge images.'''
    __slots__ = ()


class AtariSTCartSTCMagicHeader(
    FixedHeader,
    name='Atari ST Cartridge Header',
    regex=_CART_HEADER_REGEX,
    offset=_CART_STC_HEADER_SIZE,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_cart_type,
        ),
    ),
):
    '''4-byte signature header following the 4-byte STC prefix.'''
    __slots__ = ()


class AtariSTCartSTC(
    HeaderROM,
    name='Atari ST Cartridge Dump (STC)',
    id='atari-st-cart-stc',
    file_extensions=frozenset({
        '.stc',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=AtariSTCartSTCDummyHeader,
    canonical_extension='.img',
    headers=(AtariSTCartSTCDummyHeader, AtariSTCartSTCMagicHeader),
    file_size=FileSizeConstraint(
        minimum=_CART_STC_SIZE,
        maximum=_CART_STC_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    header_required=False,
):
    '''Class for 128 KiB Atari ST cartridge ROM dumps with a 4-byte STC header.'''
    __slots__ = ()


class AtariSTTOSHeader(
    FixedHeader,
    name='Atari ST TOS Header',
    regex=_TOS_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Entry', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Version Raw', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Reset Handler', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Base Address', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='OS End', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='GEM Magic', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Date Raw', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Config', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='DOS Date', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='OS Root', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Keyboard Shift', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='OS Run', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Extended Signature', type=FieldType.FIXED_STRING, size=4),
    ),
    data=(
        HeaderDataMeta(name='Entry', type=int, validator=_validate_tos_entry),
        HeaderDataMeta(name='Version Raw', type=int, validator=_validate_tos_version),
        HeaderDataMeta(name='TOS Version', parser=_parse_tos_version),
        HeaderDataMeta(name='Base Address', type=int),
        HeaderDataMeta(name='Build Date', parser=_parse_tos_date),
        HeaderDataMeta(name='Country', parser=_parse_tos_country),
        HeaderDataMeta(name='Video Standard', parser=_parse_tos_video),
        HeaderDataMeta(name='EmuTOS', parser=_parse_tos_emutos),
    ),
):
    '''48-byte OSHEADER structure at the start of an Atari ST TOS ROM image.'''
    __slots__ = ()


class AtariSTTOS(
    FlatROM,
    name='Atari ST TOS Firmware Image',
    id='atari-st-tos',
    file_extensions=frozenset({
        '.img',
        '.rom',
        '.tos',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.FIRMWARE,),
    headers=(AtariSTTOSHeader,),
    file_size=FileSizeConstraint(
        minimum=_TOS_MIN_SIZE,
        maximum=_TOS_MAX_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari ST / STE / TT / Falcon TOS and EmuTOS firmware ROM images.'''
    __slots__ = ()


class AtariSTGEMDOSHeader(
    FixedHeader,
    name='Atari ST GEMDOS Header',
    regex=_GEMDOS_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Text Size', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Data Size', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='BSS Size', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Symbol Table Size', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Program Flags', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Relocation Flag', type=FieldType.INTEGER, size=2, little_endian=False),
    ),
    data=(
        HeaderDataMeta(name='Text Size', type=int),
        HeaderDataMeta(name='Data Size', type=int),
        HeaderDataMeta(name='BSS Size', type=int),
        HeaderDataMeta(name='Symbol Table Size', type=int),
        HeaderDataMeta(name='Program Flags', type=int),
        HeaderDataMeta(name='Relocatable', parser=_parse_gemdos_relocatable),
        HeaderDataMeta(name='Payload Size', parser=_parse_gemdos_payload_size, validator=_validate_gemdos_payload),
    ),
):
    '''28-byte GEMDOS executable (PH) header starting with 0x601A.'''
    __slots__ = ()


class AtariSTGEMDOS(
    FlatROM,
    name='Atari ST GEMDOS Executable',
    id='atari-st-gemdos',
    file_extensions=frozenset({
        '.app',
        '.prg',
        '.tos',
        '.ttp',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(AtariSTGEMDOSHeader,),
    file_size=FileSizeConstraint(
        minimum=_GEMDOS_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari ST GEMDOS executables (.prg, .tos, .ttp, .app).'''
    __slots__ = ()


class AtariSTDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (ST)',
    id='atari-st-st',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.st',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=_ST_MIN_SIZE,
        maximum=_ST_MAX_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-st-dim': _convert_dim_to_st,
        'atari-st-msa': _convert_msa_to_st,
    }),
    multi_image=True,
):
    '''Class for headerless raw Atari ST floppy disk images (.st).'''
    __slots__ = ('_filesystem',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = _open_st_fat(self._parts['patched'])
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @classmethod
    def _heuristic_match(cls: type[AtariSTDisk], file: ROBinary, size: int) -> bool:
        if size % ST_SECTOR_SIZE != 0:
            return False
        if _open_st_fat(file) is not None:
            return True
        with stream_lock(file):
            file.seek(0)
            boot = file.read(ST_SECTOR_SIZE)
        return _has_st_boot_checksum(boot)

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


class AtariSTMSAHeader(
    FixedHeader,
    name='Atari ST MSA Header',
    regex=_MSA_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Sectors per Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Sides Raw', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Starting Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Ending Track', type=FieldType.INTEGER, size=2, little_endian=False),
    ),
    data=(
        HeaderDataMeta(name='Sectors per Track', type=int),
        HeaderDataMeta(name='Sides', parser=_parse_msa_sides),
        HeaderDataMeta(name='Starting Track', type=int),
        HeaderDataMeta(name='Ending Track', type=int, validator=_validate_msa_stream),
    ),
):
    '''10-byte Magic Shadow Archiver (MSA) floppy image header.'''
    __slots__ = ()


class AtariSTMSA(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (MSA)',
    id='atari-st-msa',
    file_extensions=frozenset({
        '.msa',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTMSAHeader,),
    file_size=FileSizeConstraint(
        minimum=MSA_HEADER_SIZE + 2,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-st-st': _convert_st_to_msa,
    }),
    multi_image=True,
):
    '''Class for Magic Shadow Archiver (MSA) Atari ST floppy disk images.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        if self.headers['Atari ST MSA Header']['Starting Track'].value == 0:
            buf = SpooledCompressedTempFile()
            decode_msa(self._parts['patched'], buf)
            buf.seek(0)
            fs = _open_st_fat(buf)
            if fs is not None:
                self._decoded = buf
                self._filesystem = fs
                self._parts['data'] = fs
                self._parts['fs0'] = fs
            else:
                buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the decompressed disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


class AtariSTDIMHeader(
    FixedHeader,
    name='Atari ST DIM Header',
    regex=_DIM_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Disk Config', type=FieldType.INTEGER, size=1, little_endian=False),
        HeaderFieldMeta(name='Used Sectors Flag', type=FieldType.INTEGER, size=1, little_endian=False),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=1, little_endian=False),
        HeaderFieldMeta(name='Sides Raw', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Sectors per Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Starting Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Ending Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Density Raw', type=FieldType.INTEGER, size=1, little_endian=False),
        HeaderFieldMeta(name='BPB', type=FieldType.FIXED_STRING, size=18),
    ),
    data=(
        HeaderDataMeta(name='Sectors per Track', type=int),
        HeaderDataMeta(name='Sides', parser=_parse_dim_sides),
        HeaderDataMeta(name='Starting Track', type=int),
        HeaderDataMeta(name='Ending Track', type=int, validator=_validate_dim_stream),
        HeaderDataMeta(name='Used Sectors Only', parser=_parse_dim_used_only),
        HeaderDataMeta(name='Density', parser=_parse_dim_density),
    ),
):
    '''32-byte FastCopy Pro (DIM) floppy image header.'''
    __slots__ = ()


class AtariSTDIM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (DIM)',
    id='atari-st-dim',
    file_extensions=frozenset({
        '.dim',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTDIMHeader,),
    file_size=FileSizeConstraint(
        minimum=DIM_HEADER_SIZE + ST_SECTOR_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for FastCopy Pro (DIM) Atari ST floppy disk images.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        if self.headers['Atari ST DIM Header']['Starting Track'].value == 0:
            buf = SpooledCompressedTempFile()
            src = self._parts['patched']
            decode_dim(src, file_size(src), buf)
            buf.seek(0)
            fs = _open_st_fat(buf)
            if fs is not None:
                self._decoded = buf
                self._filesystem = fs
                self._parts['data'] = fs
                self._parts['fs0'] = fs
            else:
                buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the expanded disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


class AtariSTSTXHeader(
    FixedHeader,
    name='Atari ST Pasti STX Header',
    regex=_STX_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Imaging Tool Raw', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Reserved 1', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Tracks', type=FieldType.INTEGER, size=1, little_endian=True),
        HeaderFieldMeta(name='Revision', type=FieldType.INTEGER, size=1, little_endian=True),
        HeaderFieldMeta(name='Reserved 2', type=FieldType.INTEGER, size=4, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Version', type=int),
        HeaderDataMeta(name='Imaging Tool', parser=_parse_stx_tool),
        HeaderDataMeta(name='Tracks', type=int),
        HeaderDataMeta(name='Revision', type=int, validator=_validate_stx_stream),
    ),
):
    '''16-byte Pasti STX floppy image header.'''
    __slots__ = ()


class AtariSTSTX(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (Pasti STX)',
    id='atari-st-stx',
    file_extensions=frozenset({
        '.stx',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTSTXHeader,),
    file_size=FileSizeConstraint(
        minimum=STX_HEADER_SIZE + 16,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Pasti STX copy-protected Atari ST floppy disk images.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        buf = SpooledCompressedTempFile()
        if extract_stx_sectors(self._parts['patched'], buf):
            buf.seek(0)
            fs = _open_st_fat(buf)
            if fs is not None:
                self._decoded = buf
                self._filesystem = fs
                self._parts['data'] = fs
                self._parts['fs0'] = fs
                return
        buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem reconstructed from standard 512-byte STX sectors, or None.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


class AtariSTMFMHeader(
    MFMHeader,
    name='HxC MFM floppy header',
    regex=MFMHeader.META.regex,
    fields=MFMHeader.META.fields,
    data=MFMHeader.META.data,
):
    '''19-byte HxC MFM floppy image header for Atari ST disks.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        iftype = cast(bytes, self.fields['MFM header'])[14]
        if iftype in _MFM_ATARI_ST_INTERFACES:
            return
        track0 = self.track_table.get((0, 0))
        if track0 is not None:
            boot = read_mfm_track_sectors(file, track0[0], track0[1]).get(1)
            if boot is not None and len(boot) == ST_SECTOR_SIZE and not boot.startswith(b'IPL4'):
                if _has_st_boot_checksum(boot) or (boot[0] == 0x60 and int.from_bytes(boot[0x0b:0x0d], 'little') == ST_SECTOR_SIZE):
                    return
        raise BadHeader('HxC MFM image does not identify as an Atari ST floppy disk')


class AtariSTMFM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Floppy Disk Image (HxC MFM)',
    id='atari-st-mfm',
    file_extensions=frozenset({
        '.mfm',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTMFMHeader,),
    file_size=FileSizeConstraint(
        minimum=MFM_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Atari ST floppy disk images in HxC MFM format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        hdr = cast(AtariSTMFMHeader, self.headers['HxC MFM floppy header'])
        track0 = hdr.track_table.get((0, 0))
        if track0 is None:
            return
        src = self._parts['patched']
        t0_secs = read_mfm_track_sectors(src, track0[0], track0[1])
        boot = t0_secs.get(1)
        if boot is None or len(boot) != ST_SECTOR_SIZE:
            return
        spt = int.from_bytes(boot[0x18:0x1a], 'little')
        sides = int.from_bytes(boot[0x1a:0x1c], 'little')
        if not (1 <= spt <= MSA_MAX_SPT) or sides not in (1, 2):
            return
        buf = SpooledCompressedTempFile()
        zero_sec = bytes(ST_SECTOR_SIZE)
        for cyl in range(hdr.tracks):
            for side in range(sides):
                entry = hdr.track_table.get((cyl, side))
                secs = read_mfm_track_sectors(src, entry[0], entry[1]) if entry is not None else frozendict()
                for sec_id in range(1, spt + 1):
                    sec = secs.get(sec_id)
                    buf.write(sec if sec is not None and len(sec) == ST_SECTOR_SIZE else zero_sec)
        buf.seek(0)
        fs = _open_st_fat(buf)
        if fs is not None:
            self._decoded = buf
            self._filesystem = fs
            self._parts['data'] = fs
            self._parts['fs0'] = fs
        else:
            buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem decoded from the MFM tracks, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


def _caps_encoder(header: BaseHeader) -> str:
    enc = cast('_AtariSTCAPSHeader', header).caps_info.encoder_type
    return CAPS_ENCODERS.get(enc, f'Unknown ({enc})')


def _caps_release(header: BaseHeader) -> int:
    return cast('_AtariSTCAPSHeader', header).caps_info.release


def _caps_revision(header: BaseHeader) -> int:
    return cast('_AtariSTCAPSHeader', header).caps_info.revision


def _caps_cylinders(header: BaseHeader) -> int:
    info = cast('_AtariSTCAPSHeader', header).caps_info
    return info.max_cylinder - info.min_cylinder + 1


def _caps_sides(header: BaseHeader) -> int:
    info = cast('_AtariSTCAPSHeader', header).caps_info
    return info.max_head - info.min_head + 1


def _caps_disk_number(header: BaseHeader) -> int:
    return cast('_AtariSTCAPSHeader', header).caps_info.disk_number


def _ipf_tracks(header: BaseHeader) -> int:
    return cast('AtariSTIPFHeader', header).caps_info.image_count


def _ctraw_tracks(header: BaseHeader) -> int:
    return cast('AtariSTCTRawHeader', header).caps_info.track_count


def _hdd_scheme(header: BaseHeader) -> str:
    return cast('AtariSTHDDHeader', header).scheme


def _hdd_byte_swapped(header: BaseHeader) -> bool:
    return cast('AtariSTHDDHeader', header).byte_swapped


def _hdd_partition_count(header: BaseHeader) -> int:
    return len(cast('AtariSTHDDHeader', header).partitions)


class _AtariSTCAPSHeader(
    FixedHeader,
    base=True,
    fields=(
        HeaderFieldMeta(name='CAPS Record', type=FieldType.FIXED_STRING, size=CAPS_RECORD_HEADER_SIZE),
    ),
):
    '''Base header for Atari ST CAPS/SPS container images (IPF and CTRaw).'''
    __slots__ = ('_caps_info',)

    @property
    def caps_info(self: Self) -> CAPSInfo:
        '''Parsed CAPS container metadata.'''
        return self._caps_info

    def _parse_caps(self: Self, file: ROBinary) -> CAPSInfo:
        try:
            info = parse_caps_container(file)
        except ValueError as exc:
            raise BadHeader(str(exc)) from exc
        if CAPS_PLATFORM_ATARI_ST not in info.platforms:
            raise BadHeader('CAPS container is not tagged for Atari ST')
        self._caps_info = info
        return info


class AtariSTIPFHeader(
    _AtariSTCAPSHeader,
    name='Atari ST IPF Header',
    regex=_CAPS_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='CAPS Record', type=FieldType.FIXED_STRING, size=CAPS_RECORD_HEADER_SIZE),
    ),
    data=(
        HeaderDataMeta(name='Encoder', parser=_caps_encoder),
        HeaderDataMeta(name='Release', parser=_caps_release),
        HeaderDataMeta(name='Revision', parser=_caps_revision),
        HeaderDataMeta(name='Cylinders', parser=_caps_cylinders),
        HeaderDataMeta(name='Sides', parser=_caps_sides),
        HeaderDataMeta(name='Tracks', parser=_ipf_tracks),
        HeaderDataMeta(name='Disk Number', parser=_caps_disk_number),
    ),
):
    '''CAPS/SPS container header for Atari ST IPF disk images.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        info = self._parse_caps(file)
        if info.image_count == 0 or info.track_count > 0:
            raise BadHeader('CAPS container is not an IPF image')


class AtariSTIPF(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (IPF)',
    id='atari-st-ipf',
    file_extensions=frozenset({
        '.ipf',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTIPFHeader,),
    file_size=FileSizeConstraint(
        minimum=CAPS_RECORD_HEADER_SIZE + CAPS_INFO_RECORD_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Atari ST floppy disk images in SPS IPF format.'''
    __slots__ = ()


class AtariSTCTRawHeader(
    _AtariSTCAPSHeader,
    name='Atari ST CTRaw Header',
    regex=_CAPS_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='CAPS Record', type=FieldType.FIXED_STRING, size=CAPS_RECORD_HEADER_SIZE),
    ),
    data=(
        HeaderDataMeta(name='Encoder', parser=_caps_encoder),
        HeaderDataMeta(name='Release', parser=_caps_release),
        HeaderDataMeta(name='Revision', parser=_caps_revision),
        HeaderDataMeta(name='Cylinders', parser=_caps_cylinders),
        HeaderDataMeta(name='Sides', parser=_caps_sides),
        HeaderDataMeta(name='Tracks', parser=_ctraw_tracks),
        HeaderDataMeta(name='Disk Number', parser=_caps_disk_number),
    ),
):
    '''CAPS/SPS container header for Atari ST CTRaw raw floppy captures.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        info = self._parse_caps(file)
        if info.track_count == 0:
            raise BadHeader('CAPS container does not contain CTRaw TRCK records')


class AtariSTCTRaw(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Raw Floppy Capture (CTRaw)',
    id='atari-st-ctr',
    file_extensions=frozenset({
        '.ctr',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTCTRawHeader,),
    file_size=FileSizeConstraint(
        minimum=CAPS_RECORD_HEADER_SIZE + CAPS_INFO_RECORD_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Atari ST raw floppy captures in CAPS CTRaw format.'''
    __slots__ = ()


class AtariSTHDDHeader(
    FixedHeader,
    name='Atari ST Hard Disk Partition Table',
    regex=_HDD_ROOT_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Root Sector', type=FieldType.FIXED_STRING, size=ST_SECTOR_SIZE),
    ),
    data=(
        HeaderDataMeta(name='Partition Scheme', parser=_hdd_scheme),
        HeaderDataMeta(name='Byte Swapped', parser=_hdd_byte_swapped),
        HeaderDataMeta(name='Partitions', parser=_hdd_partition_count),
    ),
):
    '''512-byte root sector holding an AHDI, ICD, or MBR partition table.'''
    __slots__ = ('_scheme', '_byte_swapped', '_partitions')

    @property
    def scheme(self: Self) -> str:
        '''Detected partition table scheme (AHDI, ICD, or MBR).'''
        return self._scheme

    @property
    def byte_swapped(self: Self) -> bool:
        '''True if the image uses 16-bit byte-swapped IDE sector ordering.'''
        return self._byte_swapped

    @property
    def partitions(self: Self) -> tuple[tuple[str, int, int], ...]:
        '''Tuple of (kind, byte_offset, byte_size) for each partition.'''
        return self._partitions

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        root = cast(bytes, self.fields['Root Sector'])
        try:
            self._scheme, self._byte_swapped, self._partitions = parse_st_hdd_partitions(root, file_size(file))
        except ValueError as exc:
            raise BadHeader(str(exc)) from exc


class AtariSTHDD(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST / TT / Falcon Hard Disk Image',
    id='atari-st-hdd',
    file_extensions=frozenset({
        '.acsi',
        '.ahd',
        '.hd',
        '.ide',
        '.img',
        '.scsi',
        '.shd',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(AtariSTHDDHeader,),
    file_size=FileSizeConstraint(
        minimum=ST_SECTOR_SIZE * 2,
        alignment=ST_SECTOR_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for raw Atari ST / TT / Falcon ACSI, SCSI, and IDE hard disk images.'''
    __slots__ = ('_decoded', '_filesystems')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        hdr = cast(AtariSTHDDHeader, self.headers['Atari ST Hard Disk Partition Table'])
        decoded: list[SpooledCompressedTempFile] = []
        filesystems: list[FATImage | None] = []
        src = self._parts['patched']
        for index, (_kind, start, size) in enumerate(hdr.partitions, 1):
            part_file = ROMFile(file=src, name=f'Partition {index}', start=start, size=size)
            if hdr.byte_swapped:
                buf = SpooledCompressedTempFile()
                with stream_lock(src):
                    src.seek(start)
                    remaining = size
                    while remaining > 0:
                        chunk = src.read(min(remaining, 0x10000))
                        buf.write(byteswap_words(chunk))
                        remaining -= len(chunk)
                buf.seek(0)
                fs = _open_st_fat(buf)
                if fs is not None:
                    decoded.append(buf)
                else:
                    buf.close()
            else:
                fs = _open_st_fat(part_file)
            filesystems.append(fs)
            self._parts[f'partition{index:02}'] = fs or part_file
        self._decoded = tuple(decoded)
        self._filesystems = tuple(filesystems)
        recognized = tuple(fs for fs in filesystems if fs is not None)
        for idx, fs in enumerate(recognized):
            self._parts[f'fs{idx}'] = fs
        if recognized:
            self._parts['data'] = recognized[0]

    @property
    def filesystems(self: Self) -> tuple[FATImage | None, ...]:
        '''Recognized FAT filesystems for each partition, or None where unrecognized.'''
        return self._filesystems

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'filesystems': tuple(f'FAT{fs.fat_bits}' for fs in self._filesystems if fs is not None),
        }


ATARI_ST_CART: Final = CompoundROMFormat(
    name='Atari ST Cartridge Dump',
    id='atari-st-cart',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        AtariSTCartSTC,
        AtariSTCartRaw,
    ),
)

ATARI_ST: Final = CompoundROMFormat(
    name='Atari ST ROM',
    id='atari-st',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        AtariSTCartSTC,
        AtariSTCartRaw,
        AtariSTTOS,
        AtariSTGEMDOS,
        AtariSTMSA,
        AtariSTDIM,
        AtariSTSTX,
        AtariSTMFM,
        AtariSTIPF,
        AtariSTCTRaw,
        AtariSTHDD,
        AtariSTDisk,
    ),
)

#: The formats provided by this module.
FORMATS: Final = (
    ATARI_ST,
    ATARI_ST_CART,
    AtariSTCTRaw,
    AtariSTCartRaw,
    AtariSTCartSTC,
    AtariSTDIM,
    AtariSTDisk,
    AtariSTGEMDOS,
    AtariSTHDD,
    AtariSTIPF,
    AtariSTMFM,
    AtariSTMSA,
    AtariSTSTX,
    AtariSTTOS,
)
