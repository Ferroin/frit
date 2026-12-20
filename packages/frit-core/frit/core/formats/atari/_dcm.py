# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DiskComm (DCM) compressed Atari 8-bit disk image decoder.'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import BinaryIO, Final

    from ...types.file import ROBinary

DCM_DENSITIES: Final = frozendict({
    0: ('Single', 720, 128),
    1: ('Double', 720, 256),
    2: ('Enhanced', 1040, 128),
})

_ATR_MAGIC: Final = b'\x96\x02'


def _read_byte(source: ROBinary) -> int:
    data = source.read(1)
    if len(data) != 1:
        raise ValueError('Unexpected end of DCM stream')
    return data[0]


def _read_exact(source: ROBinary, count: int) -> bytes:
    data = source.read(count)
    if len(data) != count:
        raise ValueError('Unexpected end of DCM stream')
    return data


def _build_atr_header(sector_count: int, sector_size: int) -> bytes:
    '''Build a 16-byte ATR header for the given sector count and sector size.'''
    if sector_size != 256 or sector_count <= 3:
        paragraphs = sector_count << 3
    else:
        paragraphs = (sector_count << 4) - 0x18

    return (
        _ATR_MAGIC
        + (paragraphs & 0xffff).to_bytes(2, 'little')
        + sector_size.to_bytes(2, 'little')
        + ((paragraphs >> 16) & 0xff).to_bytes(1, 'little')
        + ((paragraphs >> 24) & 0xff).to_bytes(1, 'little')
        + b'\x00' * 8
    )


def _decode_sector_record(
    source: ROBinary,
    sector_type: int,
    sector_buf: bytearray,
    sector_size: int,
) -> None:
    '''Decode a single DCM sector record into `sector_buf`.'''
    code = sector_type & 0x7f

    if code == 0x41:
        idx = _read_byte(source)
        if idx >= sector_size:
            raise ValueError(f'DCM type 0x41 index {idx} exceeds sector size {sector_size}')
        for pos in range(idx, -1, -1):
            sector_buf[pos] = _read_byte(source)
    elif code == 0x42:
        tail = _read_exact(source, 5)
        sector_buf[123:128] = tail
        sector_buf[0:123] = bytes([tail[0]]) * 123
    elif code == 0x43:
        pos = 0
        while pos < sector_size:
            end = _read_byte(source)
            if end < pos:
                if end != 0:
                    raise ValueError('Invalid DCM RLE uncompressed end offset')
                end = 256
            if end > sector_size:
                raise ValueError('DCM RLE uncompressed end exceeds sector size')
            if pos < end:
                sector_buf[pos:end] = _read_exact(source, end - pos)
            if end >= sector_size:
                break
            pos = _read_byte(source)
            if pos < end:
                if pos != 0:
                    raise ValueError('Invalid DCM RLE fill end offset')
                pos = 256
            if pos > sector_size:
                raise ValueError('DCM RLE fill end exceeds sector size')
            fill = _read_byte(source)
            sector_buf[end:pos] = bytes([fill]) * (pos - end)
    elif code == 0x44:
        idx = _read_byte(source)
        if idx >= sector_size:
            raise ValueError(f'DCM type 0x44 index {idx} exceeds sector size {sector_size}')
        sector_buf[idx:sector_size] = _read_exact(source, sector_size - idx)
    elif code == 0x46:
        pass
    elif code == 0x47:
        sector_buf[0:sector_size] = _read_exact(source, sector_size)
    else:
        raise ValueError(f'Unrecognized DCM sector coding type 0x{sector_type:02x}')


def decode_dcm_to_atr(source: ROBinary, output: BinaryIO | None = None) -> tuple[int, int]:
    '''Validate a DCM stream and optionally write the decompressed ATR image to `output`.

       Returns `(sector_count, sector_size)` on success, or raises `ValueError`
       if the stream is not a valid complete DCM archive.'''
    archive_type = _read_byte(source)
    if archive_type not in {0xf9, 0xfa}:
        raise ValueError(f'Invalid DCM archive type 0x{archive_type:02x}')

    archive_flags = _read_byte(source)
    if (archive_flags & 0x1f) != 1:
        raise ValueError('DCM archive must begin with pass 1')

    density_code = (archive_flags >> 5) & 0x03
    density_info = DCM_DENSITIES.get(density_code)
    if density_info is None:
        raise ValueError(f'Unrecognized DCM density code {density_code}')

    _, sector_count, sector_size = density_info
    current_sector = 1
    zero_buf = bytes(256)

    def write_sector(buf: bytes | bytearray) -> None:
        nonlocal current_sector
        size = 128 if current_sector <= 3 else sector_size
        current_sector += 1
        if output is not None:
            output.write(buf[:size])

    if output is not None:
        output.write(_build_atr_header(sector_count, sector_size))

    pass_flags = archive_flags
    while True:
        sector_buf = bytearray(256)
        while True:
            sector_no = int.from_bytes(_read_exact(source, 2), 'little')
            sector_type = _read_byte(source)
            if sector_type == 0x45:
                break
            if sector_no < current_sector:
                raise ValueError(f'DCM sector {sector_no} precedes current sector {current_sector}')
            while current_sector < sector_no:
                write_sector(zero_buf)
            while True:
                _decode_sector_record(source, sector_type, sector_buf, sector_size)
                write_sector(sector_buf)
                if not (sector_type & 0x80):
                    break
                sector_type = _read_byte(source)
                if sector_type == 0x45:
                    break
            if sector_type == 0x45:
                break

        if pass_flags & 0x80:
            break

        block_type = _read_byte(source)
        if block_type != archive_type:
            raise ValueError('Mismatched or truncated multi-pass DCM archive')
        pass_flags = _read_byte(source)
        if (pass_flags ^ archive_flags) & 0x60:
            raise ValueError('Density changed between DCM passes')

    last_sector = current_sector - 1
    if last_sector <= sector_count:
        while current_sector <= sector_count:
            write_sector(zero_buf)
    else:
        sector_count = last_sector
        if output is not None:
            output.seek(0)
            output.write(_build_atr_header(sector_count, sector_size))

    return (sector_count, sector_size)
