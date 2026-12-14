# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read legacy NKit v1 disc images, optionally wrapped in Dolphin GCZ.

   The on-disc layout is described at https://wiki.gbatemp.net/wiki/NKit/NKitFormat.
   NKit v1's public reader also describes the junk seed and filesystem boundary rules.
'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy from bisect import bisect_right
lazy from struct import pack, pack_into, unpack_from

lazy from .gcwii import (
    GAMECUBE_DISC_SIZE,
    WII_DL_DISC_SIZE,
    WII_SECTOR_DATA_SIZE,
    WII_SECTOR_HEADER_SIZE,
    WII_SECTOR_SIZE,
    BlockStream,
    DiscImageError,
    GCZFile,
    _aes_cbc_decrypt,
    _read_exact,
)
lazy from .rvz import _LFG, _aes_cbc_encrypt, _reconstruct_wii_sectors
lazy from ...util import file_size, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from ...types.file import ROBinary

_MARKER: Final = b'NKIT v01'
_BLOCK_SIZE: Final = 0x8000
_WII_HEADER_SIZE: Final = 0x5_0000
_PARTITION_HEADER_SIZE: Final = 0x2_0000
_GROUP_SECTORS: Final = 64
_MASK32: Final = 0xffff_ffff


def _read(file: ROBinary, offset: int, size: int) -> bytes:
    if offset < 0 or size < 0:
        raise DiscImageError('NKit extent is outside the image')
    with stream_lock(file):
        return _read_exact(file, offset, size, 'NKit data')


def _word(data: bytes | bytearray, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], 'big')


def reject_nkit(file: ROBinary) -> ROBinary:
    '''Keep native ISO and GCZ readers from treating compacted NKit bytes as a disc.'''
    with preserve_stream_position(file):
        file.seek(0x200)
        marker = file.read(len(_MARKER))
    if marker == _MARKER:
        raise DiscImageError('NKit data requires the NKit disc reader')
    return file


def _aligned(size: int) -> int:
    return (size + 3) & ~3


@dataclass(frozen=True, slots=True, kw_only=True)
class _Extent:
    end: int
    read: Callable[[int, int], bytes]


class _Layout:
    '''Build a disc stream from compacted data and generated extents.'''

    __slots__ = ('__extents', '__size', 'size')

    def __init__(self: Self, size: int) -> None:
        self.__extents: list[_Extent] = []
        self.__size = size
        self.size = 0

    @property
    def remaining(self: Self) -> int:
        return self.__size - self.size

    def add(self: Self, length: int, read: Callable[[int, int], bytes]) -> None:
        if not 0 <= length <= self.remaining:
            raise DiscImageError('NKit data exceeds the restored image size')
        if length:
            self.size += length
            self.__extents.append(_Extent(end=self.size, read=read))

    def copy(self: Self, file: ROBinary, offset: int, size: int) -> None:
        if offset < 0 or size < 0 or offset > file_size(file) - size:
            raise DiscImageError('Truncated NKit file data')
        self.add(size, lambda start, count: _read(file, offset + start, count))

    def literal(self: Self, data: bytes | bytearray) -> None:
        self.add(len(data), lambda start, count: bytes(data[start:start + count]))

    def fill(self: Self, size: int, value: int = 0) -> None:
        self.add(size, lambda _start, count: bytes((value,)) * count)

    def open(self: Self, *, complete: bool = True) -> BlockStream:
        if self.size != self.__size:
            raise DiscImageError('Restored NKit size differs from the size in the header')
        extents = tuple(self.__extents)
        ends = tuple(extent.end for extent in extents)

        def read_block(index: int) -> bytes:
            pos = index * _BLOCK_SIZE
            end = min(pos + _BLOCK_SIZE, self.__size)
            extent_index = bisect_right(ends, pos)
            result = bytearray()
            while pos < end:
                extent = extents[extent_index]
                first = 0 if extent_index == 0 else ends[extent_index - 1]
                count = min(end, extent.end) - pos
                result.extend(extent.read(pos - first, count))
                pos += count
                extent_index += 1
            return bytes(result)

        return BlockStream(self.__size, _BLOCK_SIZE, read_block, complete=complete, overlap_hashing=True)


def _junk_block(game_id: bytes, disc_number: int, index: int) -> bytes:
    a, b, c, d = game_id
    sample = ((c << 24) | (b << 16) | ((d + c) << 8) | (a + b)) ^ disc_number
    sample = ((sample * 0x0260_bcd5) ^ (index * 0x1ef2_9123)) & _MASK32
    seed = []
    for _ in range(17):
        word = 0
        for _ in range(32):
            sample = (sample * 0x5d58_8b65 + 1) & _MASK32
            word = (word >> 1) | (sample & 0x8000_0000)
        seed.append(word)
    seed[16] ^= (seed[0] >> 9) ^ ((seed[16] << 23) & _MASK32)
    return _LFG(pack('>17I', *seed)).generate(_BLOCK_SIZE)


class _Decoder:
    '''State local to one compacted filesystem or to the space between Wii partitions.'''

    __slots__ = ('disc_number', 'file', 'game_id', 'junk_enabled', 'layout', 'pos', 'scrub_patterns')

    def __init__(
        self: Self, file: ROBinary, layout: _Layout, pos: int, game_id: bytes, disc_number: int,
        *, junk_enabled: bool = True, scrub_patterns: tuple[bytes, bytes] | None = None,
    ) -> None:
        self.file = file
        self.layout = layout
        self.pos = pos
        self.game_id = game_id
        self.disc_number = disc_number
        self.junk_enabled = junk_enabled
        self.scrub_patterns = scrub_patterns

    def word(self: Self) -> int:
        word = _word(_read(self.file, self.pos, 4), 0)
        self.pos += 4
        return word

    def junk(self: Self, length: int, zeros: int) -> None:
        if not 0 <= zeros <= length:
            raise DiscImageError('Invalid NKit junk padding')
        self.layout.fill(zeros)
        if not self.junk_enabled:
            self.layout.fill(length - zeros)
            return

        origin = self.layout.size
        game_id = self.game_id
        disc_number = self.disc_number

        def read_junk(start: int, count: int) -> bytes:
            result = bytearray()
            start += origin
            while count:
                index, offset = divmod(start, _BLOCK_SIZE)
                take = min(_BLOCK_SIZE - offset, count)
                result.extend(_junk_block(game_id, disc_number, index)[offset:offset + take])
                start += take
                count -= take
            return bytes(result)

        self.layout.add(length - zeros, read_junk)

    def scrub(self: Self, size: int, value: int) -> None:
        if self.scrub_patterns is None:
            self.layout.fill(size, value)
            return
        if value not in (0, 0xff):
            raise DiscImageError('Unsupported Wii NKit partition scrub byte')
        pattern = self.scrub_patterns[value != 0]
        phase = self.layout.size % 16

        def read_pattern(start: int, count: int) -> bytes:
            offset = (phase + start) % 16
            return (pattern * ((offset + count + 15) // 16))[offset:offset + count]

        self.layout.add(size, read_pattern)

    def gap(self: Self, available: int, null_end: int, *, edge: bool, file_length: int = -1) -> int:
        if available == 0:
            return file_length
        if available < 4:
            raise DiscImageError('Truncated NKit data')
        start = self.pos
        word = self.word()
        kind = word & 3
        size = word & ~3
        if kind == 3:
            if file_length != 0:
                raise DiscImageError('Unexpected NKit junk file')
            file_length = self.word()
            self.junk(_aligned(file_length), (size & 0xfc) >> 2)
            if available == 8 or not self.layout.remaining:
                return file_length
            word = self.word()
            kind = word & 3
            size = word & ~3
        elif file_length == 0:
            null_end = self.layout.size + 28

        if size == 0xffff_fffc:
            size += self.word()
        if kind == 0:
            zeros = min(size, max(0, null_end - self.layout.size)) if edge or size < 0x4_0000 else 0
            self.junk(size, zeros)
        elif kind == 1:
            self.scrub(size, 0)
        elif kind == 2:
            mode = -1
            value = 0
            remaining = size
            while remaining:
                run = self.word()
                count = run & 0x3fff_ffff
                tag = run >> 30
                if tag != 3:
                    mode = tag
                    if tag == 2:
                        value = count & 0xff
                        count >>= 8
                length = min(remaining, count * 256)
                if mode < 0 or length == 0 or self.pos > start + available:
                    raise DiscImageError('Invalid NKit mixed gap run')
                if mode == 0:
                    zeros = min(length, max(0, null_end - self.layout.size)) if edge or length < 0x4_0000 else 0
                    self.junk(length, zeros)
                elif mode == 1:
                    self.layout.copy(self.file, self.pos, length)
                    self.pos += length
                else:
                    self.scrub(length, value)
                remaining -= length
        else:
            raise DiscImageError('Invalid NKit gap type')
        if self.pos > start + available:
            raise DiscImageError('NKit gap overlaps the next file')
        return file_length


def _files(fst: bytearray, start: int, end: int, unit: int) -> list[tuple[int, int, int]]:
    if len(fst) < 12 or fst[0] != 1:
        return []
    count = _word(fst, 8)
    if not 1 <= count <= len(fst) // 12:
        return []
    items = sorted(
        (_word(fst, entry + 4) * unit, _word(fst, entry + 8), entry)
        for entry in range(12, count * 12, 12) if fst[entry] == 0
    )
    for offset, length, _ in items:
        if not start <= offset <= end - length:
            return []
        start = min(end, _aligned(offset + length))
    return items


def _filesystem(
    decoder: _Decoder, header: bytearray, source_end: int, output_size: int, *, unit: int,
    flag_size: int = 0,
) -> bytes:
    '''Restore the filesystem and return the Wii hash mask, if present.'''
    disc_start = decoder.pos
    fst_offset = _word(header, 0x424) * unit
    fst_size = _aligned(_word(header, 0x428) * unit)
    if not len(header) <= fst_offset <= source_end - disc_start - fst_size:
        raise DiscImageError('Invalid NKit filesystem extent')
    fst = bytearray(_read(decoder.file, disc_start + fst_offset, fst_size))
    decoder.layout.literal(header)
    decoder.layout.copy(decoder.file, disc_start + len(header), fst_offset - len(header))
    decoder.layout.literal(fst)
    decoder.pos = disc_start + fst_offset + fst_size
    flags = _read(decoder.file, decoder.pos, flag_size)
    decoder.pos += flag_size
    if decoder.pos > source_end:
        raise DiscImageError('Truncated NKit filesystem')
    entries = _files(fst, decoder.pos - disc_start, source_end - disc_start, unit)
    if not entries:
        if decoder.layout.size < output_size:
            decoder.gap(source_end - decoder.pos, decoder.layout.size + 28, edge=True)
        return flags

    first = disc_start + entries[0][0]
    decoder.gap(first - decoder.pos, decoder.layout.size + 28, edge=True)
    dol = _word(header, 0x420) * unit
    null_end = decoder.layout.size + 28
    for index, (offset, length, entry) in enumerate(entries):
        last = index == len(entries) - 1
        next_file = source_end if last else disc_start + entries[index + 1][0]
        decoder.pos = disc_start + offset
        if offset == dol:
            pack_into('>I', header, 0x420, decoder.layout.size // unit)
        pack_into('>I', fst, entry + 4, decoder.layout.size // unit)
        packed_size = min(_aligned(length), next_file - decoder.pos)
        count = min(packed_size, output_size - decoder.layout.size)
        if count < length:
            raise DiscImageError('Truncated NKit filesystem file')
        decoder.layout.copy(decoder.file, decoder.pos, count)
        decoder.pos += packed_size
        if length:
            null_end = decoder.layout.size + 28
        if decoder.layout.size < output_size:
            length = decoder.gap(next_file - decoder.pos, null_end, edge=last, file_length=length)
            pack_into('>I', fst, entry + 8, length)
    return flags


def _clear_marker(header: bytearray) -> None:
    header[0x200:0x21c] = bytes(28)


def _open_gamecube(file: ROBinary, header: bytearray) -> BlockStream:
    size = _word(header, 0x210)
    if not 0x2440 <= size <= GAMECUBE_DISC_SIZE:
        raise DiscImageError('Invalid NKit GameCube disc size')
    game_id = bytes(header[0x214:0x218]) if _word(header, 0x214) else bytes(header[:4])
    _clear_marker(header)
    layout = _Layout(size)
    decoder = _Decoder(file, layout, 0, game_id, header[6])
    _filesystem(decoder, header, file_size(file), size, unit=1)
    return layout.open()


def _partition_entries(header: bytearray, size: int) -> list[tuple[int, int, int]]:
    entries = []
    for group in range(0x4_0000, 0x4_0020, 8):
        count, table = unpack_from('>II', header, group)
        table *= 4
        if count and not (count <= 256 and 0x4_0020 <= table <= len(header) - count * 8):
            raise DiscImageError('Invalid NKit Wii partition table')
        for entry in range(table, table + count * 8, 8):
            offset, kind = unpack_from('>II', header, entry)
            offset *= 4
            if not _WII_HEADER_SIZE <= offset <= size - _PARTITION_HEADER_SIZE or offset % _BLOCK_SIZE:
                raise DiscImageError('Invalid NKit Wii partition offset')
            entries.append((offset, kind, entry))
    return sorted(entries)


def _title_key(header: bytes, common_key: bytes | None) -> bytes | None:
    if common_key is None or header[0x1f1] != 0:
        return None
    return _aes_cbc_decrypt(common_key, bytes(header[0x1dc:0x1e4]) + bytes(8), bytes(header[0x1bf:0x1cf]))


def _encrypted_partition(
    plain: BlockStream,
    source: ROBinary,
    hashes: dict[int, int],
    key: bytes,
    patterns: tuple[bytes, bytes],
) -> BlockStream:
    sectors = plain.size // WII_SECTOR_DATA_SIZE
    group_bytes = _GROUP_SECTORS * WII_SECTOR_SIZE

    def read_group(index: int) -> bytes:
        count = min(_GROUP_SECTORS, sectors - index * _GROUP_SECTORS)
        data = _read(plain, index * _GROUP_SECTORS * WII_SECTOR_DATA_SIZE, count * WII_SECTOR_DATA_SIZE)
        if index not in hashes:
            result = bytearray(_reconstruct_wii_sectors(key, data, (), count))
        else:
            result = bytearray()
            preserved = _read(source, hashes[index], count * WII_SECTOR_HEADER_SIZE)
            for sector in range(count):
                start = sector * WII_SECTOR_HEADER_SIZE
                header = _aes_cbc_encrypt(key, bytes(16), preserved[start:start + WII_SECTOR_HEADER_SIZE])
                start = sector * WII_SECTOR_DATA_SIZE
                result.extend(header)
                result.extend(_aes_cbc_encrypt(key, header[0x3d0:0x3e0], data[start:start + WII_SECTOR_DATA_SIZE]))

        for sector in range(count):
            start = sector * WII_SECTOR_DATA_SIZE
            payload = data[start:start + WII_SECTOR_DATA_SIZE]
            for value, pattern in zip((0, 0xff), patterns, strict=True):
                if payload == pattern * (WII_SECTOR_DATA_SIZE // 16):
                    start = sector * WII_SECTOR_SIZE
                    result[start:start + WII_SECTOR_SIZE] = bytes((value,)) * WII_SECTOR_SIZE
                    break
        return bytes(result)

    return BlockStream(sectors * WII_SECTOR_SIZE, group_bytes, read_group)


def _wii_partition(
    source: ROBinary,
    disc: _Decoder,
    next_offset: int,
    title_key: bytes | None,
    *,
    encrypt: bool,
) -> bytes:
    partition = bytearray(_read(source, disc.pos, _PARTITION_HEADER_SIZE))
    if _word(partition, 0x2b8) * 4 != _PARTITION_HEADER_SIZE:
        raise DiscImageError('Invalid NKit Wii partition data offset')
    start = disc.pos + _PARTITION_HEADER_SIZE
    limit = start + _word(partition, 0x2bc) * 4
    if not start + 0x440 <= limit <= next_offset:
        raise DiscImageError('Invalid compacted NKit Wii partition size')
    header = bytearray(_read(source, start, 0x440))
    game_id = bytes(header[:4])
    null_id = game_id == bytes(4)
    if not null_id and header[0x200:0x208] != _MARKER:
        raise DiscImageError('Invalid NKit Wii partition signature')
    original_size = (int.from_bytes(_read(source, start + 0x440, 4), 'big') if null_id else _word(header, 0x210)) * 4
    if not 0 < original_size <= WII_DL_DISC_SIZE or original_size % WII_SECTOR_SIZE:
        raise DiscImageError('Invalid original NKit Wii partition size')

    sectors = original_size // WII_SECTOR_SIZE
    output_size = sectors * WII_SECTOR_DATA_SIZE
    groups = (sectors + _GROUP_SECTORS - 1) // _GROUP_SECTORS
    patterns = None
    if title_key is not None:
        patterns = (
            _aes_cbc_decrypt(title_key, bytes(16), bytes(16)),
            _aes_cbc_decrypt(title_key, b'\xff' * 16, b'\xff' * 16),
        )
    layout = _Layout(output_size)
    decoder = _Decoder(source, layout, start, game_id, header[6], scrub_patterns=patterns)

    if null_id:
        layout.literal(header)
        decoder.pos += 0x444
        decoder.gap(limit - decoder.pos, 0, edge=True)
        flags = b''
    else:
        _clear_marker(header)
        flags = _filesystem(decoder, header, limit, output_size, unit=4, flag_size=((groups + 31) // 32) * 4)

    hashes = {}
    if flags:
        for group in range(groups):
            if flags[group // 8] & (0x80 >> (group % 8)):
                hashes[group] = decoder.pos
                decoder.pos += min(_GROUP_SECTORS, sectors - group * _GROUP_SECTORS) * WII_SECTOR_HEADER_SIZE
    if decoder.pos > limit:
        raise DiscImageError('NKit Wii hashes extend beyond the partition')
    plain = layout.open()
    if encrypt:
        assert title_key is not None and patterns is not None
        data = _encrypted_partition(plain, source, hashes, title_key, patterns)
    else:
        data = plain
    pack_into('>I', partition, 0x2bc, data.size // 4)
    disc.layout.literal(partition)
    disc.layout.copy(data, 0, data.size)
    if not encrypt:
        # Preserve the original partition extents in an unencrypted ISO.
        disc.layout.fill(original_size - data.size)
    disc.pos = decoder.pos
    return game_id


def _open_wii(source: ROBinary, common_key: bytes | None) -> BlockStream:
    header = bytearray(_read(source, 0, _WII_HEADER_SIZE))
    size = _word(header, 0x210) * 4
    if not _WII_HEADER_SIZE <= size <= WII_DL_DISC_SIZE:
        raise DiscImageError('Invalid original NKit Wii disc size')
    source_size = file_size(source)
    entries = _partition_entries(header, source_size)
    missing_update = bool(_word(header, 0x218))
    title_keys = tuple(_title_key(_read(source, offset, 0x2c0), common_key) for offset, _, _ in entries)
    encrypt = all(key is not None for key in title_keys)
    _clear_marker(header)
    header[0x60:0x62] = bytes(2) if encrypt else b'\x01\x01'
    layout = _Layout(size)
    layout.literal(header)
    disc = _Decoder(source, layout, _WII_HEADER_SIZE, bytes(header[:4]), header[6])
    last_kind = -1

    if missing_update and entries:
        # The backup table provides the original start of the first surviving partition.
        original = bytearray(header)
        original[0x4_0000:0x4_0100] = _read(source, _WII_HEADER_SIZE, 0x100)
        remaining = [offset for offset, kind, _ in _partition_entries(original, size) if kind != 1]
        if not remaining or entries[0][0] < _WII_HEADER_SIZE + _BLOCK_SIZE:
            raise DiscImageError('Invalid NKit Wii update partition backup')
        layout.fill(remaining[0] - layout.size)
        disc.pos = entries[0][0]

    for index, (offset, kind, entry) in enumerate(entries):
        if disc.pos > offset:
            raise DiscImageError('Overlapping NKit Wii partitions')
        if disc.pos < offset:
            disc.gap(offset - disc.pos, layout.size + 28, edge=True)
        next_offset = entries[index + 1][0] if index + 1 < len(entries) else source_size
        pack_into('>I', header, entry, layout.size // 4)
        disc.pos = offset
        game_id = _wii_partition(source, disc, next_offset, title_keys[index], encrypt=encrypt)
        disc.game_id = game_id if kind == 0 else bytes(header[:4])
        disc.junk_enabled = kind != 1
        last_kind = kind

    if layout.size < size:
        disc.gap(source_size - disc.pos, size if last_kind == 1 else layout.size + 28, edge=True)
    return layout.open(complete=encrypt and not missing_update)


def open_nkit(
    source: ROBinary, *, wii: bool, gcz: bool, common_key: bytes | None = None,
) -> BlockStream:
    '''Open an NKit v1 disc of the expected platform and outer encoding.'''
    file = GCZFile(source).open_disc() if gcz else source
    header = bytearray(_read(file, 0, 0x440))
    magic = b'\x5d\x1c\x9e\xa3\0\0\0\0' if wii else b'\0\0\0\0\xc2\x33\x9f\x3d'
    if header[0x18:0x20] != magic or header[0x200:0x208] != _MARKER:
        raise DiscImageError('Invalid NKit v1 disc signature')
    return _open_wii(file, common_key) if wii else _open_gamecube(file, header)
