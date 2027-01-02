# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Conversion of decoded optical media to CUE/BIN, GDI, single-track, CHD, and RVZ disc images.'''

import io

from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING, Self, cast
lazy import errno
lazy import os

lazy from functools import partial

from .base import OpticalMedia, OpticalROM
from .chd.codec import CD_FRAME_SIZE, CODECS
from .rvz import RVZ_DEFAULT_CHUNK_SIZE
from ..convert import LINE_ENDING_OPTION, ConversionOption, ROMConverter, resolve_line_ending
lazy from .base import track_stream
lazy from .chd.cd import DEFAULT_CD_CODECS, DEFAULT_CD_HUNK_SIZE, write_cd_chd
lazy from .chd.dvd import DEFAULT_DVD_CODECS, DEFAULT_DVD_HUNK_SIZE, DVD_SECTOR_SIZE, write_dvd_chd
lazy from .chd.ecc import SYNC, regenerate_many
lazy from .chd.file import write_chd
lazy from .chd.hard_disk import HARD_DISK_SECTOR_SIZE, write_hard_disk_chd
lazy from .cue import HIGH_DENSITY_LBA, CUETrack, CUETrackType
lazy from .rvz import RVZDiscType, validate_rvz_chunk_size, write_rvz
lazy from .subchannel import CONTROL_4CH, CONTROL_DCP, CONTROL_PRE, q_differences, recorded_control, sbi_data
lazy from ..fs.iso9660 import ISO9660Image
lazy from ..fs.udf import UDFImage
lazy from ...formats._plugin.wii import wii_keys
lazy from ...formats.platform import Platform
lazy from ...types.format import InvalidFormat
lazy from ...util import copy_file_data, new_output

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path
    from typing import BinaryIO, Final

    from ..base import ROM
    from ..convert import ConversionOptions
    from ...types.file import ROBinary


@contextmanager
def open_output(path: Path) -> Iterator[BinaryIO]:
    '''Write a new output file, which only appears at `path` once it is complete.

       This is frit.core.util.new_output(), so the stream MAY be read from
       and repositioned, an existing file is never replaced, and nothing is
       left at `path` if writing fails.'''
    with new_output(path) as stream:
        yield stream


def _check_new(path: Path, /) -> None:
    '''Raise FileExistsError if `path` exists, before any of the files of a multi-file output are written.'''
    if os.path.lexists(path):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(path))


def _msf(frames: int) -> str:
    if not 0 <= frames < 450000:
        raise InvalidFormat('Sector address exceeds the range of a CD timestamp')
    return f'{frames // 4500:02}:{frames // 75 % 60:02}:{frames % 75:02}'


def _edc_entry(value: int) -> int:
    for _ in range(8):
        value = (value >> 1) ^ (0xd8018001 if value & 1 else 0)
    return value


_EDC: Final = tuple(map(_edc_entry, range(256)))


def edc32(data: bytes | bytearray, edc: int = 0) -> int:
    '''Update the ECMA-130 32-bit EDC with the given bytes.'''
    for value in data:
        edc = (edc >> 8) ^ _EDC[(edc ^ value) & 255]
    return edc


def _raw_mode1(data: bytes, first: int) -> bytes:
    '''Encode cooked Mode 1 sectors with the address, EDC and parity specified by ECMA-130.'''
    sectors = []
    for index in range(0, len(data), 2048):
        sector = bytearray(2352)
        sector[:12] = SYNC
        sector[12:15] = bytes.fromhex(_msf(first + index // 2048 + 150).replace(':', ''))
        sector[15] = 1
        sector[16:2064] = data[index:index + 2048]
        sector[2064:2068] = edc32(sector[:2064]).to_bytes(4, 'little')
        sectors.append(sector)
    regenerate_many(sectors)
    return b''.join(sectors)


def _write_iso(track: CUETrack, output: BinaryIO, *, raw: bool) -> None:
    size = track.sector_size
    kind = track.track_type
    if kind in (CUETrackType.AUDIO, CUETrackType.CDG, CUETrackType.MODE2_2324) or track.size % size:
        raise InvalidFormat(f'Cannot store {kind} track in an ISO image')
    if raw and size == 2352:
        position = track.tell()
        try:
            track.seek(0)
            header = track.read(16)
        finally:
            track.seek(position)
        if header[:12] != SYNC or header[15] != 1:
            raise InvalidFormat('3DO raw ISO requires a Mode 1 sector header')
    if (raw and size == 2352) or (not raw and size == 2048):
        copy_file_data(track, output)
        return
    position = track.tell()
    try:
        track.seek(0)
        for start in range(0, track.size, 128 * size):
            data = track.read(min(128 * size, track.size - start))
            if raw:
                output.write(_raw_mode1(data, start // size))
            else:
                offset = 16 if size == 2352 else 0
                if kind is not CUETrackType.MODE1_2352:
                    if any(value & 0x20 for value in data[offset + 2::size]) or any(
                        data[i + offset:i + offset + 4] != data[i + offset + 4:i + offset + 8] for i in range(0, len(data), size)
                    ):
                        raise InvalidFormat('ISO requires Mode 2 Form 1 sectors with matching XA subheaders')
                    offset += 8
                output.write(b''.join(data[i + offset:i + offset + 2048] for i in range(0, len(data), size)))
    finally:
        track.seek(position)


def _source_chd_type(rom: OpticalROM) -> str:
    '''Return the type of CHD that the disc of a ROM is normally stored in.'''
    source = rom._conversion_source
    if source is None or source.dvd:
        return 'dvd'
    return 'gd' if rom.media == OpticalMedia.GD_ROM else 'cd'


def _chd_unit(chd_type: str) -> int:
    '''Return the size in bytes of the units that the hunks of a type of CHD consist of.'''
    match chd_type:
        case 'cd' | 'gd':
            return CD_FRAME_SIZE
        case 'dvd':
            return DVD_SECTOR_SIZE
        case _:
            return HARD_DISK_SECTOR_SIZE


def _check_chd_options(chd_type: str | None, options: ConversionOptions) -> None:
    '''Raise ValueError if the options cannot be used for a type of CHD, or for any type if it is None.'''
    codecs = cast('tuple[str, ...]', options.get('codecs', ()))
    if len(codecs) > 4:
        raise ValueError('CHD images support at most four codecs')
    if chd_type not in (None, 'cd', 'gd') and (cd_only := [codec for codec in codecs if codec.startswith('cd')]):
        raise ValueError(f'The CHD codec {cd_only[0]!r} can only be used for CDs and GD-ROMs')
    hunk_size = cast(int, options.get('hunk-size', 0))
    if 'hunk-size' in options and hunk_size <= 0:
        raise ValueError('The CHD hunk size must be positive')
    if chd_type is not None and hunk_size % _chd_unit(chd_type):
        raise ValueError(f'The CHD hunk size must be a multiple of {_chd_unit(chd_type)} bytes for this type of CHD, not {hunk_size}')


def _convert_chd(rom: OpticalROM, target: Path, options: ConversionOptions, *, chd_type: str) -> None:
    if rom._has_subcodes:
        raise InvalidFormat('CHD output does not preserve subcode data')
    _check_chd_options(chd_type, options)
    source = rom._conversion_source
    cd = chd_type in ('cd', 'gd')
    codecs = cast('tuple[str, ...]', options.get('codecs', DEFAULT_CD_CODECS if cd else DEFAULT_DVD_CODECS))
    hunk_size = cast(int, options.get('hunk-size', DEFAULT_CD_HUNK_SIZE if cd else DEFAULT_DVD_HUNK_SIZE))

    if not cd:
        name = {'dvd': 'DVD', 'hd': 'Hard disk', 'raw': 'Raw'}[chd_type]
        stream: ROBinary
        if source is None:
            stream = rom['data']
            logical_bytes = stream.size
        else:
            tracks, lbas = source.tracks, source.lbas
            if len(tracks) != 1 or tracks[0].stored_pregap or tracks[0].postgap or lbas[0] != 0:
                raise InvalidFormat(f'{name} CHD output requires one data track starting at LBA 0 without pregaps or postgaps')
            if tracks[0].track_type not in (CUETrackType.MODE1_2048, CUETrackType.MODE2_2048):
                raise InvalidFormat(f'{name} CHD output cannot store {tracks[0].track_type} tracks without losing data')
            stream = tracks[0]
            logical_bytes = tracks[0].size
        if not logical_bytes or logical_bytes % DVD_SECTOR_SIZE:
            raise InvalidFormat(f'{name} CHD output requires a positive whole number of 2048-byte sectors')
        with open_output(target) as output:
            match chd_type:
                case 'dvd':
                    write_dvd_chd(output, stream, logical_bytes=logical_bytes, hunk_bytes=hunk_size, codecs=codecs)
                case 'hd':
                    write_hard_disk_chd(output, stream, logical_bytes=logical_bytes, hunk_bytes=hunk_size, codecs=codecs)
                case _:
                    write_chd(
                        output, stream, logical_bytes=logical_bytes, hunk_bytes=hunk_size, unit_bytes=_chd_unit(chd_type), codecs=codecs,
                    )
        return

    gd_rom = rom.media == OpticalMedia.GD_ROM
    if gd_rom is not (chd_type == 'gd'):
        raise InvalidFormat(f'{"GD-ROM" if chd_type == "gd" else "CD"} CHD output requires a {"GD-ROM" if chd_type == "gd" else "CD"} image')

    if source is None:
        data = rom['data']
        if not data.size or data.size % DVD_SECTOR_SIZE:
            raise InvalidFormat('CD CHD output requires a positive whole number of 2048-byte sectors')
        tracks = (CUETrack(data, start=0, size=data.size, number=1, track_type=CUETrackType.MODE1_2048),)
        lbas = (0,)
    else:
        tracks, lbas = source.tracks, source.lbas
    with open_output(target) as output:
        try:
            write_cd_chd(
                output, tracks, lbas, gd_rom=gd_rom, hunk_bytes=hunk_size, codecs=codecs,
                session_starts=source.session_starts if source is not None else (),
            )
        except ValueError as exc:
            raise InvalidFormat(str(exc)) from exc


#: Range of compression levels for each RVZ compression algorithm that has them.
_RVZ_LEVELS: Final = frozendict({'bzip2': (1, 9), 'lzma': (0, 9), 'lzma2': (0, 9), 'zstd': (1, 22)})


def _check_rvz_options(options: ConversionOptions) -> None:
    validate_rvz_chunk_size(options['block-size'], name='The RVZ block size')
    if 'compression-level' in options:
        compression = cast(str, options['compression'])
        if compression not in _RVZ_LEVELS:
            raise ValueError('A compression level cannot be used without compression')
        low, high = _RVZ_LEVELS[compression]
        if not low <= cast(int, options['compression-level']) <= high:
            raise ValueError(f'The compression level for {compression} must be from {low} to {high}')


def _convert_rvz(rom: OpticalROM, target: Path, options: ConversionOptions) -> None:
    if rom.META.id.startswith('nintendo-wii-'):
        disc_type = RVZDiscType.WII
        if rom.META.id == 'nintendo-wii-nfs':
            source: ROBinary = _NFSUnencryptedStream(rom['data'])
            common_key: bytes | None = None
        else:
            source = rom['data']
            common_key = wii_keys()[0]
    else:
        disc_type = RVZDiscType.GAMECUBE
        source = rom['data']
        common_key = None

    with open_output(target) as output:
        write_rvz(
            output,
            source,
            disc_type=disc_type,
            compression=cast(str, options['compression']),
            chunk_size=cast(int, options['block-size']),
            compression_level=cast('int | None', options.get('compression-level')),
            common_key=common_key,
        )


class _NFSUnencryptedStream:
    '''Wrap an NFS disc stream so byte 0x61 in the disc header marks partitions as unencrypted.

       The position of the wrapper is its own, independent of the cursor
       of the wrapped stream, which is positioned for each read.'''
    __slots__ = (
        '__pos',
        '__source',
    )

    def __init__(self: Self, source: ROBinary) -> None:
        self.__source = source
        self.__pos = 0

    @property
    def size(self: Self) -> int:
        '''The size of the wrapped stream, found without moving either position.'''
        if (size := getattr(self.__source, 'size', None)) is not None:
            return cast('int', size)
        position = self.__source.tell()
        try:
            return self.__source.seek(0, io.SEEK_END)
        finally:
            self.__source.seek(position, io.SEEK_SET)

    def tell(self: Self) -> int:
        return self.__pos

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        match whence:
            case io.SEEK_SET:
                position = offset
            case io.SEEK_CUR:
                position = self.__pos + offset
            case io.SEEK_END:
                position = self.size + offset
            case _:
                raise ValueError(f'Invalid whence value: {whence}')
        if position < 0:
            raise ValueError(f'Negative seek position {position}')
        self.__pos = position
        return position

    def read(self: Self, size: int = -1) -> bytes:
        start = self.__pos
        self.__source.seek(start)
        data = self.__source.read(size)
        self.__pos = start + len(data)
        if start <= 0x61 < self.__pos:
            buf = bytearray(data)
            buf[0x61 - start] = 1
            return bytes(buf)
        return data


def _convert(rom: ROM, target: Path, options: ConversionOptions = frozendict(), *, destination: str) -> None:
    assert isinstance(rom, OpticalROM)
    if rom.META.id == 'unknown-chd' and not rom.disc_regions:
        raise InvalidFormat('Optical conversion requires a CD, GD-ROM, or DVD-style CHD')
    if 'disc02' in rom:
        raise InvalidFormat('The output format holds only one disc')
    if destination in ('chd-cd', 'chd-dvd', 'chd-auto'):
        _convert_chd(rom, target, options, chd_type=_resolve_chd_type(destination, rom, options) or _source_chd_type(rom))
        return
    if destination == 'rvz':
        _convert_rvz(rom, target, options)
        return
    source = rom._conversion_source
    tracks: tuple[CUETrack, ...]
    lbas: tuple[int, ...]
    if source is None:
        data = rom['data']
        if destination == 'disc':
            with open_output(target) as output:
                copy_file_data(data, output)
                if rom.META.id == 'nintendo-wii-nfs':
                    # NFS stores the partitions decrypted. Indicate this in the ISO disc header.
                    output.seek(0x61)
                    output.write(b'\x01')
            return
        tracks = (CUETrack(data, start=0, size=data.size, number=1, track_type=CUETrackType.MODE1_2048),)
        lbas = (0,)
    else:
        tracks, lbas = source.tracks, source.lbas
    if destination == 'gdi':
        _write_gdi(
            tracks, lbas, target, layout=cast(str, options['bin-layout']), newline=resolve_line_ending(options['line-ending']),
        )
        return
    if destination != 'cue':
        if len(tracks) != 1 or tracks[0].stored_pregap or lbas[0] != 0:
            raise InvalidFormat('ISO output requires one data track starting at LBA 0 without a stored pregap')
        with open_output(target) as output:
            _write_iso(tracks[0], output, raw=destination == 'raw')
            if destination in ('iso9660', 'udf'):
                # The output is only published once checked, so the check reads it back through the stream.
                output.flush()
                output.seek(0)
                try:
                    (ISO9660Image if destination == 'iso9660' else UDFImage)(output)
                except (NotImplementedError, ValueError) as exc:
                    raise InvalidFormat(f'Disc does not contain a {destination} filesystem') from exc
        return

    _write_cue(
        tracks, lbas, target, gd_rom=rom.media == OpticalMedia.GD_ROM,
        cd_graphics=rom.META.platform in (Platform.CD_G, Platform.CD_EG),
        session_starts=source.session_starts if source is not None else (),
        layout=cast(str, options['bin-layout']), newline=resolve_line_ending(options['line-ending']),
    )


def _write_files(files: Mapping[Path, Sequence[ROBinary]], target: Path, lines: Sequence[str], newline: str) -> None:
    '''Write the data files of a sheet, each from the given streams in order, and then the sheet itself.

       The sheet is published last, so that it only appears once every other file is in place. Nothing is left if writing fails.'''
    _check_new(target)
    with ExitStack() as cleanup:
        for path, streams in files.items():
            with open_output(path) as output:
                for stream in streams:
                    copy_file_data(stream, output, target_offset=None)
            cleanup.callback(path.unlink)
        with open_output(target) as sheet:
            sheet.write(newline.join((*lines, '')).encode())
        cleanup.pop_all()


def _write_gdi(
    tracks: tuple[CUETrack, ...], lbas: tuple[int, ...], target: Path, *, layout: str = 'track', newline: str = '\n',
) -> None:
    '''Write the tracks as a GDI sheet, with files holding a track, an area, or the whole disc, as chosen by `layout`.

       Tracks are stored one after another, with the offset of their INDEX 01 in the sheet. The first one in each file is
       preceded by its stored pregap. Those of the others are omitted, since a track ends where the next one in its file
       starts, so the pregap would become part of the track before it. The LBAs in the sheet still account for it.'''
    lines = [str(len(tracks))]
    files: dict[Path, list[ROBinary]] = {}
    sizes: dict[Path, int] = {}
    end = 0
    for number, (track, lba) in enumerate(zip(tracks, lbas, strict=True), 1):
        if track.number != number or number > 99 or lba < end or not track.size or track.size % track.sector_size:
            raise InvalidFormat('Track layout cannot be represented in a GDI sheet')
        if track.track_type not in (CUETrackType.MODE1_2048, CUETrackType.MODE1_2352, CUETrackType.AUDIO):
            raise InvalidFormat(f'Cannot store {track.track_type} track in a GDI image')
        audio = track.track_type is CUETrackType.AUDIO
        match layout:
            case 'rom':
                suffix = '.bin'
            case 'area':
                suffix = f' ({"High" if lba >= HIGH_DENSITY_LBA else "Low"}-Density).bin'
            case _:
                suffix = f' (Track {number:02}).{"raw" if audio else "bin"}'
        binary = target.with_name(f'{target.stem}{suffix}')
        if '"' in binary.name or binary.name.splitlines() != [binary.name]:
            raise InvalidFormat('Output filename cannot be quoted in a GDI sheet')
        if binary in files:
            offset = sizes[binary]
            files[binary].append(track)
        else:
            offset = track.stored_pregap * track.sector_size
            files[binary] = [track_stream(track)]
        lines.append(f'{number} {lba} {0 if audio else 4} {track.sector_size} "{binary.name}" {offset}')
        sizes[binary] = offset + track.size
        end = lba + track.size // track.sector_size
    _write_files(files, target, lines, newline)


def _write_cue(
    tracks: tuple[CUETrack, ...], lbas: tuple[int, ...], target: Path, *, gd_rom: bool,
    cd_graphics: bool = False, session_starts: tuple[int, ...] = (), layout: str = 'track', newline: str = '\n',
) -> None:
    '''Write the tracks as a CUE sheet, with BIN files holding a track, a session, or the whole disc, as chosen by `layout`.

       The areas of a GD-ROM count as sessions, and the disc as a single session if `session_starts` is empty. The
       control field of each track, or the one recorded in its subchannel data, is written as FLAGS. Q subchannel
       frames recorded in the subchannel data of the tracks that differ from those implied by the TOC are written to an
       SBI file with the name of the CUE sheet, as described for frit.core.rom.optical.subchannel.'''
    lines: list[str] = []
    files: dict[Path, list[ROBinary]] = {}
    replacements: dict[int, bytes] = {}
    flag_bits = (('DCP', CONTROL_DCP), ('4CH', CONTROL_4CH), ('PRE', CONTROL_PRE))
    end = 0
    session = 1
    # The number of sectors stored in the current file before the current track.
    position = 0
    sessions = dict(zip(session_starts, range(1, len(session_starts) + 1))) if not gd_rom and len(session_starts) > 1 else {}
    for track, lba in zip(tracks, lbas, strict=True):
        stored = track.stored_pregap
        gap = lba - end - stored
        if gd_rom and lba >= HIGH_DENSITY_LBA and (not lines or end <= HIGH_DENSITY_LBA):
            lines.append('REM HIGH-DENSITY AREA')
            gap = lba - HIGH_DENSITY_LBA - stored
            session = 2
        session = sessions.get(track.number, session)
        match layout:
            case 'rom':
                suffix = ''
            case 'session':
                suffix = f' (Session {session:02})'
            case _:
                suffix = '' if len(tracks) == 1 else f' (Track {track.number:02})'
        binary = target.with_name(f'{target.stem}{suffix}.bin')
        if '"' in binary.name or binary.name.splitlines() != [binary.name]:
            raise InvalidFormat('Output filename cannot be quoted in a CUE sheet')
        if gap < 0 or track.size % track.sector_size:
            raise InvalidFormat('Track layout cannot be represented in a CUE sheet')
        if track.number in sessions:
            lines.append(f'REM SESSION {sessions[track.number]:02}')
        packed = track.packed_data if cd_graphics and track.track_type is CUETrackType.AUDIO else None
        kind = CUETrackType.CDG if packed is not None else track.track_type
        if binary not in files:
            files[binary] = []
            position = 0
            lines.append(f'FILE "{binary.name}" BINARY')
        files[binary].append(track_stream(track) if packed is None else packed)
        lines.append(f'  TRACK {track.number:02} {kind}')
        control = track.control
        if packed is None and track.subchannel is not None:
            recorded = recorded_control(track)
            control = track.control if recorded is None else recorded
            replacements.update(q_differences(track, lba, control=control))
        if flags := [name for name, bit in flag_bits if control & bit]:
            lines.append(f'    FLAGS {" ".join(flags)}')
        if gap:
            lines.append(f'    PREGAP {_msf(gap)}')
        if stored:
            lines.append(f'    INDEX 00 {_msf(position)}')
        start = position + stored
        lines.append(f'    INDEX 01 {_msf(start)}')
        lines.extend(f'    INDEX {index:02} {_msf(start + offset)}' for index, offset in enumerate(track.indexes, 2))
        if track.postgap:
            lines.append(f'    POSTGAP {_msf(track.postgap)}')
        sectors = track.size // track.sector_size
        position = start + sectors
        end = lba + sectors + track.postgap
    if replacements:
        files[target.with_name(f'{target.stem}.sbi')] = [io.BytesIO(sbi_data(replacements))]
    _write_files(files, target, lines, newline)


_CUE_OPTIONS: Final = frozendict({
    'line-ending': LINE_ENDING_OPTION,
    'bin-layout': ConversionOption(
        type=str,
        default='track',
        doc=(
            'What each BIN file holds: `track` for one file per track, `session` for one file per session, or area of a GD-ROM, '
            'or `rom` for a single file. Sources that do not record sessions count as having one.'
        ),
        choices=('track', 'session', 'rom'),
    ),
})
_GDI_OPTIONS: Final = frozendict({
    'line-ending': LINE_ENDING_OPTION,
    'bin-layout': ConversionOption(
        type=str,
        default='track',
        doc=(
            'What each track file holds: `track` for one file per track, `area` for one file per area of the disc, or `rom` for a '
            'single file. Files with several tracks need file offsets in the sheet, which MAME and chdman ignore, so they only '
            'work with the default. The data of pregaps between tracks in the same file is omitted.'
        ),
        choices=('track', 'area', 'rom'),
    ),
})
_CHD_CODECS: Final = ConversionOption(
    type=tuple,
    doc=(
        'Codecs that each hunk is compressed with the best of, at most four, or none for an uncompressed image. The `cd` ones '
        'only work for CDs and GD-ROMs. Defaults to those used by chdman, which are `cdlz`, `cdzl`, and `cdfl` for CDs and '
        'GD-ROMs, and `lzma`, `zlib`, `huff`, and `flac` for everything else.'
    ),
    choices=tuple(sorted(CODECS.keys() - {'avhu'})),
)
_CHD_OPTIONS: Final = frozendict({
    'hunk-size': ConversionOption(
        type=int,
        doc=(
            'Size in bytes of the parts of the image that are compressed independently, which must be a multiple of 2448 for CDs '
            'and GD-ROMs, 2048 for DVDs, or 512 for hard disks and raw images. Defaults to that used by chdman, which is 19584 for '
            'CDs and GD-ROMs, and 4096 for everything else.'
        ),
    ),
    'codecs': _CHD_CODECS,
})
_RVZ_OPTIONS: Final = frozendict({
    'compression': ConversionOption(
        type=str, default='zstd', doc='Compression algorithm.', choices=('none', 'bzip2', 'lzma', 'lzma2', 'zstd'),
    ),
    'compression-level': ConversionOption(
        type=int,
        doc=(
            'Compression level, from 1 to 9 for `bzip2`, 0 to 9 for `lzma` and `lzma2`, or 1 to 22 for `zstd`. Cannot be used '
            'without compression. Defaults to 9 for `bzip2`, 6 for `lzma` and `lzma2`, and 5 for `zstd`.'
        ),
    ),
    'block-size': ConversionOption(
        type=int,
        default=RVZ_DEFAULT_CHUNK_SIZE,
        doc=(
            'Size in bytes of the parts of the image that are compressed independently. Values below 2 MiB must be a power of two '
            'of at least 32 KiB, and larger values must be a multiple of 2 MiB.'
        ),
    ),
})
_OPTIONS: Final[Mapping[str, Mapping[str, ConversionOption]]] = frozendict({
    'cue': _CUE_OPTIONS,
    'gdi': _GDI_OPTIONS,
    'chd-cd': _CHD_OPTIONS,
    'chd-dvd': _CHD_OPTIONS,
    'chd-auto': frozendict({
        'chd-type': ConversionOption(
            type=str,
            doc=(
                'Type of CHD to write: `cd`, `gd` for a GD-ROM, `dvd`, `hd` for a hard disk, or `raw` for an image without any '
                'metadata. All but `cd` and `gd` need a disc with one track that only holds user data. Defaults to the type '
                'matching the source.'
            ),
            choices=('cd', 'dvd', 'gd', 'hd', 'raw'),
        ),
        **_CHD_OPTIONS,
    }),
    'rvz': _RVZ_OPTIONS,
})


def _resolve_chd_type(destination: str, rom: ROM | None, options: Mapping[str, object]) -> str | None:
    match destination:
        case 'chd-dvd':
            return 'dvd'
        case 'chd-cd':
            # Whether it is a CD or a GD-ROM makes no difference to the options.
            return 'gd' if isinstance(rom, OpticalROM) and rom.media == OpticalMedia.GD_ROM else 'cd'
        case 'chd-auto' if isinstance(requested := options.get('chd-type'), str):
            return requested
        case 'chd-auto' if isinstance(rom, OpticalROM):
            return _source_chd_type(rom)
        case _:
            return None


class OpticalConverter(ROMConverter):
    '''Converter between the encodings of a disc, as returned by optical_converter().'''
    __slots__ = (
        '__destination',
    )

    def __init__(self: Self, destination: str, sources: Iterable[str]) -> None:
        self.__destination = destination
        convert = partial(_convert, destination=destination)
        super().__init__(dict.fromkeys(sources, convert), _OPTIONS.get(destination, frozendict()), self.__validate)

    def __validate(self: Self, options: ConversionOptions) -> None:
        if self.__destination == 'rvz':
            _check_rvz_options(options)
        elif self.__destination.startswith('chd-'):
            _check_chd_options(self.chd_type(None, options), options)

    def chd_type(self: Self, rom: ROM | None, options: Mapping[str, object]) -> str | None:
        '''Return the type of CHD written for a source ROM and conversion options, as a value of the `chd-type` option.

           Returns None if the format is not a CHD format, or if the type depends on the source and `rom` is None.'''
        return _resolve_chd_type(self.__destination, rom, options)


def optical_converter(destination: str, platform_id: str, *sources: str) -> OpticalConverter:
    '''Register other disc encodings belonging to the same platform as input formats.'''
    return OpticalConverter(destination, [f'{platform_id}-{source}' for source in sources])
