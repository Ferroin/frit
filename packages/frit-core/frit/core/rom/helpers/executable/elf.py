# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read ELF file headers and program headers using the System V ABI layout.'''

from dataclasses import dataclass
from struct import Struct
from typing import TYPE_CHECKING, Final, Self

from ....types.exceptions import FRITException
lazy from ....util import read_exact, stream_lock

if TYPE_CHECKING:
    from ....types.file import ROBinary

#: The four-byte ELF signature at the start of the identification block.
ELF_MAGIC: Final = b'\x7fELF'
ET_EXEC: Final = 2
EM_MIPS: Final = 8
PT_LOAD: Final = 1

_LAYOUTS: Final = frozendict({
    (1, 1): (Struct('<HHIIIIIHHHHHH'), Struct('<8I'), 'little'),
    (1, 2): (Struct('>HHIIIIIHHHHHH'), Struct('>8I'), 'big'),
    (2, 1): (Struct('<HHIQQQIHHHHHH'), Struct('<II6Q'), 'little'),
    (2, 2): (Struct('>HHIQQQIHHHHHH'), Struct('>II6Q'), 'big'),
})


class InvalidELF(FRITException, ValueError):
    '''Raised when an ELF header or its program headers are invalid or unsupported.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class ELFSegment:
    '''An ELF program header, with offsets and sizes expressed in bytes.'''
    type: int
    flags: int
    offset: int
    virtual_address: int
    physical_address: int
    file_size: int
    memory_size: int
    alignment: int

    def file_offset(self: Self, address: int, size: int = 1) -> int | None:
        '''Translate a virtual address range into a file offset if backed by this segment.'''
        relative = address - self.virtual_address
        if size <= 0 or relative < 0 or relative + size > self.file_size:
            return None
        return self.offset + relative


@dataclass(kw_only=True, frozen=True, slots=True)
class ELFHeader:
    '''ELF identification and program headers in their original order.'''
    bits: int
    byte_order: str
    os_abi: int
    abi_version: int
    type: int
    machine: int
    entry_point: int
    flags: int
    segments: tuple[ELFSegment, ...]


def parse_elf(file: ROBinary) -> ELFHeader:
    '''Read an ELF file from offset zero and preserve the stream position.

       Supports 32- and 64-bit files in either byte order. Section headers
       and extended program header numbering are outside the scope of this
       parser. Raises InvalidELF for malformed or unsupported headers.'''
    read = read_exact
    with stream_lock(file):
        position = file.tell()
        try:
            file.seek(0)
            ident = read(file, 0x10)
            if ident[:4] != ELF_MAGIC or ident[6] != 1:
                raise InvalidELF('Invalid ELF identification')
            layout = _LAYOUTS.get((ident[4], ident[5]))
            if layout is None:
                raise InvalidELF('Unsupported ELF class or byte order')

            header, program_header, byte_order = layout
            elf_type, machine, version, entry, phoff, _, flags, ehsize, phentsize, phnum, _, _, _ = (
                header.unpack(read(file, header.size))
            )
            if version != 1 or ehsize < 0x10 + header.size:
                raise InvalidELF('Invalid ELF header version or size')

            file_size = file.seek(0, 2)
            if ehsize > file_size:
                raise InvalidELF('ELF header extends past end of file')
            if phnum and (phnum == 0xFFFF or phoff < ehsize or phentsize < program_header.size
                          or phoff + phnum * phentsize > file_size):
                raise InvalidELF('Invalid ELF program header table')

            is_32_bit = ident[4] == 1
            segments = []
            for index in range(phnum):
                file.seek(phoff + index * phentsize)
                fields = program_header.unpack(read(file, program_header.size))
                if is_32_bit:
                    segment_type, offset, vaddr, paddr, filesz, memsz, segment_flags, align = fields
                else:
                    segment_type, segment_flags, offset, vaddr, paddr, filesz, memsz, align = fields

                if segment_type == PT_LOAD and (filesz > memsz or filesz and offset + filesz > file_size):
                    raise InvalidELF('Invalid ELF load segment size')
                segments.append(ELFSegment(
                    type=segment_type, flags=segment_flags, offset=offset, virtual_address=vaddr, physical_address=paddr,
                    file_size=filesz, memory_size=memsz, alignment=align,
                ))
        except OSError as error:
            raise InvalidELF('Could not read ELF headers') from error
        finally:
            file.seek(position)

    return ELFHeader(
        bits=32 if is_32_bit else 64, byte_order=byte_order, os_abi=ident[7], abi_version=ident[8],
        type=elf_type, machine=machine, entry_point=entry, flags=flags, segments=tuple(segments),
    )
