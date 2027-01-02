# Copyright (c) 2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Conversion of other floppy disk image formats to TeleDisk (TD0) images.

   The functions named `td0_from_*()` build the tracks and sectors of a
   TeleDisk image from those of another image. They raise ValueError for
   anything that a TeleDisk image cannot hold, or that would be lost
   without a trace, such as sectors whose ID or data cannot be read. What
   is not part of the recorded sectors, such as names, write protection,
   and the lengths of gaps, is not kept.
'''

from typing import TYPE_CHECKING, cast
lazy import struct

lazy from functools import partial
lazy from io import BytesIO

from ...convert import TD0_COMPRESSION_OPTION, ROMConverter
lazy from .d88 import MEDIA_2HD
lazy from .dsk import read_dsk
lazy from .mfm import MFMHeader, mfm_bit_rate, read_mfm_track
lazy from .td0 import TD0Disk, TD0Sector, TD0Track, encode_td0_disk
lazy from ...header.exceptions import BadHeader
lazy from ....util import le_int, new_output, read_bounded, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path
    from typing import Any, Final

    from .d88 import D88Disk
    from .mfm import MFMSector
    from ...base import ROM
    from ...convert import ConversionOptions
    from ....types.file import ROBinary

_FLAG_BAD_CRC: Final = 0x02
_FLAG_DELETED: Final = 0x04

_RATE_CODES: Final = frozendict({250: 0, 300: 1, 500: 2})

#: Largest amount of sector data that fits into a track recorded at 250 kbit/s.
_MAX_DOUBLE_DENSITY: Final = 6400

# Bits of the FDC status registers 1 and 2 recorded for the sectors of DSK images.
_DSK_FLAGS: Final = frozendict({
    (0x00, 0x00): 0,
    (0x20, 0x20): _FLAG_BAD_CRC,
    (0x00, 0x40): _FLAG_DELETED,
    (0x20, 0x60): _FLAG_BAD_CRC | _FLAG_DELETED,
})

# FDC status recorded for the sectors of D88 images. Deleted sectors are also marked separately.
_D88_FLAGS: Final = frozendict({0x00: 0, 0x10: 0, 0xb0: _FLAG_BAD_CRC})


def td0_converter(
    sources: Mapping[str, Callable[[Any], TD0Disk]], validate: Callable[[ROBinary], object] | None = None,
) -> ROMConverter:
    '''Return the converter for a TeleDisk format, including its conversion options.

       `sources` maps the IDs of source formats to functions returning the
       contents of the image for a ROM. Only the sector data is checked when
       reading images back, so some formats only accept disks with specific
       contents. `validate` is called with the image without compression
       before anything is written, and should raise ValueError or BadHeader
       if the format would not accept it.'''
    def convert(rom: ROM, target: Path, options: ConversionOptions, *, build: Callable[[Any], TD0Disk]) -> None:
        disk = build(rom)
        plain = encode_td0_disk(disk)
        if validate is not None:
            try:
                validate(BytesIO(plain))
            except (BadHeader, ValueError) as error:
                raise ValueError(f'The disk would not be recognized after conversion: {error}') from error
        encoded = encode_td0_disk(disk, advanced=True) if options['compression'] == 'advanced' else plain
        with new_output(target) as output:
            output.write(encoded)

    return ROMConverter({source: partial(convert, build=build) for source, build in sources.items()}, {'compression': TD0_COMPRESSION_OPTION})


def _disk(tracks: Iterable[TD0Track], *, sides: int, rate: int, drive_525: bool = False) -> TD0Disk:
    '''Build a disk from its tracks, recorded at `rate` kbit/s. `drive_525` is for disks with 80 tracks in 5.25-inch drives.'''
    if rate not in _RATE_CODES:
        raise ValueError(f'TeleDisk images cannot represent a data rate of {rate} kbit/s')
    tracks = tuple(tracks)
    if not any(track.sectors for track in tracks):
        raise ValueError('The disk image has no readable sectors')
    if rate == 250 and max(track.cylinder for track in tracks) < 43:
        drive = 1
    elif drive_525:
        drive = 2
    else:
        drive = 3 if rate == 250 else 4
    return TD0Disk(
        tracks=tracks, sides=sides, comment=None, rate=_RATE_CODES[rate], drive=drive, stepping=0, dos_only=False,
    )


def _guess_rate(tracks: Iterable[TD0Track]) -> int:
    '''Return the data rate for images that do not record it, based on the most data in a track.'''
    largest = max((sum(128 << sector.size_code for sector in track.sectors) for track in tracks), default=0)
    return 250 if largest <= _MAX_DOUBLE_DENSITY else 500


def _sector(data: bytes, *, cylinder: int, head: int, number: int, size_code: int, flags: int) -> TD0Sector:
    if size_code > 6 or len(data) != 128 << size_code:
        raise ValueError(f'TeleDisk images cannot represent the size of sector {number} of cylinder {cylinder}')
    return TD0Sector(cylinder=cylinder, head=head, number=number, size_code=size_code, flags=flags, data=data)


def _read_at(source: ROBinary, offset: int, size: int) -> bytes:
    with stream_lock(source):
        source.seek(offset)
        return read_bounded(source, size)


def td0_from_image(
    source: ROBinary, *, cylinders: int, sides: int, sectors: int, sector_size: int, rate: int | None = None, offset: int = 0,
    first: int = 1, sequential: bool = False, record_side: bool = True,
) -> TD0Disk:
    '''Convert an image that only holds the data of the sectors in logical order, starting at `offset`.

       The sectors of each track are numbered from `first`. Tracks alternate between the sides, unless `sequential` is
       set for images with all tracks of the first side before those of the second. Sector IDs hold the side, unless
       `record_side` is not set. Data missing at the end of the image is filled with zeros.'''
    size_code = (sector_size // 128).bit_length() - 1
    track_size = sectors * sector_size
    with stream_lock(source):
        source.seek(offset)
        data = source.read(cylinders * sides * track_size).ljust(cylinders * sides * track_size, b'\0')

    tracks = []
    for cylinder in range(cylinders):
        for side in range(sides):
            start = (side * cylinders + cylinder if sequential else cylinder * sides + side) * track_size
            tracks.append(TD0Track(cylinder=cylinder, head=side, fm=False, sectors=tuple(
                _sector(
                    data[start + index * sector_size:start + (index + 1) * sector_size], cylinder=cylinder,
                    head=side if record_side else 0, number=first + index, size_code=size_code, flags=0,
                ) for index in range(sectors)
            )))
    return _disk(tracks, sides=sides, rate=_guess_rate(tracks) if rate is None else rate)


def td0_from_dsk_image(source: ROBinary) -> TD0Disk:
    '''Convert a DSK or extended DSK image.'''
    with stream_lock(source):
        image = read_dsk(source)
    tracks = []
    for (cylinder, side), records in image.track_map.items():
        sectors = []
        for record in records:
            flags = _DSK_FLAGS.get((record.status1, record.status2))
            if flags is None:
                raise ValueError(f'TeleDisk images cannot represent the status of sector {record.record} of cylinder {cylinder}')
            sectors.append(_sector(
                _read_at(source, record.offset, record.size), cylinder=record.cylinder, head=record.head, number=record.record,
                size_code=record.size_code, flags=flags,
            ))
        tracks.append(TD0Track(cylinder=cylinder, head=side, fm=False, sectors=tuple(sectors)))
    return _disk(tracks, sides=image.sides, rate=_guess_rate(tracks))


def td0_from_d88(disks: tuple[D88Disk, ...], source: ROBinary, *, drive_525: bool = False) -> TD0Disk:
    '''Convert a D88 image holding a single disk.'''
    if len(disks) != 1:
        raise ValueError('TeleDisk images can only hold one disk')
    disk = disks[0]
    # Images of single-sided disks may still have entries for the other side.
    interleaved = disk.sides == 2 or (len(disk.tracks) > 1 and not any(disk.tracks[1::2]))
    tracks = []
    for index, records in enumerate(disk.tracks):
        cylinder, side = divmod(index, 2) if interleaved else (index, 0)
        if side >= disk.sides:
            continue
        sectors = []
        for record in records:
            flags = _D88_FLAGS.get(record.status)
            if flags is None:
                raise ValueError(f'TeleDisk images cannot represent the status of sector {record.record} of cylinder {cylinder}')
            sectors.append(_sector(
                _read_at(source, record.offset, record.size), cylinder=record.cylinder, head=record.head, number=record.record,
                size_code=record.size_code, flags=flags | (_FLAG_DELETED if record.deleted else 0),
            ))
        densities = {record.density & 0x40 for record in records}
        if len(densities) > 1:
            raise ValueError(f'TeleDisk images cannot represent the mixed densities of cylinder {cylinder}')
        tracks.append(TD0Track(cylinder=cylinder, head=side, fm=densities == {0x40}, sectors=tuple(sectors)))
    return _disk(tracks, sides=disk.sides, rate=500 if disk.media == MEDIA_2HD else 250, drive_525=drive_525)


def td0_track_from_mfm(cylinder: int, side: int, sectors: Iterable[MFMSector]) -> TD0Track:
    '''Build a track from sectors decoded from an MFM bitstream.'''
    return TD0Track(cylinder=cylinder, head=side, fm=False, sectors=tuple(
        _sector(
            sector.data, cylinder=sector.cylinder, head=sector.head, number=sector.number, size_code=sector.size_code,
            flags=(_FLAG_DELETED if sector.deleted else 0) | (0 if sector.valid else _FLAG_BAD_CRC),
        ) for sector in sectors
    ))


def td0_from_mfm_tracks(tracks: Iterable[TD0Track], *, sides: int) -> TD0Disk:
    '''Build a disk from tracks returned by td0_track_from_mfm() for an image that does not record the data rate.'''
    tracks = tuple(tracks)
    return _disk(tracks, sides=sides, rate=_guess_rate(tracks))


def td0_from_mfm(source: ROBinary, *, drive_525: bool = False) -> TD0Disk:
    '''Convert an HxC MFM image.'''
    with stream_lock(source):
        source.seek(0)
        header = MFMHeader(source)
    return _disk(
        (
            td0_track_from_mfm(cylinder, side, read_mfm_track(source, offset, size))
            for (cylinder, side), (offset, size) in header.track_table.items()
        ),
        sides=header.sides, rate=mfm_bit_rate(header), drive_525=drive_525,
    )


def td0_from_fdi(source: ROBinary) -> TD0Disk:
    '''Convert an FDI image, as used for the ZX Spectrum and MSX, which has to be known to be valid.

       The flags of each sector hold a bit for each size code, which is set if the CRC is correct for that size. Bit 6 is
       set for sectors without data, and bit 7 for deleted ones.'''
    with stream_lock(source):
        source.seek(0)
        header = read_bounded(source, 14)
        cylinders, sides, _description, data_start, extra = struct.unpack_from('<5H', header, 4)
        source.seek(14 + extra)
        tracks = []
        for index in range(cylinders * sides):
            entry = read_bounded(source, 7)
            records = [read_bounded(source, 7) for _ in range(entry[6])]
            position = source.tell()
            cylinder, side = divmod(index, sides)
            sectors = []
            for record in records:
                number, size_code, flags = record[2:5]
                if flags & 0x40 or size_code > 6:
                    raise ValueError(f'TeleDisk images cannot represent sector {number} of cylinder {cylinder}')
                data = _read_at(source, data_start + le_int(entry, 0, 4) + le_int(record, 5), 128 << size_code)
                sectors.append(_sector(
                    data, cylinder=record[0], head=record[1], number=number, size_code=size_code,
                    flags=(0 if flags & 0x3f else _FLAG_BAD_CRC) | (_FLAG_DELETED if flags & 0x80 else 0),
                ))
            tracks.append(TD0Track(cylinder=cylinder, head=side, fm=False, sectors=tuple(sectors)))
            source.seek(position)
    return _disk(tracks, sides=cast(int, sides), rate=_guess_rate(tracks))
