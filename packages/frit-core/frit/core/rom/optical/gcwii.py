# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Readers for the GCZ, CISO, WBFS, and NFS GameCube and Wii disc image formats.

   Each reader maps the data of a disc to the blocks of an image, as described by Dolphin's readers for these
   formats (Source/Core/DiscIO/CompressedBlob.cpp, CISOBlob.cpp, WbfsBlob.cpp, and NFSBlob.cpp):

   - GCZ images hold the disc in zlib-compressed blocks, each with an Adler-32 checksum of its stored data. All
     header fields are little endian.
   - CISO images hold the used blocks of the disc as is, after a 0x8000-byte header with a map of the used blocks.
   - WBFS images hold a single disc in a WBFS partition, with a table mapping each WBFS sector of the disc to a
     sector of the partition.
   - NFS images are the disc images of Wii titles released for the Wii U, split into files of at most 0xFA00000
     bytes named `hif_000000.nfs`, `hif_000001.nfs`, and so on. The used ranges of 0x8000-byte blocks of the disc
     are stored AES-128-CBC encrypted with the key in the `code/htk.bin` file of the title, with the big endian
     index of each block as the IV of the block.

   Blocks that an image does not store read as zeroes. Also provided is a helper to decrypt the data of Wii
   partition sectors, which frit.native.dolphin accelerates when it is installed.
'''

import io
import struct

from typing import TYPE_CHECKING, Final, Self
lazy import zlib

lazy from threading import Lock

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ...types.exceptions import FRITException
lazy from ...file.expansion import check_expanded_size
lazy from ...types.cache import Cache
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from ...types.file import ROBinary

GCZ_MAGIC: Final = 0xB10BC001
CISO_MAGIC: Final = b'CISO'
WBFS_MAGIC: Final = b'WBFS'
WBFS_MAX_FILES: Final = 10
'''The largest number of files that a WBFS image can be split into.'''
NFS_MAGIC: Final = b'EGGS'
NFS_END_MAGIC: Final = b'SGGE'

#: The size of a full single-layer GameCube Game Disc.
GAMECUBE_DISC_SIZE: Final = 1_459_978_240
#: The sizes of full single-layer and dual-layer Wii Optical Discs.
WII_SL_DISC_SIZE: Final = 4_699_979_776
WII_DL_DISC_SIZE: Final = 8_511_160_320

WII_SECTOR_SIZE: Final = 0x8000
WII_SECTOR_HEADER_SIZE: Final = 0x400
WII_SECTOR_DATA_SIZE: Final = 0x7C00
_WII_IV_OFFSET: Final = 0x3D0

_GCZ_HEADER: Final = struct.Struct('<IIQQII')
_GCZ_UNCOMPRESSED: Final = 1 << 63

_CISO_HEADER_SIZE: Final = 0x8000
_CISO_HEADER: Final = struct.Struct('<4sI')
_CISO_MAP_SIZE: Final = _CISO_HEADER_SIZE - _CISO_HEADER.size

_WBFS_HEADER: Final = struct.Struct('>4sIBB2x')
_WBFS_DISC_HEADER_SIZE: Final = 0x100
#: The number of Wii sectors covered by the sector table of a WBFS disc.
_WBFS_DISC_SECTORS: Final = 143_432 * 2

NFS_BLOCK_SIZE: Final = 0x8000
NFS_MAX_FILE_SIZE: Final = 0xFA0_0000
NFS_FIRST_FILE: Final = 'hif_000000.nfs'
NFS_KEY_PATH: Final = 'code/htk.bin'
_NFS_HEADER_SIZE: Final = 0x200
_NFS_HEADER: Final = struct.Struct('>4sIIII')
_NFS_MAX_RANGES: Final = 61
_NFS_RANGE: Final = struct.Struct('>II')
_NFS_END_MAGIC_OFFSET: Final = 0x1FC

#: The number of blocks the streams keep decoded.
_CACHE_BLOCKS: Final = 8


class DiscImageError(FRITException, ValueError):
    '''Raised when a GCZ, CISO, WBFS, or NFS image is malformed or unsupported.'''
    __slots__ = ()


def _read_exact(file: ROBinary, offset: int, size: int, description: str) -> bytes:
    '''Read exactly `size` bytes at an offset, raising DiscImageError if the file ends first.'''
    file.seek(offset)
    data = file.read(size)

    if len(data) != size:
        raise DiscImageError(f'Truncated {description}')

    return data


def standard_disc_size(used_size: int, block_size: int, *, wii: bool) -> int:
    '''The size of the smallest full GameCube or Wii disc holding data that ends in the block of `block_size` bytes
       ending at `used_size`.

       Images that only record which blocks of a disc they store are read as discs of this size, as a disc does not
       necessarily end at the end of a block. Raises DiscImageError if no disc of the given type is large enough.'''
    sizes = (WII_SL_DISC_SIZE, WII_DL_DISC_SIZE) if wii else (GAMECUBE_DISC_SIZE,)

    for size in sizes:
        if used_size - block_size < size:
            return size

    raise DiscImageError(f'Image holds {used_size} bytes, more than fit on a disc')


class BlockStream:
    '''Seekable read-only ``ROBinary`` stream over the data of a disc stored in blocks of a fixed size.

       `read_block` is called with the index of a block, and returns its data, which may be shorter than `block_size`
       only for the last block. Blocks for which it returns None read as zeroes. The most recently read blocks are
       cached. `complete` indicates whether the stream reproduces every block of the disc.
       Set `overlap_hashing` when reading a block requires substantial decoding work.'''
    __slots__ = (
        '__weakref__',
        '__block_size',
        '__cache',
        '__complete',
        '__pos',
        '__read_block',
        '__size',
        '__overlap_hashing',
    )

    def __init__(
        self: Self,
        size: int,
        block_size: int,
        read_block: Callable[[int], bytes | None],
        *,
        complete: bool = True,
        overlap_hashing: bool = False,
    ) -> None:
        self.__overlap_hashing = overlap_hashing
        self.__complete = complete
        self.__size = size
        self.__block_size = block_size
        self.__read_block = read_block
        self.__pos = 0
        self.__cache = Cache[int, bytes](maxsize=_CACHE_BLOCKS)

    @property
    def _overlap_hashing(self: Self) -> bool:
        return self.__overlap_hashing

    @property
    def complete(self: Self) -> bool:
        '''Whether the stream reproduces every block of the original disc.'''
        return self.__complete

    @property
    def size(self: Self) -> int:
        '''The size of the data.'''
        return self.__size

    def tell(self: Self) -> int:
        return self.__pos

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            new_pos = offset
        elif whence == io.SEEK_CUR:
            new_pos = self.__pos + offset
        elif whence == io.SEEK_END:
            new_pos = self.__size + offset
        else:
            raise ValueError(f'Invalid whence value: {whence}')

        if new_pos < 0:
            raise ValueError('Negative seek position')

        self.__pos = new_pos
        return self.__pos

    def __block(self: Self, index: int) -> bytes:
        cached = self.__cache.get(index)

        if cached is not None:
            return cached

        data = self.__read_block(index)
        size = min(self.__block_size, self.__size - index * self.__block_size)
        block = bytes(size) if data is None else data[:size].ljust(size, b'\0')
        self.__cache[index] = block
        return block

    def read(self: Self, size: int = -1) -> bytes:
        if self.__pos >= self.__size or size == 0:
            return b''

        end = self.__size if size < 0 else min(self.__size, self.__pos + size)
        out = bytearray()
        pos = self.__pos

        while pos < end:
            index, in_block = divmod(pos, self.__block_size)
            block = self.__block(index)
            take = min(end - pos, len(block) - in_block)
            out.extend(block[in_block:in_block + take])
            pos += take

        self.__pos = pos
        return bytes(out)


class GCZFile:
    '''Parser for GCZ disc images.'''
    __slots__ = (
        '__block_size',
        '__checksums',
        '__compressed_size',
        '__data_offset',
        '__disc_size',
        '__file',
        '__file_lock',
        '__pointers',
        '__sub_type',
    )

    def __init__(self: Self, file: ROBinary) -> None:
        self.__file = file
        self.__file_lock = Lock()
        size = file.seek(0, io.SEEK_END)
        magic, sub_type, compressed_size, disc_size, block_size, n_blocks = _GCZ_HEADER.unpack(
            _read_exact(file, 0, _GCZ_HEADER.size, 'GCZ header'),
        )

        if magic != GCZ_MAGIC:
            raise DiscImageError('Invalid GCZ magic')

        if n_blocks == 0 or block_size == 0:
            raise DiscImageError('GCZ image has no blocks')

        if disc_size > n_blocks * block_size:
            raise DiscImageError('GCZ disc size exceeds the size of its blocks')

        table = _read_exact(file, _GCZ_HEADER.size, n_blocks * 12, 'GCZ block table')
        check_expanded_size(disc_size)
        self.__data_offset = _GCZ_HEADER.size + n_blocks * 12

        if self.__data_offset + compressed_size > size:
            raise DiscImageError('GCZ data extends beyond the end of the image')

        # The types of values unpacked by struct are only known at runtime.
        self.__pointers: tuple[int, ...] = struct.unpack_from(f'<{n_blocks}Q', table)
        self.__checksums: tuple[int, ...] = struct.unpack_from(f'<{n_blocks}I', table, n_blocks * 8)
        self.__sub_type: int = sub_type
        self.__compressed_size: int = compressed_size
        self.__disc_size: int = disc_size
        self.__block_size: int = block_size

        for index in range(n_blocks):
            start, end = self.__extent(index)

            if not start <= end <= compressed_size:
                raise DiscImageError(f'Invalid GCZ block pointer for block {index}')

            if self.__pointers[index] & _GCZ_UNCOMPRESSED and end - start != block_size:
                raise DiscImageError(f'Uncompressed GCZ block {index} has the wrong size')

    def __extent(self: Self, index: int) -> tuple[int, int]:
        '''The start and end of the stored data of a block, relative to the start of the data.'''
        start = self.__pointers[index] & ~_GCZ_UNCOMPRESSED
        end = self.__pointers[index + 1] & ~_GCZ_UNCOMPRESSED if index + 1 < len(self.__pointers) else self.__compressed_size
        return start, end

    @property
    def sub_type(self: Self) -> int:
        '''The sub type of the image, which Dolphin sets to 0 for GameCube discs and 1 for Wii discs.'''
        return self.__sub_type

    @property
    def disc_size(self: Self) -> int:
        '''The size of the disc.'''
        return self.__disc_size

    @property
    def block_size(self: Self) -> int:
        '''The size of the blocks of the disc.'''
        return self.__block_size

    def read_block(self: Self, index: int) -> bytes:
        '''Read, check, and decompress one block of the disc.

           Raises DiscImageError if the checksum of the stored data does not match, or if it does not decompress to
           a whole block.'''
        start, end = self.__extent(index)
        with self.__file_lock:
            data = _read_exact(self.__file, self.__data_offset + start, end - start, f'GCZ block {index}')

        if zlib.adler32(data) != self.__checksums[index]:
            raise DiscImageError(f'GCZ block {index} checksum mismatch')

        if self.__pointers[index] & _GCZ_UNCOMPRESSED:
            return data

        try:
            check_expanded_size(self.__block_size)
            decompressor = zlib.decompressobj()
            block = decompressor.decompress(data, self.__block_size)
        except zlib.error as exc:
            raise DiscImageError(f'GCZ block {index} is corrupt: {exc}') from exc

        if len(block) != self.__block_size:
            raise DiscImageError(f'GCZ block {index} does not decompress to a whole block')

        return block

    def open_disc(self: Self) -> BlockStream:
        '''Return a seekable read-only stream of the disc.'''
        return BlockStream(self.__disc_size, self.__block_size, self.read_block, overlap_hashing=True)


class CISOFile:
    '''Parser for CISO disc images.'''
    __slots__ = (
        '__block_size',
        '__file',
        '__file_lock',
        '__map',
        '__used_blocks',
    )

    def __init__(self: Self, file: ROBinary) -> None:
        self.__file = file
        self.__file_lock = Lock()
        header = _read_exact(file, 0, _CISO_HEADER_SIZE, 'CISO header')
        magic, block_size = _CISO_HEADER.unpack_from(header)

        if magic != CISO_MAGIC:
            raise DiscImageError('Invalid CISO magic')

        if block_size == 0:
            raise DiscImageError('Invalid CISO block size')

        flags = header[_CISO_HEADER.size:]

        if any(flag > 1 for flag in flags):
            raise DiscImageError('Invalid CISO block map')

        stored: list[int | None] = []
        count = 0

        for flag in flags:
            stored.append(count if flag else None)
            count += flag

        size = file.seek(0, io.SEEK_END)

        if _CISO_HEADER_SIZE + count * block_size > size:
            raise DiscImageError('CISO data extends beyond the end of the image')

        self.__block_size: int = block_size
        self.__map = tuple(stored)
        self.__used_blocks = max((index + 1 for index, flag in enumerate(flags) if flag), default=0)

    @property
    def block_size(self: Self) -> int:
        '''The size of the blocks of the disc.'''
        return self.__block_size

    @property
    def used_size(self: Self) -> int:
        '''The offset of the end of the last block that the image stores.'''
        return self.__used_blocks * self.__block_size

    def read_block(self: Self, index: int) -> bytes | None:
        '''Read one block of the disc, or return None if the image does not store it.'''
        stored = self.__map[index] if index < len(self.__map) else None

        if stored is None:
            return None

        with self.__file_lock:
            return _read_exact(self.__file, _CISO_HEADER_SIZE + stored * self.__block_size, self.__block_size, f'CISO block {index}')

    def open_disc(self: Self, size: int) -> BlockStream:
        '''Return a seekable read-only stream of the first `size` bytes of the disc.'''
        check_expanded_size(size)
        blocks = -(-size // self.__block_size)
        complete = blocks <= len(self.__map) and all(index is not None for index in self.__map[:blocks])
        return BlockStream(size, self.__block_size, self.read_block, complete=complete)


class WBFSFile:
    '''Parser for WBFS images holding a single disc.

       `files` holds the opened files of the image in order, starting with the `.wbfs` file, which holds the WBFS
       header. As for Dolphin, the data of the files is concatenated, and the size of the WBFS partition given in the
       header must not be smaller than the size of the files together. Images split into several files are named with the
       extensions `.wbfs` and `.wbf1` through `.wbf9`, so there can be at most `WBFS_MAX_FILES` files.

       Unlike in Dolphin, files at the end that lie entirely beyond the WBFS partition are ignored, such as those left
       over from another image with the same name. `file_count` is the number of files that are used.

       If the files hold less data than the WBFS partition, as when files of the image are missing, the image is
       still parsed, `missing_size` is the size of the data that is missing, and WBFS sectors of the disc that lie in
       that data raise DiscImageError when they are read.'''
    __slots__ = (
        '__ranges',
        '__sector_size',
        '__size',
        '__stored',
        '__table',
    )

    def __init__(self: Self, files: Sequence[ROBinary]) -> None:
        if not files:
            raise DiscImageError('WBFS image has no files')

        if len(files) > WBFS_MAX_FILES:
            raise DiscImageError(f'WBFS images have at most {WBFS_MAX_FILES} files')

        ranges = []
        stored = 0

        for file in files:
            with stream_lock(file):
                size = file.seek(0, io.SEEK_END)

            ranges.append((stored, size, file))
            stored += size

        self.__ranges: tuple[tuple[int, int, ROBinary], ...] = tuple(ranges)
        self.__stored = stored
        magic, hd_sectors, hd_shift, wbfs_shift = _WBFS_HEADER.unpack(self.__read(0, _WBFS_HEADER.size, 'WBFS header'))

        if magic != WBFS_MAGIC:
            raise DiscImageError('Invalid WBFS magic')

        if not 9 <= hd_shift <= wbfs_shift < 64:
            raise DiscImageError('Invalid WBFS sector sizes')

        hd_sector_size = 1 << hd_shift
        sector_size = 1 << wbfs_shift
        partition_size = hd_sectors * hd_sector_size

        while len(ranges) > 1 and ranges[-1][0] >= partition_size:
            stored -= ranges.pop()[1]

        self.__ranges = tuple(ranges)
        self.__stored = stored

        if partition_size < stored:
            raise DiscImageError('WBFS partition size does not match the size of the image')

        if sector_size < WII_SECTOR_SIZE:
            raise DiscImageError('WBFS sectors are smaller than Wii sectors')

        if self.__read(_WBFS_HEADER.size, 1, 'WBFS disc table')[0] == 0:
            raise DiscImageError('WBFS image holds no disc')

        n_sectors = -(-_WBFS_DISC_SECTORS * WII_SECTOR_SIZE // sector_size)
        table_data = self.__read(hd_sector_size + _WBFS_DISC_HEADER_SIZE, n_sectors * 2, 'WBFS sector table')
        table = struct.unpack(f'>{n_sectors}H', table_data)

        if any(entry * sector_size + sector_size > partition_size for entry in table):
            raise DiscImageError('WBFS sector lies beyond the end of the image')

        self.__size: int = partition_size
        self.__sector_size: int = sector_size
        self.__table: tuple[int, ...] = table

    def __read(self: Self, offset: int, size: int, description: str) -> bytes:
        '''Read exactly `size` bytes at an offset in the concatenated data of the files of the image.

           Raises DiscImageError if the data is not held by the files.'''
        out = bytearray()

        for base, length, file in self.__ranges:
            if len(out) == size:
                break

            position = offset + len(out)

            if not base <= position < base + length:
                continue

            count = min(size - len(out), base + length - position)

            with stream_lock(file):
                file.seek(position - base)
                chunk = file.read(count)

            out.extend(chunk)

            if len(chunk) != count:
                break

        if len(out) != size:
            raise DiscImageError(f'Truncated {description}')

        return bytes(out)

    @property
    def file_count(self: Self) -> int:
        '''The number of files, from the start of `files`, that hold data of the WBFS partition.'''
        return len(self.__ranges)

    @property
    def missing_size(self: Self) -> int:
        '''The size of the data of the WBFS partition that the files of the image do not hold.'''
        return self.__size - self.__stored

    @property
    def sector_size(self: Self) -> int:
        '''The size of the WBFS sectors of the disc.'''
        return self.__sector_size

    @property
    def used_size(self: Self) -> int:
        '''The offset of the end of the last WBFS sector of the disc that the image stores.'''
        return max((index + 1 for index, entry in enumerate(self.__table) if entry), default=0) * self.__sector_size

    def __available(self: Self, entry: int) -> bool:
        return entry * self.__sector_size + self.__sector_size <= self.__stored

    def read_block(self: Self, index: int) -> bytes | None:
        '''Read one WBFS sector of the disc, or return None if the image does not store it.

           Sector 0 of the partition holds the WBFS header, so a table entry of 0 marks a sector that is not stored.
           Raises DiscImageError if the sector is stored in data that the files of the image do not hold.'''
        entry = self.__table[index] if index < len(self.__table) else 0

        if entry == 0:
            return None

        if not self.__available(entry):
            raise DiscImageError(f'WBFS sector {index} is stored in a missing file of the image')

        return self.__read(entry * self.__sector_size, self.__sector_size, f'WBFS sector {index}')

    def open_disc(self: Self, size: int) -> BlockStream:
        '''Return a seekable read-only stream of the first `size` bytes of the disc.

           The stream is complete only if it reproduces every block of the disc, so that no sectors are missing.'''
        check_expanded_size(size)
        sectors = -(-size // self.__sector_size)
        complete = sectors <= len(self.__table) and all(entry and self.__available(entry) for entry in self.__table[:sectors])
        return BlockStream(size, self.__sector_size, self.read_block, complete=complete)


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def decrypt_nfs_blocks(key: bytes, data: bytes, first_block: int) -> bytes:
    '''Decrypt consecutive 0x8000-byte NFS blocks, the first of which is block `first_block` of the disc.'''
    if len(key) != 16 or len(data) % NFS_BLOCK_SIZE or first_block < 0:
        raise DiscImageError('Invalid NFS decryption arguments')

    try:
        from frit.native.dolphin import CryptoError, DecodeError, decrypt_nfs_blocks as native
    except ImportError:
        pass
    else:
        try:
            return native(key, data, first_block)
        except (CryptoError, DecodeError) as exc:  # pragma: no cover
            raise DiscImageError(str(exc)) from exc

    return b''.join(
        _aes_cbc_decrypt(key, bytes(8) + (first_block + index).to_bytes(8, 'big'), data[offset:offset + NFS_BLOCK_SIZE])
        for index, offset in enumerate(range(0, len(data), NFS_BLOCK_SIZE))
    )


def decrypt_wii_sectors(key: bytes, data: bytes) -> bytes:
    '''Decrypt the data of consecutive encrypted 0x8000-byte Wii partition sectors.

       Returns the 0x7C00 bytes of data of each sector, decrypted with the IV stored at offset 0x3D0 of its encrypted
       hash header.'''
    if len(key) != 16 or len(data) % WII_SECTOR_SIZE:
        raise DiscImageError('Invalid Wii sector decryption arguments')

    try:
        from frit.native.dolphin import CryptoError, DecodeError, decrypt_wii_sectors as native
    except ImportError:
        pass
    else:
        try:
            return native(key, data)
        except (CryptoError, DecodeError) as exc:  # pragma: no cover
            raise DiscImageError(str(exc)) from exc

    return b''.join(
        _aes_cbc_decrypt(
            key,
            data[offset + _WII_IV_OFFSET:offset + _WII_IV_OFFSET + 16],
            data[offset + WII_SECTOR_HEADER_SIZE:offset + WII_SECTOR_SIZE],
        )
        for offset in range(0, len(data), WII_SECTOR_SIZE)
    )


class NFSFile:
    '''Parser for NFS disc images.

       `files` holds the opened files of the image, starting with `hif_000000.nfs`, and `key` the 16-byte key from the
       `code/htk.bin` file of the title.'''
    __slots__ = (
        '__file_lock',
        '__files',
        '__key',
        '__ranges',
    )

    def __init__(self: Self, files: Sequence[ROBinary], key: bytes) -> None:
        self.__file_lock = Lock()
        if not files:
            raise DiscImageError('NFS image has no files')

        if len(key) != 16:
            raise DiscImageError('Invalid NFS key length')

        header = _read_exact(files[0], 0, _NFS_HEADER_SIZE, 'NFS header')
        magic, _version, _unknown1, _unknown2, n_ranges = _NFS_HEADER.unpack_from(header)

        if magic != NFS_MAGIC or header[_NFS_END_MAGIC_OFFSET:] != NFS_END_MAGIC:
            raise DiscImageError('Invalid NFS magic')

        ranges = tuple(
            _NFS_RANGE.unpack_from(header, _NFS_HEADER.size + index * _NFS_RANGE.size)
            for index in range(min(n_ranges, _NFS_MAX_RANGES))
        )
        stored = sum(count for _, count in ranges) * NFS_BLOCK_SIZE

        if sum(file.seek(0, io.SEEK_END) for file in files) < _NFS_HEADER_SIZE + stored:
            raise DiscImageError('NFS image is missing data')

        self.__files = tuple(files)
        self.__key = key
        self.__ranges: tuple[tuple[int, int], ...] = ranges

    @staticmethod
    def file_count(first: ROBinary) -> int:
        '''The number of files of the image starting with `first`, which must be `hif_000000.nfs`.'''
        header = _read_exact(first, 0, _NFS_HEADER_SIZE, 'NFS header')
        magic, _version, _unknown1, _unknown2, n_ranges = _NFS_HEADER.unpack_from(header)

        if magic != NFS_MAGIC:
            raise DiscImageError('Invalid NFS magic')

        blocks: int = sum(
            _NFS_RANGE.unpack_from(header, _NFS_HEADER.size + index * _NFS_RANGE.size)[1]
            for index in range(min(n_ranges, _NFS_MAX_RANGES))
        )
        return max(1, -(-(_NFS_HEADER_SIZE + blocks * NFS_BLOCK_SIZE) // NFS_MAX_FILE_SIZE))

    @property
    def used_size(self: Self) -> int:
        '''The offset of the end of the last block of the disc that the image stores.'''
        return max((start + count for start, count in self.__ranges), default=0) * NFS_BLOCK_SIZE

    def __physical_block(self: Self, index: int) -> int | None:
        physical = 0

        for start, count in self.__ranges:
            if start <= index < start + count:
                return physical + index - start

            physical += count

        return None

    def __read_physical(self: Self, offset: int, size: int) -> bytes:
        '''Read data at an offset in the concatenated data of the files of the image.'''
        out = bytearray()
        file_index, in_file = divmod(offset, NFS_MAX_FILE_SIZE)

        while len(out) < size:
            if file_index >= len(self.__files):
                raise DiscImageError('NFS image is missing data')

            file = self.__files[file_index]
            with self.__file_lock:
                file.seek(in_file)
                chunk = file.read(min(size - len(out), NFS_MAX_FILE_SIZE - in_file))

            if not chunk:
                raise DiscImageError('NFS image is missing data')

            out.extend(chunk)
            file_index += 1
            in_file = 0

        return bytes(out)

    def read_block(self: Self, index: int) -> bytes | None:
        '''Read and decrypt one block of the disc, or return None if the image does not store it.'''
        physical = self.__physical_block(index)

        if physical is None:
            return None

        data = self.__read_physical(_NFS_HEADER_SIZE + physical * NFS_BLOCK_SIZE, NFS_BLOCK_SIZE)
        return decrypt_nfs_blocks(self.__key, data, index)

    def open_disc(self: Self, size: int) -> BlockStream:
        '''Return a seekable read-only stream of the first `size` bytes of the disc.'''
        # NFS stores decrypted Wii partitions and cannot restore the original sectors.
        return BlockStream(size, NFS_BLOCK_SIZE, self.read_block, complete=False, overlap_hashing=True)
