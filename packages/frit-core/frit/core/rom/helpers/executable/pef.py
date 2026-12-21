# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read Classic Mac OS Preferred Executable Format (PEF) container headers.'''

from dataclasses import dataclass
from struct import Struct
from typing import TYPE_CHECKING, Final

from ....types.exceptions import FRITException
lazy from ....util import read_exact, stream_lock

if TYPE_CHECKING:
    from ....types.file import ROBinary

#: The 8-byte PEF container signature (`Joy!peff`).
PEF_MAGIC: Final = b'Joy!peff'

_PEF_HDR: Final = Struct('>8s4sIIIIIHHI')
_PEF_SCN: Final = Struct('>iIIIIIBBBB')

_PEF_ARCHS: Final = frozendict({
    b'pwpc': 'PowerPC',
    b'm68k': 'M68K',
})

_PEF_SECTION_KINDS: Final = frozendict({
    0: 'Code',
    1: 'Unpacked Data',
    2: 'Pattern-Initialized Data',
    3: 'Constant',
    4: 'Loader',
    5: 'Debug',
    6: 'Executable Data',
    7: 'Exception',
    8: 'Traceback',
})


class InvalidPEF(FRITException, ValueError):
    '''Raised when a PEF container header or section table is invalid.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class PEFSection:
    '''A PEF container section header.'''
    kind: str
    default_address: int
    total_length: int
    unpacked_length: int
    container_length: int
    container_offset: int
    alignment: int


@dataclass(kw_only=True, frozen=True, slots=True)
class PEFHeader:
    '''Parsed PEF container header and section headers.'''
    architecture: str
    format_version: int
    timestamp: int
    old_def_version: int
    old_imp_version: int
    current_version: int
    instantiated_sections: int
    sections: tuple[PEFSection, ...]


def parse_pef(file: ROBinary) -> PEFHeader:
    '''Read a Mac OS PEF container header from offset zero and preserve the stream position.'''
    with stream_lock(file):
        position = file.tell()
        try:
            file.seek(0)
            file_size = file.seek(0, 2)
            if file_size < _PEF_HDR.size:
                raise InvalidPEF('File too small for PEF header')
            file.seek(0)
            (
                magic, arch_raw, fmt_ver, timestamp, old_def, old_imp, cur_ver,
                scn_count, inst_scns, reserved,
            ) = _PEF_HDR.unpack(read_exact(file, _PEF_HDR.size))
            if magic != PEF_MAGIC or fmt_ver != 1 or reserved != 0:
                raise InvalidPEF('Invalid PEF header signature, version, or reserved field')
            arch = _PEF_ARCHS.get(arch_raw)
            if arch is None:
                raise InvalidPEF('Unsupported PEF architecture')
            if inst_scns > scn_count:
                raise InvalidPEF('Instantiated section count exceeds total section count')
            scn_table_end = _PEF_HDR.size + scn_count * _PEF_SCN.size
            if scn_table_end > file_size:
                raise InvalidPEF('PEF section table extends past end of file')

            sections = []
            for _ in range(scn_count):
                _, def_addr, total_len, unpacked_len, cont_len, cont_off, kind, align, _, _ = (
                    _PEF_SCN.unpack(read_exact(file, _PEF_SCN.size))
                )
                if cont_len and (cont_off < scn_table_end or cont_off + cont_len > file_size):
                    raise InvalidPEF('PEF section data extends past end of file')
                sections.append(PEFSection(
                    kind=_PEF_SECTION_KINDS.get(kind, f'0x{kind:02x}'),
                    default_address=def_addr,
                    total_length=total_len,
                    unpacked_length=unpacked_len,
                    container_length=cont_len,
                    container_offset=cont_off,
                    alignment=1 << align,
                ))
        except OSError as error:
            raise InvalidPEF('Could not read PEF header') from error
        finally:
            file.seek(position)

    return PEFHeader(
        architecture=arch,
        format_version=fmt_ver,
        timestamp=timestamp,
        old_def_version=old_def,
        old_imp_version=old_imp,
        current_version=cur_ver,
        instantiated_sections=inst_scns,
        sections=tuple(sections),
    )
