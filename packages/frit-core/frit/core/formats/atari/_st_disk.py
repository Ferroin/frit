# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Codecs and disk parsers for Atari ST floppy and hard disk images.'''

import struct

from typing import TYPE_CHECKING

lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import BinaryIO, Final

    from ...types.file import ROBinary, WRBinary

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
        if pos + 2 > len(fat):
            return False
        entry = int.from_bytes(fat[pos:pos + 2], 'little')
        return entry not in (0x0000, 0x0001) and not (0xfff0 <= entry <= 0xfff7)
    pos = (cluster * 3) // 2
    if pos + 2 > len(fat):
        return False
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

        if recsiz != ST_SECTOR_SIZE or clsiz == 0 or fsiz == 0 or datrec == 0 or datrec > total_sectors or fatrec + fsiz > datrec:
            raise ValueError('Invalid DIM BPB for used-sectors-only image')
        header_area_bytes = datrec * ST_SECTOR_SIZE
        header_area = source.read(header_area_bytes)
        if len(header_area) < header_area_bytes:
            raise ValueError('Truncated DIM header/FAT area')
        fat2 = header_area[fatrec * ST_SECTOR_SIZE:(fatrec + fsiz) * ST_SECTOR_SIZE]
        fat16 = bool(bflags & 1)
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
                if off + cluster_bytes <= len(expanded):
                    expanded[off:off + cluster_bytes] = chunk
        if output is not None and expanded is not None:
            output.write(bytes(expanded))
    return spt, sides, start_track, end_track, True
