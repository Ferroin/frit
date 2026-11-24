# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic Philips CD-i discs, shared between test modules.

   The layouts follow the CD-i Full Functional Specification (the Green Book) at https://www.icdia.co.uk/docs/GRNBK/:

   - Sectors (chapter II, sections II.4.4 to II.4.8): a 12-byte sync pattern, a 4-byte header holding the BCD
     minutes, seconds, and sector of the address, with block 0 at 00:02:00, and mode 2, and an 8-byte subheader made
     of the file number, channel number, submode, and coding information bytes, recorded twice. Bit 5 of the submode
     is the form, bit 0 the end of record, bit 3 the data bit, and bit 7 the end of file. Form 1 sectors then hold
     2048 bytes of user data, 4 bytes of EDC, and 276 bytes of ECC; Form 2 sectors hold 2324 bytes of user data and 4
     reserved bytes. EDC and ECC bytes are left zeroed, since nothing under test reads them.
   - The Disc Label (chapter III, section III.2): a File Structure Volume Descriptor at block 16, holding the record
     type (byte position 1), `CD-I ` (2 to 6), version 1 (7), the system identifier `CD-RTOS` (9 to 40), the volume
     identifier (41 to 72), the Path Table size (137 to 140), the Path Table address (149 to 152), and the application
     identifier (575 to 702), followed by a Terminator record of type 255.
   - Path Table records (section III.3.3): the name size, extended attribute record length, directory block address,
     parent directory number, and name, padded to an even length. The root is record 1, its own parent, and named by
     a single 0x00 byte.
   - Directory records (section III.3.2): the record length, extended attribute record length, 4 reserved bytes, the
     first block, 4 reserved bytes, the file size in bytes, a 6-byte creation date (years since 1900, month, day,
     hour, minute, second), a reserved byte, file flags (bit 0 hidden), a 2-byte interleave (file sectors and other
     sectors), 2 reserved bytes, the album set sequence number, the name size and name, a padding byte when the name
     size is even, the owner ID (group ID, then user ID), attributes (bit 15 directory, bit 14 CD-DA), 2 reserved
     bytes, the file number, and a reserved byte. A directory starts with records for itself, named by a 0x00 byte,
     and its parent, named by a 0x01 byte. Records do not cross blocks.

   Multi-byte numbers are big-endian.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Final

BLOCK: Final = 0x800
FORM2_SIZE: Final = 2324
RAW_SECTOR: Final = 2352
SYNC: Final = b'\x00' + b'\xff' * 10 + b'\x00'
FORM2: Final = 0x20
DATA: Final = 0x08
EOR: Final = 0x01
EOF: Final = 0x80
DIRECTORY: Final = 0x8000
CD_DA: Final = 0x4000
LABEL_BLOCK: Final = 16
PATH_TABLE_BLOCK: Final = 18
ROOT_BLOCK: Final = 19


def disc_label(
    *,
    record_type: int = 1,
    standard_id: bytes = b'CD-I ',
    version: int = 1,
    system_id: bytes = b'CD-RTOS',
    volume_id: bytes = b'EXAMPLE DISC',
    application: bytes = b'/CDI_APP',
    path_table_size: int = 10,
    path_table: int = PATH_TABLE_BLOCK,
) -> bytes:
    '''A File Structure Volume Descriptor record of a Disc Label.'''
    label = bytearray(BLOCK)
    label[0] = record_type
    label[0x01:0x06] = standard_id
    label[0x06] = version
    label[0x08:0x28] = system_id.ljust(32, b' ')
    label[0x28:0x48] = volume_id.ljust(32, b' ')
    label[0x88:0x8c] = path_table_size.to_bytes(4, 'big')
    label[0x94:0x98] = path_table.to_bytes(4, 'big')
    label[0x23e:0x2be] = application.ljust(128, b' ')
    return bytes(label)


TERMINATOR: Final = bytes((0xff,)) + b'CD-I ' + bytes((1,)) + bytes(BLOCK - 7)


def path_table_record(name: bytes, block: int, parent: int, *, xar: int = 0) -> bytes:
    '''A Path Table record, padded to an even length.'''
    record = bytes((len(name), xar)) + block.to_bytes(4, 'big') + parent.to_bytes(2, 'big') + name
    return record + bytes(len(record) % 2)


def directory_record(
    name: bytes,
    block: int,
    size: int,
    *,
    attributes: int = 0x0555,
    owner: tuple[int, int] = (0, 0),
    file_number: int = 0,
    flags: int = 0,
    interleave: tuple[int, int] = (0, 0),
    created: bytes = bytes((95, 6, 15, 12, 30, 45)),
    xar: int = 0,
) -> bytes:
    '''A directory record. `owner` holds the group ID and user ID.'''
    body = (
        bytes((xar,)) + bytes(4) + block.to_bytes(4, 'big') + bytes(4) + size.to_bytes(4, 'big') + created + bytes(1)
        + bytes((flags, *interleave)) + bytes(2) + (1).to_bytes(2, 'big') + bytes((len(name),)) + name
        + bytes(1 - len(name) % 2) + owner[0].to_bytes(2, 'big') + owner[1].to_bytes(2, 'big')
        + attributes.to_bytes(2, 'big') + bytes(2) + bytes((file_number, 0))
    )
    return bytes((len(body) + 1,)) + body


def directory(own: int, parent: int, size: int, records: Sequence[bytes], *, parent_size: int | None = None) -> bytes:
    '''The contents of a directory of `size` bytes starting at block `own`: records for itself and its parent, followed
       by `records`, packed into blocks without crossing block boundaries.'''
    entries = [
        directory_record(b'\x00', own, size, attributes=DIRECTORY | 0x0555),
        directory_record(b'\x01', parent, size if parent_size is None else parent_size, attributes=DIRECTORY | 0x0555),
        *records,
    ]
    blocks = [b'']
    for entry in entries:
        if len(blocks[-1]) + len(entry) > BLOCK:
            blocks.append(b'')
        blocks[-1] += entry
    return b''.join(data.ljust(BLOCK, b'\0') for data in blocks).ljust(size, b'\0')


@dataclass(frozen=True, slots=True, kw_only=True)
class Sector:
    '''A sector of a disc. `data` is padded to the user data size of its form.'''
    data: bytes = b''
    form2: bool = False
    file_number: int = 0
    channel: int = 0
    submode: int = DATA

    def raw(self: Sector, block: int) -> bytes:
        '''The 2352 bytes of the sector at a block.'''
        minutes, rest = divmod(block + 150, 75 * 60)
        header = bytes(int(f'{value:02}', 16) for value in (minutes, *divmod(rest, 75))) + b'\x02'
        submode = self.submode | (FORM2 if self.form2 else 0)
        subheader = bytes((self.file_number, self.channel, submode, 0)) * 2
        size = FORM2_SIZE if self.form2 else BLOCK
        return SYNC + header + subheader + self.data.ljust(size, b'\0') + bytes(RAW_SECTOR - 24 - size)

    def user_data(self: Sector) -> bytes:
        '''The user data of the sector, padded to the user data size of its form.'''
        return self.data.ljust(FORM2_SIZE if self.form2 else BLOCK, b'\0')


def blocks(data: bytes, *, file_number: int = 0) -> list[Sector]:
    '''Form 1 sectors holding `data`, the last of which has the end of record and end of file bits set.'''
    chunks = [data[offset:offset + BLOCK] for offset in range(0, len(data), BLOCK)] or [b'']
    return [Sector(data=chunk, submode=DATA | (EOR | EOF if index == len(chunks) - 1 else 0), file_number=file_number)
            for index, chunk in enumerate(chunks)]


@dataclass(frozen=True, slots=True, kw_only=True)
class Disc:
    '''A synthetic disc whose sectors are given by block, with empty Form 1 sectors filling the blocks not given.

       By default, the disc holds the Disc Label, its Terminator, a Path Table holding only the root directory, and
       an empty root directory.'''
    label: bytes = field(default_factory=disc_label)
    sectors: Mapping[int, Sector] = field(default_factory=dict)

    def all_sectors(self: Disc) -> list[Sector]:
        '''Every sector of the disc, in order.'''
        given: dict[int, Sector] = {
            LABEL_BLOCK: Sector(data=self.label, submode=DATA | EOR),
            LABEL_BLOCK + 1: Sector(data=TERMINATOR, submode=DATA | EOR | EOF),
            PATH_TABLE_BLOCK: Sector(data=path_table_record(b'\x00', ROOT_BLOCK, 1), submode=DATA | EOR | EOF),
            ROOT_BLOCK: Sector(data=directory(ROOT_BLOCK, ROOT_BLOCK, BLOCK, ()), submode=DATA | EOR | EOF),
            **self.sectors,
        }
        return [given.get(block, Sector()) for block in range(max(given) + 1)]

    def raw(self: Disc) -> bytes:
        '''The disc as raw 2352-byte sectors.'''
        return b''.join(sector.raw(block) for block, sector in enumerate(self.all_sectors()))

    def mode2_2336(self: Disc) -> bytes:
        '''The disc as 2336-byte sectors, without their sync pattern and header.'''
        return b''.join(sector.raw(block)[16:] for block, sector in enumerate(self.all_sectors()))

    def cooked(self: Disc) -> bytes:
        '''The disc as 2048-byte sectors, holding only the first 2048 bytes of the user data of each sector.'''
        return b''.join(sector.user_data()[:BLOCK] for sector in self.all_sectors())
