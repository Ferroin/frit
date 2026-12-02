# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Decode Error Code Modeler v1 images as specified by Neill Corlett's format.txt.'''

from typing import TYPE_CHECKING, Final

lazy from .chd._ecc import SYNC, regenerate_many
lazy from .convert import edc32
lazy from ..base import ROMFile
lazy from ..exceptions import ROMTooSmall
lazy from ...file.expansion import check_expanded_size
lazy from ...file.tempfile import SpooledCompressedTempFile
lazy from ...threads import reserve_threads

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ...types.file import ROBinary

_MAGIC: Final = b'ECM\0'
_END: Final = 0xffff_ffff
_INPUT_SIZES: Final = (1, 2051, 2052, 2328)
_OUTPUT_SIZES: Final = (1, 2352, 2336, 2336)
_BATCH_SECTORS: Final = 128
_SECTORS_PER_THREAD: Final = 32


def _read_exact(source: ROBinary, size: int) -> bytes:
    data = source.read(size)
    if len(data) != size:
        raise ValueError('Truncated ECM image')
    return data


def _record(source: ROBinary) -> tuple[int, int]:
    first = _read_exact(source, 1)[0]
    kind = first & 3
    count = (first >> 2) & 0x1f
    byte = first
    for shift in (5, 12, 19, 26):
        if not byte & 0x80:
            break
        byte = _read_exact(source, 1)[0]
        count |= (byte & 0x7f) << shift
    if kind == 0 and count == _END and not byte & 0x80:
        return kind, 0
    if byte & 0x80 or count >= 0x7fff_ffff:
        raise ValueError('Invalid ECM record count')
    return kind, count + 1


def _restore(kind: int, records: bytes) -> bytes:
    sectors = []
    width = _INPUT_SIZES[kind]
    for start in range(0, len(records), width):
        payload = records[start:start + width]
        sector = bytearray(2352)
        if kind == 1:
            sector[:0xc] = SYNC
            sector[0xc:0xf] = payload[:3]
            sector[0xf] = 1
            sector[0x10:0x810] = payload[3:]
            sector[0x810:0x814] = edc32(sector[:0x810]).to_bytes(4, 'little')
        else:
            sector[0xf] = 2
            sector[0x10:0x14] = payload[:4]
            end = 0x14 + width
            sector[0x14:end] = payload
            sector[end:end + 4] = edc32(sector[0x10:end]).to_bytes(4, 'little')
        sectors.append(sector)
    if kind != 3:
        regenerate_many(sectors)
    return b''.join(sector if kind == 1 else sector[0x10:] for sector in sectors)


def _decode_batch(kind: int, payload: bytes, checksum: int = 0) -> tuple[bytes, int]:
    if not 0 <= kind < len(_INPUT_SIZES):
        raise ValueError('Invalid ECM record kind')
    if len(payload) % _INPUT_SIZES[kind]:
        raise ValueError('Incomplete ECM sector')
    data = _restore(kind, payload) if kind else payload
    return data, edc32(data, checksum)


def _decode(source: ROBinary, max_size: int) -> Iterator[bytes]:
    try:
        from frit.native.ecm import decode_batch
    except ImportError:
        decode_native = None
    else:
        decode_native = decode_batch

    size = checksum = 0
    while True:
        kind, count = _record(source)
        if count == 0:
            break
        size += count * _OUTPUT_SIZES[kind]
        if size > max_size:
            raise ValueError('Decoded ECM image exceeds the maximum CD size')
        check_expanded_size(size)
        while count:
            batch = min(count, _BATCH_SECTORS if kind else 0x10_0000)
            payload = _read_exact(source, batch * _INPUT_SIZES[kind])
            if decode_native is None:
                data, checksum = _decode_batch(kind, payload, checksum)
            elif kind and batch >= 2 * _SECTORS_PER_THREAD:
                with reserve_threads(batch // _SECTORS_PER_THREAD - 1) as reservation:
                    data, checksum = decode_native(kind, payload, checksum, threads=reservation.count + 1)
            else:
                data, checksum = decode_native(kind, payload, checksum)
            yield data
            count -= batch
    if int.from_bytes(_read_exact(source, 4), 'little') != checksum:
        raise ValueError('ECM image checksum does not match decoded data')
    if source.read(1):
        raise ValueError('Trailing data after ECM checksum')


def read_ecm(source: ROBinary, *, max_size: int) -> SpooledCompressedTempFile:
    '''Decode the whole image to a seekable stream, validating its final EDC.

       The caller owns the returned stream. Its position is initially zero.'''
    try:
        view = ROMFile(file=source, name='ECM image')
    except ROMTooSmall as exc:
        raise ValueError('File is not an ECM image') from exc
    if view.read(len(_MAGIC)) != _MAGIC:
        raise ValueError('File is not an ECM image')

    output = SpooledCompressedTempFile(max_size=0x80_0000)
    try:
        for chunk in _decode(view, max_size):
            output.write(chunk)
        output.seek(0)
    except BaseException:
        output.close()
        raise
    return output
