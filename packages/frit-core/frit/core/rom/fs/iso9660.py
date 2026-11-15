# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only ISO 9660 (interchange levels 1–3) and Joliet filesystems.

   ISO9660Image accepts a seekable binary stream without taking ownership of it.
   Joliet takes precedence over the primary hierarchy. Children are case-sensitive;
   file version suffixes and an empty final extension are removed. Directory records
   are scanned incrementally and cached, including unsuccessful lookups. Unsupported
   extensions contribute no names, permissions, links, or alternate file contents.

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
   - It prefers Rock Ridge names, does not report unsupported extensions, and
     diagnoses malformed images differently, so results would depend on whether
     an optional package is installed.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.fs._timestamps',
    'frit.core.rom.fs._filesystem',
    'frit.core.rom.base',
    'typing',
    'warnings',
)

import warnings

from typing import TYPE_CHECKING

from ._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
from ._timestamps import iso_timestamp
from ..base import ROMFSDir, ROMFSFile, ROMFSImage

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ...types.file import ROBinary

# Bounds on the SUSP continuation areas followed from a single System Use field.
_MAX_CONTINUATION_AREAS: Final = 64
_MAX_CONTINUATION_BYTES: Final = 0x10000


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

    __slots__ = ('_block_size', '_joliet', '_warned', '_children_map', '_susp_skip', '_volume_sequence', '_primary_root')

    def __init__(self: Self, file: ROBinary, *, session_start: int = 0) -> None:
        if session_start < 0 or session_start % 0x800:
            raise ValueError('Invalid ISO 9660 session start')
        size = file.seek(0, 2)
        super().__init__(file, (_Extent(start=0, size=size),), '')
        self._warned: set[str] = set()
        self._susp_skip = 0
        primary = None
        joliet = None
        # Volume descriptors always occupy 2048-byte logical sectors, irrespective
        # of the logical block size used for extents.
        for offset in range(session_start + 0x8000, size, 0x800):
            descriptor = self._at(offset, 0x800)
            identifier = descriptor[1:6]
            if identifier == b'CDW02':
                self._warn('ISO 13490')
                continue
            if identifier != b'CD001':
                raise ValueError('Invalid ISO 9660 volume descriptor identifier')
            kind = descriptor[0]
            if kind == 0xff:
                break
            if descriptor[6] != 1:
                continue
            if kind == 1 and primary is None:
                primary = descriptor
            elif kind == 2 and descriptor[0x58:0x5b] in (b'%/@', b'%/C', b'%/E'):
                if joliet is None or descriptor[0x5a] > joliet[0x5a]:
                    joliet = descriptor
        else:
            raise ValueError('Missing ISO 9660 volume descriptor terminator')
        if primary is None:
            raise ValueError('Missing ISO 9660 primary volume descriptor')
        self._joliet = joliet is not None
        selected = joliet if joliet is not None else primary
        self._block_size = self._both(selected, 0x80, 2)
        if self._block_size < 0x200 or self._block_size & (self._block_size - 1) or 0x800 % self._block_size:
            raise ValueError('Invalid ISO 9660 logical block size')
        self._volume_sequence = self._both(selected, 0x7c, 2)
        # The Volume Space Size is not compared with the stream size; see the module docstring.
        self._both(selected, 0x50, 4)
        self._name = self._decode(selected[0x28:0x48]).rstrip(' \x00')
        if primary[8:0x28].rstrip() == b'APPLE COMPUTER, INC.':
            self._warn('Apple')
        root = selected[0x9c:0xbe]
        self._validate_record(root)
        root_extent = self._extent(root)
        self._stat_metadata.update(iso_timestamp(root[0x12:0x19]), size=root_extent.size)
        self._children_map = _Children(self._children(root_extent, frozenset({root_extent.start})))
        self._primary_root = self._extent(primary[0x9c:0xbe]) if self._joliet else None
        # ISO 13490 volume recognition descriptors may follow the ISO terminator.
        offset += 0x800
        while offset + 0x800 <= size:
            descriptor = self._at(offset, 0x800)
            if descriptor[1:6] not in (b'BEA01', b'TEA01', b'CDW02', b'NSR02', b'NSR03', b'BOOT2'):
                break
            if descriptor[1:6] == b'CDW02':
                self._warn('ISO 13490')
            offset += 0x800

    @property
    def fs_image(self: Self) -> Self:
        return self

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

    def _system_use(self: Self, data: bytes) -> None:
        # Follow only SUSP continuation metadata, never its alternate filesystem
        # semantics. SUSP 1.12 section 5.1 allows at most one CE entry per System
        # Use field or Continuation Area, so continuations form a single chain.
        # Visited locations stop cycles, and the chain length and total size are
        # bounded because an area may be up to 4 GiB long.
        initial = self._susp_skip
        if data[0xe:0x10] == b'SP':  # CD-ROM XA prefix
            initial = 0xe
        elif data.startswith(b'SP'):
            initial = 0
        area = data
        offset = initial
        seen: set[int] = set()
        areas = 0
        remaining = _MAX_CONTINUATION_BYTES
        while True:
            continuation: tuple[int, int] | None = None
            while offset + 4 <= len(area):
                signature = area[offset:offset + 2]
                length = area[offset + 2]
                if length < 4 or offset + length > len(area):
                    break
                entry = area[offset:offset + length]
                offset += length
                if signature in (b'AA', b'AB'):
                    self._warn('Apple')
                elif signature == b'SP' and entry[4:6] == b'\xbe\xef' and length == 7:
                    self._susp_skip = entry[6]
                    self._warn('SUSP')
                elif signature in (b'CE', b'PD', b'ST', b'ER', b'ES'):
                    self._warn('SUSP')
                elif signature in (b'RR', b'PX', b'PN', b'SL', b'NM', b'CL', b'PL', b'RE', b'TF', b'SF'):
                    self._warn('SUSP')
                    self._warn('Rock Ridge')
                if signature == b'ER' and any(tag in entry for tag in (b'RRIP_1991A', b'IEEE_P1282', b'IEEE_1282')):
                    self._warn('Rock Ridge')
                if signature == b'ST':
                    break
                if signature == b'CE' and length == 0x1c and continuation is None:
                    continuation = (self._both(entry, 4, 4) * self._block_size + self._both(entry, 0xc, 4), self._both(entry, 0x14, 4))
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

    def _records(self: Self, extent: _Extent) -> Iterator[bytes]:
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
                self._system_use(record[0x21 + record[0x20] + (1 - record[0x20] % 2):])
                yield record
                offset += length

    def _children(self: Self, extent: _Extent, ancestors: frozenset[int | None]) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        if self._primary_root is not None:
            primary_root = self._primary_root
            self._primary_root = None
            # Rock Ridge is commonly recorded only in the primary hierarchy of
            # a Joliet disc. Inspect its self record for extension declarations.
            next(self._records(primary_root), None)
        records = iter(self._records(extent))
        for record in records:
            identifier = record[0x21:0x21 + record[0x20]]
            if identifier in (b'\x00', b'\x01'):
                continue
            name = self._decode(identifier)
            directory = bool(record[0x19] & 2)
            if not self._joliet and (len(identifier) > 31 or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.;' for c in name)):
                self._warn('Romeo')
            if not directory:
                stem, separator, version = name.rpartition(';')
                if separator and version.isdecimal():
                    name = stem
                name = name.removesuffix('.')
            metadata = iso_timestamp(record[0x12:0x19])
            metadata['flags'] = record[0x19]
            extents = [self._extent(record, check=directory)]
            associated = bool(record[0x19] & 4)
            while record[0x19] & 0x80:
                try:
                    following = next(records)
                except StopIteration as exc:
                    raise ValueError('Incomplete ISO 9660 multi-extent file') from exc
                if directory or following[0x21:0x21 + following[0x20]] != identifier or following[0x19] & 6 != record[0x19] & 6:
                    raise ValueError('Inconsistent ISO 9660 multi-extent file')
                record = following
                extents.append(self._extent(record, check=directory))
            if associated:
                continue
            if directory:
                if extents[0].start in ancestors:
                    raise ValueError('ISO 9660 directory refers to itself or an ancestor')
                child = ISO9660Directory(self, extents[0], name, ancestors | {extents[0].start})
                child._stat_metadata.update(metadata)
                child._stat_metadata['size'] = extents[0].size
                yield name, child
            else:
                file = ISO9660File(self, tuple(extents), name)
                file._stat_metadata.update(metadata)
                yield name, file
