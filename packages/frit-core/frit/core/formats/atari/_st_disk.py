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
_ST_BOOT_CHECKSUM: Final = 0x1234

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
