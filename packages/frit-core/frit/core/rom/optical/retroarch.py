# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Ports of the disc identification of RetroArch's database scanner, shared by formats of several platforms.

   These replicate detect_system(), intfstream_get_serial(), and the detect_*_game() functions they use in RetroArch
   (tasks/task_database_cue.c), which read the serial number from the start of a file or data track as it is stored,
   and the selection of the data track RetroArch reads from BIN/CUE images by cue_find_track_internal() and from GDI
   images by gdi_find_track_internal() in the same file, and from CHD images by chdstream_find_special_track()
   (libretro-common/streams/chd_stream.c).'''

import re

from typing import TYPE_CHECKING, Final, Self
lazy import zlib

from ..hash import DeferredHash
from ...types.file import ROFileBase
lazy from .base import ConcatenatedROMPart, OpticalROM, libretro_disc_suffix
lazy from .chd.cd import CHDCD, stored_tracks
lazy from .chd.file import CHDError, CHDLogicalFile, CHDMissingParentError
lazy from .cue import CUETrack, CUETrackType
lazy from ..base import ROMFile
lazy from ..systems import dreamcast, gamecube, megacd, playstation, saturn
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from .base import DiscSource
    from .chd.file import CHDFile
    from ..base import ROM, ROMPart
    from ...types.file import ROBinary

#: The largest amount of data any of the detectors reads, which is what detect_ps2_game() reads.
SCAN_SIZE: Final = 600_000

#: RetroArch's MAGIC_NUMBERS table, in order: system name, magic number, and offset. RetroArch compares only the
#: bytes before the first NUL byte of each magic number, so the trailing NUL byte of the CD-i magic number is omitted.
MAGIC_NUMBERS: Final = (
    ('Nintendo - GameCube', b'\xc2\x33\x9f\x3d', 0x1c),
    ('Nintendo - GameCube', b'\xc2\x33\x9f\x3d', 0x74),
    ('Nintendo - Wii', b'\x5d\x1c\x9e\xa3', 0x18),
    ('Nintendo - Wii', b'\x5d\x1c\x9e\xa3', 0x218),
    ('Nintendo - Wii', b'\x5d\x1c\x9e\xa3', 0x70),
    ('Sega - Dreamcast', b'SEGA SEGAKATANA', 0x10),
    ('Sega - Mega-CD - Sega CD', b'SEGADISCSYSTEM', 0x10),
    ('Sega - Saturn', b'SEGA SEGASATURN', 0x10),
    ('Sony - PlayStation', b'Sony Computer ', 0x24f8),
    ('Sony - PlayStation 2', b'PLAYSTATION', 0x9320),
    ('Sony - PlayStation 2', b'PLAYSTATION', 0x8008),
    ('Sony - PlayStation 2', b'           ', 0x8008),
    ('Sony - PlayStation Portable', b'PSP GAME', 0x8008),
    ('Philips - CD-i', b'\xff' * 10, 0x1),
)

_PS2_SCAN_SIZE: Final = 600_000
_PS2_SERIAL: Final = re.compile(
    rb'(?:SLPM|SLES|SCES|SLUS|SLPS|SCED|SCUS|SCPS|SCAJ|SLKA|SCKA|SLAJ|TCPS|KOEI|PBPX|PCPX|PAPX|SCCS|ALCH|TCES|CPCS|SLED|'
    rb'TLES|GUST|CF00|SCPN|SCPM|PSXC|SLPN|ULKS|LDTL|PKP2|WLFD|CZP2|HAKU|SRPM|MTP2|NMP2|ARZE|VUGJ|ARP2|ROSE)_',
)
_PSP_SCAN_SIZE: Final = 300_000
_PSP_SERIAL: Final = re.compile(
    rb'(?:ULES|ULUS|ULJS|ULEM|ULUM|ULJM|UCES|UCUS|UCJS|UCAS|UCKS|ULKS|ULAS|'
    rb'NPEH|NPUH|NPJH|NPHH|NPEG|NPUG|NPJG|NPHG|NPEZ|NPUZ|NPJZ)-',
)
# The size of the blocks that RetroArch scans for serial numbers, from SERIAL_WINDOW_READ.
_SCAN_WINDOW: Final = 3072
_C_SPACE: Final = b' \t\n\v\f\r'


def detect_system(data: bytes) -> str | None:
    '''The system detect_system() detects for a file or data track starting with `data`, or None if it detects none.'''
    for system, magic, offset in MAGIC_NUMBERS:
        if data[offset:offset + len(magic)] == magic:
            return system
    return None


def ps2_serial(data: bytes) -> str | None:
    '''The serial number detect_ps2_game() finds in a file or data track starting with `data`, without any disc suffix.

       The first 600000 bytes, with the last of them replaced by a NUL byte, are scanned for the first string starting
       with a known serial number prefix, such as `SLUS_`. The 12 bytes from it are read as a C string, the underscore
       is replaced by a hyphen, the period in the forms `SLUS_123.45` and `SLPS_02.261` is removed, the string is cut
       to 10 characters, control characters 0x12 in the last two digits are replaced by `3`, and whitespace is removed.
       Bytes past the end of `data` are read as NUL bytes.'''
    disc = bytearray(data[:_PS2_SCAN_SIZE].ljust(_PS2_SCAN_SIZE, b'\0'))
    disc[-1] = 0
    # RetroArch only tries positions before the last 12 bytes, so the 5-byte prefix ends at most 4 bytes after them.
    match = _PS2_SERIAL.search(disc, 0, _PS2_SCAN_SIZE - 12 + 4)

    if match is None:
        return None

    raw = bytearray(disc[match.start():match.start() + 12].split(b'\0', 1)[0].ljust(13, b'\0'))
    raw[4] = 0x2d

    if raw[8] == 0x2e:
        raw[8:11] = bytes(raw[9:11]) + b'\0'
    elif raw[7] == 0x2e:
        raw[7:11] = bytes(raw[8:11]) + b'\0'
    else:
        raw[10] = 0

    for index in (8, 9):
        if raw[index] == 0x12:
            raw[index] = 0x33

    return bytes(c for c in raw.split(b'\0', 1)[0] if c not in _C_SPACE).decode('latin-1')


def psp_serial(data: bytes) -> str | None:
    '''The serial number detect_psp_game() finds in a file or data track starting with `data`, without any disc suffix.

       The first 300000 bytes are scanned for the first string starting with a known serial number prefix, such as
       `ULUS-`, that is followed by at least 5 more bytes, and the 10 bytes from it are read as a C string.'''
    data = data[:_PSP_SCAN_SIZE]
    match = _PSP_SERIAL.search(data, 0, max(0, len(data) - 5))

    if match is None:
        return None

    return data[match.start():match.start() + 10].split(b'\0', 1)[0].decode('latin-1')


def wii_serial(data: bytes) -> str | None:
    '''The serial number detect_wii_game() reads from a file starting with `data`, without any disc suffix.

       This is the 6-byte disc ID at the start of the file, or at offset 0x200 of WBFS files and 0x58 of RVZ and WIA
       files, read as a C string. None is returned if it starts with a NUL byte or a space.'''
    offset = 0x200 if data[:4] == b'WBFS' else 0x58 if data[:3] in {b'RVZ', b'WIA'} else 0
    game_id = data[offset:offset + 6].split(b'\0', 1)[0]

    if not game_id or game_id[0] == 0x20:
        return None

    return game_id.decode('latin-1')


def serial(data: bytes, name: str, *, scannable: int | None = None) -> str | None:
    '''The serial number intfstream_get_serial() reads from a file or data track starting with `data`.

       `name` is the name of the file it is read from, which gives the disc suffix described for
       frit.core.rom.optical.base.libretro_disc_suffix(). None is returned if RetroArch detects no system or no serial
       number, which it does not for CD-i discs. If `scannable` is given, only as many bytes of `data` are scanned for the
       serial numbers of PlayStation, PlayStation 2, and PlayStation Portable discs, which have no fixed position.'''
    match detect_system(data):
        case 'Nintendo - GameCube':
            return gamecube.libretro_serial(data[:4].decode('latin-1'), name)
        case 'Nintendo - Wii':
            found = wii_serial(data)
        case 'Sega - Dreamcast':
            return dreamcast.libretro_serial(data, name)
        case 'Sega - Mega-CD - Sega CD':
            return megacd.libretro_serial(data, name)
        case 'Sega - Saturn':
            return saturn.libretro_serial(data, name)
        case 'Sony - PlayStation':
            found = playstation.libretro_serial(data[:scannable])
        case 'Sony - PlayStation 2':
            found = ps2_serial(data[:scannable])
        case 'Sony - PlayStation Portable':
            found = psp_serial(data[:scannable])
        case _:
            found = None

    return None if found is None else found + libretro_disc_suffix(name)


def is_iso_name(name: str) -> bool:
    '''Return whether RetroArch's database scanner reads the serial number of a disc image without a descriptor named `name`.

       It identifies those that do not have the `.iso` extension by the CRC32 of the file.'''
    return name.lower().endswith('.iso')


class LibRetroBareImage(
    DeferredHash,
    name='Disc serial number of ISO images, or CRC32 of the file',
):
    '''Deferred hash for the libretro playlist ID of a disc image consisting of a single file with no descriptor.

       RetroArch's database scanner reads the serial number of files with the `.iso` extension as described for
       serial(), from the start of the file as it is stored, recording the ID as `<serial>|serial`, and records no ID
       for those it finds no serial number in, so the value is then `Not Supported`. It does not read files with other
       extensions, such as `.bin`, `.gcm`, and `.img`, as disc images, and identifies them by the CRC32 of the file,
       recorded as `<CRC32>|crc` with the CRC32 written as 8 uppercase hexadecimal digits.

       The Wii U and Xbox discs RetroArch also looks for in ISO images that have no other serial number are not
       considered, as FRIT has separate formats for those discs.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, OpticalROM):
            raise TypeError('LibRetroBareImage can only hash optical-media ROMs')

        data = rom['raw']
        name = rom._libretro_source

        with preserve_stream_position(data):
            data.seek(0)

            if is_iso_name(name):
                found = serial(data.read(SCAN_SIZE), name)
                self.__value = 'Not Supported' if found is None else f'{found}|serial'
                return

            crc = 0
            while block := data.read(0x10_0000):
                crc = zlib.crc32(block, crc)

        self.__value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value


#: The sync pattern starting every raw CD sector, by which RetroArch recognizes the data of CD-i discs in AUDIO tracks.
_CD_SYNC: Final = b'\0' + b'\xff' * 10 + b'\0'
#: The longest token task_database_cue_get_token() returns, longer ones being split.
_MAX_TOKEN_LEN: Final = 255
#: The most data intfstream_file_get_serial_fd() reads from a data track that is not a whole file.
_SERIAL_PROBE_SPAN: Final = 600 * 1024


class _CUETokens:
    '''The tokens task_database_cue_get_token() reads from a CUE sheet.

       RetroArch reads every token into the same buffer, and ends it with a NUL byte. If the sheet ends in a token, as
       it does without a final line break, the token is reported as missing, but it has already been written over the
       start of the previous ones without a NUL byte. RetroArch does not check for that within a line, so that
       `00:00:00` following `MODE1/2352` is read as `00:00:0052`. Parts of the buffer that were never written are
       undefined in RetroArch, and are taken as NUL bytes.

       Instances MUST NOT be used from several threads at once.'''
    __slots__ = ('__buffer', '__position', '__sheet')

    def __init__(self: Self, sheet: bytes) -> None:
        self.__sheet = sheet
        self.__position = 0
        self.__buffer = bytearray(_MAX_TOKEN_LEN)

    def read(self: Self) -> bool:
        '''Read the next token into `token`, and return whether there was a complete one.'''
        length = 0
        quoted = False

        while self.__position < len(self.__sheet):
            byte = self.__sheet[self.__position]
            self.__position += 1

            if byte in b' \t\r\n' and not (quoted and length):
                if not length:
                    continue
                break

            if byte == 0x22:
                if length:
                    break
                quoted = True
                continue

            self.__buffer[length] = byte
            length += 1
            if length == _MAX_TOKEN_LEN - 1:
                break
        else:
            return False

        self.__buffer[length] = 0
        return True

    @property
    def token(self: Self) -> bytes:
        '''The contents of the buffer.'''
        return bytes(self.__buffer.split(b'\0', 1)[0])

    def next(self: Self) -> bytes:
        '''The contents of the buffer after reading the next token, whether or not there was a complete one.'''
        self.read()
        return self.token


def _size(file: ROBinary) -> int:
    with preserve_stream_position(file):
        return file.seek(0, 2)


def _index_offset(value: bytes) -> int | None:
    '''The byte offset of a CUE INDEX time, or None if RetroArch rejects it.

       Each field is read with strtol(), which skips leading whitespace, and reads an empty field as 0 but rejects a
       sign without digits. Anything may follow a space or tab after the last field.'''
    match = re.fullmatch(rb'((?:\s*[+-]?\d+)?):((?:\s*[+-]?\d+)?):((?:\s*[+-]?\d+)?)(?:[ \t].*)?', value, re.DOTALL)
    if match is None:
        return None
    minutes, seconds, frames = (int(field or b'0') for field in match.groups())
    return ((minutes * 60 + seconds) * 75 + frames) * 2352


def cue_track(sheet: bytes, files: Mapping[str, ROBinary], *, first: bool) -> tuple[str, int, int] | None:
    '''The data track span cue_find_track_internal() selects from a CUE sheet, as the file name, offset, and size.

       `files` maps the file names used in the sheet to their data; files missing from it are treated as missing. The
       names are decoded as frit.core.rom.optical.base.load_cue() decodes them: as UTF-8, or as Latin-1 if the sheet is
       not valid UTF-8.
       The sheet is read as described for _CUETokens.
       Every INDEX is converted to a byte offset as if sectors held 2352 bytes, and a data track spans from its first
       INDEX to the next INDEX of another track or the end of its file. A first AUDIO track starting with the sync
       pattern of a raw sector counts as a data track, as CD-i discs store their data in such tracks. If `first`, the
       first data track with a span is selected, as for reading the serial number, and otherwise the one with the
       largest span, the earliest of equally large ones, as for computing the CRC32. If there is no data track, the
       span of the first track of the second session is selected when computing the CRC32. None is returned if no
       span is selected, or if the sheet has a malformed INDEX. The offset is negative if the first INDEX is, in which
       case RetroArch fails to read the span.'''
    try:
        sheet.decode('utf-8')
        encoding = 'utf-8'
    except UnicodeDecodeError:
        encoding = 'latin-1'

    tokens = _CUETokens(sheet)
    largest = 0
    selected: tuple[str, int, int] | None = None
    last_file = ''
    file_size = last_index = cand_index = cand_track = -1
    track = 0
    session = 1
    is_data = has_data = session2_seen = after_rem = False
    fb_track = 0
    fb_start = fb_end = -1
    fb_in_file = False
    fb_file = ''

    def update() -> bool:
        nonlocal cand_index, largest, selected
        if cand_index == -1:
            return False
        updated = last_index >= cand_index and last_index - cand_index > largest
        if updated:
            largest = last_index - cand_index
            selected = (last_file, cand_index, largest)
        cand_index = -1
        return updated

    while tokens.read():
        keyword = tokens.token.upper()
        rem, after_rem = after_rem, keyword == b'REM'

        if rem and keyword == b'SESSION':
            value = tokens.next()
            session = int(m[0]) if (m := re.match(rb'\s*[+-]?\d+', value)) else 0
        elif keyword == b'FILE':
            if file_size != -1:
                last_index = file_size
            if fb_in_file:
                if fb_end == -1:
                    fb_end = last_index
                fb_in_file = False
            if update() and first:
                return selected
            # Tokens that are too long may be split within a character.
            last_file = tokens.next().decode(encoding, 'surrogateescape')
            data = files.get(last_file)
            file_size = -1 if data is None else _size(data)
            tokens.next()
        elif keyword == b'TRACK':
            tokens.next()
            is_data = tokens.next().upper() != b'AUDIO'
            track += 1
            if not is_data and track == 1 and (data := files.get(last_file)) is not None:
                with preserve_stream_position(data):
                    data.seek(0)
                    is_data = data.read(len(_CD_SYNC)) == _CD_SYNC
            if is_data:
                has_data = True
            elif session >= 2 and not session2_seen and not has_data and not first:
                fb_track = track
            if session >= 2:
                session2_seen = True
        elif keyword == b'INDEX':
            tokens.next()
            offset = _index_offset(tokens.next())
            if offset is None:
                return None
            last_index = offset
            if fb_track:
                if track == fb_track:
                    if fb_start == -1 and not has_data:
                        fb_start = last_index
                        fb_in_file = True
                        fb_file = last_file
                elif fb_in_file and fb_end == -1:
                    fb_end = last_index
            if cand_track != -1 and track != cand_track and update() and first:
                return selected
            if is_data and cand_index == -1:
                cand_index = last_index
                cand_track = track

    if file_size != -1:
        last_index = file_size
    update()

    if fb_in_file and fb_end == -1:
        fb_end = last_index

    if selected is None and not has_data and fb_start != -1 and fb_end > fb_start:
        return (fb_file, fb_start, fb_end - fb_start)

    return selected


class _Zeros(ROFileBase):
    '''A stream of zero bytes.

       Instances MUST NOT be used from several threads at once.'''
    __slots__ = ('__position', '__size')

    def __init__(self: Self, size: int) -> None:
        self.__size = size
        self.__position = 0

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.__size - self.__position)
        count = remaining if size < 0 else min(size, remaining)
        self.__position += count
        return bytes(count)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                new = offset
            case 1:
                new = self.__position + offset
            case 2:
                new = self.__size + offset
            case _:
                raise ValueError('Invalid seek origin')

        if new < 0:
            raise ValueError('Negative seek position')

        self.__position = new
        return new

    def tell(self: Self) -> int:
        return self.__position

    def close(self: Self) -> None:
        pass

    @property
    def closed(self: Self) -> bool:
        return False

    @property
    def name(self: Self) -> str:
        return 'Pregap'


def chd_track(tracks: Sequence[CUETrack], *, first: bool, pregaps: Mapping[int, int] = frozendict()) -> CUETrack | None:
    '''The track RetroArch reads from a CHD image holding `tracks`, or None if it reads none.

       `tracks` MUST hold all of the frames stored for each track, including those of a stored pregap, and `pregaps`
       the lengths in sectors of pregaps that are not stored, by track number. RetroArch reads zero bytes for the
       latter ahead of the track, but does not count them when comparing tracks.

       The first track is read if it starts with the sync pattern of a raw sector, as CD-i discs store their data in
       AUDIO tracks. Otherwise, if `first`, the first track that is not an AUDIO track is read for the serial number,
       as by CHDSTREAM_TRACK_FIRST_DATA, and if not, the track that is not an AUDIO track with the most sectors, the
       first of equally large ones, is read for the CRC32, as by CHDSTREAM_TRACK_PRIMARY. A first track with a start that
       cannot be read without the parent of the CHD is not taken to be of a CD-i disc.'''
    if not tracks:
        return None

    if not pregaps.get(tracks[0].number):
        with preserve_stream_position(tracks[0]):
            tracks[0].seek(0)
            try:
                if tracks[0].read(len(_CD_SYNC)) == _CD_SYNC:
                    return tracks[0]
            except CHDMissingParentError:
                pass

    data = [track for track in tracks if track.track_type is not CUETrackType.AUDIO]

    if not data:
        return None

    if first:
        return data[0]

    return max(data, key=lambda track: (track.size // track.sector_size, -track.number))


def _chd_data(chd: CHDFile, tracks: Sequence[CUETrack], *, first: bool) -> tuple[ROMPart, int] | None:
    '''The data RetroArch reads from the track chd_track() selects from a CHD image and its sector size, or None if it selects none.

       chdstream_open() reads the frames stored for the track, which include a pregap with a PGTYPE starting with `V`.
       It takes other pregaps to be stored separately, and presents zero bytes in place of them.

       RetroArch does not open the parent of a CHD image, so the data is presented as described for
       frit.core.rom.optical.chd.file.CHDFile.without_parent().'''
    if chd.header.has_parent:
        chd = chd.without_parent()
        try:
            tracks = CHDCD(chd).tracks
        except CHDError:
            tracks = (CUETrack(CHDLogicalFile(chd), start=0, size=chd.logical_bytes, number=1, track_type=CUETrackType.MODE1_2048),)

    try:
        stored = stored_tracks(chd, tracks)
    except CHDError:
        # DVD-style images describe no tracks, and are read as a single track.
        track = chd_track(tracks, first=first)
        return None if track is None else (track, track.sector_size)

    pregaps = {info.number: info.pregap for info, _ in stored if info.pregap and not info.pregap_stored}
    track = chd_track(tuple(track for _, track in stored), first=first, pregaps=pregaps)

    if track is None:
        return None

    if track.number not in pregaps:
        return track, track.sector_size

    pregap = _Zeros(pregaps[track.number] * track.sector_size)
    return ConcatenatedROMPart((pregap, track), name=track.name), track.sector_size


def chd_serial(chd: CHDFile, tracks: Sequence[CUETrack], *, suffix_name: str = '') -> str | None:
    '''The serial number RetroArch reads from a CHD image holding `tracks`, as described for disc_serial().

       RetroArch takes data it cannot read to not match any magic number, and stops scanning for a serial number at the
       first block it cannot read all of. This only happens for data in the parent of a CHD image.'''
    selected = _chd_data(chd, tracks, first=True)

    if selected is None:
        return None

    track, sector_size = selected

    with preserve_stream_position(track):
        track.seek(0)
        try:
            return serial(track.read(SCAN_SIZE), suffix_name)
        except CHDMissingParentError:
            pass

        # Hunks hold whole sectors, so each sector can either be read completely or not at all.
        data = bytearray()
        scannable = None
        while len(data) < SCAN_SIZE:
            track.seek(len(data))
            try:
                sector = track.read(sector_size)
            except CHDMissingParentError:
                if scannable is None:
                    scannable = len(data) // _SCAN_WINDOW * _SCAN_WINDOW
                sector = bytes(min(sector_size, track.size - len(data)))
            if not sector:
                break
            data += sector

    return serial(bytes(data[:SCAN_SIZE]), suffix_name, scannable=scannable)


def chd_crc_data(chd: CHDFile, tracks: Sequence[CUETrack]) -> ROMPart | None:
    '''The data RetroArch computes the CRC32 of for a CHD image holding `tracks`, as described for disc_crc_data().

       Reading it raises CHDMissingParentError if part of it is in the parent of the CHD image.'''
    selected = _chd_data(chd, tracks, first=False)
    return None if selected is None else selected[0]


def _cue_files(source: DiscSource) -> frozendict[str, ROBinary]:
    '''The files of a BIN/CUE image as stored. RetroArch does not decode any of them, such as CBN images.'''
    return source.files | source.stored_files


def _compressed_serial(track: CUETrack, suffix_name: str) -> str | None:
    '''The serial number RetroArch reads from an image that holds `track` in a format it supports, as described for disc_serial().'''
    with preserve_stream_position(track):
        track.seek(0)
        data = track.read(SCAN_SIZE)

    found = serial(data, suffix_name)

    if found is not None or track.sector_size != 2048:
        return found

    # The error detection and correction data is left out, as RetroArch only looks for text.
    mode2 = track.track_type is CUETrackType.MODE2_2048
    prefix = _CD_SYNC + bytes((0, 0, 0, 2 if mode2 else 1)) + bytes(8 if mode2 else 0)
    framed = b''.join((prefix + data[start:start + 2048]).ljust(2352, b'\0') for start in range(0, len(data), 2048))
    return serial(framed[:SCAN_SIZE], suffix_name)


def disc_serial(source: DiscSource, name: str, *, suffix_name: str = '') -> str | None:
    '''The serial number RetroArch reads from the BIN/CUE, CHD, or GDI image `source` loaded from the file `name`.

       The serial number is read as described for serial(), with the disc suffix given by `suffix_name`, which is none
       by default, from the span cue_track() selects for BIN/CUE images, the track chd_track() selects for CHD images,
       with its pregap, and the whole file of the first track that is not an AUDIO track for GDI images. RetroArch does
       not read compressed images such as ISZ files, so the serial number is what it would read from an image it supports
       of the same disc. This is the data as stored, or if it finds none there, the same data in full 2352-byte sectors,
       which are the only ones it finds the serial number of PlayStation, Mega CD, Saturn, and Dreamcast discs in.

       None is returned for other images. Use LibRetroBareImage for images without a descriptor.

       As intfstream_file_get_serial_fd() does, None is also returned if the part of a BIN/CUE span that is searched
       starts after the beginning of its file and extends past the end of it.'''
    suffix = name.lower().rpartition('.')[2]

    if source.chd is not None:
        return chd_serial(source.chd, source.tracks, suffix_name=suffix_name)

    if source.compressed:
        return _compressed_serial(source.tracks[0], suffix_name)

    if suffix == 'cue':
        files = _cue_files(source)
        span = cue_track(_read_all(source.raw), files, first=True)
        if span is None or span[1] < 0 or (file := files.get(span[0])) is None:
            return None
        data: ROBinary = file
        offset, size = span[1], min(span[2], _SERIAL_PROBE_SPAN)
        if offset and offset + size > _size(file):
            return None
    elif suffix == 'gdi':
        # The offset of the track in its file is ignored.
        first = next((track for track in source.tracks if track.track_type is not CUETrackType.AUDIO), None)
        if first is None:
            return None
        data, offset, size = source.files[first.file_name], 0, SCAN_SIZE
    else:
        return None

    with preserve_stream_position(data):
        data.seek(offset)
        return serial(data.read(min(size, SCAN_SIZE)), suffix_name)


def disc_crc_data(source: DiscSource, name: str) -> ROMPart | None:
    '''The data RetroArch computes the CRC32 of for the BIN/CUE, CHD, or GDI image `source` loaded from the file `name`.

       This is the span cue_track() selects for BIN/CUE images, the track chd_track() selects for CHD images, with its
       pregap, and the file gdi_find_track_internal() selects for GDI images, which is the largest file holding a track
       that is not an AUDIO track, the first of equally large ones. For compressed images, as described for
       disc_serial(), it is their only track as stored. None is returned for other images, which RetroArch identifies only by
       serial number or by the CRC32 of the whole file, and if no data is selected.

       A BIN/CUE span that extends past the end of its file is read as the whole file if it starts at the beginning, as
       by task_database_crc_open(). RetroArch fails to read any other such span, so None is returned.'''
    if source.chd is not None:
        return chd_crc_data(source.chd, source.tracks)

    if source.compressed:
        return source.tracks[0]

    suffix = name.lower().rpartition('.')[2]

    if suffix == 'gdi':
        names = [track.file_name for track in source.tracks if track.track_type is not CUETrackType.AUDIO]
        if not names:
            return None
        largest = max(names, key=lambda file_name: _size(source.files[file_name]))
        return ROMFile(file=source.files[largest], name=largest)

    if suffix != 'cue':
        return None

    files = _cue_files(source)
    span = cue_track(_read_all(source.raw), files, first=False)

    if span is None or span[1] < 0 or (file := files.get(span[0])) is None:
        return None

    file_name, offset, size = span
    available = _size(file) - offset

    if offset and size > available:
        return None

    return ROMFile(file=file, start=offset, size=min(size, available), name=file_name)


def _read_all(part: ROBinary) -> bytes:
    with preserve_stream_position(part):
        part.seek(0)
        return part.read()
