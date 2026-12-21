# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read COFF, ECOFF, and XCOFF file headers, optional headers, and section headers.'''

import re

from dataclasses import dataclass
from struct import Struct
from typing import TYPE_CHECKING, Final

from ....types.exceptions import FRITException
lazy from ....util import read_exact, stream_lock

if TYPE_CHECKING:
    from ....types.file import ROBinary

_COFF_HDR_LE: Final = Struct('<HHIIIHH')
_COFF_HDR_BE: Final = Struct('>HHIIIHH')
_XCOFF64_HDR_BE: Final = Struct('>HHIQHHI')
_ALPHA_ECOFF_HDR_LE: Final = Struct('<HHIQIHH')

_COFF_OPT_LE: Final = Struct('<HHIIIIII')
_COFF_OPT_BE: Final = Struct('>HHIIIIII')
_ALPHA_ECOFF_OPT_LE: Final = Struct('<HHHHQQQQQQQIIQ')
_XCOFF64_OPT_BE: Final = Struct('>HHIQQQHHHHHHHH2sBBBBBBQQQQ')

_COFF_SCN_LE: Final = Struct('<8sIIIIIIHHI')
_COFF_SCN_BE: Final = Struct('>8sIIIIIIHHI')
_ALPHA_ECOFF_SCN_LE: Final = Struct('<8sQQQQQQHHI')
_XCOFF64_SCN_BE: Final = Struct('>8sQQQQQQIIII')

_OPT_MAGICS: Final = frozenset({
    0x0107,  # OMAGIC
    0x0108,  # NMAGIC
    0x010b,  # ZMAGIC / XCOFF / PE32
    0x010d,  # LIBMAGIC
    0x020b,  # PE32+
})

# Big-endian COFF, ECOFF, and XCOFF magic numbers: magic -> (variant, bits, machine_name)
_BE_MAGICS: Final = frozendict({
    0x0120: ('COFF', 32, 'NUON'),
    0x0150: ('COFF', 32, 'M68K'),
    0x0151: ('COFF', 32, 'M68K'),
    0x0152: ('COFF', 32, 'M68K'),
    0x0160: ('ECOFF', 32, 'MIPS'),
    0x0170: ('COFF', 32, 'WE32000'),
    0x01df: ('XCOFF', 32, 'PowerPC'),
    0x01f7: ('XCOFF', 64, 'PowerPC64'),
    0x0500: ('COFF', 32, 'SH'),
})

# Little-endian COFF and ECOFF magic numbers: magic -> (variant, bits, machine_name)
_LE_MAGICS: Final = frozendict({
    0x014c: ('COFF', 32, 'I386'),
    0x014d: ('COFF', 32, 'I860'),
    0x0162: ('ECOFF', 32, 'MIPS'),
    0x0166: ('COFF', 32, 'MIPS'),
    0x0183: ('ECOFF', 64, 'Alpha'),
    0x0184: ('COFF', 32, 'Alpha'),
    0x01c0: ('COFF', 32, 'ARM'),
    0x01c2: ('COFF', 32, 'Thumb'),
    0x01c4: ('COFF', 32, 'ARMNT'),
    0x01d3: ('COFF', 32, 'AM33'),
    0x01f0: ('COFF', 32, 'PowerPC'),
    0x0200: ('COFF', 64, 'IA64'),
    0x0266: ('COFF', 32, 'MIPS16'),
    0x0550: ('COFF', 32, 'SH'),
    0x5032: ('COFF', 32, 'RISCV32'),
    0x5064: ('COFF', 64, 'RISCV64'),
    0x8664: ('COFF', 64, 'AMD64'),
    0xaa64: ('COFF', 64, 'ARM64'),
})

_STYP_BSS: Final = 0x0080

#: Compiled regex matching the 20-byte prefix of any supported COFF, ECOFF, or XCOFF file.
COFF_MAGIC_REGEX: Final = re.compile(
    b'(?:'
    + b'|'.join(
        re.escape(magic.to_bytes(2, 'big')) for magic in sorted(_BE_MAGICS)
    )
    + b'|'
    + b'|'.join(
        re.escape(magic.to_bytes(2, 'little')) for magic in sorted(_LE_MAGICS)
    )
    + b').{18}',
    re.DOTALL,
)


class InvalidCOFF(FRITException, ValueError):
    '''Raised when a COFF, ECOFF, or XCOFF header is invalid or unsupported.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class COFFSection:
    '''A COFF, ECOFF, or XCOFF section header.'''
    name: str
    physical_address: int
    virtual_address: int
    size: int
    file_offset: int
    flags: int


@dataclass(kw_only=True, frozen=True, slots=True)
class COFFHeader:
    '''Parsed COFF, ECOFF, or XCOFF file header, optional header, and section headers.'''
    variant: str
    bits: int
    byte_order: str
    magic: int
    machine: str
    timestamp: int
    flags: int
    optional_header_size: int
    entry_point: int | None
    text_size: int | None
    data_size: int | None
    bss_size: int | None
    text_start: int | None
    data_start: int | None
    sections: tuple[COFFSection, ...]


def _decode_section_name(raw: bytes) -> str:
    return raw.split(b'\x00', 1)[0].decode('ascii', errors='replace')


def _detect_magic(prefix: bytes) -> tuple[str, int, str, int, str]:
    be_magic = int.from_bytes(prefix, 'big')
    if be_magic in _BE_MAGICS:
        variant, bits, machine = _BE_MAGICS[be_magic]
        return variant, bits, 'big', be_magic, machine
    le_magic = int.from_bytes(prefix, 'little')
    if le_magic in _LE_MAGICS:
        variant, bits, machine = _LE_MAGICS[le_magic]
        return variant, bits, 'little', le_magic, machine
    raise InvalidCOFF('Unrecognized COFF magic number')


def parse_coff(file: ROBinary) -> COFFHeader:
    '''Read a COFF, ECOFF, or XCOFF file from offset zero and preserve the stream position.

       Supports 32- and 64-bit standard COFF, ECOFF (MIPS and Alpha), and XCOFF
       (32- and 64-bit) headers. Raises InvalidCOFF for malformed or unsupported headers.'''
    read = read_exact
    with stream_lock(file):
        position = file.tell()
        try:
            file.seek(0)
            prefix = read(file, 2)
            variant, bits, byte_order, magic, machine = _detect_magic(prefix)
            file.seek(0)
            file_size = file.seek(0, 2)
            file.seek(0)

            if variant == 'XCOFF' and bits == 64:
                hdr_struct = _XCOFF64_HDR_BE
                scn_struct = _XCOFF64_SCN_BE
                _, nscns, timdat, symptr, opthdr, flags, nsyms = hdr_struct.unpack(read(file, hdr_struct.size))
            elif variant == 'ECOFF' and bits == 64:
                hdr_struct = _ALPHA_ECOFF_HDR_LE
                scn_struct = _ALPHA_ECOFF_SCN_LE
                _, nscns, timdat, symptr, nsyms, opthdr, flags = hdr_struct.unpack(read(file, hdr_struct.size))
            else:
                hdr_struct = _COFF_HDR_BE if byte_order == 'big' else _COFF_HDR_LE
                scn_struct = _COFF_SCN_BE if byte_order == 'big' else _COFF_SCN_LE
                _, nscns, timdat, symptr, nsyms, opthdr, flags = hdr_struct.unpack(read(file, hdr_struct.size))

            scn_table_end = hdr_struct.size + opthdr + nscns * scn_struct.size
            if scn_table_end > file_size:
                raise InvalidCOFF('COFF header or section table extends past end of file')
            if symptr and (symptr < scn_table_end or symptr > file_size):
                raise InvalidCOFF('COFF symbol table offset is out of range')
            if symptr and nsyms and variant != 'ECOFF' and symptr + nsyms * 18 > file_size:
                raise InvalidCOFF('COFF symbol table extends past end of file')

            entry_point: int | None = None
            text_size: int | None = None
            data_size: int | None = None
            bss_size: int | None = None
            text_start: int | None = None
            data_start: int | None = None
            if opthdr:
                opt_bytes = read(file, opthdr)
                if variant == 'XCOFF' and bits == 64 and opthdr >= _XCOFF64_OPT_BE.size:
                    opt_fields = _XCOFF64_OPT_BE.unpack_from(opt_bytes)
                    if opt_fields[0] not in _OPT_MAGICS:
                        raise InvalidCOFF('Invalid XCOFF64 optional header magic')
                    text_start, data_start = opt_fields[3], opt_fields[4]
                    text_size, data_size, bss_size, entry_point = opt_fields[21], opt_fields[22], opt_fields[23], opt_fields[24]
                elif variant == 'ECOFF' and bits == 64 and opthdr >= _ALPHA_ECOFF_OPT_LE.size:
                    opt_fields = _ALPHA_ECOFF_OPT_LE.unpack_from(opt_bytes)
                    if opt_fields[0] not in _OPT_MAGICS:
                        raise InvalidCOFF('Invalid Alpha ECOFF optional header magic')
                    text_size, data_size, bss_size, entry_point = opt_fields[4], opt_fields[5], opt_fields[6], opt_fields[7]
                    text_start, data_start = opt_fields[8], opt_fields[9]
                elif opthdr >= _COFF_OPT_LE.size:
                    opt_struct = _COFF_OPT_BE if byte_order == 'big' else _COFF_OPT_LE
                    opt_magic, _, text_size, data_size, bss_size, entry_point, text_start, data_start = opt_struct.unpack_from(opt_bytes)
                    if opt_magic not in _OPT_MAGICS:
                        raise InvalidCOFF('Invalid COFF optional header magic')

            sections = []
            for _ in range(nscns):
                raw_name, paddr, vaddr, size, scnptr, _, _, _, _, scn_flags, *_ = scn_struct.unpack(read(file, scn_struct.size))
                if scnptr and size and not (scn_flags & _STYP_BSS):
                    if scnptr < scn_table_end or scnptr + size > file_size:
                        raise InvalidCOFF('COFF section data extends past end of file')
                sections.append(COFFSection(
                    name=_decode_section_name(raw_name),
                    physical_address=paddr,
                    virtual_address=vaddr,
                    size=size,
                    file_offset=scnptr,
                    flags=scn_flags,
                ))
        except OSError as error:
            raise InvalidCOFF('Could not read COFF headers') from error
        finally:
            file.seek(position)

    return COFFHeader(
        variant=variant,
        bits=bits,
        byte_order=byte_order,
        magic=magic,
        machine=machine,
        timestamp=timdat,
        flags=flags,
        optional_header_size=opthdr,
        entry_point=entry_point,
        text_size=text_size,
        data_size=data_size,
        bss_size=bss_size,
        text_start=text_start,
        data_start=data_start,
        sections=tuple(sections),
    )
