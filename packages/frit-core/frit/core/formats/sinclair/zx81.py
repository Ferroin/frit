# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sinclair ZX81 program dumps and ZX80/ZX81 cassette images.'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

from ..platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.exceptions import BadHeader
from ...rom.magnetic.base import MagneticMedia
from ...rom.magnetic.tape.csw import CSW_HEADER_MIN_SIZE, CSW_MAGIC, CSWHeader, read_csw_pulses
from ...rom.magnetic.tape.tzx import TZX_MAGIC, tzx_blocks, tzx_compatible_computer, tzx_header
from ...rom.validated import ValidatedImage
from ...types.format import PRIORITY_DEFAULT, PRIORITY_HEURISTIC, PRIORITY_STEP
from ...util import le_int, read_bounded, skip_bounded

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
    header = read_bounded(source, _P_SYSTEM_SIZE)
    display, variables, end = le_int(header, 3), le_int(header, 7), le_int(header, 11)
    if not _P_START + _P_SYSTEM_SIZE <= display <= variables < end <= _P_START + size:
        raise ValueError('Invalid ZX81 program memory bounds')
    return {
        'load_address': _P_START,
        'display_address': display,
        'variables_address': variables,
        'end_address': end,
    }


def _named_program(source: ROBinary, size: int) -> InfoDict:
    offset, title = _name(read_bounded(source, min(_MAX_NAME_LENGTH, size)))
    source.seek(offset)
    return _program(source, size - offset) | {'title': title}


def _t81(source: ROBinary, size: int) -> InfoDict:
    if read_bounded(source, 4) != _T81_MAGIC:
        raise ValueError('Invalid ZX81 T81 signature')
    program_names = []
    pauses = []
    while source.tell() < size:
        fields = read_bounded(source, 48)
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
            skip_bounded(source, count, size)
            program_names.append(name.decode('latin-1'))
    return {'blocks': len(program_names) + len(pauses), 'program_names': tuple(program_names), 'pauses_ms': tuple(pauses)}


def _zx_data_block(source: ROBinary, length: int) -> tuple[bool, str]:
    '''Recognize two-symbol ZX80/ZX81 encoding with four and nine pulses.'''
    if length < 14:
        return False, ''
    header = read_bounded(source, 14)
    bit_count = le_int(header, 8, 4)
    pulse_count = header[12]
    if le_int(header, 2, 4) or header[13] != 2 or pulse_count < 18 or not bit_count or bit_count % 8:
        return False, ''
    symbol_size = 1 + 2 * pulse_count
    if 14 + 2 * symbol_size + bit_count // 8 != length:
        return False, ''
    for expected in (8, 18):
        symbol = read_bounded(source, symbol_size)
        pulses = [le_int(symbol, offset) for offset in range(1, symbol_size, 2)]
        if any(pulses[expected:]) or not all(350 <= pulse <= 750 for pulse in pulses[:expected - 1]):
            return False, ''
        if not 3500 <= pulses[expected - 1] <= 6500:
            return False, ''
    payload_size = bit_count // 8
    start = source.tell()
    try:
        offset, title = _name(read_bounded(source, min(_MAX_NAME_LENGTH, payload_size)))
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
            identified |= tzx_compatible_computer(source, length, (0x0c, 0x0d))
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


def _has_zx81_csw_signal(pulses: tuple[int, ...], sample_rate: int) -> tuple[bool, str]:
    '''Detect ZX80/ZX81 4-pulse / 9-pulse cassette encoding in a CSW pulse stream.'''
    scale = 3_250_000 / sample_rate
    total = len(pulses)
    pos = 0
    while pos < total:
        decoded = bytearray()
        byte = 0
        bits = 0
        run_pos = pos
        while run_pos < total:
            short_count = 0
            while run_pos < total and 300 <= pulses[run_pos] * scale <= 850:
                short_count += 1
                run_pos += 1
            if run_pos >= total or not (2800 <= pulses[run_pos] * scale <= 7000):
                break
            if short_count in (7, 8):
                bit = 0
            elif short_count in (17, 18):
                bit = 1
            else:
                break
            run_pos += 1
            byte = (byte << 1) | bit
            bits += 1
            if bits == 8:
                decoded.append(byte)
                byte = 0
                bits = 0
        if len(decoded) >= 16:
            title = ''
            try:
                offset, candidate = _name(bytes(decoded[:_MAX_NAME_LENGTH]))
                _program(BytesIO(bytes(decoded[offset:])), len(decoded) - offset)
            except ValueError:
                pass
            else:
                title = candidate
            return True, title
        pos = max(pos + 1, run_pos)
    return False, ''


def _csw(source: ROBinary, size: int) -> InfoDict:
    del size
    try:
        header = CSWHeader(source)
    except BadHeader as exc:
        raise ValueError(str(exc)) from exc
    pulses = read_csw_pulses(source, header.data_offset, header.encoded_bytes, header.compression)
    if pulses is None:
        raise ValueError('Invalid CSW Z-RLE stream')
    matched, title = _has_zx81_csw_signal(pulses, header.sample_rate)
    if not matched:
        raise ValueError('CSW has no ZX80 or ZX81 cassette signal')
    return {
        'version': header.version,
        'sample_rate': header.sample_rate,
        'compression': header.compression_name,
        'initial_high': header.initial_high,
        'encoded_bytes': header.encoded_bytes,
        'program_names': (title,) if title else (),
    }


class CSW(
    ValidatedImage,
    name='Sinclair ZX80 / ZX81 Cassette Image (CSW)',
    id='sinclair-zx81-csw',
    platform=Platform.SINCLAIR_ZX81,
    file_extensions=frozenset({'.csw'}),
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_size=FileSizeConstraint(minimum=CSW_HEADER_MIN_SIZE),
):
    '''CSW cassette image with evidence of ZX80 or ZX81 pulse encoding.'''

    __slots__ = ()
    _reader = staticmethod(_csw)
    _signatures = ((0, CSW_MAGIC),)


FORMATS: Final = (P, P81, T81, TZX, CSW)
