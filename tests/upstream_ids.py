# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Expected RetroAchievements and libretro IDs, computed as rcheevos and RetroArch compute them, shared between test modules.

   The rules followed are those of the current master branches of rcheevos (src/hash/rc_hash.c and
   src/hash/rc_hash_rom.c) and RetroArch (tasks/task_database.c).'''

import hashlib
import re
import zlib

from types import MappingProxyType
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from frit.core.rom.base import ROM

#: The first 12 bytes of a raw CD sector, which RetroArch takes as the magic number of a CD-i data track in track 1.
_CDI_MAGIC: Final = b'\0' + b'\xff' * 10 + b'\0'
_RAW_SECTOR: Final = 2352
_CUE_TOKEN: Final = re.compile(r'"([^"]*)"|(\S+)')


def md5(data: bytes) -> str:
    '''The MD5 of `data` as rcheevos records it, as 32 lowercase hexadecimal digits.'''
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def libretro_crc(data: bytes) -> str:
    '''The libretro ID RetroArch's database scanner records for a file holding `data` that it identifies by CRC32.

       This is how RetroArch identifies every file other than disc images and archives that it reads specially: the
       CRC32 of the whole file as it is stored, written as `%08lX|crc`.'''
    return f'{zlib.crc32(data):08X}|crc'


def check_ids(rom: ROM, data: bytes, *, ra_data: bytes | None = None) -> None:
    '''Check the IDs of `rom`, read from a file holding `data`, against those of rcheevos and RetroArch.

       The libretro ID MUST be the CRC32 of the whole file. If `ra_data` is given, the RetroAchievements hash MUST be
       its MD5, as rcheevos hashes the whole file, or the part left after removing a header it ignores.'''
    if ra_data is not None:
        assert rom.hashes['retroachievements_hash'] == md5(ra_data)
    assert rom.hashes['libretro_crc'] == libretro_crc(data)


def _cue_tokens(text: str) -> Iterator[str]:
    '''The tokens of a CUE sheet as task_database_cue_get_token() leaves them in the buffer they are all read into.

       A token that the sheet ends in is not terminated, so what is left of earlier tokens in the buffer follows it.'''
    buffer = ''
    for match in _CUE_TOKEN.finditer(text):
        token = match[1] if match[1] is not None else match[2]
        if match[1] is None and match.end() == len(text):
            yield (token + buffer[len(token):]).partition('\0')[0]
            return
        buffer = token + '\0' + buffer[len(token) + 1:]
        yield token


def retroarch_cue_crc(cue: Path) -> str | None:
    '''The libretro ID RetroArch records for a BIN/CUE image without a serial number that it detects, or None if it has none.

       This follows cue_find_track_internal() in tasks/task_database_cue.c as task_database_crc_open() calls it: the
       data track spanning the most bytes is selected, counting from its first INDEX to the next INDEX of another
       track or the end of its file, with every INDEX converted to a byte offset as if sectors held 2352 bytes. A first
       AUDIO track starting with the sync pattern of a raw sector counts as a CD-i data track. The ID is the CRC32 of
       the selected span of its file. There is none if an INDEX has an invalid time, which it can also have if
       the sheet does not end in a line break, as described for _cue_tokens(), or if the span extends past the end of its
       file, unless it starts at the beginning of the file, which is then read whole. The fallback to the first track of a
       second session is not followed.'''
    tokens = _cue_tokens(cue.read_text())
    largest = 0
    best: tuple[Path, int, int] | None = None
    cand_index = cand_track = last_index = file_size = -1
    last_file: Path | None = None
    track = 0
    is_data = False

    def update() -> None:
        nonlocal cand_index, largest, best
        if cand_index != -1:
            assert last_file is not None
            if last_index >= cand_index and last_index - cand_index > largest:
                largest = last_index - cand_index
                best = (last_file, cand_index, largest)
            cand_index = -1

    for token in tokens:
        match token.upper():
            case 'FILE':
                if file_size != -1:
                    last_index = file_size
                update()
                last_file = cue.parent / next(tokens)
                file_size = last_file.stat().st_size if last_file.exists() else -1
                next(tokens)
            case 'TRACK':
                next(tokens)
                is_data = next(tokens).upper() != 'AUDIO'
                track += 1
                if not is_data and track == 1 and last_file is not None and last_file.exists():
                    with last_file.open('rb') as stream:
                        is_data = stream.read(len(_CDI_MAGIC)) == _CDI_MAGIC
            case 'INDEX':
                next(tokens)
                time = re.fullmatch(r'(\d+):(\d+):(\d+)(?:[ \t].*)?', next(tokens))
                if time is None:
                    return None
                minutes, seconds, frames = map(int, time.groups())
                last_index = ((minutes * 60 + seconds) * 75 + frames) * _RAW_SECTOR
                if cand_track != -1 and track != cand_track:
                    update()
                if is_data and cand_index == -1:
                    cand_index = last_index
                    cand_track = track

    if file_size != -1:
        last_index = file_size
    update()

    if best is None:
        return None
    path, offset, size = best
    if offset and offset + size > path.stat().st_size:
        return None
    with path.open('rb') as stream:
        stream.seek(offset)
        return libretro_crc(stream.read(size))


def retroarch_chd_crc(tracks: Sequence[tuple[str, bytes]], pregaps: Mapping[int, int] = MappingProxyType({})) -> str | None:
    '''The libretro ID RetroArch records for a CHD image without a serial number that it detects, or None if it has none.

       `tracks` holds the CHD track type and the sector data stored for each track, including a pregap with a PGTYPE
       starting with `V`, which is part of the frames of the track. `pregaps` maps the numbers of tracks with any other
       pregap to its length in sectors, for which the CHD stream reads zero bytes ahead of the track. This follows
       task_database_crc_open() in tasks/task_database_cue.c and chdstream_find_special_track() and chdstream_open() in
       libretro-common/streams/chd_stream.c: a first track starting with the sync pattern of a raw sector is selected
       for CD-i discs, and otherwise the first DVD track, or else the non-AUDIO track with the most frames, the first of
       them if several have as many. The ID is the CRC32 of the sectors of that track, which the CHD stream reads in
       full for raw tracks and as 2048 bytes for cooked mode 1 tracks.'''
    sizes = {'MODE1': 2048, 'MODE1_RAW': _RAW_SECTOR, 'MODE2_RAW': _RAW_SECTOR, 'AUDIO': _RAW_SECTOR}
    streams = [
        bytes(pregaps.get(number, 0) * sizes.get(kind, 0)) + data for number, (kind, data) in enumerate(tracks, 1)
    ]
    if streams and streams[0].startswith(_CDI_MAGIC):
        return libretro_crc(streams[0])
    selected: bytes | None = None
    largest = 0
    for (kind, data), stream in zip(tracks, streams, strict=True):
        if kind == 'DVD':
            return libretro_crc(data)
        if kind != 'AUDIO' and len(data) // sizes[kind] > largest:
            largest = len(data) // sizes[kind]
            selected = stream
    return None if selected is None else libretro_crc(selected)


def retroarch_single_track_id(kind: str, path: Path, data: bytes) -> str | None:
    '''The libretro ID RetroArch records for an image of a disc with one data track holding `data` in 2048-byte sectors.

       `kind` is `iso`, `cue`, `chd` for a DVD-style CHD image, or `chd-cd` for a CD-style one, and `path` is the image.
       No serial number is expected to be found. RetroArch records no ID for ISO images without one, and otherwise
       identifies the image by the CRC32 of the data track it selects.'''
    assert retroarch_serial(data, path.name) is None
    match kind:
        case 'iso':
            return None
        case 'cue':
            return retroarch_cue_crc(path)
        case 'chd':
            return retroarch_chd_crc([('DVD', data)])
        case _:
            return retroarch_chd_crc([('MODE1', data)])


def check_libretro_id(rom: ROM, expected: str | None) -> None:
    '''Check that the libretro ID of `rom` is `expected`, or `Not Supported` if RetroArch records no ID for it.'''
    assert rom.hashes['libretro_crc'] == ('Not Supported' if expected is None else expected)


def check_bare_image_ids(fmt: type[ROM], directory: Path, data: bytes) -> None:
    '''Check the libretro IDs of a disc image without a descriptor that holds `data`, read as `fmt`.

       extension_to_file_type() in tasks/task_database.c selects serial number detection for the `.iso` extension, without
       a fallback, and does not list extensions such as `.img` and `.bin`, so the ID is the CRC32 of the file for them.'''
    path = directory / 'libretro.iso'
    path.write_bytes(data)
    serial = retroarch_serial(data, path.name)
    check_libretro_id(fmt(path), None if serial is None else f'{serial}|serial')
    for suffix in ('.img', '.bin'):
        path = path.with_suffix(suffix)
        path.write_bytes(data)
        check_libretro_id(fmt(path), libretro_crc(data))


#: RetroArch's MAGIC_NUMBERS table in tasks/task_database_cue.c, in order: system name, magic number, and offset.
_MAGIC_NUMBERS: Final = (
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
    ('Philips - CD-i', b'\xff' * 10 + b'\0', 0x1),
)
_PS1_PREFIXES: Final = (
    b'SCUS_', b'SLUS_', b'SLES_', b'SCED_', b'SLPS_', b'SLPM_', b'SCPS_', b'SLED_', b'SIPS_', b'ESPM_', b'SCES_', b'SLKA_', b'SCAJ_',
)
_PS2_PREFIXES: Final = tuple(f'{prefix}_'.encode() for prefix in (
    'SLPM', 'SLES', 'SCES', 'SLUS', 'SLPS', 'SCED', 'SCUS', 'SCPS', 'SCAJ', 'SLKA', 'SCKA', 'SLAJ', 'TCPS', 'KOEI', 'PBPX', 'PCPX',
    'PAPX', 'SCCS', 'ALCH', 'TCES', 'CPCS', 'SLED', 'TLES', 'GUST', 'CF00', 'SCPN', 'SCPM', 'PSXC', 'SLPN', 'ULKS', 'LDTL', 'PKP2',
    'WLFD', 'CZP2', 'HAKU', 'SRPM', 'MTP2', 'NMP2', 'ARZE', 'VUGJ', 'ARP2', 'ROSE',
))
_PSP_PREFIXES: Final = tuple(f'{prefix}-'.encode() for prefix in (
    'ULES', 'ULUS', 'ULJS', 'ULEM', 'ULUM', 'ULJM', 'UCES', 'UCUS', 'UCJS', 'UCAS', 'UCKS', 'ULKS', 'ULAS', 'NPEH', 'NPUH', 'NPJH',
    'NPHH', 'NPEG', 'NPUG', 'NPJG', 'NPHG', 'NPEZ', 'NPUZ', 'NPJZ',
))


def _disc_suffix(filename: str) -> str:
    '''cue_append_multi_disc_suffix(): `-<N - 1>` for a filename naming disc N with `(Disc N)` or a variant of it.'''
    match = re.search(r'\((?:Disc|disc|Disk|disk) (.)', filename)
    if match is None:
        return ''
    letter = match[1]
    number = 'abcdefghi'.index(letter.lower()) + 1 if letter.lower() in 'abcdefghi' else ord(letter) - ord('0')
    return f'-{number - 1}' if number >= 1 else ''


def _c_string(data: bytes, pos: int, size: int) -> bytearray:
    '''The bytes strlcpy() copies from `data` at `pos` into a buffer of `size` bytes, padded with NUL bytes to `size`.'''
    end = data.find(b'\0', pos, pos + size - 1)
    return bytearray(data[pos:end if end != -1 else pos + size - 1].ljust(size, b'\0'))


def _ps1_boots_psx_exe(data: bytes) -> bool:
    if re.search(rb'(?i)cdrom:\\*PSX\.EXE', data):
        return True
    return b'PSX.EXE' in data and b'SYSTEM.CNF' not in data


def _ps1_serial(data: bytes) -> str | None:
    data = data[:60000]
    if _ps1_boots_psx_exe(data):
        return None
    for pos in range(len(data)):
        game_id = _c_string(data, pos, 50)
        game_id[12:] = bytes(len(game_id) - 12)
        if game_id[:1] in (b'S', b'E') and bytes(game_id[:5]) in _PS1_PREFIXES:
            game_id[4:5] = b'-'
            if game_id[8:9] == b'.':
                game_id[8:10] = game_id[9:11]
            elif game_id[7:8] == b'.':
                game_id[7:10] = game_id[8:11]
            return bytes(game_id[:10]).split(b'\0')[0].translate(None, b' \t\r\n\v\f').decode('latin-1')
        if bytes(game_id[:4]) == b'LSP-':
            return bytes(game_id[:10]).split(b'\0')[0].translate(None, b' \t\r\n\v\f').decode('latin-1')
    return None


def _ps2_serial(data: bytes) -> str | None:
    data = data[:600000 - 1]
    for pos in range(len(data) - 11):
        game_id = _c_string(data, pos, 13)
        if bytes(game_id[:5]) in _PS2_PREFIXES:
            game_id[4:5] = b'-'
            if game_id[8:9] == b'.':
                game_id[8:11] = bytes(game_id[9:11]) + b'\0'
            elif game_id[7:8] == b'.':
                game_id[7:11] = bytes(game_id[8:11]) + b'\0'
            else:
                game_id[10:11] = b'\0'
            for index in (8, 9):
                if game_id[index] == 0x12:
                    game_id[index] = ord('3')
            return bytes(game_id).split(b'\0')[0].translate(None, b' \t\r\n\v\f').decode('latin-1')
    return None


def _psp_serial(data: bytes) -> str | None:
    data = data[:300000]
    for pos in range(len(data) - 9):
        if data[pos:pos + 5] in _PSP_PREFIXES:
            return _c_string(data, pos, 11).split(b'\0')[0].decode('latin-1')
    return None


def _wii_serial(data: bytes) -> str | None:
    if data[:4] == b'WBFS':
        data = data[0x200:]
    elif data[:3] in (b'RVZ', b'WIA'):
        data = data[0x58:]
    game_id = data[:6].split(b'\0')[0]
    if not game_id or game_id[:1] == b' ':
        return None
    return game_id.decode('latin-1')


def retroarch_serial(data: bytes, filename: str) -> str | None:
    '''The serial number RetroArch's intfstream_get_serial() reads from the data track or disc image holding `data`.

       `filename` is the name of the file it is read from, which gives the disc suffix. The system is detected as by
       detect_system() from the first entry of MAGIC_NUMBERS that matches, and only the serial numbers of PlayStation,
       PlayStation 2, PlayStation Portable, and Wii discs are read; NotImplementedError is raised for the systems of other
       entries that read a serial number. None is returned if no serial number is found.'''
    for system, magic, offset in _MAGIC_NUMBERS:
        if data[offset:offset + len(magic)] == magic:
            break
    else:
        return None
    match system:
        case 'Sony - PlayStation':
            serial = _ps1_serial(data)
        case 'Sony - PlayStation 2':
            serial = _ps2_serial(data)
        case 'Sony - PlayStation Portable':
            serial = _psp_serial(data)
        case 'Nintendo - Wii':
            serial = _wii_serial(data)
        case 'Philips - CD-i':
            serial = None
        case _:
            raise NotImplementedError(f'Serial numbers of {system} discs are not read')
    return None if serial is None else serial + _disc_suffix(filename)
