# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Directories of tape images in T64 format.

   T64 images follow the T64 chapter of the VICE file formats specification
   and the T64 reader of VICE, with every value little-endian. A 64-byte
   header holding a signature padded with zeros to 32 bytes, the version, the
   number of directory entries, the number of used entries, and a description
   padded with spaces is followed by the 32-byte directory entries and the
   contents of the files. Each directory entry holds the entry type, which is
   0 for free entries, the CBM file type, the start and end addresses of the
   file, the offset of its contents in the image, and its name padded with
   spaces.

   Many images hold wrong end addresses, so as in VICE the size of each file
   is the distance from its contents to those of the next file, and that of
   the last file is limited to the end of the image. Headers listing no
   directory entries are read as listing one, as in VICE.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

#: Signatures that T64 images may start with, as accepted by VICE.
SIGNATURES: Final = (b'C64 tape image file', b'C64S tape file', b'C64S tape image file')

#: Size of the header of T64 images.
HEADER_SIZE: Final = 0x40

#: Size of each directory entry.
ENTRY_SIZE: Final = 0x20


@dataclass(frozen=True, slots=True)
class T64Entry:
    '''A used directory entry of a T64 image.'''
    #: Position of the entry in the directory.
    index: int
    #: Entry type, 1 for normal tape files.
    entry_type: int
    #: CBM file type, 0 for C64S session snapshots.
    file_type: int
    #: Start address of the file.
    start: int
    #: End address of the file as stored in the entry.
    end: int
    #: Offset of the contents of the file in the image.
    offset: int
    #: Size of the contents of the file, or None if they do not start inside the image after the directory.
    size: int | None
    #: Name of the file, without its padding.
    name: bytes


def directory_entries(header: bytes) -> int:
    '''Return the number of directory entries listed in a header, reading 0 as 1.'''
    return max(int.from_bytes(header[0x22:0x24], 'little'), 1)


def read_t64(source: ROBinary, size: int) -> tuple[T64Entry, ...]:
    '''Return the used directory entries of a T64 image of `size` bytes, in directory order.

       Raises ValueError if the header is truncated, lists more used entries
       than directory entries, or lists more directory entries than the image
       holds.'''
    source.seek(0)
    header = source.read(HEADER_SIZE)
    if len(header) != HEADER_SIZE:
        raise ValueError('Truncated T64 header')
    entries = directory_entries(header)
    used = int.from_bytes(header[0x24:0x26], 'little')
    if used > entries:
        raise ValueError(f'T64 header lists {used} used entries but only {entries} directory entries')
    data_start = HEADER_SIZE + entries * ENTRY_SIZE
    if data_start > size:
        raise ValueError(f'T64 directory of {entries} entries runs past the end of the image')
    directory = source.read(entries * ENTRY_SIZE)
    records = [directory[index * ENTRY_SIZE:(index + 1) * ENTRY_SIZE] for index in range(entries)]
    listed = [(index, record) for index, record in enumerate(records) if record[0]]
    starts = sorted({
        offset for _, record in listed
        if data_start <= (offset := int.from_bytes(record[8:12], 'little')) <= size
    })
    result = []
    for index, record in listed:
        start, end = int.from_bytes(record[2:4], 'little'), int.from_bytes(record[4:6], 'little')
        offset = int.from_bytes(record[8:12], 'little')
        length: int | None = None
        if offset in starts:
            position = starts.index(offset)
            if position + 1 < len(starts):
                length = starts[position + 1] - offset
            else:
                length = min((end - start) & 0xffff, size - offset)
        result.append(T64Entry(index, record[0], record[1], start, end, offset, length, record[16:32].rstrip(b' \0')))
    return tuple(result)
