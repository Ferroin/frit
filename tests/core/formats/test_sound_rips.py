# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for sound rips loaded through the built-in ROM registry.'''

from typing import TYPE_CHECKING
lazy import struct
lazy import zlib

import pytest

lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.header.exceptions import BadHeader
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.types.info import InfoDict


def _gb() -> bytes:
    header = struct.pack('<4sBB4HBB', b'GBS\x01', 3, 2, 0x400, 0x420, 0x440, 0xFFFE, 15, 4)
    return header + struct.pack('32s32s32s', b'Game', b'Composer', b'Copyright') + b'\xc9'


def _nsf(version: int = 1, program_size: int = 0) -> bytes:
    header = struct.pack('<5sBBB3H32s32s32s', b'NESM\x1a', version, 3, 2, 0x8000, 0x8003, 0x8006, b'Music', b'Artist', b'Year')
    timing = struct.pack('<H8sHBBB', 16639, bytes(range(8)), 19997, 2, 4, 0)
    return header + timing + program_size.to_bytes(3, 'little') + b'\x60'


def _chunk(kind: bytes, data: bytes = b'') -> bytes:
    return struct.pack('<I4s', len(data), kind) + data


def _nsfe_info(track_count: int = 2) -> bytes:
    return _chunk(b'INFO', struct.pack('<3HBBB', 0x8000, 0x8100, 0x8200, 0, 4, track_count))


def _nsfe() -> bytes:
    return (
        b'NSFE' + _nsfe_info() + _chunk(b'DATA', b'\x60') + _chunk(b'auth', b'Score\0Artist\0Year\0Ripper\0')
        + _chunk(b'tlbl', b'Intro\0Finale\0') + _chunk(b'text', b'Description\0') + _chunk(b'NEND') + b'trailing'
    )


def _hes_record(address: int, data: bytes) -> bytes:
    return struct.pack('<4sIII', b'DATA', len(data), address, 0) + data


def _hes() -> bytes:
    header = struct.pack('<4sBBH8s', b'HESM', 0, 2, 0x2345, bytes(range(8)))
    return header + _hes_record(0x2000, b'\x60') + _hes_record(0x4000, b'\x60\x60')


def _wsr() -> bytes:
    return b'\xcbWSRF\0\x04' + bytes(26)


def _spc(with_tag: bool = True) -> bytes:
    header = bytearray(0x100)
    header[:0x23] = b'SNES-SPC700 Sound File Data v0.30\x1a\x1a'
    header[0x23:0x2C] = struct.pack('<BBH5B', 0x1A if with_tag else 0x1B, 30, 0xBEEF, 1, 2, 3, 4, 5)
    header[0x2E:0x9E] = struct.pack('32s32s16s32s', b'Track', b'Game', b'Dumper', b'Comment')
    return bytes(header) + bytes(0x10100)


def _psf(version: int, tags: bytes = b'[TAG]TITLE=Two\r\nartist=Alice\nartist=Bob\n_lib=base.lib\nunused\n') -> bytes:
    program = zlib.compress(b'\x00')
    return struct.pack('<3sBIII', b'PSF', version, 1, len(program), zlib.crc32(program)) + b'R' + program + tags


@pytest.mark.parametrize(('extension', 'format_id', 'data', 'expected'), (
    ('.wsr', 'bandai-wonderswan-wsr', _wsr(), {'first_track': 4, 'program_size': 1}),
    ('.hes', 'nec-pc-engine-hes', _hes(), {'first_track': 2, 'init_address': 0x2345,
                                         'data_records': ({'address': 0x2000, 'size': 1}, {'address': 0x4000, 'size': 2})}),
    ('.gbs', 'nintendo-gameboy-gbs', _gb(), {'title': 'Game', 'artist': 'Composer', 'track_count': 3, 'play_address': 0x440}),
    ('.nsf', 'nintendo-entertainment-system-nsf', _nsf(), {'title': 'Music', 'region_flags': 2, 'program_size': 1}),
    ('.nsf', 'nintendo-entertainment-system-nsf', _nsf(2, 1) + _chunk(b'NEND'), {'version': 2, 'program_size': 1}),
    ('.nsfe', 'nintendo-entertainment-system-nsfe',
     b'NSFE' + _chunk(b'INFO', _nsfe_info()[8:] + b'\x01') + _chunk(b'DATA') + _chunk(b'NEND'),
     {'first_track': 1, 'program_size': 0}),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', _nsfe(), {'title': 'Score', 'first_track': 0, 'track_titles': ('Intro', 'Finale')}),
    ('.spc', 'super-nintendo-entertainment-system-spc', _spc(), {'title': 'Track', 'program_counter': 0xBEEF}),
    ('.spc', 'super-nintendo-entertainment-system-spc', _spc(with_tag=False), {'register_y': 3}),
    ('.minigsf', 'nintendo-gameboy-advance-gsf', _psf(0x22), {'version': 0x22, 'reserved_size': 1}),
    ('.minissf', 'sega-saturn-ssf', _psf(0x11, b'[TAG]_utf8=1\ntitle=\xc3\xa9\n'), {'version': 0x11, 'tags': {'title': ('é',), '_utf8': ('1',)}}),
    ('.psf1', 'sony-playstation-1-psf', _psf(0x01), {'version': 1, 'tags': {'title': ('Two',), 'artist': ('Alice', 'Bob'), '_lib': ('base.lib',)}}),
    ('.snsflib', 'super-nintendo-entertainment-system-snsf', _psf(0x23, b''), {'version': 0x23, 'tags': {}}),
    ('.psf2', 'unknown-portable-sound-format', _psf(0x02), {'version': 2, 'reserved_size': 1}),
))
def test_sound_rip(tmp_path: Path, extension: str, format_id: str, data: bytes, expected: InfoDict) -> None:
    path = tmp_path / f'Music{extension}'
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats[format_id]

    assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]
    assert fmt.file_match(path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    rom = fmt(path)
    assert rom['data'].read() == data
    headers = rom.info['headers']
    assert isinstance(headers, dict)
    header_info, = headers.values()
    assert isinstance(header_info, dict)
    metadata = header_info['metadata']
    assert isinstance(metadata, frozendict)
    assert {key: metadata[key] for key in expected} == expected


@pytest.mark.parametrize(('extension', 'format_id', 'data'), (
    ('.wsr', 'bandai-wonderswan-wsr', _wsr()[1:]),
    ('.hes', 'nec-pc-engine-hes', _hes()[:0x10]),
    ('.hes', 'nec-pc-engine-hes', _hes()[:0x10] + bytes(0x10)),
    ('.hes', 'nec-pc-engine-hes', _hes()[:-1]),
    ('.hes', 'nec-pc-engine-hes', b'HESM\x01' + _hes()[5:]),
    ('.gbs', 'nintendo-gameboy-gbs', _gb()[:5] + b'\x04' + _gb()[6:]),
    ('.gbs', 'nintendo-gameboy-gbs', _gb()[:-1]),
    ('.nsf', 'nintendo-entertainment-system-nsf', _nsf(2, 2)),
    ('.nsf', 'nintendo-entertainment-system-nsf', _nsf(3)),
    ('.nsf', 'nintendo-entertainment-system-nsf', _nsf()[:-1]),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', b'NSFE' + _chunk(b'INFO', bytes(8)) + _chunk(b'DATA') + _chunk(b'NEND')),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', b'NSFE' + _nsfe_info() + _nsfe_info() + _chunk(b'DATA') + _chunk(b'NEND')),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', b'NSFE' + _nsfe_info() + _chunk(b'DATA') + _chunk(b'DATA') + _chunk(b'NEND')),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', b'NSFE' + _nsfe_info() + _chunk(b'DATA', b'\x60')),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', b'NSFE' + _nsfe_info(0) + _chunk(b'DATA', b'\x60') + _chunk(b'NEND')),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', b'NSFE' + _chunk(b'DATA', b'\x60') + _nsfe_info() + _chunk(b'NEND')),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', b'NSFE' + _nsfe_info() + _chunk(b'DATA', b'\x60') + _chunk(b'auth', b'x')[:-1]),
    ('.nsfe', 'nintendo-entertainment-system-nsfe', b'NSFE' + _nsfe_info() + _chunk(b'NEND') + bytes(8)),
    ('.spc', 'super-nintendo-entertainment-system-spc', _spc()[:-1]),
    ('.spc', 'super-nintendo-entertainment-system-spc', _spc()[:0x23] + b'\x00' + _spc()[0x24:]),
    ('.psf', 'sony-playstation-1-psf', _psf(2)),
    ('.psf', 'sony-playstation-1-psf', _psf(1, b'broken tag')),
    ('.gsf', 'nintendo-gameboy-advance-gsf', _psf(0x22, b'')[:-1]),
))
def test_malformed_sound_rip(tmp_path: Path, extension: str, format_id: str, data: bytes) -> None:
    path = tmp_path / f'Music{extension}'
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats[format_id]

    assert fmt.file_match(path) < FormatMatch.POSSIBLE_MATCH
    with pytest.raises(BadHeader):
        fmt(path)


def test_portable_sound_format_fallback(tmp_path: Path) -> None:
    path = tmp_path / 'rip.unrecognized'
    path.write_bytes(_psf(0xFE, b''))
    generic = FORMAT_REGISTRY.formats['unknown-portable-sound-format']
    assert FORMAT_REGISTRY.detect_format(path, ignore_extensions=True) == [(generic, FormatMatch.STRUCTURE_MATCH)]
    assert generic.META.platform == 'Unknown'

    path.write_bytes(_psf(0x01))
    psf = FORMAT_REGISTRY.formats['sony-playstation-1-psf']
    assert FORMAT_REGISTRY.detect_format(path, ignore_extensions=True) == [(psf, FormatMatch.STRUCTURE_MATCH)]
    assert FORMAT_REGISTRY.detect_format(path, skip_formats=(psf.META.id,), ignore_extensions=True) == [(generic, FormatMatch.STRUCTURE_MATCH)]



def test_oversized_psf_tags(tmp_path: Path) -> None:
    path = tmp_path / 'Music.psf'
    path.write_bytes(_psf(1, b'[TAG]title=' + b'x' * (1024 * 1024)))
    fmt = FORMAT_REGISTRY.formats['sony-playstation-1-psf']

    headers = fmt(path).info['headers']
    assert isinstance(headers, dict)
    header_info, = headers.values()
    assert isinstance(header_info, dict)
    metadata = header_info['metadata']
    assert isinstance(metadata, frozendict)
    assert metadata['tags'] == {}
