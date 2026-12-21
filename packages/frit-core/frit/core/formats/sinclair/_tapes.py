# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Structure and metadata of Sinclair ZX Spectrum tape images.'''

from functools import reduce
from operator import xor
from typing import TYPE_CHECKING

from .._helpers.csw import CSW_INSPECT_LIMIT, CSW_MAGIC, read_csw_pulses
from ...util import iter_chunks, le_int, read_bounded, skip_bounded

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator
    from typing import Final

    from ...types.file import ROBinary
    from ...types.info import InfoDict

TZX_MAGIC: Final = b'ZXTape!\x1a'
Z80EM_MAGIC: Final = b'\0' * 48 + b'Raw tape sample\0'


def tap_blocks(source: ROBinary, size: int, variant: str) -> Iterator[bytes]:
    '''Yield standard TAP blocks, restoring the flag to derived parity where needed.'''
    while source.tell() < size:
        length = le_int(read_bounded(source, 2), 0)
        if variant != 'tap':
            length += 1 if variant == 'sta' else 2
        if length < (1 if variant == 'sta' else 2):
            raise ValueError('Invalid Spectrum tape block length')
        block = read_bounded(source, length)
        if variant == 'sta':
            block += bytes((reduce(xor, block, 0),))
        elif variant == 'spc':
            block = block[:-1] + bytes((block[-1] ^ block[0],))
        yield block


def _title(block: bytes) -> str | None:
    '''Get the filename of a standard 19-byte Spectrum ROM header.'''
    if len(block) == 19 and block[0] == 0 and block[1] <= 3:
        return block[2:12].decode('latin-1').rstrip(' \0')
    return None


def tap(source: ROBinary, size: int, *, variant: str = 'tap') -> InfoDict:
    '''Inspect ROM-loader block boundaries, parity, and program names.'''
    blocks = 0
    bad_parity = 0
    titles = []
    for block in tap_blocks(source, size, variant):
        blocks += 1
        bad_parity += bool(reduce(xor, block, 0))
        if title := _title(block):
            titles.append(title)
    if not blocks:
        raise ValueError('Empty Spectrum tape image')
    return {'blocks': blocks, 'bad_parity_blocks': bad_parity, 'program_names': tuple(titles)}


def spc(source: ROBinary, size: int) -> InfoDict:
    '''Inspect SPC tape blocks with payload-only parity.'''
    return tap(source, size, variant='spc')


def sta(source: ROBinary, size: int) -> InfoDict:
    '''Inspect STA tape blocks with omitted parity.'''
    return tap(source, size, variant='sta')


def ltp(source: ROBinary, size: int) -> InfoDict:
    '''Inspect LTP tape blocks with ordinary Spectrum parity.'''
    return tap(source, size, variant='ltp')


def warajevo(source: ROBinary, size: int) -> InfoDict:
    '''Follow the Warajevo record chain, including its terminal link record.'''
    end = 0xffffffff
    header = read_bounded(source, 12)
    if le_int(header, 8, 4) != end:
        raise ValueError('Invalid Warajevo signature')
    offset = le_int(header, 0, 4)
    if offset == end and size != 12:
        raise ValueError('Unexpected data after empty Warajevo header')
    visited: set[int] = set()
    blocks = 0
    while offset != end:
        if offset in visited or not 12 <= offset <= size - 8:
            raise ValueError('Invalid Warajevo block pointer')
        visited.add(offset)
        source.seek(offset + 4)
        following = le_int(read_bounded(source, 4), 0, 4)
        if following != end:
            length = le_int(read_bounded(source, 2), 0)
            if length < 0xfffe:
                skip_bounded(source, length + 1, size)
            else:
                read_bounded(source, 1)
            blocks += 1
        offset = following
    return {'blocks': blocks}


# Fixed record prefix length, length-field offset and length-field width. A zero width means no following payload.
_TZX_RECORDS: Final = {
    0x10: (4, 2, 2), 0x11: (18, 15, 3), 0x12: (4, 0, 0), 0x14: (10, 7, 3), 0x15: (8, 5, 3),
    0x16: (4, 0, 4), 0x17: (4, 0, 4), 0x18: (4, 0, 4), 0x19: (4, 0, 4),
    0x20: (2, 0, 0), 0x21: (1, 0, 1), 0x22: (0, 0, 0), 0x23: (2, 0, 0), 0x24: (2, 0, 0),
    0x25: (0, 0, 0), 0x27: (0, 0, 0), 0x28: (2, 0, 2), 0x2a: (4, 0, 4), 0x2b: (4, 0, 4),
    0x30: (1, 0, 1), 0x31: (2, 1, 1), 0x32: (2, 0, 2), 0x34: (8, 0, 0), 0x35: (20, 16, 4),
    0x40: (4, 1, 3), 0x5a: (9, 0, 0),
}
_TZX_COUNTED_RECORDS: Final = {0x13: (1, 2), 0x26: (2, 2), 0x33: (1, 3)}


def tzx_header(source: ROBinary) -> str:
    '''Read the TZX signature and version.'''
    header = read_bounded(source, 10)
    if header[:8] != TZX_MAGIC or header[8] != 1:
        raise ValueError('Unsupported TZX header')
    return f'{header[8]}.{header[9]:02}'


def tzx_blocks(source: ROBinary, size: int) -> Iterator[tuple[int, bytes, int]]:
    '''Yield each framed block with the stream positioned at its payload.'''
    while source.tell() < size:
        tag = read_bounded(source, 1)[0]
        if tag in _TZX_COUNTED_RECORDS:
            width, element_size = _TZX_COUNTED_RECORDS[tag]
            fields = read_bounded(source, width)
            length = le_int(fields, 0, width) * element_size
        else:
            prefix, offset, width = _TZX_RECORDS.get(tag, (4, 0, 4))
            fields = read_bounded(source, prefix)
            length = le_int(fields, offset, width)
        end = source.tell() + length
        if end > size:
            raise ValueError('Truncated TZX block')
        yield tag, fields, length
        source.seek(end)


def tzx_compatible_computer(source: ROBinary, length: int, computers: Collection[int]) -> bool:
    '''Check a TZX hardware block for a compatible computer from the supplied IDs.'''
    hardware = read_bounded(source, length)
    return any(
        hardware[offset] == 0 and hardware[offset + 1] in computers and hardware[offset + 2] < 3
        for offset in range(0, length, 3)
    )


# Computer IDs for the Sinclair Spectrum models and the Inves Spectrum+.
_SPECTRUM_HARDWARE: Final = frozenset({0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x0e, 0x0f, 0x1e})


def inspect_tzx(source: ROBinary, size: int) -> tuple[InfoDict, bool]:
    '''Read TZX metadata and report whether any blocks identify Spectrum tape encoding or hardware.'''
    version = tzx_header(source)
    blocks = 0
    titles = []
    spectrum = False
    for tag, _, length in tzx_blocks(source, size):
        blocks += 1
        if (tag == 0x10 and length >= 2) or tag == 0x2a:
            spectrum = True
        if tag in (0x10, 0x11, 0x14) and length == 19:
            title = _title(read_bounded(source, length))
            spectrum |= title is not None
            if title:
                titles.append(title)
        elif tag == 0x33 and not spectrum:
            spectrum = tzx_compatible_computer(source, length, _SPECTRUM_HARDWARE)
    return {'version': version, 'blocks': blocks, 'program_names': tuple(titles)}, spectrum


def tzx(source: ROBinary, size: int) -> InfoDict:
    '''Walk TZX block framing and read names from standard Spectrum tape headers.'''
    return inspect_tzx(source, size)[0]


def pzx(source: ROBinary, size: int) -> InfoDict:
    '''Read the PZX version and title and check declared chunk boundaries.'''
    records = iter_chunks(source, size)
    first = next(records, None)
    if first is None or first[0] != b'PZXT' or first[1] < 2:
        raise ValueError('Missing PZX header chunk')
    version = read_bounded(source, 2)
    if version[0] != 1:
        raise ValueError('Unsupported PZX major version')
    title = ''
    if first[1] > 2:
        title = read_bounded(source, min(first[1] - 2, 4096)).split(b'\0', 1)[0].decode('latin-1')
    blocks = 0
    for tag, length in records:
        blocks += 1
        if tag == b'DATA':
            if length < 8:
                raise ValueError('Truncated PZX data block')
            header = read_bounded(source, 8)
            bits = le_int(header, 0, 4) & 0x7fffffff
            if 8 + 2 * (header[6] + header[7]) + (bits + 7) // 8 > length:
                raise ValueError('Invalid PZX data block length')
        elif (tag == b'PULS' and length % 2) or (tag == b'PAUS' and length < 4) or (tag == b'STOP' and length < 2):
            raise ValueError('Invalid PZX block length')
    return {'version': f'{version[0]}.{version[1]}', 'title': title, 'blocks': blocks}


_CSW_INSPECT_LIMIT: Final = CSW_INSPECT_LIMIT


def _has_spectrum_csw_block(pulses: tuple[int, ...], sample_rate: int) -> bool:
    '''Report whether a CSW pulse stream contains a standard ZX Spectrum ROM tape block.'''
    scale = 3_500_000 / sample_rate
    total = len(pulses)
    pos = 0
    while pos < total:
        pilot_start = pos
        while pos < total and 1500 <= pulses[pos] * scale <= 2900:
            pos += 1
        if pos - pilot_start < 64 or pos + 2 > total:
            pos = max(pos, pilot_start + 1)
            continue
        if not (400 <= pulses[pos] * scale <= 1100 and 400 <= pulses[pos + 1] * scale <= 1100):
            continue
        pos += 2
        block = bytearray()
        byte = 0
        bits = 0
        while pos + 1 < total:
            first = pulses[pos] * scale
            second = pulses[pos + 1] * scale
            if 500 <= first <= 1280 and 500 <= second <= 1280:
                bit = 0
            elif 1280 < first <= 2400 and 1280 < second <= 2400:
                bit = 1
            else:
                break
            byte = (byte << 1) | bit
            bits += 1
            if bits == 8:
                block.append(byte)
                byte = 0
                bits = 0
            pos += 2
        if len(block) == 19 and block[0] == 0 and block[1] <= 3 and not reduce(xor, block, 0):
            return True
        if len(block) >= 3 and block[0] == 0xff and not reduce(xor, block, 0):
            return True
    return False


def read_csw(source: ROBinary, size: int) -> tuple[InfoDict, int, tuple[int, ...]]:
    '''Read CSW v1/v2 metadata, the sample rate, and the pulse lengths in samples from the start of the pulse stream.

       The pulse lengths are empty if Z-RLE data cannot be decompressed.'''
    if read_bounded(source, len(CSW_MAGIC)) != CSW_MAGIC:
        raise ValueError('Missing CSW signature')
    major, minor = read_bounded(source, 2)
    metadata: InfoDict = {'version': f'{major}.{minor}'}
    if major == 1:
        header = read_bounded(source, 7)
        sample_rate = le_int(header, 0)
        compression = header[2]
        flags = header[3]
        if compression != 1:
            raise ValueError('Unsupported CSW v1 compression')
    elif major == 2:
        header = read_bounded(source, 27)
        sample_rate = le_int(header, 0, 4)
        metadata['pulse_count'] = le_int(header, 4, 4)
        compression = header[8]
        flags = header[9]
        skip_bounded(source, header[10], size)
    else:
        raise ValueError('Unsupported CSW version')
    if not sample_rate or compression not in (1, 2):
        raise ValueError('Invalid CSW sample rate or compression')
    encoded_bytes = size - source.tell()
    info = metadata | {
        'sample_rate': sample_rate,
        'compression': 'RLE' if compression == 1 else 'Z-RLE',
        'initial_high': bool(flags & 1),
        'encoded_bytes': encoded_bytes,
    }
    pulses = read_csw_pulses(source, source.tell(), encoded_bytes, compression, limit=_CSW_INSPECT_LIMIT)
    return info, sample_rate, () if pulses is None else pulses


def inspect_csw(source: ROBinary, size: int) -> tuple[InfoDict, bool]:
    '''Read CSW v1/v2 metadata and report whether the pulse stream holds a ZX Spectrum tape block.'''
    info, sample_rate, pulses = read_csw(source, size)
    return info, _has_spectrum_csw_block(pulses, sample_rate)


def csw(source: ROBinary, size: int) -> InfoDict:
    '''Read CSW v1 RLE or v2 RLE/Z-RLE pulse metadata.'''
    return inspect_csw(source, size)[0]


def z80em(source: ROBinary, size: int) -> InfoDict:
    '''Read the Z80Em raw pulse recording header.'''
    if read_bounded(source, 64) != Z80EM_MAGIC:
        raise ValueError('Missing Z80Em raw tape signature')
    return {'pulse_bytes': size - 64}
