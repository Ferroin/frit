# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only ISO 9660 (interchange levels 1–3), Joliet, Rock Ridge, and ISO 13490 filesystems.

   ISO9660Image accepts a seekable binary stream without taking ownership of it.
   Joliet takes precedence over the primary hierarchy, unless the primary hierarchy
   uses Rock Ridge. Children are case-sensitive; file version suffixes and an empty
   final extension are removed from ISO 9660 names. Romeo names, which may be up to
   128 characters long and use any characters, are accepted in the primary hierarchy
   and decoded as ISO 8859-1. Directory records are scanned
   incrementally and cached, including unsuccessful lookups. Unsupported extensions
   contribute no names, permissions, links, or alternate file contents.

   The SUSP framework (IEEE P1281 1.12) is interpreted in full. Rock Ridge (IEEE
   P1282 1.12, and the PX entries of RRIP 1.10) provides Alternate Names, POSIX
   attributes as `mode`, `nlink`, `uid`, `gid`, `ino` and `rdev` metadata, TF time
   stamps, symbolic links, relocated directories, and sparse files. Amiga Rock Ridge
   AS entries provide `amiga_protection` and `amiga_comment` metadata. Apple extensions
   provide `file_type` and `aux_type` (ProDOS), or `hfs_type`, `hfs_creator` and
   `finder_flags` (HFS) metadata, and an Associated File preceding a file with the
   same identifier is its `resource_fork`. Files compressed
   with zisofs, or with zisofs2 using zlib, xz, Zstandard or bzip2, are decompressed
   transparently; zisofs2 LZ4 compression is not supported. Symbolic links
   are files without data whose target is the `symlink_target` metadata; they are
   not resolved. Relocated directories appear only at their original location.

   ISO 13490 (ECMA-168 part 3) volumes without ECMA-119 volume descriptors are read
   from the file set of the prevailing Primary Volume Descriptor, using its path table,
   ECMA-119 and ECMA-168 directories, and the FC and MF extended attributes. Alias files
   are reported as symbolic links, and other extended attributes, associated files, and
   file sections on other volumes are not supported. When ECMA-119 volume descriptors
   are also present, the ECMA-119 hierarchy is used.

   Deviation from ECMA-119: the Volume Space Size recorded in the volume descriptor
   may exceed the size of the stream. On mixed-mode CDs, where the filesystem is in
   a data track followed by audio tracks, the recorded size may cover the whole disc
   rather than just the data track, as has been observed with PlayStation disc images.
   Only the dual-endian encoding of the field is validated. For the same reason, files
   recorded in such filesystems may lie in sectors after the data track, such as the
   padding files found on some PlayStation disc images. Directory extents outside the
   stream are rejected when the directory is listed, but file extents outside it are
   accepted, and reading data from them raises ValueError.

   A filesystem may be recorded in a session or area that does not start at the
   beginning of the disc, such as the high-density area of a GD-ROM. Its volume
   descriptors are then located relative to the start of that session, while the
   locations of its extents remain relative to the start of the disc, as ECMA-119
   section 6.1.2 numbers logical sectors from the start of the volume. Such a
   filesystem is read by providing a stream covering the disc from its start, and
   the offset of the session within it.

   This module intentionally does not use libarchive through frit.native.archive,
   even though it can read ISO 9660 images:

   - It exposes neither the location of file extents, which extent_offset requires,
     nor seekable file data.
   - It reads the complete directory hierarchy before returning the first entry.
     That makes listing a whole image several times faster than this module, but
     looking up individual files, which is how images are used here, slower.
   - It ignores interleaving and extended attribute records, and reports files
     sharing an extent as hard links, without any indication that it did so, so
     its results cannot be trusted or checked for images that use those features.
   - It does not report unsupported extensions, and diagnoses malformed images
     differently, so results would depend on whether an optional package is
     installed.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bz2',
    'dataclasses',
    'lzma',
    'zlib',
    'frit.core.rom.fs._timestamps',
    'frit.core.rom.fs._filesystem',
    'frit.core.rom.base',
    'frit.core.types.frozen',
    'typing',
    'warnings',
)

import bz2
import lzma
import warnings
import zlib

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
from ._timestamps import iso_long_timestamp, iso_short_timestamp, iso_timestamp
from ..base import ROMFSDir, ROMFSFile, ROMFSImage
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ...types.file import ROBinary

# Bounds on the SUSP continuation areas followed from a single System Use field.
_MAX_CONTINUATION_AREAS: Final = 64
_MAX_CONTINUATION_BYTES: Final = 0x10000

# RRIP 1.12 section 4.1 and RRIP 1.09 System Use Entry signatures.
_ROCK_RIDGE: Final = frozenset((b'RR', b'PX', b'PN', b'SL', b'NM', b'CL', b'PL', b'RE', b'TF', b'SF'))

# Metadata keys of the RRIP 1.12 section 4.1.6 TF timestamps, in flag bit order.
_TF_KEYS: Final = ('created', 'modified', 'accessed', 'changed', 'backed_up', 'expires', 'effective')

# zisofs and zisofs2 "File Header" magic numbers, and zisofs2 "Supported compressors".
_ZISOFS_MAGIC: Final = bytes.fromhex('37e45396c9dbd607')
_ZISOFS2_MAGIC: Final = bytes.fromhex('ef2255a1bc1b95a0')
_ZISOFS2_ALGORITHMS: Final = frozendict({1: 'zlib', 2: 'xz', 3: 'lz4', 4: 'zstd', 5: 'bzip2'})
_ZISOFS2_NAMES: Final = frozendict({b'PZ': 'zlib', b'XZ': 'xz', b'L4': 'lz4', b'ZD': 'zstd', b'B2': 'bzip2'})

# ECMA-168 part 2 section 8.3 and ECMA-167 part 2 Volume Structure Descriptor identifiers, other than CD001.
_RECOGNITION: Final = frozenset((b'BEA01', b'TEA01', b'CDW02', b'NSR02', b'NSR03', b'BOOT2'))

# Display names of the extensions identified by recognized SUSP ER Extension Identifiers.
_EXTENSION_NAMES: Final = frozendict({
    'RRIP_1991A': 'Rock Ridge',
    'IEEE_P1282': 'Rock Ridge',
    'IEEE_1282': 'Rock Ridge',
})

# Display names of the extensions that are supported.
_SUPPORTED_EXTENSIONS: Final = frozenset(('Rock Ridge',))


@dataclass(slots=True, kw_only=True)
class _RockRidge:
    '''Rock Ridge information from the System Use Area of a directory record.'''
    name: str | None = None
    symlink: str | None = None
    child: int | None = None
    relocated: bool = False
    sparse: bytes | None = None
    zisofs: bytes | None = None
    metadata: dict[str, object] = field(default_factory=dict)


class ISO9660File(_FilesystemFile['ISO9660Image']):
    '''An independently seekable file, including multi-extent and interleaved files.'''
    __slots__ = ()

    FORMAT: ClassVar[str] = 'ISO 9660'

    def __init__(self: Self, image: ISO9660Image, extents: tuple[_Extent, ...], name: str) -> None:
        super().__init__(image._source, image, extents, name)
        self._stat_metadata['extent_offset'] = self.extent_offset

    @property
    def extent_offset(self: Self) -> int | None:
        '''Byte offset within the image of the start of the file's first extent, or None if no extent is recorded.'''
        return self._extents[0].start if self._extents else None


@dataclass(frozen=True, slots=True, kw_only=True)
class _Zisofs:
    '''Parameters of a zisofs or zisofs2 compressed file, from its ZF or Z2 entry.'''
    version: int
    algorithm: str
    header_words: int
    block_log: int
    size: int


class ISO9660CompressedFile(ISO9660File):
    '''A zisofs or zisofs2 compressed file, read as its uncompressed contents.

       The extents, and therefore extent_offset, are those of the compressed data,
       whose size is reported as `compressed_size` metadata. Blocks are decompressed
       when read, and the most recently read block is cached. Malformed compressed
       data raises ValueError when it is read.'''
    __slots__ = ('_raw', '_zisofs', '_pointers', '_cache')

    def __init__(self: Self, image: ISO9660Image, extents: tuple[_Extent, ...], name: str, zisofs: _Zisofs) -> None:
        super().__init__(image, extents, name)
        self._raw = _Stream(image._source, extents, name)
        self._zisofs = zisofs
        self._size = zisofs.size
        self._pointers: tuple[int, ...] | None = None
        self._cache = (-1, b'')
        self._stat_metadata.update(size=zisofs.size, compressed_size=self._raw.size,
                                   compression='zisofs' if zisofs.version == 1 else f'zisofs2-{zisofs.algorithm}')

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.size - self._position)
        if size >= 0:
            remaining = min(size, remaining)
        chunks = []
        while remaining:
            index, offset = divmod(self._position, 1 << self._zisofs.block_log)
            chunk = self._block(index)[offset:offset + remaining]
            chunks.append(chunk)
            self._position += len(chunk)
            remaining -= len(chunk)
        return b''.join(chunks)

    def _raw_read(self: Self, offset: int, size: int) -> bytes:
        if offset + size > self._raw.size:
            raise ValueError('Truncated zisofs file data')
        self._raw.seek(offset)
        return self._raw.read(size)

    def _load_pointers(self: Self) -> tuple[int, ...]:
        '''Read and validate the file header and block pointers (zisofs and zisofs2 "File Header" and "Block Pointers").'''
        zisofs = self._zisofs
        header = self._raw_read(0, zisofs.header_words * 4)
        if zisofs.version == 1:
            valid = (header[:8] == _ZISOFS_MAGIC and int.from_bytes(header[8:0xc], 'little') == zisofs.size
                     and header[0xc] == zisofs.header_words and header[0xd] == zisofs.block_log)
            width = 4
        else:
            valid = (header[:9] == _ZISOFS2_MAGIC + b'\x00' and header[9] == zisofs.header_words
                     and _ZISOFS2_ALGORITHMS.get(header[0xa]) == zisofs.algorithm and header[0xb] == zisofs.block_log
                     and int.from_bytes(header[0xc:0x14], 'little') == zisofs.size)
            width = 8
        if not valid:
            raise ValueError('Invalid zisofs file header')
        count = -(-zisofs.size >> zisofs.block_log) + 1
        data = self._raw_read(len(header), count * width)
        pointers = tuple(int.from_bytes(data[index:index + width], 'little') for index in range(0, len(data), width))
        if any(start > end for start, end in zip(pointers, pointers[1:])):
            raise ValueError('Invalid zisofs block pointers')
        return pointers

    def _block(self: Self, index: int) -> bytes:
        if self._cache[0] == index:
            return self._cache[1]
        if self._pointers is None:
            self._pointers = self._load_pointers()
        block_size = 1 << self._zisofs.block_log
        expected = min(block_size, self.size - index * block_size)
        start, end = self._pointers[index], self._pointers[index + 1]
        # A zero-length block represents a block full of zeros.
        data = _decompress(self._zisofs.algorithm, self._raw_read(start, end - start), expected) if end > start else bytes(expected)
        if len(data) != expected:
            raise ValueError('Invalid zisofs compressed block')
        self._cache = (index, data)
        return data


def _decompress(algorithm: str, data: bytes, expected: int) -> bytes:
    '''Decompress one block, producing at most one byte more than expected so that oversized blocks are detected cheaply.'''
    try:
        match algorithm:
            case 'zlib':
                return zlib.decompressobj().decompress(data, expected + 1)
            case 'xz':
                return lzma.LZMADecompressor(lzma.FORMAT_XZ).decompress(data, expected + 1)
            case 'bzip2':
                return bz2.BZ2Decompressor().decompress(data, expected + 1)
        from compression.zstd import ZstdDecompressor, ZstdError
        try:
            return ZstdDecompressor().decompress(data, expected + 1)
        except ZstdError as error:
            raise ValueError(f'Invalid zisofs compressed block: {error}') from error
    except (zlib.error, lzma.LZMAError, OSError, EOFError) as error:
        raise ValueError(f'Invalid zisofs compressed block: {error}') from error


def _zstd_available() -> bool:
    try:
        import compression.zstd  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass(frozen=True, slots=True, kw_only=True)
class _PathTableRecord:
    '''An ECMA-168 Path Table Record, with the number of its parent directory and the extent of its directory.'''
    record: bytes
    parent: int
    extent: _Extent


class ISO13490Directory(_Directory['ISO9660Image']):
    '''A directory of an ECMA-168 file set, identified by its directory number in the path table.'''
    __slots__ = ()

    def __init__(self: Self, image: ISO9660Image, number: int, name: str) -> None:
        super().__init__(image, image._ecma168_children(number), name)


class ISO9660Directory(_Directory['ISO9660Image']):
    '''A directory whose children are read only when requested.

       `ancestors` holds the extent locations of this directory and every
       directory above it, so that a directory referring back to one of
       them is detected when it is reached.'''
    __slots__ = ()

    def __init__(self: Self, image: ISO9660Image, extent: _Extent, name: str, ancestors: frozenset[int | None]) -> None:
        super().__init__(image, image._children(extent, ancestors), name)


class ISO9660Image(_Stream, ROMFSImage):
    '''An ISO 9660 filesystem over an arbitrary read-only seekable binary stream.

       Malformed structures and missing ISO 9660 primary descriptors raise ValueError.
       Warnings are issued once per extension type per image, as metadata is visited.
       SUSP continuation areas followed from one System Use field are limited in
       number and total size, and a RuntimeWarning is issued when a limit is reached.
       Only cooked filesystem sectors are accepted (not raw CD sector framing).

       `session_start` is the byte offset within the stream of the start of the
       session holding the volume descriptors, as described in the module docstring.
       It must be a multiple of 2048, or ValueError is raised.
    '''
    FORMAT: ClassVar[str] = 'ISO 9660'

    __slots__ = (
        '_block_size', '_joliet', '_warned', '_children_map', '_susp_skip', '_susp_extensions', '_root', '_loaded', '_volume_sequence',
        '_primary', '_path_table', '_charset',
    )

    def __init__(self: Self, file: ROBinary, *, session_start: int = 0) -> None:
        if session_start < 0 or session_start % 0x800:
            raise ValueError('Invalid ISO 9660 session start')
        size = file.seek(0, 2)
        super().__init__(file, (_Extent(start=0, size=size),), '')
        self._warned: set[str] = set()
        self._susp_skip = 0
        primary = None
        joliet = None
        # ECMA-168 part 3 section 9.1.7: the prevailing Primary Volume Descriptor is that of the last CD-WO Extended Area.
        prevailing = None
        terminated = False
        # Volume descriptors always occupy 2048-byte logical sectors, irrespective
        # of the logical block size used for extents.
        for offset in range(session_start + 0x8000, size, 0x800):
            descriptor = self._at(offset, 0x800)
            identifier = descriptor[1:6]
            if identifier in _RECOGNITION:
                if identifier == b'CDW02' and descriptor[0] == 1 and descriptor[6] == 2:
                    prevailing = descriptor
                continue
            if identifier != b'CD001':
                if prevailing is not None and primary is None:
                    break
                raise ValueError('Invalid ISO 9660 volume descriptor identifier')
            kind = descriptor[0]
            if kind == 0xff:
                terminated = True
                break
            if descriptor[6] != 1:
                continue
            if kind == 1 and primary is None:
                primary = descriptor
            elif kind == 2 and descriptor[0x58:0x5b] in (b'%/@', b'%/C', b'%/E'):
                if joliet is None or descriptor[0x5a] > joliet[0x5a]:
                    joliet = descriptor
        # A volume recognition area holding only CD-WO Extended Areas has no ECMA-119 terminator.
        if not terminated and (prevailing is None or primary is not None):
            raise ValueError('Missing ISO 9660 volume descriptor terminator')
        self._susp_extensions: tuple[str, ...] = ()
        self._path_table: tuple[_PathTableRecord, ...] = ()
        self._charset = 0
        if primary is None:
            if prevailing is None:
                raise ValueError('Missing ISO 9660 primary volume descriptor')
            self._joliet = False
            self._loaded = True
            self._primary = None
            self._select_ecma168(prevailing)
            return
        self._joliet = joliet is not None
        self._name = self._decode((joliet or primary)[0x28:0x48]).rstrip(' \x00')
        self._loaded = False
        self._primary = (primary, joliet) if joliet is not None else None
        self._root = self._select(joliet or primary)
        self._children_map = _Children(self._root_children())

    def _select_ecma168(self: Self, primary: bytes) -> None:
        '''Use the file set of an ECMA-168 part 3 volume, from its prevailing Primary Volume Descriptor.

           The prevailing End Transaction Descriptor identifies the prevailing File System
           Descriptor Set (ECMA-168 part 3 sections 10.1 and 10.4), whose first File Set
           Descriptor gives the character set of identifiers (section 12.1), and the path
           table of that file set, whose first record is the root directory (section 13.3).'''
        block_size = self._both(primary, 0x110, 4)
        if block_size < 0x200 or block_size & (block_size - 1) or 0x800 % block_size:
            raise ValueError('Invalid ISO 13490 logical block size')
        self._block_size = block_size
        self._volume_sequence = self._both(primary, 0x10c, 2)
        self._name = self._dstring(primary[0x68:0x88], primary[8])
        transaction = self._at(self._both(primary, 0x120, 4) * 0x800, 0x800)
        if transaction[:7] != b'\x06CDW02\x02':
            raise ValueError('Invalid ISO 13490 End Transaction Descriptor')
        offset = self._both(transaction, 0x58, 4) * 0x800
        while True:
            descriptor = self._at(offset, 0x800)
            if descriptor[1:7] != b'CDW02\x02' or descriptor[0] == 0xff:
                raise ValueError('Missing ISO 13490 File Set Descriptor')
            if descriptor[0] == 3 and self._both(descriptor, 0xa8, 2) == 1:
                self._charset = descriptor[0x48]
                break
            offset += 0x800
        information = transaction[0x190:0x290]
        location, length = self._both(information, 2, 4), self._both(information, 0xa, 4)
        if information[0x19] & 2:
            # Section 13.3.4: a Path Tables Location Directory identifies the path table
            # of each file set by its File Set Descriptor Sequence Number.
            for record in self._part3_records(self._block_extent(location, length)):
                if record[0x20] == 4 and record[0x21:0x25] == b'\x01\x00\x00\x01':
                    location, length = self._both(record, 2, 4), self._both(record, 0xa, 4)
                    break
            else:
                raise ValueError('Missing ISO 13490 path table')
        self._path_table = self._read_path_table(self._block_extent(location, length))
        root = self._path_table[0]
        self._stat_metadata.update(iso_timestamp(root.record[0x12:0x19]), size=root.extent.size)
        self._stat_metadata['susp_extensions'] = ()
        self._root = root.extent
        self._children_map = _Children(self._ecma168_children(1))

    def _block_extent(self: Self, location: int, size: int) -> _Extent:
        start = location * self._block_size
        if start + size > self.size:
            raise ValueError('ISO 13490 extent outside image')
        return _Extent(start=start, size=size)

    def _dstring(self: Self, data: bytes, charset: int) -> str:
        '''Decode a dstring (ECMA-168 part 1 section 7.2.12), whose last byte is the length of its content.'''
        return self._charspec_decode(data[:min(data[-1], len(data) - 1)], charset)

    @staticmethod
    def _charspec_decode(data: bytes, charset: int) -> str:
        '''Decode characters of a charspec Character Set Type (ECMA-168 part 1 section 7.2.1).

           CS1 is decoded as UCS-2 in big-endian byte order, as with Joliet, and all
           other character sets, which are subsets of ECMA-94, as ISO 8859-1.'''
        return data.decode('utf-16-be', 'replace') if charset == 1 else data.decode('latin-1')

    def _read_path_table(self: Self, extent: _Extent) -> tuple[_PathTableRecord, ...]:
        '''Read the Path Table Records of a path table (ECMA-168 part 3 sections 13.3 and 15.2).

           Each record other than the first must have an earlier record as its parent, as
           section 13.3.1 orders records by level, so the hierarchy cannot contain cycles.'''
        assert extent.start is not None
        data = self._at(extent.start, extent.size)
        records: list[_PathTableRecord] = []
        offset = 0
        while offset + 0x22 <= len(data):
            length = int.from_bytes(data[offset:offset + 2], 'little')
            record = data[offset:offset + length]
            if length < 0x22 or len(record) < length or 0x21 + record[0x20] > length:
                raise ValueError('Invalid ISO 13490 path table record')
            parent = self._both(record, 0x1c, 2)
            if not 1 <= parent <= max(len(records), 1) or not records and parent != 1:
                raise ValueError('Invalid ISO 13490 path table parent')
            records.append(_PathTableRecord(record=record, parent=parent,
                                            extent=self._block_extent(self._both(record, 2, 4), self._both(record, 0xa, 4))))
            offset += length
        if not records:
            raise ValueError('Empty ISO 13490 path table')
        return tuple(records)

    def _ecma168_children(self: Self, number: int) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        '''List a directory of an ECMA-168 file set.

           Subdirectories are those identified by the path table, as the Directory Records
           of directories are not interpreted (ECMA-168 part 3 section 15.1.5). Files are
           read from ECMA-119 Directory Records if the Version bit of the Path Table Record
           is clear, and from ECMA-168 Directory Records otherwise (section 13.1).'''
        directory = self._path_table[number - 1]
        for index, entry in enumerate(self._path_table[1:], 2):
            if entry.parent == number:
                name = self._charspec_decode(entry.record[0x21:0x21 + entry.record[0x20]], self._charset)
                child = ISO13490Directory(self, index, name)
                child._stat_metadata.update(iso_timestamp(entry.record[0x12:0x19]), flags=entry.record[0x19], size=entry.extent.size)
                yield name, child
        if directory.record[0x19] & 0x20:
            yield from self._part3_files(directory.extent)
        else:
            for name, node in self._children(directory.extent, frozenset()):
                if isinstance(node, ROMFSFile):
                    yield name, node

    def _part3_records(self: Self, extent: _Extent) -> Iterator[bytes]:
        '''Read the Directory Records of a directory file (ECMA-168 part 3 sections 13.2 and 15.1).'''
        stream = _Stream(self._source, (extent,), '')
        while stream.tell() < stream.size:
            block = stream.read(min(0x800, stream.size - stream.tell()))
            offset = 0
            while offset + 2 <= len(block):
                length = int.from_bytes(block[offset:offset + 2], 'little')
                if not length:
                    break
                record = block[offset:offset + length]
                if length < 0x25 or len(record) < length or 0x25 + record[0x20] > length:
                    raise ValueError('Invalid ISO 13490 directory record')
                yield record
                offset += length

    @staticmethod
    def _extended_attributes(area: bytes) -> dict[int, bytes]:
        '''Return the Attribute Data of each extended attribute in an Extended Attribute Area, by Attribute Type.

           ECMA-168 part 3 sections 14.1 and 15.3.1: the area starts with the Standard
           Defined Extended Attribute Existence field, and short and long form extended
           attributes follow until the area or its #00 padding ends.'''
        attributes: dict[int, bytes] = {}
        offset = 4
        while offset + 6 <= len(area):
            kind = int.from_bytes(area[offset:offset + 4], 'little')
            length, header = area[offset + 5], 6
            if length == 0xff and offset + 0xe <= len(area):
                length, header = int.from_bytes(area[offset + 6:offset + 0xa], 'little'), 0xe
            if not kind or length < header or offset + length > len(area):
                break
            attributes.setdefault(kind, area[offset + header:offset + length])
            offset += length
        return attributes

    def _part3_files(self: Self, extent: _Extent) -> Iterator[tuple[str, ROMFSFile]]:
        '''List the files of an ECMA-168 directory (ECMA-168 part 3 sections 13.5 and 15.1).

           Directories, associated files, and the "." and ".." records are omitted. File
           contents are recorded in an "FC" extended attribute, in the file sections of an
           "MF" extended attribute, or in a single extent; a location of #FFFFFFFF denotes
           unrecorded zeros. Alias files are reported as symbolic links. Other extended
           attributes are ignored.'''
        for record in self._part3_records(extent):
            flags = record[0x19]
            identifier = record[0x21:0x21 + record[0x20]]
            if identifier in (b'\x00', b'\x01') or flags & 6:
                continue
            attributes = self._extended_attributes(record[0x21 + record[0x20]:-4])
            size = self._both(record, 0xa, 4)
            unit, gap = record[0x1a] * self._block_size, record[0x1b] * self._block_size
            if 7 in attributes:
                contents = attributes[7]
                if len(contents) < size:
                    raise ValueError('Truncated ISO 13490 FC extended attribute')
                extents = [_Extent(start=None, size=size, data=contents[:size])]
            else:
                if flags & 0x80:
                    records = attributes.get(9, b'')
                    sections = tuple(records[index:index + 0x14] for index in range(0, len(records) - 0x13, 0x14))
                else:
                    sections = (record[0x1c:0x20] + record[2:0x12],)
                extents = []
                for section in sections:
                    if self._both(section, 0, 2) != self._volume_sequence:
                        raise ValueError('ISO 13490 file belongs to another volume')
                    location, length = self._both(section, 4, 4), self._both(section, 0xc, 4)
                    start = None if location == 0xffff_ffff else location * self._block_size
                    extents.append(_Extent(start=start, size=length, unit=unit if start is not None else 0, gap=gap))
            name = self._charspec_decode(identifier, self._charset)
            metadata = iso_timestamp(record[0x12:0x19])
            metadata.update(flags=flags, file_version=self._both(record, len(record) - 4, 2))
            file = ISO9660File(self, tuple(extents), name)
            if flags & 0x40:
                metadata['symlink_target'] = self._pathname(file.read())
                file = ISO9660File(self, (), name)
            file._stat_metadata.update(metadata)
            yield name, file

    def _pathname(self: Self, data: bytes) -> str:
        '''Decode the Path Components of a pathname (ECMA-168 part 3 sections 13.4 and 15.4) as a POSIX path.

           Components of types 1 and 2 denote the root, and any file version numbers are
           ignored.'''
        components: list[str] = []
        offset = 0
        while offset + 4 <= len(data):
            kind, length = data[offset], data[offset + 1]
            content = data[offset + 4:offset + 4 + length]
            offset += 4 + length
            if kind in (1, 2):
                components = ['']
            elif kind in (3, 4):
                components.append('..' if kind == 3 else '.')
            elif kind == 5:
                components.append(self._charspec_decode(content, self._charset))
        return '/' if components == [''] else '/'.join(components)

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def metadata(self: Self) -> Mapping[str, object]:
        '''Image metadata, including `susp_extensions`, the SUSP Extension Identifiers recorded in ER entries.'''
        self._load_susp()
        return super().metadata

    def _select(self: Self, descriptor: bytes) -> _Extent:
        '''Use the Directory Hierarchy of a volume descriptor, returning the extent of its root directory.'''
        block_size = self._both(descriptor, 0x80, 2)
        if block_size < 0x200 or block_size & (block_size - 1) or 0x800 % block_size:
            raise ValueError('Invalid ISO 9660 logical block size')
        self._block_size = block_size
        self._volume_sequence = self._both(descriptor, 0x7c, 2)
        # The Volume Space Size is not compared with the stream size; see the module docstring.
        self._both(descriptor, 0x50, 4)
        root = descriptor[0x9c:0xbe]
        self._validate_record(root)
        extent = self._extent(root)
        self._stat_metadata.update(iso_timestamp(root[0x12:0x19]), size=extent.size)
        return extent

    def _load_susp(self: Self) -> None:
        '''Read the SUSP entries of the root directory when first required.

           SUSP 1.12 sections 5.3 and 5.5: SP and the ER entries, whose order assigns
           Extension Sequence Numbers, are recorded in the "." record of the root.
           Rock Ridge is commonly recorded only in the primary hierarchy of a Joliet
           disc, and that hierarchy is used instead of the Joliet one when it is.'''
        if self._loaded:
            return
        self._loaded = True
        entries: list[tuple[bytes, bytes]] | None = None
        if self._primary is not None:
            primary, joliet = self._primary
            self._joliet = False
            try:
                self._root = self._select(primary)
                entries = self._self_record(self._root)[1]
            except ValueError:
                entries = []
            if not self._has_rock_ridge(entries):
                self._joliet = True
                self._susp_skip = 0
                self._root = self._select(joliet)
                entries = None
        if entries is None:
            entries = self._self_record(self._root)[1]
        self._susp_extensions = tuple(self._extension_reference(entry) for signature, entry in entries if signature == b'ER')
        for identifier in filter(None, self._susp_extensions):
            name = _EXTENSION_NAMES.get(identifier, identifier)
            if name not in _SUPPORTED_EXTENSIONS:
                self._warn(name)
        self._stat_metadata['susp_extensions'] = tuple(filter(None, self._susp_extensions))
        self._stat_metadata.update(self._rock_ridge(entries).metadata)

    def _has_rock_ridge(self: Self, entries: list[tuple[bytes, bytes]]) -> bool:
        return any(signature in _ROCK_RIDGE or _EXTENSION_NAMES.get(self._extension_reference(entry)) == 'Rock Ridge'
                   for signature, entry in entries)

    def _root_children(self: Self) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        self._load_susp()
        yield from self._children(self._root, frozenset({self._root.start}))

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @staticmethod
    def _both(data: bytes, offset: int, width: int) -> int:
        little = int.from_bytes(data[offset:offset + width], 'little')
        big = int.from_bytes(data[offset + width:offset + width * 2], 'big')
        if little != big:
            raise ValueError('Inconsistent ISO 9660 dual-endian integer')
        return little

    def _decode(self: Self, data: bytes) -> str:
        return data.decode('utf-16-be' if self._joliet else 'latin-1')

    def _warn(self: Self, extension: str) -> None:
        if extension not in self._warned:
            self._warned.add(extension)
            warnings.warn(f'{extension} extensions are not supported and will be ignored', UserWarning, stacklevel=3)

    def _validate_record(self: Self, record: bytes) -> None:
        if len(record) < 0x22 or record[0] != len(record) or not record[0x20] or 0x21 + record[0x20] > len(record):
            raise ValueError('Invalid ISO 9660 directory record')
        if self._both(record, 0x1c, 2) != self._volume_sequence:
            raise ValueError('ISO 9660 file belongs to another volume')
        if record[0x1b] and not record[0x1a]:
            raise ValueError('ISO 9660 interleave gap without file unit')

    def _extent(self: Self, record: bytes, *, check: bool = True) -> _Extent:
        '''Decode the extent of a directory record.

           Raises ValueError if `check` is set and the extent lies outside the image. File extents are not
           checked; see the module docstring.'''
        unit = record[0x1a] * self._block_size
        gap = record[0x1b] * self._block_size
        start = (self._both(record, 2, 4) + record[1]) * self._block_size
        if unit and record[1]:
            start += gap
        size = self._both(record, 0xa, 4)
        end = start + size
        if unit and size:
            end += (size - 1) // unit * gap
        if check and end > self.size:
            raise ValueError('ISO 9660 file extent outside image')
        return _Extent(start=start, size=size, unit=unit, gap=gap)

    def _system_use(self: Self, data: bytes) -> list[tuple[bytes, bytes]]:
        '''Return the System Use Entries of a System Use field and its Continuation Areas.

           Entries are returned as (signature, entry) pairs in recording order. The SUSP
           framework entries CE, PD, SP and ST are interpreted here and not returned. ES
           entries are returned, but entries following an ES entry that selects an
           extension without a recognized ER identifier are skipped, as SUSP 1.12
           section 6.2 requires.

           SUSP 1.12 section 5.1 allows at most one CE entry per System Use field or
           Continuation Area, so continuations form a single chain. Visited locations
           stop cycles, and the chain length and total size are bounded because an
           area may be up to 4 GiB long.'''
        initial = self._susp_skip
        if data[0xe:0x10] == b'SP':  # CD-ROM XA prefix
            initial = 0xe
        elif data.startswith(b'SP'):
            initial = 0
        entries, end = self._old_apple(data)
        area = data
        offset = max(initial, end) if entries else initial
        seen: set[int] = set()
        areas = 0
        remaining = _MAX_CONTINUATION_BYTES
        selected = True
        while True:
            continuation: tuple[int, int] | None = None
            while offset + 4 <= len(area):
                signature = area[offset:offset + 2]
                length = area[offset + 2]
                if length < 4 or offset + length > len(area):
                    break
                entry = area[offset:offset + length]
                offset += length
                if signature == b'ST':
                    break
                if signature == b'PD':
                    continue
                if signature == b'SP':
                    if entry[4:6] == b'\xbe\xef' and length == 7:
                        self._susp_skip = entry[6]
                elif signature == b'CE':
                    if length == 0x1c and continuation is None:
                        continuation = (self._both(entry, 4, 4) * self._block_size + self._both(entry, 0xc, 4), self._both(entry, 0x14, 4))
                elif signature == b'ES':
                    if length == 5:
                        sequence = entry[4]
                        selected = sequence < len(self._susp_extensions) and self._susp_extensions[sequence] in _EXTENSION_NAMES
                elif signature == b'ER' or selected:
                    entries.append((signature, entry))
            if continuation is None or continuation[0] in seen:
                break
            start, count = continuation
            if areas == _MAX_CONTINUATION_AREAS:
                warnings.warn(f'Ignoring SUSP continuation areas beyond the first {_MAX_CONTINUATION_AREAS}', RuntimeWarning, stacklevel=3)
                break
            if count > remaining:
                warnings.warn(f'Ignoring SUSP continuation areas beyond {_MAX_CONTINUATION_BYTES} bytes in total', RuntimeWarning, stacklevel=3)
                break
            seen.add(start)
            areas += 1
            remaining -= count
            area, offset = self._at(start, count), 0
        return entries

    @staticmethod
    def _old_apple(data: bytes) -> tuple[list[tuple[bytes, bytes]], int]:
        '''Decode BA extensions (Apple Technical Note FL36), which lack a length byte, at the start of a System Use field.

           They are returned as equivalent AA entries, with the offset following them.
           Like SUSP entries, they follow a CD-ROM XA System Use Information field.'''
        start = 0xe if data[0xe:0x10] == b'BA' else 0
        entries = []
        while data[start:start + 2] == b'BA':
            if data[start + 2] == 1 and start + 6 <= len(data):
                entries.append((b'AA', b'AA\x07\x01' + data[start + 3:start + 6]))
                start += 6
            elif data[start + 2] == 6 and start + 0xd <= len(data):
                entries.append((b'AA', b'AA\x0e\x02' + data[start + 3:start + 0xd]))
                start += 0xd
            else:
                break
        return entries, start

    def _rr_decode(self: Self, data: bytes) -> str:
        '''Decode Rock Ridge name content (RRIP 1.12 section 3.4).

           In the primary hierarchy, the portable filename character set is a subset
           of ASCII, but UTF-8 is commonly recorded in practice; content that is not
           valid UTF-8 is decoded as ISO 8859-1.'''
        if self._joliet:
            return data.decode('utf-16-be', 'replace')
        try:
            return data.decode('utf-8')
        except UnicodeDecodeError:
            return data.decode('latin-1')

    def _rock_ridge(self: Self, entries: list[tuple[bytes, bytes]]) -> _RockRidge:
        '''Interpret the RRIP 1.12 section 4.1 entries of a System Use Area.

           RRIP 1.10 PX entries, which lack a File Serial Number, are also accepted.
           Malformed entries are ignored.'''
        result = _RockRidge()
        metadata = result.metadata
        name: list[bytes] | None = None
        link: list[bytes] | None = None
        comment: list[bytes] = []
        named = linked = commented = False
        device = None
        for signature, entry in entries:
            length = len(entry)
            if signature == b'PX' and length in (36, 44):
                metadata.update(mode=self._both(entry, 4, 4), nlink=self._both(entry, 0xc, 4), uid=self._both(entry, 0x14, 4),
                                gid=self._both(entry, 0x1c, 4))
                if length == 44:
                    metadata['ino'] = self._both(entry, 0x24, 4)
            elif signature == b'PN' and length == 20:
                device = self._both(entry, 4, 4) << 32 | self._both(entry, 0xc, 4)
            elif signature == b'NM' and length >= 5 and not named:
                if not entry[4] & 0x26:
                    name = (name or []) + [entry[5:]]
                named = not entry[4] & 1
            elif signature == b'SL' and length >= 5 and not linked:
                link = (link or []) + [entry[5:]]
                linked = not entry[4] & 1
            elif signature == b'CL' and length == 12:
                result.child = self._both(entry, 4, 4)
            elif signature == b'RE':
                result.relocated = True
            elif signature == b'TF' and length >= 5:
                self._timestamps(entry, metadata)
            elif signature == b'SF' and length == 21:
                result.sparse = entry
            elif signature in (b'ZF', b'Z2') and length == 16:
                result.zisofs = entry
            elif signature in (b'AA', b'AB'):
                self._apple(entry, metadata)
            elif signature == b'AS' and length >= 5 and not commented:
                commented = self._amiga(entry, metadata, comment)
        mode = metadata.get('mode')
        file_type = mode & 0o170000 if isinstance(mode, int) else None
        if device is not None and file_type in (0o020000, 0o060000):
            metadata['rdev'] = device
        if comment:
            metadata['amiga_comment'] = b''.join(comment).decode('latin-1')
        if name is not None:
            result.name = self._rr_decode(b''.join(name))
        if link is not None and file_type in (None, 0o120000):
            result.symlink = self._symlink(b''.join(link))
            metadata['symlink_target'] = result.symlink
        return result

    def _zisofs(self: Self, entry: bytes) -> _Zisofs | None:
        '''Decode a ZF or Z2 entry (zisofs and zisofs2 "ZF System Use Entry Format" and "Z2 System Use Entry Format").

           Returns None, with a warning, for unsupported or malformed entries, whose
           files are then read without decompression.'''
        version, algorithm = entry[3], entry[4:6]
        if entry[:2] == b'ZF' and version == 1 and algorithm == b'pz':
            name = 'zlib'
            size = self._both(entry, 8, 4)
        elif version == 2 and algorithm in _ZISOFS2_NAMES:
            name = _ZISOFS2_NAMES[algorithm]
            size = int.from_bytes(entry[8:0x10], 'little')
        else:
            name = ''
            size = 0
        if not name or name == 'lz4' or name == 'zstd' and not _zstd_available() or not 15 <= entry[7] <= 17:
            self._warn('zisofs ' + (name or algorithm.decode('latin-1')))
            return None
        return _Zisofs(version=version, algorithm=name, header_words=entry[6], block_log=entry[7], size=size)

    @staticmethod
    def _apple(entry: bytes, metadata: dict[str, object]) -> None:
        '''Decode an AA extension (Apple Technical Note FL36), or an AB extension, which some sources describe with the same layout.

           Its fourth byte is the SystemUseID: 1 for ProDOS file and auxiliary types,
           and 2 for HFS file types, creators and Finder flags.'''
        if len(entry) == 7 and entry[3] == 1:
            metadata.update(file_type=entry[4], aux_type=int.from_bytes(entry[5:7], 'little'))
        elif len(entry) == 0xe and entry[3] == 2:
            metadata.update(hfs_type=entry[4:8].decode('mac_roman'), hfs_creator=entry[8:0xc].decode('mac_roman'),
                            finder_flags=int.from_bytes(entry[0xc:0xe], 'big'))

    @staticmethod
    def _amiga(entry: bytes, metadata: dict[str, object], comment: list[bytes]) -> bool:
        '''Decode an Amiga Rock Ridge AS entry, returning whether the file comment is complete.

           After the flags, the AmigaOS protection bits are recorded as a big-endian
           32-bit number if bit 0 is set, followed if bit 1 is set by part of the file
           comment, preceded by its length including the length byte. Bit 2 indicates
           that the comment continues in the next AS entry.'''
        flags = entry[4]
        position = 5
        if flags & 1:
            if len(entry) < 9:
                return False
            metadata['amiga_protection'] = int.from_bytes(entry[5:9], 'big')
            position = 9
        if not flags & 2 or position >= len(entry):
            return False
        comment.append(entry[position + 1:position + max(entry[position], 1)])
        return not flags & 4

    @staticmethod
    def _timestamps(entry: bytes, metadata: dict[str, object]) -> None:
        '''Decode the timestamps of a TF entry (RRIP 1.12 section 4.1.6).'''
        flags = entry[4]
        width = 17 if flags & 0x80 else 7
        position = 5
        for bit, key in enumerate(_TF_KEYS):
            if not flags & 1 << bit:
                continue
            stamp = entry[position:position + width]
            position += width
            value = iso_long_timestamp(stamp) if width == 17 else iso_short_timestamp(stamp)
            if value is not None:
                metadata[key] = value

    def _symlink(self: Self, area: bytes) -> str:
        '''Decode the Component Records of SL entries (RRIP 1.12 section 4.1.3.1).

           The implementation-specific mount point flag is treated as the root, and
           components flagged as the host name are omitted.'''
        components: list[str] = []
        current = b''
        offset = 0
        while offset + 2 <= len(area):
            flags, length = area[offset], area[offset + 1]
            content = area[offset + 2:offset + 2 + length]
            offset += 2 + length
            if flags & 0x18:
                components = ['']
            elif flags & 2:
                components.append('.')
            elif flags & 4:
                components.append('..')
            elif not flags & 0x20:
                current += content
                if flags & 1:
                    continue
                components.append(self._rr_decode(current))
                current = b''
        if current:
            components.append(self._rr_decode(current))
        return '/' if components == [''] else '/'.join(components)

    def _sparse(self: Self, extents: list[_Extent], entry: bytes) -> tuple[_Extent, ...]:
        '''Decode the File Section of a sparse file (RRIP 1.12 section 4.1.7.1).

           Raises ValueError if the file is not recorded in a single non-interleaved
           extent, or if its index blocks are malformed.'''
        if len(extents) != 1 or extents[0].unit or extents[0].start is None:
            raise ValueError('Unsupported ISO 9660 sparse file layout')
        section = extents[0]
        base = extents[0].start
        size = self._both(entry, 4, 4) << 32 | self._both(entry, 0xc, 4)
        if not 1 <= entry[0x14] <= 7:
            raise ValueError('Invalid Rock Ridge sparse file table depth')
        result: list[_Extent] = []
        visited: set[int] = set()

        def append(start: int | None, length: int) -> None:
            if result:
                last = result[-1]
                if start is None and last.start is None or start is not None and last.start is not None and last.start + last.size == start:
                    result[-1] = _Extent(start=last.start, size=last.size + length)
                    return
            result.append(_Extent(start=start, size=length))

        def walk(block: int, depth: int, position: int) -> None:
            if block in visited or (block + 1) * 0x800 > section.size:
                raise ValueError('Invalid Rock Ridge sparse file index block')
            visited.add(block)
            table = self._at(base + block * 0x800, 0x800)
            region = 0x100 << 8 * (depth - 1)
            for index in range(0x100):
                if position >= size:
                    return
                value = self._both(table, index * 8, 4)
                length = min(region, size - position)
                if value & 0x4000_0000:
                    if depth == 1 or value & 0x8000_0000:
                        raise ValueError('Invalid Rock Ridge sparse file index entry')
                    walk(value & 0xff_ffff, depth - 1, position)
                elif value & 0x8000_0000:
                    append(None, length)
                else:
                    start = (value & 0xff_ffff) * 0x100
                    if start + length > section.size:
                        raise ValueError('Rock Ridge sparse file data outside its file section')
                    append(base + start, length)
                position += region

        walk(1, entry[0x14], 0)
        recorded = sum(extent.size for extent in result)
        if recorded < size:
            append(None, size - recorded)
        return tuple(result)

    @staticmethod
    def _extension_reference(entry: bytes) -> str:
        '''Decode the Extension Identifier of an ER entry (SUSP 1.12 section 5.5), or '' if it is malformed.'''
        if len(entry) < 8 or 8 + entry[4] + entry[5] + entry[6] > len(entry):
            return ''
        return entry[8:8 + entry[4]].decode('latin-1')

    @staticmethod
    def _system_use_field(record: bytes) -> bytes:
        return record[0x21 + record[0x20] + (1 - record[0x20] % 2):]

    def _self_record(self: Self, extent: _Extent) -> tuple[bytes | None, list[tuple[bytes, bytes]]]:
        '''Return the "." record of a directory and its System Use Entries.'''
        if not extent.size or extent.start is None:
            return None, []
        length = self._at(extent.start, 1)[0]
        if not length:
            return None, []
        record = self._at(extent.start, length)
        self._validate_record(record)
        return record, self._system_use(self._system_use_field(record))

    def _records(self: Self, extent: _Extent) -> Iterator[tuple[bytes, list[tuple[bytes, bytes]]]]:
        stream = _Stream(self._source, (extent,), '')
        while stream.tell() < stream.size:
            block = stream.read(min(0x800, stream.size - stream.tell()))
            offset = 0
            while offset < len(block):
                length = block[offset]
                if not length:
                    break
                if offset + length > len(block):
                    raise ValueError('ISO 9660 directory record crosses a logical sector')
                record = block[offset:offset + length]
                self._validate_record(record)
                # The System Use fields of "." and ".." records are read only when
                # required, by _self_record.
                yield record, [] if record[0x20] == 1 and record[0x21] < 2 else self._system_use(self._system_use_field(record))
                offset += length

    def _children(self: Self, extent: _Extent, ancestors: frozenset[int | None]) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        self._load_susp()
        records = iter(self._records(extent))
        # ECMA-119 section 9.1.6: an Associated File precedes the file with the same
        # identifier, as for the resource forks of Apple Technical Note FL36.
        fork: tuple[bytes, ISO9660File] | None = None
        for record, entries in records:
            identifier = record[0x21:0x21 + record[0x20]]
            if identifier in (b'\x00', b'\x01'):
                continue
            directory = bool(record[0x19] & 2)
            metadata = iso_timestamp(record[0x12:0x19])
            metadata['flags'] = record[0x19]
            extents = [self._extent(record, check=directory)]
            associated = bool(record[0x19] & 4)
            while record[0x19] & 0x80:
                try:
                    following, entries = next(records)
                except StopIteration as exc:
                    raise ValueError('Incomplete ISO 9660 multi-extent file') from exc
                if directory or following[0x21:0x21 + following[0x20]] != identifier or following[0x19] & 6 != record[0x19] & 6:
                    raise ValueError('Inconsistent ISO 9660 multi-extent file')
                record = following
                extents.append(self._extent(record, check=directory))
            if associated:
                fork = None if directory else (identifier, ISO9660File(self, tuple(extents), self._iso_name(identifier, False)))
                if fork is not None:
                    fork[1]._stat_metadata.update(metadata)
                continue
            resource_fork = fork[1] if fork is not None and fork[0] == identifier and not directory else None
            fork = None
            # SUSP 1.12 section 4: the entries of the last extent apply to the whole file.
            rock_ridge = self._rock_ridge(entries)
            if rock_ridge.relocated:
                continue
            name = rock_ridge.name if rock_ridge.name is not None else self._iso_name(identifier, directory)
            metadata.update(rock_ridge.metadata)
            if rock_ridge.child is not None:
                # RRIP 1.12 section 4.1.5.1: the attributes of a relocated directory are
                # those of the "." record at its new location.
                dot, dot_entries = self._self_record(_Extent(start=rock_ridge.child * self._block_size, size=self._block_size))
                if dot is None:
                    raise ValueError('Invalid Rock Ridge relocated directory')
                directory = True
                extents = [self._extent(dot)]
                metadata = iso_timestamp(dot[0x12:0x19])
                metadata['flags'] = dot[0x19]
                metadata.update(self._rock_ridge(dot_entries).metadata)
            if directory:
                if extents[0].start in ancestors:
                    raise ValueError('ISO 9660 directory refers to itself or an ancestor')
                child = ISO9660Directory(self, extents[0], name, ancestors | {extents[0].start})
                child._stat_metadata.update(metadata)
                child._stat_metadata['size'] = extents[0].size
                yield name, child
            else:
                zisofs = None
                if rock_ridge.symlink is not None:
                    extents = []
                elif rock_ridge.sparse is not None:
                    extents = list(self._sparse(extents, rock_ridge.sparse))
                elif rock_ridge.zisofs is not None:
                    zisofs = self._zisofs(rock_ridge.zisofs)
                file = ISO9660File(self, tuple(extents), name) if zisofs is None else ISO9660CompressedFile(self, tuple(extents), name, zisofs)
                file._stat_metadata.update(metadata)
                if resource_fork is not None:
                    file._stat_metadata['resource_fork'] = resource_fork
                yield name, file

    def _iso_name(self: Self, identifier: bytes, directory: bool) -> str:
        '''Decode an ISO 9660 File Identifier, removing any version suffix and empty extension of a file.

           Romeo identifiers, which are longer than ECMA-119 allows and use characters
           outside its d-characters, are decoded like any other in the primary hierarchy.'''
        name = self._decode(identifier)
        if not directory:
            stem, separator, version = name.rpartition(';')
            if separator and version.isdecimal():
                name = stem
            name = name.removesuffix('.')
        return name
