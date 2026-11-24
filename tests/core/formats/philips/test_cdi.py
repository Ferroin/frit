# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Philips CD-i disc identification.

   The Disc Label follows chapter III of the CD-i Full Functional Specification (the Green Book) at
   https://www.icdia.co.uk/docs/GRNBK/BY_NUMBER/chap3: it starts at block 16 of track 1, and its File Structure Volume
   Descriptor holds the record type (1 or 2) at byte position 1, the volume structure standard ID `CD-I ` at byte
   positions 2 to 6, the volume structure version 1 at byte position 7, the system identifier `CD-RTOS` padded with
   spaces at byte positions 9 to 40, the volume identifier at byte positions 41 to 72, and the application identifier
   at byte positions 575 to 702. A Terminator record (record type 255) ends the Disc Label. Raw sectors follow
   ECMA-130 section 14 for the sync pattern and Mode 2 header, and the Green Book for the 8-byte subheader of Form 1
   sectors. EDC and ECC bytes are left zeroed, since nothing under test reads them.'''

import struct
import zlib

from typing import TYPE_CHECKING
lazy import hashlib

import pytest

lazy from frit.core.formats.philips import CD_I, CDiCCD, CDiCHD, CDiCUE, CDiDisc, CDiMDS, CDiNRG, CDiTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.rom.optical.chd.builder import build_v5_uncompressed, cht2
lazy from tests.disc_descriptors import check_descriptor_formats

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

BLOCK: Final = 0x800
SYNC: Final = b'\x00' + b'\xff' * 10 + b'\x00'
#: Subheader of Disc Label sectors: file and channel numbers and coding information zero, and the EOR and data bits
#: set in the submode byte, recorded twice.
SUBHEADER: Final = bytes((0, 0, 0x09, 0)) * 2


def disc_label(
    *,
    record_type: int = 1,
    standard_id: bytes = b'CD-I ',
    version: int = 1,
    system_id: bytes = b'CD-RTOS',
    volume_id: bytes = b'EXAMPLE DISC',
    application: bytes = b'/CDI_APP',
) -> bytes:
    '''A File Structure Volume Descriptor record of a Disc Label.'''
    label = bytearray(BLOCK)
    label[0] = record_type
    label[0x01:0x06] = standard_id
    label[0x06] = version
    label[0x08:0x28] = system_id.ljust(32, b' ')
    label[0x28:0x48] = volume_id.ljust(32, b' ')
    label[0x23e:0x2be] = application.ljust(128, b' ')
    return bytes(label)


def user_data(label: bytes | None = None) -> list[bytes]:
    '''The user data of the sectors of track 1: 16 empty blocks, the Disc Label, and its Terminator record.'''
    terminator = bytes((0xff,)) + b'CD-I ' + bytes((1,)) + bytes(BLOCK - 7)
    return [bytes(BLOCK)] * 16 + [disc_label() if label is None else label, terminator]


def raw_track(sectors: list[bytes]) -> bytes:
    '''Raw Mode 2 Form 1 sectors holding the given user data.'''
    raw = b''
    for lba, data in enumerate(sectors):
        minutes, rest = divmod(lba + 150, 75 * 60)
        msf = bytes(int(f'{value:02}', 16) for value in (minutes, *divmod(rest, 75)))
        raw += SYNC + msf + b'\x02' + SUBHEADER + data + bytes(280)
    return raw


def write_cue(tmp_path: Path, track: bytes, mode: str = 'CDI/2352', *, name: str = 'disc') -> Path:
    '''Write a single-track BIN/CUE image.'''
    (tmp_path / f'{name}.bin').write_bytes(track)
    path = tmp_path / f'{name}.cue'
    path.write_text(f'FILE "{name}.bin" BINARY\n  TRACK 01 {mode}\n    INDEX 01 00:00:00\n')
    return path


def write_chd(tmp_path: Path, track: bytes) -> Path:
    '''Write an uncompressed single-track CHD image with raw Mode 2 sectors.'''
    frames = len(track) // 2352
    data = b''.join(track[i:i + 2352].ljust(2448, b'\0') for i in range(0, len(track), 2352)) + bytes(-frames % 4 * 2448)
    chd = bytearray(build_v5_uncompressed(hunk_bytes=len(data), blocks=(1,), data=data, metadata=(cht2(1, 'MODE2_RAW', frames),)))
    struct.pack_into('>I', chd, 0x3c, 2448)
    path = tmp_path / 'disc.chd'
    path.write_bytes(chd)
    return path


def write_toc(tmp_path: Path, track: bytes) -> Path:
    '''Write a single-track cdrdao TOC image of a CD-i disc.'''
    (tmp_path / 'disc.bin').write_bytes(track)
    path = tmp_path / 'disc.toc'
    path.write_text('CD_I\n\nTRACK MODE2_RAW\nDATAFILE "disc.bin"\n')
    return path


def write_nrg(tmp_path: Path, track: bytes) -> Path:
    '''Write a single-track Nero NRG (version 2) image with a raw Mode 2 track (mode 6) in an ETN2 chunk.'''
    def chunk(tag: bytes, data: bytes = b'') -> bytes:
        return tag + struct.pack('>I', len(data)) + data

    metadata = chunk(b'ETN2', struct.pack('>QQIIII', 0, len(track), 6, 0, 0, 0))
    path = tmp_path / 'disc.nrg'
    path.write_bytes(track + metadata + chunk(b'END!') + struct.pack('>4sQ', b'NER5', len(track)))
    return path


WRITERS: Final[dict[str, Callable[[Path, bytes], Path]]] = {
    'cue': write_cue,
    'chd': write_chd,
    'toc': write_toc,
    'nrg': write_nrg,
}


def _format(suffix: str) -> type[CDiDisc]:
    return {'cue': CDiCUE, 'chd': CDiCHD, 'toc': CDiTOC, 'nrg': CDiNRG}[suffix]


@pytest.mark.parametrize('suffix', tuple(WRITERS))
def test_disc(tmp_path: Path, suffix: str) -> None:
    track = raw_track(user_data())
    path = WRITERS[suffix](tmp_path, track)
    fmt = _format(suffix)

    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]

    rom = fmt(path)
    assert rom.META.platform == 'Philips CD-i'
    assert rom.media is OpticalMedia.CD
    assert rom.serial is None
    assert rom.volume_label == 'EXAMPLE DISC'
    assert rom.application == '/CDI_APP'
    assert rom.info['volume_label'] == 'EXAMPLE DISC'
    assert rom.info['application'] == '/CDI_APP'
    assert rom.info['data_track'] == 1
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    assert rom.hashes.components['track01']['md5'] == hashlib.md5(track, usedforsecurity=False).hexdigest()

    # RetroArch has no CD-i serial, so BIN/CUE and CHD images use the CRC32 of the data track, and other images that
    # of the file that was scanned.
    expected = zlib.crc32(track) if suffix in {'cue', 'chd'} else zlib.crc32(path.read_bytes())
    assert rom.hashes['libretro_crc'] == f'{expected:08X}|crc'


@pytest.mark.parametrize('mode', ('MODE2/2352', 'CDI/2352'))
def test_cue_track_types(tmp_path: Path, mode: str) -> None:
    '''Track 1 may be described as a CD-ROM XA (`MODE2`) or CD-i (`CDI`) track.'''
    assert CDiCUE.file_match(write_cue(tmp_path, raw_track(user_data()), mode)) is FormatMatch.FULL_MATCH


def test_cue_cooked(tmp_path: Path) -> None:
    '''Images holding only the 2048 bytes of user data of each sector are identified.'''
    path = write_cue(tmp_path, b''.join(user_data()), 'MODE2/2048')
    assert CDiCUE.file_match(path) is FormatMatch.FULL_MATCH
    assert CDiCUE(path).volume_label == 'EXAMPLE DISC'


def test_coded_character_set_descriptor(tmp_path: Path) -> None:
    '''A Coded Character Set File Structure Volume Descriptor (record type 2) is a valid first record.'''
    path = write_cue(tmp_path, raw_track(user_data(disc_label(record_type=2))))
    assert CDiCUE.file_match(path) is FormatMatch.FULL_MATCH


@pytest.mark.parametrize('label', (
    disc_label(record_type=0xff),
    disc_label(record_type=3),
    disc_label(standard_id=b'CD001'),
    disc_label(version=2),
    disc_label(system_id=b'CD-RTOS CD-BRIDGE'),
    disc_label(system_id=b''),
    bytes(BLOCK),
))
def test_invalid_label(tmp_path: Path, label: bytes) -> None:
    path = write_cue(tmp_path, raw_track(user_data(label)))
    assert CDiCUE.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        CDiCUE(path)


def test_invalid_tracks(tmp_path: Path) -> None:
    # The Disc Label is not checked for at the start of the track.
    assert CDiCUE.file_match(write_cue(tmp_path, raw_track(user_data()[16:]), name='early')) is FormatMatch.BAD_STRUCTURE
    # The Disc Label must be complete.
    assert CDiCUE.file_match(write_cue(tmp_path, raw_track(user_data())[:16 * 2352], name='short')) is FormatMatch.BAD_STRUCTURE
    # The Disc Label is recorded in Mode 2 sectors.
    track = b''.join(user_data())
    assert CDiCUE.file_match(write_cue(tmp_path, track, 'MODE1/2048', name='mode1')) is FormatMatch.BAD_STRUCTURE
    assert CDiCUE.file_match(write_cue(tmp_path, raw_track(user_data()), 'AUDIO', name='audio')) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(ValueError, match='track 1'):
        CDiCUE._identify(())


def test_label_not_in_first_track(tmp_path: Path) -> None:
    '''The Disc Label must be in track 1.'''
    (tmp_path / 'disc.bin').write_bytes(bytes(2352 * 4) + raw_track(user_data()))
    path = tmp_path / 'disc.cue'
    path.write_text('FILE "disc.bin" BINARY\n  TRACK 01 AUDIO\n    INDEX 01 00:00:00\n  TRACK 02 CDI/2352\n    INDEX 01 00:00:04\n')
    assert CDiCUE.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_ccd_mds(tmp_path: Path) -> None:
    '''CloneCD and MDS/MDF images of a disc describe the same disc as its BIN/CUE image.'''
    check_descriptor_formats(write_cue(tmp_path, raw_track(user_data()), 'MODE2/2352'), CDiCUE, CDiCCD, CDiMDS)


@pytest.mark.parametrize(('source', 'target'), (('cue', 'chd'), ('chd', 'cue')))
def test_convert(tmp_path: Path, source: str, target: str) -> None:
    track = raw_track(user_data())
    path = WRITERS[source](tmp_path, track)
    converted = tmp_path / 'out' / f'converted.{target}'
    converted.parent.mkdir()
    destination = _format(target)
    destination.convert(_format(source)(path), converted)

    rom = destination(converted)
    assert rom.volume_label == 'EXAMPLE DISC'
    rom['track01'].seek(0)
    assert rom['track01'].read() == track


def test_compound() -> None:
    assert CD_I.META.file_extensions == frozenset({'.ccd', '.chd', '.cue', '.mds', '.nrg', '.toc'})
