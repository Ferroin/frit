# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for COFF, ECOFF, and XCOFF header parsing.'''

lazy import struct

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO

import pytest

lazy from frit.core.rom.helpers.executable.coff import InvalidCOFF, parse_coff


def _build_coff32(
    magic: int,
    endian: str,
    *,
    with_opt: bool = True,
    opt_magic: int = 0x010b,
    with_section: bool = True,
    bss_only: bool = False,
    symptr: int = 0,
    nsyms: int = 0,
) -> bytes:
    opt = struct.pack(f'{endian}HHIIIIII', opt_magic, 1, 0x10, 0x04, 0x08, 0x1000, 0x1000, 0x2000) if with_opt else b''
    nscns = 1 if with_section else 0
    hdr = struct.pack(f'{endian}HHIIIHH', magic, nscns, 0x60000000, symptr, nsyms, len(opt), 0x0002)
    scn_end = len(hdr) + len(opt) + nscns * 40
    if with_section:
        if bss_only:
            scn = struct.pack(f'{endian}8sIIIIIIHHI', b'.bss\x00\x00\x00\x00', 0x3000, 0x3000, 0x100, 0, 0, 0, 0, 0, 0x0080)
            payload = b''
        else:
            scn = struct.pack(f'{endian}8sIIIIIIHHI', b'.text\x00\x00\x00', 0x1000, 0x1000, 4, scn_end, 0, 0, 0, 0, 0x0020)
            payload = b'\x90\x90\x90\x90'
    else:
        scn = b''
        payload = b''
    return hdr + opt + scn + payload


def _build_alpha_ecoff(*, opt_magic: int = 0x010b, with_opt: bool = True) -> bytes:
    opt = struct.pack(
        '<HHHHQQQQQQQIIQ',
        opt_magic, 1, 0, 0, 0x20, 0x10, 0x08, 0x1_0000_1000, 0x1_0000_1000, 0x1_0000_2000, 0x1_0000_3000, 0, 0, 0,
    ) if with_opt else b''
    hdr = struct.pack('<HHIQIHH', 0x0183, 1, 0x60000000, 0, 0, len(opt), 0x0002)
    scn_end = len(hdr) + len(opt) + 64
    scn = struct.pack('<8sQQQQQQHHI', b'.text\x00\x00\x00', 0x1_0000_1000, 0x1_0000_1000, 4, scn_end, 0, 0, 0, 0, 0x0020)
    return hdr + opt + scn + b'\x01\x02\x03\x04'


def _build_xcoff64(*, opt_magic: int = 0x010b, with_opt: bool = True) -> bytes:
    opt = struct.pack(
        '>HHIQQQHHHHHHHH2sBBBBBBQQQQ',
        opt_magic, 1, 0, 0x1000, 0x2000, 0x3000, 1, 1, 2, 2, 0, 3, 4, 4, b'1L', 0, 0, 0, 0, 0, 0,
        0x40, 0x20, 0x10, 0x1_0000_0000,
    ) if with_opt else b''
    hdr = struct.pack('>HHIQHHI', 0x01f7, 1, 0x60000000, 0, len(opt), 0x0002, 0)
    scn_end = len(hdr) + len(opt) + 72
    scn = struct.pack('>8sQQQQQQIIII', b'.text\x00\x00\x00', 0x1000, 0x1000, 4, scn_end, 0, 0, 0, 0, 0x0020, 0)
    return hdr + opt + scn + b'\xaa\xbb\xcc\xdd'


@pytest.mark.parametrize(('magic', 'endian', 'variant', 'machine'), (
    (0x014c, '<', 'COFF', 'I386'),
    (0x0150, '>', 'COFF', 'M68K'),
    (0x0160, '>', 'ECOFF', 'MIPS'),
    (0x0162, '<', 'ECOFF', 'MIPS'),
    (0x01df, '>', 'XCOFF', 'PowerPC'),
))
def test_parse_coff32_variants(magic: int, endian: str, variant: str, machine: str) -> None:
    data = _build_coff32(magic, endian)
    source = BytesIO(data)
    source.seek(5)

    coff = parse_coff(source)

    assert source.tell() == 5
    assert coff.variant == variant
    assert coff.bits == 32
    assert coff.byte_order == ('little' if endian == '<' else 'big')
    assert coff.magic == magic
    assert coff.machine == machine
    assert coff.entry_point == 0x1000
    assert coff.text_size == 0x10
    assert coff.data_size == 0x04
    assert coff.bss_size == 0x08
    assert len(coff.sections) == 1
    assert coff.sections[0].name == '.text'


def test_parse_coff_without_optional_header_and_bss() -> None:
    data = _build_coff32(0x014c, '<', with_opt=False, bss_only=True)
    coff = parse_coff(BytesIO(data))
    assert coff.entry_point is None
    assert coff.optional_header_size == 0
    assert len(coff.sections) == 1
    assert coff.sections[0].name == '.bss'


def test_parse_coff_short_optional_header() -> None:
    '''An optional header too small for any known layout MUST be skipped, leaving its fields unset.'''
    data = struct.pack('<HHIIIHH', 0x014c, 0, 0, 0, 0, 4, 0x0002) + b'\x0b\x01\x00\x00'
    coff = parse_coff(BytesIO(data))
    assert coff.optional_header_size == 4
    assert coff.entry_point is None
    assert coff.sections == ()


def test_parse_alpha_ecoff() -> None:
    coff = parse_coff(BytesIO(_build_alpha_ecoff()))
    assert coff.variant == 'ECOFF'
    assert coff.bits == 64
    assert coff.byte_order == 'little'
    assert coff.machine == 'Alpha'
    assert coff.entry_point == 0x1_0000_1000
    assert len(coff.sections) == 1


def test_parse_xcoff64() -> None:
    coff = parse_coff(BytesIO(_build_xcoff64()))
    assert coff.variant == 'XCOFF'
    assert coff.bits == 64
    assert coff.byte_order == 'big'
    assert coff.machine == 'PowerPC64'
    assert coff.entry_point == 0x1_0000_0000
    assert len(coff.sections) == 1


def test_parse_coff_invalid_cases() -> None:
    # Unrecognized magic
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(b'\x00\x00' + bytes(30)))

    # Truncated
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(b'\x4c\x01' + bytes(5)))

    # Section table past EOF
    bad_scn_table = struct.pack('<HHIIIHH', 0x014c, 5, 0, 0, 0, 0, 0)
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(bad_scn_table))

    # Symbol table offset out of range
    bad_symptr = _build_coff32(0x014c, '<', with_opt=False, with_section=False, symptr=4)
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(bad_symptr))

    # Symbol table extends past EOF
    bad_syms = _build_coff32(0x014c, '<', with_opt=False, with_section=False, symptr=20, nsyms=2)
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(bad_syms))

    # Invalid optional header magic (COFF, Alpha ECOFF, XCOFF64)
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(_build_coff32(0x014c, '<', opt_magic=0x9999)))
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(_build_alpha_ecoff(opt_magic=0x9999)))
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(_build_xcoff64(opt_magic=0x9999)))

    # Section data extends past EOF
    bad_scn_data = _build_coff32(0x014c, '<', with_opt=False)[:-2]
    with pytest.raises(InvalidCOFF):
        parse_coff(BytesIO(bad_scn_data))


def test_coff_shared_stream_position() -> None:
    source = BytesIO(_build_coff32(0x014c, '<'))
    source.seek(7)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(parse_coff, (source,) * 16))

    assert all(header.entry_point == 0x1000 for header in results)
    assert source.tell() == 7
