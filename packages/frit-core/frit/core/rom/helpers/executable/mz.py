# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read DOS MZ and Windows NE, LE, LX, PE, and PE32+ executable headers.'''

from dataclasses import dataclass
from struct import Struct
from typing import TYPE_CHECKING, Final

from ....types.exceptions import FRITException
lazy from ....util import read_exact, stream_lock

if TYPE_CHECKING:
    from ....types.file import ROBinary

_MZ_HDR: Final = Struct('<2s13H')
_NE_HDR: Final = Struct('<2sBBHHIBBHHHHHHIIIHHHHHHBBHH')
_LE_LX_HDR: Final = Struct('<2sBBHIIHIIIIIIIIIIII')
_PE_COFF_HDR: Final = Struct('<HHIIIHH')
_PE32_OPT_PREFIX: Final = Struct('<HBBIIIIIII')
_PE32P_OPT_PREFIX: Final = Struct('<HBBIIIIIQ')
_PE_SUBSYSTEM_32: Final = Struct('<H')
_PE_SCN_HDR: Final = Struct('<8sIIIIIIHHI')

_MZ_MAGICS: Final = frozenset({b'MZ', b'ZM'})
_EXTENDED_MAGICS: Final = frozenset({b'NE', b'LE', b'LX'})

_NE_TARGET_OS: Final = frozenset({0, 1, 2, 3, 4, 5})
_NE_OS_NAMES: Final = frozendict({
    0: 'Unknown',
    1: 'OS/2',
    2: 'Windows',
    3: 'European MS-DOS 4.x',
    4: 'Windows 386',
    5: 'BOSS',
})

_LE_LX_OS_NAMES: Final = frozendict({
    0: 'Unknown',
    1: 'OS/2',
    2: 'Windows',
    3: 'DOS 4.x',
    4: 'Windows 386',
    5: 'IBM Microkernel',
})

_LE_LX_CPU_NAMES: Final = frozendict({
    1: '286',
    2: '386',
    3: '486',
    4: 'Pentium',
    0x20: 'i860',
    0x21: 'i860XR',
    0x40: 'MIPS R2000/R3000',
    0x41: 'MIPS R6000',
    0x42: 'MIPS R4000',
})

_PE_MACHINES: Final = frozendict({
    0x0000: 'Unknown',
    0x014c: 'I386',
    0x0166: 'MIPS',
    0x0184: 'Alpha',
    0x01a2: 'SH3',
    0x01a6: 'SH4',
    0x01c0: 'ARM',
    0x01c2: 'Thumb',
    0x01c4: 'ARMNT',
    0x01f0: 'PowerPC',
    0x0200: 'IA64',
    0x5032: 'RISCV32',
    0x5064: 'RISCV64',
    0x8664: 'AMD64',
    0xaa64: 'ARM64',
})

_PE_SUBSYSTEMS: Final = frozendict({
    0: 'Unknown',
    1: 'Native',
    2: 'Windows GUI',
    3: 'Windows CUI',
    5: 'OS/2 CUI',
    7: 'POSIX CUI',
    9: 'Windows CE GUI',
    10: 'EFI Application',
    11: 'EFI Boot Service Driver',
    12: 'EFI Runtime Driver',
    13: 'EFI ROM',
    14: 'Xbox',
    16: 'Windows Boot Application',
})


class InvalidMZ(FRITException, ValueError):
    '''Raised when an MZ, NE, LE, LX, PE, or PE32+ header is invalid or unsupported.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class MZHeader:
    '''Parsed DOS MZ executable header.'''
    signature: str
    last_page_bytes: int
    pages: int
    relocations: int
    header_paragraphs: int
    min_extra_paragraphs: int
    max_extra_paragraphs: int
    initial_ss: int
    initial_sp: int
    checksum: int
    initial_ip: int
    initial_cs: int
    relocation_offset: int
    overlay_number: int
    new_header_offset: int | None
    extended_signature: str | None


@dataclass(kw_only=True, frozen=True, slots=True)
class NEHeader:
    '''Parsed 16-bit New Executable (NE) header.'''
    linker_version: tuple[int, int]
    program_flags: int
    application_flags: int
    segment_count: int
    initial_cs: int
    initial_ip: int
    initial_ss: int
    initial_sp: int
    target_os: str


@dataclass(kw_only=True, frozen=True, slots=True)
class LELXHeader:
    '''Parsed Linear Executable (LE or LX) header.'''
    signature: str
    byte_order: str
    word_order: str
    format_level: int
    cpu: str
    target_os: str
    module_version: int
    module_flags: int
    page_count: int
    eip_object: int
    eip: int
    esp_object: int
    esp: int
    page_size: int


@dataclass(kw_only=True, frozen=True, slots=True)
class PESection:
    '''A PE/PE32+ section header.'''
    name: str
    virtual_size: int
    virtual_address: int
    raw_size: int
    raw_offset: int
    characteristics: int


@dataclass(kw_only=True, frozen=True, slots=True)
class PEHeader:
    '''Parsed Portable Executable (PE32 or PE32+) header.'''
    is_pe32_plus: bool
    machine: str
    timestamp: int
    characteristics: int
    entry_point: int
    image_base: int
    subsystem: str
    sections: tuple[PESection, ...]


def _read_mz_unlocked(file: ROBinary) -> tuple[MZHeader, int]:
    file.seek(0)
    file_size = file.seek(0, 2)
    if file_size < _MZ_HDR.size:
        raise InvalidMZ('File too small for MZ header')
    file.seek(0)
    (
        sig, last_page, pages, relocs, hdr_paras, min_extra, max_extra,
        ss, sp, checksum, ip, cs, reloc_off, overlay,
    ) = _MZ_HDR.unpack(read_exact(file, _MZ_HDR.size))
    if sig not in _MZ_MAGICS:
        raise InvalidMZ('Invalid MZ signature')
    hdr_bytes = hdr_paras * 16
    if hdr_paras < 2 or hdr_bytes > file_size:
        raise InvalidMZ('Invalid MZ header size')
    if pages == 0 or last_page > 512:
        raise InvalidMZ('Invalid MZ page count')
    if relocs and (reloc_off < _MZ_HDR.size or reloc_off + relocs * 4 > file_size):
        raise InvalidMZ('Invalid MZ relocation table')

    new_header_offset: int | None = None
    extended_signature: str | None = None
    if file_size >= 0x40:
        file.seek(0x3c)
        lfanew = int.from_bytes(read_exact(file, 4), 'little')
        if lfanew >= 0x40 and lfanew + 4 <= file_size:
            new_header_offset = lfanew
            file.seek(lfanew)
            ext = read_exact(file, 4)
            if ext == b'PE\x00\x00':
                extended_signature = 'PE'
            elif ext[:2] in _EXTENDED_MAGICS:
                extended_signature = ext[:2].decode('ascii')

    return (
        MZHeader(
            signature=sig.decode('ascii'),
            last_page_bytes=last_page,
            pages=pages,
            relocations=relocs,
            header_paragraphs=hdr_paras,
            min_extra_paragraphs=min_extra,
            max_extra_paragraphs=max_extra,
            initial_ss=ss,
            initial_sp=sp,
            checksum=checksum,
            initial_ip=ip,
            initial_cs=cs,
            relocation_offset=reloc_off,
            overlay_number=overlay,
            new_header_offset=new_header_offset,
            extended_signature=extended_signature,
        ),
        file_size,
    )


def parse_mz(file: ROBinary) -> MZHeader:
    '''Read a DOS MZ header from offset zero and preserve the stream position.'''
    with stream_lock(file):
        position = file.tell()
        try:
            mz, _ = _read_mz_unlocked(file)
        except OSError as error:
            raise InvalidMZ('Could not read MZ header') from error
        finally:
            file.seek(position)
    return mz


def parse_ne(file: ROBinary) -> NEHeader:
    '''Read a 16-bit Windows/OS/2 NE header from offset zero and preserve the stream position.'''
    with stream_lock(file):
        position = file.tell()
        try:
            mz, file_size = _read_mz_unlocked(file)
            if mz.extended_signature != 'NE' or mz.new_header_offset is None:
                raise InvalidMZ('Not an NE executable')
            if mz.new_header_offset + _NE_HDR.size > file_size:
                raise InvalidMZ('NE header extends past end of file')
            file.seek(mz.new_header_offset)
            fields = _NE_HDR.unpack(read_exact(file, _NE_HDR.size))
            _, lver, lrev, _, _, _, pflags, aflags, _, _, _, _, _, _, cs_ip, ss_sp, segs, *_ = fields
            target_os = fields[23]
            if target_os not in _NE_TARGET_OS:
                raise InvalidMZ('Invalid NE target OS')
        except OSError as error:
            raise InvalidMZ('Could not read NE header') from error
        finally:
            file.seek(position)

    return NEHeader(
        linker_version=(lver, lrev),
        program_flags=pflags,
        application_flags=aflags,
        segment_count=segs,
        initial_cs=(cs_ip >> 16) & 0xffff,
        initial_ip=cs_ip & 0xffff,
        initial_ss=(ss_sp >> 16) & 0xffff,
        initial_sp=ss_sp & 0xffff,
        target_os=_NE_OS_NAMES.get(target_os, f'0x{target_os:02x}'),
    )


def parse_le_lx(file: ROBinary) -> LELXHeader:
    '''Read a Windows/OS/2 LE or LX linear executable header and preserve the stream position.'''
    with stream_lock(file):
        position = file.tell()
        try:
            mz, file_size = _read_mz_unlocked(file)
            if mz.extended_signature not in ('LE', 'LX') or mz.new_header_offset is None:
                raise InvalidMZ('Not an LE or LX executable')
            if mz.new_header_offset + _LE_LX_HDR.size > file_size:
                raise InvalidMZ('LE/LX header extends past end of file')
            file.seek(mz.new_header_offset)
            (
                sig, byte_ord, word_ord, cpu, fmt_level, target_os, mod_ver, mod_flags,
                page_count, eip_obj, eip, esp_obj, esp, page_size, *_
            ) = _LE_LX_HDR.unpack(read_exact(file, _LE_LX_HDR.size))
            if byte_ord not in (0, 1) or word_ord not in (0, 1):
                raise InvalidMZ('Invalid LE/LX byte or word order')
            if page_size == 0:
                raise InvalidMZ('Invalid LE/LX page size')
        except OSError as error:
            raise InvalidMZ('Could not read LE/LX header') from error
        finally:
            file.seek(position)

    return LELXHeader(
        signature=sig.decode('ascii'),
        byte_order='little' if byte_ord == 0 else 'big',
        word_order='little' if word_ord == 0 else 'big',
        format_level=fmt_level,
        cpu=_LE_LX_CPU_NAMES.get(cpu, f'0x{cpu:04x}'),
        target_os=_LE_LX_OS_NAMES.get(target_os, f'0x{target_os:04x}'),
        module_version=mod_ver,
        module_flags=mod_flags,
        page_count=page_count,
        eip_object=eip_obj,
        eip=eip,
        esp_object=esp_obj,
        esp=esp,
        page_size=page_size,
    )


def parse_pe(file: ROBinary) -> PEHeader:
    '''Read a Windows PE (PE32) or PE32+ executable header and preserve the stream position.'''
    with stream_lock(file):
        position = file.tell()
        try:
            mz, file_size = _read_mz_unlocked(file)
            if mz.extended_signature != 'PE' or mz.new_header_offset is None:
                raise InvalidMZ('Not a PE executable')
            coff_offset = mz.new_header_offset + 4
            if coff_offset + _PE_COFF_HDR.size > file_size:
                raise InvalidMZ('PE COFF header extends past end of file')
            file.seek(coff_offset)
            machine, nscns, timdat, _, _, opthdr_size, chars = _PE_COFF_HDR.unpack(read_exact(file, _PE_COFF_HDR.size))
            scn_table_offset = coff_offset + _PE_COFF_HDR.size + opthdr_size
            scn_table_end = scn_table_offset + nscns * _PE_SCN_HDR.size
            if opthdr_size < 0x46 or scn_table_end > file_size:
                raise InvalidMZ('PE optional header or section table extends past end of file')

            opt_bytes = read_exact(file, opthdr_size)
            opt_magic = int.from_bytes(opt_bytes[:2], 'little')
            if opt_magic == 0x010b:
                is_pe32_plus = False
                _, _, _, _, _, _, entry_point, _, _, image_base = _PE32_OPT_PREFIX.unpack_from(opt_bytes)
            elif opt_magic == 0x020b:
                is_pe32_plus = True
                _, _, _, _, _, _, entry_point, _, image_base = _PE32P_OPT_PREFIX.unpack_from(opt_bytes)
            else:
                raise InvalidMZ('Invalid PE optional header magic')

            subsystem_id, = _PE_SUBSYSTEM_32.unpack_from(opt_bytes, 0x44)
            file.seek(scn_table_offset)
            sections = []
            for _ in range(nscns):
                raw_name, vsize, vaddr, rsize, roff, _, _, _, _, scn_chars = _PE_SCN_HDR.unpack(read_exact(file, _PE_SCN_HDR.size))
                if rsize and roff and roff + rsize > file_size:
                    raise InvalidMZ('PE section data extends past end of file')
                sections.append(PESection(
                    name=raw_name.split(b'\x00', 1)[0].decode('ascii', errors='replace'),
                    virtual_size=vsize,
                    virtual_address=vaddr,
                    raw_size=rsize,
                    raw_offset=roff,
                    characteristics=scn_chars,
                ))
        except OSError as error:
            raise InvalidMZ('Could not read PE header') from error
        finally:
            file.seek(position)

    return PEHeader(
        is_pe32_plus=is_pe32_plus,
        machine=_PE_MACHINES.get(machine, f'0x{machine:04x}'),
        timestamp=timdat,
        characteristics=chars,
        entry_point=entry_point,
        image_base=image_base,
        subsystem=_PE_SUBSYSTEMS.get(subsystem_id, f'0x{subsystem_id:04x}'),
        sections=tuple(sections),
    )
