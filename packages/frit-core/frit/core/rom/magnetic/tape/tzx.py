# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Block structure and metadata of TZX tape images.

   A TZX image starts with the signature `ZXTape!` followed by 0x1A and the major and minor version, and is followed
   by blocks, each starting with an ID byte. The length of a block is given by fields at fixed positions in it, as
   described by the TZX specification. Names are read from standard ZX Spectrum tape headers.'''

from typing import TYPE_CHECKING

from ....util import le_int, read_bounded

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator
    from typing import Final

    from ....types.file import ROBinary
    from ....types.info import InfoDict

#: The signature at the start of a TZX image.
TZX_MAGIC: Final = b'ZXTape!\x1a'


def _title(block: bytes) -> str | None:
    '''Get the filename of a standard 19-byte Spectrum ROM header.'''
    if len(block) == 19 and block[0] == 0 and block[1] <= 3:
        return block[2:12].decode('latin-1').rstrip(' \0')
    return None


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
