# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sinclair ZX81 program dumps and ZX80/ZX81 cassette images.'''

from typing import TYPE_CHECKING

from ._image import le, read, skip
from ._tapes import TZX_MAGIC, tzx_blocks, tzx_header
from ._validated import ValidatedImage
from .._platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic import MagneticMedia
from ...types.format import PRIORITY_DEFAULT, PRIORITY_HEURISTIC, PRIORITY_STEP

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary
    from ...types.info import InfoDict

_P_START: Final = 0x4009
_P_SYSTEM_SIZE: Final = 0x407d - _P_START
_T81_MAGIC: Final = b'EO81'
_MAX_NAME_LENGTH: Final = 127
_ZX81_TEXT: Final = (
    ' ▘▝▀▖▌▞▛▒▚▐'
    '"£$:?()><=+-*/;,.'
    '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
)


def _name(data: bytes) -> tuple[int, str]:
    '''Decode a ZX81 tape filename, including its high-bit terminator.'''
    for end, byte in enumerate(data[:_MAX_NAME_LENGTH], 1):
        if byte & 0x80:
            return end, ''.join(_ZX81_TEXT[code & 0x3f] for code in data[:end]).rstrip()
    raise ValueError('Missing ZX81 filename terminator')


def _program(source: ROBinary, size: int) -> InfoDict:
    if size <= _P_SYSTEM_SIZE:
        raise ValueError('Truncated ZX81 program')
    header = read(source, _P_SYSTEM_SIZE)
    display, variables, end = le(header, 3), le(header, 7), le(header, 11)
    if not _P_START + _P_SYSTEM_SIZE <= display <= variables < end <= _P_START + size:
        raise ValueError('Invalid ZX81 program memory bounds')
    return {
        'load_address': _P_START,
        'display_address': display,
        'variables_address': variables,
        'end_address': end,
    }


def _named_program(source: ROBinary, size: int) -> InfoDict:
    offset, title = _name(read(source, min(_MAX_NAME_LENGTH, size)))
    source.seek(offset)
    return _program(source, size - offset) | {'title': title}


def _t81(source: ROBinary, size: int) -> InfoDict:
    if read(source, 4) != _T81_MAGIC:
        raise ValueError('Invalid ZX81 T81 signature')
    program_names = []
    pauses = []
    while source.tell() < size:
        fields = read(source, 48)
        name = fields[:32].partition(b'\0')[0]
        length = fields[32:].partition(b'\0')[0].strip()
        if not length.isdigit():
            raise ValueError('Invalid T81 block length')
        count = int(length)
        if name == b'<Silence>':
            pauses.append(count)
        else:
            if count == 0:
                raise ValueError('Empty T81 program block')
            skip(source, count, size)
            program_names.append(name.decode('latin-1'))
    return {'blocks': len(program_names) + len(pauses), 'program_names': tuple(program_names), 'pauses_ms': tuple(pauses)}


def _zx_data_block(source: ROBinary, length: int) -> tuple[bool, str]:
    '''Recognize two-symbol ZX80/ZX81 encoding with four and nine pulses.'''
    if length < 14:
        return False, ''
    header = read(source, 14)
    bit_count = le(header, 8, 4)
    pulse_count = header[12]
    if le(header, 2, 4) or header[13] != 2 or pulse_count < 18 or not bit_count or bit_count % 8:
        return False, ''
    symbol_size = 1 + 2 * pulse_count
    if 14 + 2 * symbol_size + bit_count // 8 != length:
        return False, ''
    for expected in (8, 18):
        symbol = read(source, symbol_size)
        pulses = [le(symbol, offset) for offset in range(1, symbol_size, 2)]
        if any(pulses[expected:]) or not all(350 <= pulse <= 750 for pulse in pulses[:expected - 1]):
            return False, ''
        if not 3500 <= pulses[expected - 1] <= 6500:
            return False, ''
    payload_size = bit_count // 8
    start = source.tell()
    try:
        offset, title = _name(read(source, min(_MAX_NAME_LENGTH, payload_size)))
        source.seek(start + offset)
        _program(source, payload_size - offset)
    except ValueError:
        return True, ''
    return True, title


def _tzx(source: ROBinary, size: int) -> InfoDict:
    version = tzx_header(source)
    blocks = 0
    identified = False
    names = []
    for tag, fields, length in tzx_blocks(source, size):
        blocks += 1
        if tag == 0x19:
            matched, title = _zx_data_block(source, length)
            identified |= matched
            if title:
                names.append(title)
        elif tag == 0x33:
            hardware = read(source, length)
            identified |= any(
                hardware[offset] == 0 and hardware[offset + 1] in (0x0c, 0x0d) and hardware[offset + 2] < 3
                for offset in range(0, length, 3)
            )
        elif tag == 0x35 and fields[:16].rstrip(b' \0').upper() in (b'ZX80', b'ZX81') and length:
            identified = True
    if not identified:
        raise ValueError('TZX has no ZX80 or ZX81 blocks or hardware declaration')
    return {'version': version, 'blocks': blocks, 'program_names': tuple(names)}


class P(
    ValidatedImage,
    name='Sinclair ZX81 Program (P)',
    id='sinclair-zx81-p',
    platform=Platform.SINCLAIR_ZX81,
    file_extensions=frozenset({'.p', '.81'}),
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_size=FileSizeConstraint(minimum=_P_SYSTEM_SIZE + 1),
    priority=PRIORITY_HEURISTIC,
):
    '''ZX81 memory dump with its tape filename omitted.'''

    __slots__ = ()
    _reader = staticmethod(_program)


class P81(
    ValidatedImage,
    name='Sinclair ZX81 Program (P81)',
    id='sinclair-zx81-p81',
    platform=Platform.SINCLAIR_ZX81,
    file_extensions=frozenset({'.p81'}),
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_size=FileSizeConstraint(minimum=_P_SYSTEM_SIZE + 2),
    priority=PRIORITY_HEURISTIC,
):
    '''ZX81 memory dump prefixed by its tape filename.'''

    __slots__ = ()
    _reader = staticmethod(_named_program)


class T81(
    ValidatedImage,
    name='Sinclair ZX81 Cassette Image (T81)',
    id='sinclair-zx81-t81',
    platform=Platform.SINCLAIR_ZX81,
    file_extensions=frozenset({'.t81'}),
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_size=FileSizeConstraint(minimum=4),
):
    '''EightyOne tape image containing program and silence blocks.'''

    __slots__ = ()
    _reader = staticmethod(_t81)
    _signatures = ((0, _T81_MAGIC),)


class TZX(
    ValidatedImage,
    name='Sinclair ZX80 / ZX81 Cassette Image (TZX)',
    id='sinclair-zx81-tzx',
    platform=Platform.SINCLAIR_ZX81,
    file_extensions=frozenset({'.tzx'}),
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_size=FileSizeConstraint(minimum=10),
    # Machine-specific evidence outranks the general Spectrum TZX reader.
    priority=PRIORITY_DEFAULT - PRIORITY_STEP,
):
    '''TZX cassette image with evidence of ZX80 or ZX81 encoding.'''

    __slots__ = ()
    _reader = staticmethod(_tzx)
    _signatures = ((0, TZX_MAGIC),)


FORMATS: Final = (P, P81, T81, TZX)
