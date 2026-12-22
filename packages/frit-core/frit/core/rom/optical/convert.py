# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Conversion of decoded optical media to CUE/BIN, GDI, single-track, CHD, and RVZ disc images.'''

import io

from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING, Self, cast
lazy import errno
lazy import os

lazy from functools import partial

from .base import OpticalMedia, OpticalROM
from ..convert import ROMConverter
lazy from .base import track_stream
lazy from .chd.cd import write_cd_chd
lazy from .chd.dvd import DVD_SECTOR_SIZE, write_dvd_chd
lazy from .chd.ecc import SYNC, regenerate_many
lazy from .cue import HIGH_DENSITY_LBA, CUETrack, CUETrackType
lazy from .rvz import RVZDiscType, write_rvz
lazy from .subchannel import CONTROL_4CH, CONTROL_DCP, CONTROL_PRE, q_differences, recorded_control, sbi_data
lazy from ..fs.iso9660 import ISO9660Image
lazy from ..fs.udf import UDFImage
lazy from ...formats._plugin.chd import get_cd_options, get_dvd_options
lazy from ...formats._plugin.rvz import get_rvz_options
lazy from ...formats._plugin.wii import wii_keys
lazy from ...formats.platform import Platform
lazy from ...types.format import InvalidFormat
lazy from ...util import copy_file_data, new_output

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import BinaryIO, Final

    from ..base import ROM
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


def _convert_chd(rom: OpticalROM, target: Path, *, destination: str, plugin_id: str) -> None:
    if rom._has_subcodes:
        raise InvalidFormat('CHD output does not preserve subcode data')
    source = rom._conversion_source
    if destination == 'chd-auto':
        destination = 'chd-dvd' if source is None or source.dvd else 'chd-cd'
    if destination == 'chd-dvd':
        stream: ROBinary
        if source is None:
            stream = rom['data']
            logical_bytes = stream.size
        else:
            tracks, lbas = source.tracks, source.lbas
            if len(tracks) != 1 or tracks[0].stored_pregap or tracks[0].postgap or lbas[0] != 0:
                raise InvalidFormat('DVD CHD output requires one data track starting at LBA 0 without pregaps or postgaps')
            if tracks[0].track_type not in (CUETrackType.MODE1_2048, CUETrackType.MODE2_2048):
                raise InvalidFormat(f'DVD CHD output cannot store {tracks[0].track_type} tracks without losing data')
            stream = tracks[0]
            logical_bytes = tracks[0].size
        if not logical_bytes or logical_bytes % DVD_SECTOR_SIZE:
            raise InvalidFormat('DVD CHD output requires a positive whole number of 2048-byte sectors')
        codecs, hunk_size = get_dvd_options(plugin_id)
        with open_output(target) as output:
            write_dvd_chd(output, stream, logical_bytes=logical_bytes, hunk_bytes=hunk_size, codecs=codecs)
        return

    if source is None:
        data = rom['data']
        if not data.size or data.size % DVD_SECTOR_SIZE:
            raise InvalidFormat('CD CHD output requires a positive whole number of 2048-byte sectors')
        tracks = (CUETrack(data, start=0, size=data.size, number=1, track_type=CUETrackType.MODE1_2048),)
        lbas = (0,)
    else:
        tracks, lbas = source.tracks, source.lbas
    codecs, hunk_size = get_cd_options(plugin_id)
    with open_output(target) as output:
        try:
            write_cd_chd(
                output, tracks, lbas, gd_rom=rom.media == OpticalMedia.GD_ROM, hunk_bytes=hunk_size, codecs=codecs,
                session_starts=source.session_starts if source is not None else (),
            )
        except ValueError as exc:
            raise InvalidFormat(str(exc)) from exc


def _convert_rvz(rom: OpticalROM, target: Path, *, plugin_id: str) -> None:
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

    compression, block_size = get_rvz_options(plugin_id)
    with open_output(target) as output:
        write_rvz(
            output,
            source,
            disc_type=disc_type,
            compression=compression,
            chunk_size=block_size,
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


def _convert(rom: ROM, target: Path, *, destination: str, plugin_id: str = '') -> None:
    assert isinstance(rom, OpticalROM)
    if rom.META.id == 'unknown-chd' and not rom.disc_regions:
        raise InvalidFormat('Optical conversion requires a CD, GD-ROM, or DVD-style CHD')
    if 'disc02' in rom:
        raise InvalidFormat('The output format holds only one disc')
    if destination in ('chd-cd', 'chd-dvd', 'chd-auto'):
        _convert_chd(rom, target, destination=destination, plugin_id=plugin_id)
        return
    if destination == 'rvz':
        _convert_rvz(rom, target, plugin_id=plugin_id)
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
        _write_gdi(tracks, lbas, target)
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
    )


def _write_gdi(tracks: tuple[CUETrack, ...], lbas: tuple[int, ...], target: Path) -> None:
    lines = [str(len(tracks))]
    end = 0
    _check_new(target)
    with ExitStack() as cleanup:
        for number, (track, lba) in enumerate(zip(tracks, lbas, strict=True), 1):
            if track.number != number or number > 99 or lba < end or not track.size or track.size % track.sector_size:
                raise InvalidFormat('Track layout cannot be represented in a GDI sheet')
            if track.track_type not in (CUETrackType.MODE1_2048, CUETrackType.MODE1_2352, CUETrackType.AUDIO):
                raise InvalidFormat(f'Cannot store {track.track_type} track in a GDI image')
            audio = track.track_type is CUETrackType.AUDIO
            suffix = 'raw' if audio else 'bin'
            binary = target.with_name(f'{target.stem} (Track {number:02}).{suffix}')
            if '"' in binary.name or binary.name.splitlines() != [binary.name]:
                raise InvalidFormat('Output filename cannot be quoted in a GDI sheet')
            offset = track.stored_pregap * track.sector_size
            lines.append(f'{number} {lba} {0 if audio else 4} {track.sector_size} "{binary.name}" {offset}')
            with open_output(binary) as output:
                copy_file_data(track_stream(track), output)
            cleanup.callback(binary.unlink)
            end = lba + track.size // track.sector_size
        # The sheet is published last, so that it only appears once every track file is in place.
        with open_output(target) as sheet:
            sheet.write(('\n'.join(lines) + '\n').encode())
        cleanup.pop_all()


def _write_cue(
    tracks: tuple[CUETrack, ...], lbas: tuple[int, ...], target: Path, *, gd_rom: bool,
    cd_graphics: bool = False, session_starts: tuple[int, ...] = (),
) -> None:
    '''Write the tracks as a CUE sheet with one BIN file per track.

       The control field of each track, or the one recorded in its subchannel data, is written as FLAGS. Q subchannel
       frames recorded in the subchannel data of the tracks that differ from those implied by the TOC are written to an
       SBI file with the name of the CUE sheet, as described for frit.core.rom.optical.subchannel.'''
    lines: list[str] = []
    replacements: dict[int, bytes] = {}
    flag_bits = (('DCP', CONTROL_DCP), ('4CH', CONTROL_4CH), ('PRE', CONTROL_PRE))
    end = 0
    sessions = dict(zip(session_starts, range(1, len(session_starts) + 1))) if not gd_rom and len(session_starts) > 1 else {}
    _check_new(target)
    with ExitStack() as cleanup:
        for track, lba in zip(tracks, lbas, strict=True):
            suffix = '' if len(tracks) == 1 else f' (Track {track.number:02})'
            binary = target.with_name(f'{target.stem}{suffix}.bin')
            if '"' in binary.name or binary.name.splitlines() != [binary.name]:
                raise InvalidFormat('Output filename cannot be quoted in a CUE sheet')
            stored = track.stored_pregap
            gap = lba - end - stored
            if gd_rom and lba >= HIGH_DENSITY_LBA and (not lines or end <= HIGH_DENSITY_LBA):
                lines.append('REM HIGH-DENSITY AREA')
                gap = lba - HIGH_DENSITY_LBA - stored
            if gap < 0 or track.size % track.sector_size:
                raise InvalidFormat('Track layout cannot be represented in a CUE sheet')
            if track.number in sessions:
                lines.append(f'REM SESSION {sessions[track.number]:02}')
            packed = track.packed_data if cd_graphics and track.track_type is CUETrackType.AUDIO else None
            kind = CUETrackType.CDG if packed is not None else track.track_type
            lines.extend((f'FILE "{binary.name}" BINARY', f'  TRACK {track.number:02} {kind}'))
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
                lines.append('    INDEX 00 00:00:00')
            lines.append(f'    INDEX 01 {_msf(stored)}')
            lines.extend(f'    INDEX {index:02} {_msf(stored + offset)}' for index, offset in enumerate(track.indexes, 2))
            with open_output(binary) as output:
                copy_file_data(track_stream(track) if packed is None else packed, output)
            cleanup.callback(binary.unlink)
            if track.postgap:
                lines.append(f'    POSTGAP {_msf(track.postgap)}')
            end = lba + track.size // track.sector_size + track.postgap
        if replacements:
            sbi = target.with_name(f'{target.stem}.sbi')
            with open_output(sbi) as output:
                output.write(sbi_data(replacements))
            cleanup.callback(sbi.unlink)
        # The sheet is published last, so that it only appears once every other file is in place.
        with open_output(target) as sheet:
            sheet.write(('\n'.join(lines) + '\n').encode())
        cleanup.pop_all()


def optical_converter(destination: str, platform_id: str, *sources: str, plugin_id: str = '') -> ROMConverter:
    '''Register other disc encodings belonging to the same platform as input formats.'''
    convert = partial(_convert, destination=destination, plugin_id=plugin_id)
    return ROMConverter({f'{platform_id}-{source}': convert for source in sources})
