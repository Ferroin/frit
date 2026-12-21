# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CD-ROM sector sync and P/Q parity regeneration (ECMA-130 Annex A).

   The CHD CD codecs strip the sync pattern and P/Q parity from sectors whose
   parity verified when compressed. Mode 1 parity covers the sector header, but
   Mode 2 Form 1 parity is computed as though the 4-byte header were zero, so
   that it remains valid when the header is rewritten (System Description CD-ROM
   XA). The header of a Mode 2 sector is therefore zeroed while its parity is
   regenerated, and then restored, as MAME does.

   Each parity byte is a sum over GF(2^8) of input bytes multiplied by constant
   coefficients. Rather than evaluating the Annex A recurrence byte by byte, the
   inputs multiplied by the same coefficient are gathered into rows, which are
   multiplied with bytes.translate() tables and summed as integers using XOR.
   Rows from many sectors are concatenated, so that regenerating the sectors of
   a whole hunk at once costs little more than regenerating one.
'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

SYNC: Final = b'\x00' + b'\xff' * 10 + b'\x00'

_HEADER: Final = slice(0xc, 0x10)
_MODE: Final = 0xf
_P_PARITY: Final = slice(0x81c, 0x8c8)
_Q_PARITY: Final = slice(0x8c8, 0x930)

# Multiplication by the primitive element (x) modulo x^8 + x^4 + x^3 + x^2 + 1, and the inverse of y -> y ^ x * y.
_FORWARD: Final = bytes(((i << 1) ^ (0x11d if i & 0x80 else 0)) & 0xff for i in range(0x100))


def _backward() -> bytes:
    table = bytearray(0x100)
    for i in range(0x100):
        table[i ^ _FORWARD[i]] = i
    return bytes(table)


_BACKWARD: Final = _backward()


def _multiply(a: int, b: int) -> int:
    '''Multiply two elements of GF(2^8).'''
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = _FORWARD[a]
        b >>= 1
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class _Code:
    '''The P or Q code of ECMA-130 Annex A, prepared for evaluation by rows.

       The input byte for parity column `major` and term `minor` is at
       `((major >> 1) * major_mult + (major & 1) + minor * minor_inc) % size`.
       `tables[minor]` holds the multiplication tables giving that term's
       contribution to the first and second parity bytes of each column.'''
    major_count: int
    minor_count: int
    major_mult: int
    minor_inc: int
    tables: tuple[tuple[bytes, bytes], ...]

    @classmethod
    def build(cls: type[_Code], major_count: int, minor_count: int, major_mult: int, minor_inc: int) -> _Code:
        tables = []

        for term in range(minor_count):
            # Evaluate the Annex A recurrence for an input that is 1 at this term and 0 elsewhere.
            a = 0

            for minor in range(minor_count):
                a = _FORWARD[a ^ (minor == term)]

            # The second parity byte of a column is the first plus the sum of the inputs.
            first = _BACKWARD[_FORWARD[a] ^ 1]
            tables.append((
                bytes(_multiply(first, x) for x in range(0x100)),
                bytes(_multiply(first ^ 1, x) for x in range(0x100)),
            ))

        return cls(
            major_count=major_count,
            minor_count=minor_count,
            major_mult=major_mult,
            minor_inc=minor_inc,
            tables=tuple(tables),
        )

    def rows(self: _Code, data: bytes) -> list[bytes]:
        '''Gather the input bytes of each term of every column of one sector.'''
        # Tripling the data lets stepped slices run past the end instead of wrapping around.
        tripled = data * 3
        half = self.major_count // 2
        span = self.major_mult * half
        rows = []

        for minor in range(self.minor_count):
            start = minor * self.minor_inc

            if self.major_mult == 2:
                rows.append(tripled[start:start + self.major_count])
            else:
                row = bytearray(self.major_count)
                row[0::2] = tripled[start:start + span:self.major_mult]
                row[1::2] = tripled[start + 1:start + 1 + span:self.major_mult]
                rows.append(bytes(row))

        return rows

    def parity(self: _Code, inputs: Sequence[bytes]) -> list[bytes]:
        '''Compute the parity bytes of each of several sectors' inputs.'''
        count = len(inputs)
        width = self.major_count * count
        first = second = 0

        for row, (p, q) in zip(map(b''.join, zip(*map(self.rows, inputs))), self.tables, strict=True):
            first ^= int.from_bytes(row.translate(p))
            second ^= int.from_bytes(row.translate(q))

        a = first.to_bytes(width)
        b = second.to_bytes(width)
        size = self.major_count
        return [a[i * size:(i + 1) * size] + b[i * size:(i + 1) * size] for i in range(count)]


_P: Final = _Code.build(86, 24, 2, 86)
_Q: Final = _Code.build(52, 43, 86, 88)


def regenerate_many(sectors: Sequence[bytearray | memoryview]) -> None:
    '''Restore the sync pattern and P/Q parity of several 2352-byte sectors in place.

       The sector mode is read from the header byte at offset 0xf of each sector.'''
    if not sectors:
        return

    headers = []

    for sector in sectors:
        sector[0:0xc] = SYNC
        headers.append(bytes(sector[_HEADER]))

        if sector[_MODE] == 2:
            sector[_HEADER] = bytes(4)

    for sector, parity in zip(sectors, _P.parity([bytes(sector[0xc:_P_PARITY.start]) for sector in sectors]), strict=True):
        sector[_P_PARITY] = parity

    for sector, parity in zip(sectors, _Q.parity([bytes(sector[0xc:_Q_PARITY.start]) for sector in sectors]), strict=True):
        sector[_Q_PARITY] = parity

    for sector, header in zip(sectors, headers, strict=True):
        sector[_HEADER] = header


def regenerate(sector: bytearray | memoryview) -> None:
    '''Restore the sync pattern and P/Q parity of a 2352-byte sector in place.

       The sector mode is read from the header byte at offset 0xf.'''
    regenerate_many((sector,))


def strip_cd_ecc(data: bytes) -> tuple[bytes, bytes]:
    '''Verify and strip sync and P/Q parity from 2352-byte CD sectors.

       Returns `(stripped_sectors, ecc_bitmap)` where `ecc_bitmap` has one
       bit per sector (LSB-first within each byte), set when the sector
       matched the Mode 1 or Mode 2 sync pattern and ECMA-130 P/Q parity.'''
    if len(data) % 2352:
        raise ValueError('Data does not consist of whole 2352-byte CD sectors')
    frames = len(data) // 2352
    output = bytearray(data)
    bitmap = bytearray((frames + 7) // 8)
    candidates: list[tuple[int, bytearray, bytes]] = []
    for frame in range(frames):
        offset = frame * 2352
        sector = output[offset:offset + 2352]
        mode = sector[_MODE]
        if sector[:0xc] == SYNC and mode in (1, 2):
            header = bytes(sector[_HEADER])
            if mode == 2:
                sector[_HEADER] = bytes(4)
            candidates.append((frame, sector, header))
    if candidates:
        p_inputs = [bytes(sector[0xc:_P_PARITY.start]) for _, sector, _ in candidates]
        q_inputs = [bytes(sector[0xc:_Q_PARITY.start]) for _, sector, _ in candidates]
        for (frame, sector, header), p_parity, q_parity in zip(candidates, _P.parity(p_inputs), _Q.parity(q_inputs), strict=True):
            sector[_HEADER] = header
            if sector[_P_PARITY] == p_parity and sector[_Q_PARITY] == q_parity:
                bitmap[frame >> 3] |= 1 << (frame & 7)
                base = frame * 2352
                output[base:base + 0xc] = bytes(0xc)
                output[base + _P_PARITY.start:base + _Q_PARITY.stop] = bytes(_Q_PARITY.stop - _P_PARITY.start)
    return bytes(output), bytes(bitmap)
