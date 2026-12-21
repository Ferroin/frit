# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Structure and metadata of Sinclair ZX Spectrum snapshots.'''

from typing import TYPE_CHECKING

from ...util import iter_chunks, le_int, read_bounded, skip_bounded

if TYPE_CHECKING:
    from ...types.file import ROBinary
    from ...types.info import InfoDict


def sna(source: ROBinary, size: int) -> InfoDict:
    '''Read the registers and check 48K or banked 128K RAM geometry.'''
    header = read_bounded(source, 27)
    stack_pointer = le_int(header, 23)
    interrupt_mode = header[25]
    border = header[26]
    if interrupt_mode > 2 or border > 7:
        raise ValueError('Invalid SNA register values')
    if size == 27 + 0xc000:
        if not 0x4000 <= stack_pointer < 0xffff:
            raise ValueError('SNA program counter lies outside saved RAM')
        source.seek(27 + stack_pointer - 0x4000)
        pc = le_int(read_bounded(source, 2), 0)
        ram = 48
    else:
        source.seek(27 + 0xc000)
        paging = read_bounded(source, 4)
        pc = le_int(paging, 0)
        bank = paging[2] & 7
        if size != 31 + (9 if bank in (2, 5) else 8) * 0x4000:
            raise ValueError('SNA RAM banks do not match its paging register')
        ram = 128
    return {'program_counter': pc, 'stack_pointer': stack_pointer, 'border': border, 'ram_kib': ram}


def snp(source: ROBinary, size: int) -> InfoDict:
    '''Read the 31-byte register trailer of the 48K RAM dump.'''
    source.seek(0xc000)
    header = read_bounded(source, 31)
    if size != 0xc01f or header[20] > 2:
        raise ValueError('Invalid SNP snapshot')
    return {'program_counter': le_int(header, 10), 'stack_pointer': le_int(header, 12), 'border': header[2] & 7, 'ram_kib': 48}


def sp(source: ROBinary, size: int) -> InfoDict:
    '''Read a signed SP snapshot and its saved RAM range.'''
    header = read_bounded(source, 38)
    length = le_int(header, 2)
    start = le_int(header, 4)
    if header[:2] != b'SP' or not length or not 0x4000 <= start <= 0x10000 - length or size != 38 + length:
        raise ValueError('Invalid SP RAM range')
    return {'program_counter': le_int(header, 30), 'stack_pointer': le_int(header, 28), 'ram_start': start,
            'ram_bytes': length, 'border': header[34] & 7}


def _z80_rle_size(data: bytes) -> int:
    '''Measure Z80 ED ED count/value RLE without expanding it.'''
    position = 0
    size = 0
    while (marker := data.find(b'\xed\xed', position)) != -1:
        if marker + 4 > len(data) or not data[marker + 2]:
            raise ValueError('Invalid Z80 RLE run')
        size += marker - position + data[marker + 2]
        position = marker + 4
    return size + len(data) - position


def _slt_directory(source: ROBinary, size: int) -> int:
    '''Validate the directory and total extent of SLT level data.'''
    total = 0
    records = 0
    while True:
        entry = read_bounded(source, 8)
        if le_int(entry, 0) == 0:
            break
        total += le_int(entry, 4, 4)
        records += 1
    if source.tell() + total != size:
        raise ValueError('Invalid SLT directory length')
    return records


def z80(source: ROBinary, size: int, *, require_slt: bool = False) -> InfoDict:
    '''Read a Z80 snapshot and distinguish its SLT extension at a page boundary.'''
    header = read_bounded(source, 30)
    pc = le_int(header, 6)
    metadata: InfoDict = {'stack_pointer': le_int(header, 8), 'border': (header[12] >> 1) & 7}
    if pc:
        if require_slt:
            raise ValueError('SLT requires an extended Z80 header')
        if header[12] != 0xff and header[12] & 0x20:
            if size > 30 + 0xc000 * 4 + 4:
                raise ValueError('Invalid Z80 compressed RAM length')
            ram = read_bounded(source, size - 30)
            if not ram.endswith(b'\x00\xed\xed\x00') or _z80_rle_size(ram[:-4]) != 0xc000:
                raise ValueError('Invalid Z80 compressed RAM')
        elif size != 30 + 0xc000:
            raise ValueError('Invalid Z80 RAM size')
        return metadata | {'program_counter': pc, 'version': 1, 'ram_kib': 48}

    length = le_int(read_bounded(source, 2), 0)
    if length not in (23, 54, 55):
        raise ValueError('Unknown Z80 extended header')
    extended = read_bounded(source, length)
    pages: set[int] = set()
    records: int | None = None
    while source.tell() < size:
        page = read_bounded(source, 3)
        if page == b'\0\0\0':
            if read_bounded(source, 3) != b'SLT' or not require_slt:
                raise ValueError('Unexpected Z80 extension')
            records = _slt_directory(source, size)
            break
        length = le_int(page, 0)
        if not length or page[2] in pages:
            raise ValueError('Invalid Z80 RAM page')
        pages.add(page[2])
        if length == 0xffff:
            skip_bounded(source, 0x4000, size)
        elif _z80_rle_size(read_bounded(source, length)) != 0x4000:
            raise ValueError('Invalid Z80 compressed page length')
    if not pages or require_slt != (records is not None):
        raise ValueError('Snapshot is missing its RAM pages or SLT directory')
    metadata |= {'program_counter': le_int(extended, 0), 'version': 2 if len(extended) == 23 else 3,
                 'machine_id': extended[2], 'ram_pages': tuple(sorted(pages))}
    if records is not None:
        metadata['level_records'] = records
    return metadata


def slt(source: ROBinary, size: int) -> InfoDict:
    '''Read a Z80 snapshot with an SLT directory.'''
    return z80(source, size, require_slt=True)


def szx(source: ROBinary, size: int) -> InfoDict:
    '''Read the ZX-State header and identify register and RAM chunks.'''
    header = read_bounded(source, 8)
    if header[:4] != b'ZXST' or header[4] != 1:
        raise ValueError('Unsupported ZX-State header')
    metadata: InfoDict = {'version': f'{header[4]}.{header[5]}', 'machine_id': header[6], 'flags': header[7]}
    pages = []
    for tag, length in iter_chunks(source, size):
        if tag == b'Z80R':
            if length < 29:
                raise ValueError('Truncated ZX-State register chunk')
            registers = read_bounded(source, 29)
            metadata |= {'program_counter': le_int(registers, 22), 'stack_pointer': le_int(registers, 20)}
        elif tag == b'RAMP':
            if length < 3:
                raise ValueError('Truncated ZX-State RAM chunk')
            pages.append(read_bounded(source, 3)[2])
    metadata['ram_pages'] = tuple(sorted(pages))
    return metadata


def zxs(source: ROBinary, size: int) -> InfoDict:
    '''Read the RIFF SNAP header and identify machine-state and RAM chunks.'''
    header = read_bounded(source, 12)
    if header[:4] != b'RIFF' or header[8:] != b'SNAP' or le_int(header, 4, 4) != size - 8:
        raise ValueError('Invalid ZXS RIFF header')
    identifiers = tuple(tag.decode('ascii', errors='replace') for tag, _ in iter_chunks(source, size, aligned=True))
    if 'fmt ' not in identifiers:
        raise ValueError('ZXS snapshot is missing its format chunk')
    return {'chunks': identifiers}
