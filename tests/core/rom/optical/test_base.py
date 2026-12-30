# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the optical-media ROM base class and its format metadata.

   Sector sizes are checked against ECMA-130 (CD-ROM, 2352 bytes per raw
   sector) and ECMA-267 (DVD-ROM, 2048 bytes of user data per sector).
   User data offsets follow ECMA-130 section 14 for Mode 1 sectors and the
   CD-ROM XA subheader layout for Mode 2 sectors. The libretro ID cases follow
   `cue_append_multi_disc_suffix()` and `cue_find_disc_number()` in RetroArch's
   `tasks/task_database_cue.c`, and the `|serial` and `%08lX|crc` ID formats
   written by `database_info_list_iterate_found_match()` in
   `tasks/task_database.c`.'''

from dataclasses import replace
from io import BytesIO
from typing import TYPE_CHECKING, cast
lazy import gzip
lazy import hashlib
lazy import os
lazy import zlib

lazy from pathlib import Path

import pytest

from frit.core.rom.hash import LibRetroCRC, RAFullMD5, RAHeaderlessMD5
from frit.core.rom.optical.base import (
    OPTICAL_MEDIA_TYPES,
    CDUserData,
    ConcatenatedROMPart,
    DiscSource,
    LBAUserData,
    LibRetroDescriptorCRC,
    LibRetroSerial,
    OpticalMedia,
    OpticalROM,
    _OpticalROMMeta,
    libretro_disc_suffix,
)
from frit.core.rom.optical.cue import CUETrack, CUETrackType
lazy from frit.core.formats.fallback.disc import GenericCUE
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM, ROMFile, ROMPart, ROMView, ROMViewRole, ViewDerivation
lazy from frit.core.rom.optical.base import canonical_tracks
lazy from frit.core.rom.optical.chd import _native
lazy from frit.core.types.format import FormatMatch
lazy from tests.disc_descriptors import DescriptorTrack, write_ccd, write_companion_cue, write_mds, write_toc
lazy from tests.helpers import LockCheckedStream, assert_stream_lock_held

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.file import FileObjectInfo
    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoDict

_CD: Final = (OpticalMedia.CD,)
_CD_DVD: Final = (OpticalMedia.CD, OpticalMedia.DVD_5)


@pytest.fixture(autouse=True)
def no_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep test-only formats out of the global format registry.

       The registry loads the built-in format plugins when it is first read, so it is read before registration is
       disabled, so that they are not left unregistered for the tests that run after this one in the same process.'''
    len(FORMAT_REGISTRY)
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'register', lambda self, fmt: None)


class _Concrete(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Intermediate base implementing the abstract members needed for instantiation.'''
    __slots__ = ()

    @classmethod
    def _match_format(cls: type[_Concrete], file: Path | FileObjectInfo, *args: object, **kwargs: object) -> FormatMatch:
        return FormatMatch.NO_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        raise NotImplementedError

    @property
    def serial(self: Self) -> str | None:
        return 'TEST-00001'

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({'whole_disc': ()})


_KWARGS: Final = frozendict({
    'name': 'Test Optical',
    'id': 'test-optical',
    'file_extensions': frozenset({'iso'}),
    'platform': 'Test Platform',
    'ra_hash': RAHeaderlessMD5,
    'lr_crc': LibRetroCRC,
})


def _define(media_types: tuple[str, ...]) -> type[OpticalROM]:
    class Defined(_Concrete, meta=_OpticalROMMeta, media_types=media_types, **_KWARGS):
        __slots__ = ()

    return Defined


def test_optical_media_values_are_unique_strings() -> None:
    assert len({str(media) for media in OpticalMedia}) == len(OpticalMedia)
    assert str(OpticalMedia.CD) == 'CD-ROM'


def test_optical_media_types_cover_sector_based_media() -> None:
    assert set(OPTICAL_MEDIA_TYPES) == set(OpticalMedia) - {OpticalMedia.LASERDISC}
    assert all(info.max_size > 0 for info in OPTICAL_MEDIA_TYPES.values())


@pytest.mark.parametrize('media, sector_size', (
    (OpticalMedia.CD, 2352),
    (OpticalMedia.DVD_5, 2048),
    (OpticalMedia.DVD_9, 2048),
    (OpticalMedia.SACD_HYBRID, 2048),
))
def test_sector_sizes(media: OpticalMedia, sector_size: int) -> None:
    assert OPTICAL_MEDIA_TYPES[media].sector_size == sector_size


def test_meta_values() -> None:
    fmt = _define(_CD)

    assert fmt.META.media == _CD
    assert fmt.META.supports_softpatching is False
    assert fmt.META.multi_file is False
    assert fmt.META.platform == 'Test Platform'
    assert fmt.META.info['media'] == _CD
    assert fmt.META.info['name'] == 'Test Optical'


def test_meta_multi_file() -> None:
    class Defined(_Concrete, meta=_OpticalROMMeta, media_types=_CD, multi_file=True, **_KWARGS):
        __slots__ = ()

    assert Defined.META.multi_file is True


def test_base_subclass_without_media_types() -> None:
    class Intermediate(OpticalROM, meta=_OpticalROMMeta, base=True):
        __slots__ = ()

    assert issubclass(Intermediate, OpticalROM)


def test_missing_media_types() -> None:
    with pytest.raises(RuntimeError, match='At least one media type'):
        _define(())


def test_multiple_media_types_without_media_override() -> None:
    with pytest.raises(RuntimeError, match='must override the `media` property'):
        _define(_CD_DVD)


def test_multiple_media_types_with_inherited_media_override() -> None:
    class Detecting(_Concrete, meta=_OpticalROMMeta, base=True):
        __slots__ = ()

        @property
        def media(self: Self) -> OpticalMedia:
            return OpticalMedia.DVD_5

    class Defined(Detecting, meta=_OpticalROMMeta, media_types=_CD_DVD, **_KWARGS):
        __slots__ = ()

    assert Defined(Path('disc.iso')).media == OpticalMedia.DVD_5


def test_instance_media_and_info(monkeypatch: pytest.MonkeyPatch) -> None:
    def base_info(self: ROM) -> InfoDict:
        return {'format': self.META.name}

    monkeypatch.setattr(ROM, 'info', property(base_info))
    rom = _define(_CD)(Path('disc.iso'))

    assert rom.media == OpticalMedia.CD
    assert rom.info == {
        'format': 'Test Optical',
        'serial': 'TEST-00001',
        'tracks': 0,
    }


def _sector(index: int, size: int, offset: int) -> bytes:
    '''A sector with recognizable framing before and after 2048 bytes of user data at the given offset.'''
    user = bytes((index + i) % 251 for i in range(0x800))
    return b'\xee' * offset + user + b'\xdd' * (size - offset - 0x800)


@pytest.mark.parametrize('mode, offset', (
    (CUETrackType.MODE1_2048, 0),
    (CUETrackType.MODE1_2352, 16),
    (CUETrackType.MODE2_2048, 0),
    (CUETrackType.MODE2_2336, 8),
    (CUETrackType.MODE2_2352, 24),
    (CUETrackType.CDI_2336, 8),
    (CUETrackType.CDI_2352, 24),
))
def test_cd_user_data(mode: CUETrackType, offset: int) -> None:
    '''User data is extracted from each sector, and a trailing partial sector is ignored.'''
    raw = b''.join(_sector(index, mode.sector_size, offset) for index in range(3)) + b'\xcc' * 5
    track = CUETrack(BytesIO(raw), start=0, size=len(raw), number=1, track_type=mode)
    view = CDUserData(track)
    expected = b''.join(_sector(index, 0x800, 0) for index in range(3))

    assert view.name == 'Track 01'
    assert CDUserData(track, name='Data').name == 'Data'
    assert view.size == 3 * 0x800
    assert view.read() == expected
    assert view.read() == b''
    assert view.seek(0x7fe) == 0x7fe
    assert view.read(4) == expected[0x7fe:0x802]
    assert view.tell() == 0x802
    assert view.seek(-2, 1) == 0x800
    assert view.seek(-1, 2) == 3 * 0x800 - 1
    assert view.read(10) == expected[-1:]
    assert view.seek(10 * 0x800) == 10 * 0x800
    assert view.read() == b''

    for position, whence in ((-1, 0), (-0x2000, 2), (0, 3)):
        with pytest.raises(ValueError):
            view.seek(position, whence)


@pytest.mark.parametrize('native', (True, False))
def test_cd_user_data_batches_unaligned_reads(native: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    class CountingStream(LockCheckedStream):
        __slots__ = ('reads',)

        def __init__(self: Self, data: bytes) -> None:
            super().__init__(data)
            self.reads: list[int | None] = []

        def read(self: Self, size: int | None = -1, /) -> bytes:
            self.reads.append(size)
            return super().read(size)

    if native:
        pytest.importorskip('frit.native.chd')
    else:
        monkeypatch.setattr(_native, '_load', lambda: None)

    sectors = [bytes((index % 251,)) * 0x800 for index in range(640)]
    raw = b''.join(b'H' * 24 + data + b'P' * 280 for data in sectors)
    source = CountingStream(raw)
    track = CUETrack(source, start=0, size=len(raw), number=1, track_type=CUETrackType.MODE2_2352)
    view = CDUserData(track)
    view.seek(7)
    assert view.read(view.size - 12) == b''.join(sectors)[7:-5]
    assert view.tell() == view.size - 5
    assert len(source.reads) == 4
    assert all(0 < size <= 0x10_0000 for size in source.reads if size is not None)

    source.truncate(len(raw) - 281)
    view.seek(view.size - 0x1000)
    with pytest.raises(ValueError, match='Truncated CUE data'):
        view.read()
    assert view.tell() == view.size - 0x800


@pytest.mark.parametrize('mode', (CUETrackType.AUDIO, CUETrackType.CDG, CUETrackType.MODE2_2324))
def test_cd_user_data_requires_2048_byte_user_data(mode: CUETrackType) -> None:
    track = CUETrack(BytesIO(bytes(mode.sector_size)), start=0, size=mode.sector_size, number=1, track_type=mode)

    with pytest.raises(ValueError, match='do not contain 2048-byte user data'):
        CDUserData(track)


def _user_data(fill: bytes, sectors: int) -> CDUserData:
    data = fill * 0x800 * sectors
    return CDUserData(CUETrack(BytesIO(data), start=0, size=len(data), number=1, track_type=CUETrackType.MODE1_2048))


def test_lba_user_data() -> None:
    '''Tracks are placed at 2048 times their address, and the rest of the disc reads as zero bytes.'''
    view = LBAUserData(((2, _user_data(b'a', 1)), (3, _user_data(b'b', 1)), (6, _user_data(b'c', 2))), name='area')
    expected = bytes(0x1000) + b'a' * 0x800 + b'b' * 0x800 + bytes(0x1000) + b'c' * 0x1000

    assert view.name == 'area'
    assert view.size == 8 * 0x800
    assert view.read() == expected
    assert view.read() == b''
    assert view.seek(0x17ff) == 0x17ff
    assert view.read(0x802) == expected[0x17ff:0x2001]
    assert view.tell() == 0x2001
    assert view.seek(-1, 1) == 0x2000
    assert view.read(0x10) == bytes(0x10)
    assert view.seek(-3, 2) == 8 * 0x800 - 3
    assert view.read(100) == b'ccc'
    assert view.seek(0x3000) == 0x3000
    assert view.read(1) == b'c'
    assert view.seek(50 * 0x800) == 50 * 0x800
    assert view.read() == b''
    assert LBAUserData((), name='empty').read() == b''

    for position, whence in ((-1, 0), (-0x10000, 2), (0, 3)):
        with pytest.raises(ValueError):
            view.seek(position, whence)

    for tracks in (((2, _user_data(b'a', 2)), (3, _user_data(b'b', 1))), ((3, _user_data(b'a', 1)), (0, _user_data(b'b', 1)))):
        with pytest.raises(ValueError, match='overlap'):
            LBAUserData(tracks, name='area')


class _Chunked(BytesIO):
    '''Returns at most three bytes per read, as permitted for binary streams.'''
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        return super().read(3 if size is None or size < 0 else min(size, 3))


def test_concatenated_rom_part() -> None:
    part = ConcatenatedROMPart((_Chunked(b'abcdef'), BytesIO(b''), BytesIO(b'ghij')), name='joined')

    assert part.name == 'joined'
    assert part.size == 10
    assert part.read() == b'abcdefghij'
    assert part.read() == b''
    assert part.seek(4) == 4
    assert part.read(4) == b'efgh'
    assert part.tell() == 8
    assert part.seek(-1, 1) == 7
    assert part.seek(-3, 2) == 7
    assert part.read(100) == b'hij'
    assert part.seek(50) == 50
    assert part.read() == b''

    for position, whence in ((-1, 0), (-11, 2), (0, 3)):
        with pytest.raises(ValueError):
            part.seek(position, whence)


class _LockCheckedTrack(CUETrack):
    '''A track that raises AssertionError if it is read or positioned without holding its stream_lock().'''
    __slots__ = ()

    def read(self: Self, size: int = -1) -> bytes:
        assert_stream_lock_held(self)
        return super().read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if whence != 2:
            assert_stream_lock_held(self)

        return super().seek(offset, whence)


class _LockCheckedUserData(CDUserData):
    '''User data that raises AssertionError if it is read or positioned without holding its stream_lock().'''
    __slots__ = ()

    def read(self: Self, size: int = -1) -> bytes:
        assert_stream_lock_held(self)
        return super().read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if whence != 2:
            assert_stream_lock_held(self)

        return super().seek(offset, whence)


@pytest.mark.parametrize('mode', (CUETrackType.MODE1_2048, CUETrackType.MODE1_2352))
def test_views_hold_stream_lock(mode: CUETrackType) -> None:
    '''CDUserData, LBAUserData, and ConcatenatedROMPart MUST position and read the streams they view only while holding their stream_lock().'''
    raw = b''.join(_sector(index, mode.sector_size, 0 if mode.sector_size == 0x800 else 16) for index in range(2))
    track = _LockCheckedTrack(LockCheckedStream(raw), start=0, size=len(raw), number=1, track_type=mode)
    expected = b''.join(_sector(index, 0x800, 0) for index in range(2))

    assert CDUserData(track).read() == expected
    assert LBAUserData(((1, _LockCheckedUserData(track)),), name='area').read() == bytes(0x800) + expected
    assert ConcatenatedROMPart((track, LockCheckedStream(b'tail')), name='joined').read() == raw + b'tail'


def test_concatenated_rom_part_truncated() -> None:
    stream = BytesIO(b'abcdef')
    part = ConcatenatedROMPart((stream,), name='joined')
    stream.truncate(2)

    with pytest.raises(ValueError, match='Truncated'):
        part.read()


@pytest.mark.parametrize('name, suffix', (
    ('Game.bin', ''),
    ('Game (Disc 1).bin', '-0'),
    ('Game (Disc 2).bin', '-1'),
    ('Game (disc 3).bin', '-2'),
    ('Game (Disk 4).bin', '-3'),
    ('Game (disk 9).bin', '-8'),
    ('Game (Disc A).bin', '-0'),
    ('Game (Disc i).bin', '-8'),
    ('Game (Disc J).bin', '-25'),
    ('Game (Disc 0).bin', ''),
    ('Game (Disc ).bin', ''),
    ('Game (Disc ', ''),
    ('Game (Disc \u00e9).bin', ''),
    ('Game (disk 2) (Disc 3).bin', '-2'),
    ('/roms/Set (Disc 2)/Game.bin', '-1'),
))
def test_libretro_disc_suffix(name: str, suffix: str) -> None:
    assert libretro_disc_suffix(name) == suffix


def _libretro_rom(serial: str | None, path: str, crc_data: ROMPart | None, hash_data: ROMPart | None = None) -> ROM:
    '''Define and instantiate an optical ROM with the given libretro properties.

       Unless `hash_data` is given, the hashed data is separate from `crc_data`. The RetroAchievements hash is a
       deferred one, so that the full hashes can be computed.'''
    hashed = hash_data if hash_data is not None else ROMFile(file=BytesIO(b'other data'), name='data')

    class LibRetro(_Concrete, meta=_OpticalROMMeta, media_types=_CD, **(_KWARGS | {'ra_hash': RAFullMD5})):
        __slots__ = ()

        @property
        def _hash_data(self: Self) -> ROMPart:
            return hashed

        @property
        def _libretro_serial(self: Self) -> str | None:
            return serial

        @property
        def _libretro_crc_data(self: Self) -> ROMPart | None:
            return crc_data

    return LibRetro(Path(path))


def test_libretro_serial_with_serial() -> None:
    libretro = LibRetroSerial()
    libretro.update(_libretro_rom('SLUS-00001', 'Game (Disc 2).cue', None))

    assert libretro.value == 'SLUS-00001-1|serial'


def test_libretro_serial_crc_fallback() -> None:
    data = bytes(range(256)) * 0x2000
    libretro = LibRetroSerial()
    libretro.update(_libretro_rom(None, 'Game (Disc 2).cue', ROMFile(file=BytesIO(data), name='track')))

    assert libretro.value == f'{zlib.crc32(data):08X}|crc'
    assert libretro.value.split('|')[0].isupper()


class _CountingStream(BytesIO):
    '''Counts the bytes read from it.'''
    __slots__ = ('count',)

    def __init__(self: Self, data: bytes) -> None:
        super().__init__(data)
        self.count = 0

    def read(self: Self, size: int | None = -1, /) -> bytes:
        ret = super().read(size)
        self.count += len(ret)
        return ret


@pytest.mark.parametrize('concatenated', (False, True))
def test_libretro_serial_crc_reuses_hash(concatenated: bool) -> None:
    '''When the primary data track is all of the hashed data, its CRC32 MUST be reused instead of read again.'''
    data = bytes(range(256)) * 0x2000
    stream = _CountingStream(data)
    track = ROMFile(file=stream, name='track01')
    hash_data = ConcatenatedROMPart((track,), name='data') if concatenated else track
    libretro = LibRetroSerial()
    libretro.update(_libretro_rom(None, 'Game.cue', track, hash_data))

    assert libretro.value == f'{zlib.crc32(data):08X}|crc'
    assert stream.count == len(data)


@pytest.mark.parametrize('kind', ('track', 'file'))
@pytest.mark.parametrize(('start', 'size', 'reused'), ((0, 0x200000, True), (0x930, 0x200000 - 0x930, False), (0, 0x1000, False)))
def test_libretro_serial_crc_of_whole_file_track(kind: str, start: int, size: int, reused: bool) -> None:
    '''A track MUST only reuse the CRC32 of the hashed data when it covers the whole file the hashed data consists of.'''
    data = bytes(range(256)) * 0x2000
    stream = _CountingStream(data)
    track: ROMPart
    if kind == 'track':
        track = CUETrack(stream, start=start, size=size, number=1, track_type=CUETrackType.MODE1_2352)
    else:
        track = ROMFile(file=stream, start=start, size=size, name='disc.bin')
    libretro = LibRetroSerial()
    libretro.update(_libretro_rom(None, 'Game.cue', track, ConcatenatedROMPart((stream,), name='data')))

    assert libretro.value == f'{zlib.crc32(data[start:start + size]):08X}|crc'
    assert (stream.count == len(data)) is reused


def test_libretro_serial_crc_of_one_track_of_several() -> None:
    '''When the hashed data holds more than the primary data track, the CRC32 MUST be of the track alone.'''
    track = ROMFile(file=BytesIO(b'track one'), name='track01')
    libretro = LibRetroSerial()
    libretro.update(_libretro_rom(None, 'Game.cue', track, ConcatenatedROMPart((track, BytesIO(b'track two')), name='data')))

    assert libretro.value == f'{zlib.crc32(b"track one"):08X}|crc'


def test_libretro_serial_not_supported() -> None:
    libretro = LibRetroSerial()
    libretro.update(_libretro_rom(None, 'Game.cue', None))

    assert libretro.value == 'Not Supported'


def test_libretro_serial_requires_optical_rom() -> None:
    with pytest.raises(TypeError, match='optical-media'):
        LibRetroSerial().update(cast(ROM, object()))


def test_libretro_defaults() -> None:
    '''By default, the serial number and path of the ROM are used, and no CRC32 fallback data is available.'''
    rom = _define(_CD)(Path('dir/Game (Disc 1).cue'))

    assert rom._libretro_serial == 'TEST-00001'
    assert rom._libretro_source == str(Path('dir/Game (Disc 1).cue'))
    assert rom._libretro_crc_data is None

    libretro = LibRetroSerial()
    libretro.update(rom)
    assert libretro.value == 'TEST-00001-0|serial'


def _disc_rom(source: DiscSource) -> OpticalROM:
    rom = _define(_CD)(Path('disc.cue'))
    rom._disc_source = source
    return rom


def _source(*, separate_files: bool) -> DiscSource:
    return DiscSource(
        raw=ROMFile(file=BytesIO(b'sheet'), name='disc.cue'),
        files=frozendict({'track01.bin': BytesIO(b'one'), 'track02.bin': BytesIO(b'two')}),
        separate_files=separate_files,
        tracks=(),
        libretro_source='disc.cue',
        lbas=(),
    )


def test_match_views_without_disc_source() -> None:
    '''Optical ROMs without a DiscSource MUST use the default views of the ROM base class.'''
    rom = _define(_CD)(Path('disc.iso'))
    rom._parts['raw'] = ROMFile(file=BytesIO(b'image'), name='disc.iso')

    assert tuple((view.part, view.role) for view in rom.match_views) == (('raw', ROMViewRole.STORED),)
    assert rom.match_unreproducible == frozenset()


def test_match_views_separate_files() -> None:
    '''Separate files MUST be STORED views, using the file parts where they exist.'''
    source = _source(separate_files=True)
    rom = _disc_rom(source)
    rom._parts['raw'] = source.raw
    rom._parts['file01'] = ROMFile(file=source.files['track01.bin'], name='track01.bin')
    views = rom.match_views

    assert tuple((view.name, view.role, view.part) for view in views) == (
        ('disc.cue', ROMViewRole.STORED, 'raw'),
        ('track01.bin', ROMViewRole.STORED, 'file01'),
        ('track02.bin', ROMViewRole.STORED, None),
    )
    assert views[1].data is rom['file01']
    assert views[2].data.read() == b'two'
    # The files the streams present are not known.
    assert all((view.derivations, view.path) == (frozenset(), None) for view in views)
    assert rom.match_unreproducible == frozenset()


def test_match_views_extracted_files() -> None:
    '''Files extracted from the image MUST be DERIVED views, and the sheets describing them MUST be unreproducible.'''
    rom = _disc_rom(_source(separate_files=False))
    views = rom.match_views

    assert tuple((view.name, view.role, view.part) for view in views) == (
        ('disc.cue', ROMViewRole.STORED, None),
        ('track01.bin', ROMViewRole.DERIVED, None),
        ('track02.bin', ROMViewRole.DERIVED, None),
    )
    assert views[1].data.read() == b'one'
    assert tuple(view.derivations for view in views) == (frozenset(), {ViewDerivation.EXTRACTED}, {ViewDerivation.EXTRACTED})
    assert rom.match_unreproducible == frozenset({'.cue', '.gdi'})


def test_match_views_decoded_files() -> None:
    '''Separate files decoded when loading the image MUST be DERIVED views of decompressed data.'''
    rom = _disc_rom(replace(_source(separate_files=True), stored_files=frozendict({'track02.bin': BytesIO()})))

    assert tuple((view.name, view.role, view.derivations) for view in rom.match_views) == (
        ('disc.cue', ROMViewRole.STORED, frozenset()),
        ('track01.bin', ROMViewRole.STORED, frozenset()),
        ('track02.bin', ROMViewRole.DERIVED, {ViewDerivation.DECOMPRESSED}),
    )


@pytest.mark.parametrize('separate_files', (False, True))
def test_match_views_auxiliary_files(separate_files: bool) -> None:
    '''Companion files MUST be views only if the files are separate, even if they are empty.'''
    auxiliary: frozendict[str, ROBinary] = frozendict({'disc.sbi': BytesIO(b'sbi'), 'disc.cdt': BytesIO()})
    rom = _disc_rom(replace(_source(separate_files=separate_files), auxiliary_files=auxiliary))
    views = rom.match_views[3:]

    assert tuple((view.name, view.role, view.part, view.data.read()) for view in views) == ((
        ('disc.sbi', ROMViewRole.STORED, None, b'sbi'), ('disc.cdt', ROMViewRole.STORED, None, b''),
    ) if separate_files else ())


def test_match_views_companion_files(tmp_path: Path) -> None:
    '''The companion files of CUE and CCD images MUST be STORED views with their paths, after the tracks.'''
    cue = write_companion_cue(tmp_path)
    for sheet, fmt, extensions in (
        (cue, 'unknown-cue', ('.cue', '.bin', '.cdt', '.sbi')),
        (write_ccd(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=bytes(2352), lba=0),), sub=bytes(96)), 'unknown-ccd',
         ('.ccd', '.img', '.sub')),
    ):
        rom = FORMAT_REGISTRY[fmt](sheet)
        paths = tuple(sheet.with_suffix(extension) for extension in extensions)
        assert tuple((view.name, view.role, view.derivations, view.path) for view in rom.match_views) == tuple(
            (path.name, ROMViewRole.STORED, frozenset(), path) for path in paths
        )
        assert tuple(view.data.read() for view in rom.match_views) == tuple(path.read_bytes() for path in paths)
        assert (rom.primary_path, *rom.secondary_paths) == paths

    # A companion file that is already a view, such as the sheet itself, is not repeated.
    cue.write_text(cue.read_text().replace('disc.cdt', 'disc.cue'))
    assert [view.name for view in FORMAT_REGISTRY['unknown-cue'](cue).match_views] == ['disc.cue', 'disc.bin', 'disc.sbi']


def test_renamable_files(tmp_path: Path) -> None:
    '''Sheets and the files found by their names MUST be renamable, but not the files they name.'''
    tracks = (DescriptorTrack(number=1, mode='MODE1', data=bytes(2352), lba=0),)

    def renamable(name: str, path: Path) -> dict[str, str]:
        rom = FORMAT_REGISTRY[name](path)
        assert rom.renamable_files.keys() <= {rom.primary_path, *rom.secondary_paths}
        assert all(path.name.endswith(ending) for path, ending in rom.renamable_files.items())
        return {path.name: ending for path, ending in rom.renamable_files.items()}

    assert renamable('unknown-cue', write_companion_cue(tmp_path)) == {'disc.cue': '.cue', 'disc.sbi': '.sbi'}
    assert renamable('unknown-toc', write_toc(tmp_path, tracks, name='toc')) == {'toc.toc': '.toc'}
    assert renamable('unknown-ccd', write_ccd(tmp_path, tracks, name='a.b')) == {'a.b.ccd': '.ccd', 'a.b.img': '.img'}
    assert renamable('unknown-ccd', write_ccd(tmp_path, tracks, name='sub', sub=bytes(96))) == {
        'sub.ccd': '.ccd', 'sub.img': '.img', 'sub.sub': '.sub',
    }
    assert renamable('unknown-mds', write_mds(tmp_path, tracks, name='short')) == {'short.mds': '.mds', 'short.mdf': '.mdf'}
    assert renamable('unknown-mds', write_mds(tmp_path, tracks, name='full', data_file='full.mdf')) == {'full.mds': '.mds'}


def test_renamable_files_default() -> None:
    '''Images without a sheet or files found by name MUST NOT be renamable.'''
    assert _disc_rom(_source(separate_files=False)).renamable_files == {}


@pytest.mark.parametrize(('names', 'unmovable'), (
    (('a.bin', 'sub/b.bin'), ()),
    # The folder of the sheet keeps its name, as it is not the one that holds all of the files.
    (('../c.bin', '../{name}/a.bin', 'sub/../a.bin'), ('a.bin',)),
    (('../c.bin', '../{name}/a.bin', '../{name}/sub/b.bin'), ()),
    (('a.bin', '../{name}/sub/b.bin'), ('sub/b.bin',)),
    (('a.bin', 'sub/b.bin', 'sub/../sub/b.bin'), ()),
    (('a.bin', '{folder}/../{name}/sub/b.bin'), ('sub/b.bin',)),
))
def test_unmovable_paths(names: tuple[str, ...], unmovable: tuple[str, ...], tmp_path: Path) -> None:
    '''The files that a copy with another name for the common folder would not find MUST be marked, but not others.'''
    folder = tmp_path / 'game'
    (folder / 'sub').mkdir(parents=True)
    for name in ('a.bin', 'sub/b.bin', '../c.bin'):
        (folder / name).write_bytes(bytes(2352))
    cue = folder / 'disc.cue'
    cue.write_text(''.join(
        f'FILE "{name.format(name=folder.name, folder=folder.as_posix())}" BINARY\n  TRACK {track:02} MODE1/2352\n    INDEX 01 00:00:00\n'
        for track, name in enumerate(names, 1)
    ), encoding='utf-8')

    assert FORMAT_REGISTRY['unknown-cue'](cue).unmovable_paths == {folder / name for name in unmovable}


def test_unmovable_paths_on_other_drive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files without a common folder MUST be handled, as for files on different drives of Windows.'''
    def commonpath(_paths: object) -> str:
        raise ValueError

    (tmp_path / 'a.bin').write_bytes(bytes(2352))
    cue = tmp_path / 'disc.cue'
    cue.write_text(f'FILE "{tmp_path.as_posix()}/a.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n', encoding='utf-8')
    rom = FORMAT_REGISTRY['unknown-cue'](cue)
    monkeypatch.setattr(os.path, 'commonpath', commonpath)

    assert rom.unmovable_paths == {tmp_path / 'a.bin'}


def test_match_views_compressed_track(tmp_path: Path) -> None:
    '''A track in a compressed file MUST stay a STORED view, like other files FRIT decompresses, but MUST NOT have a path.'''
    (tmp_path / 'disc.bin.gz').write_bytes(gzip.compress(bytes(2352)))
    cue = tmp_path / 'disc.cue'
    cue.write_text('FILE "disc.bin.gz" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    sheet, track = FORMAT_REGISTRY['unknown-cue'](cue).match_views

    assert sheet.path == cue
    assert (track.role, track.derivations, track.path) == (ROMViewRole.STORED, frozenset(), None)
    assert track.data.read() == bytes(2352)


def test_libretro_descriptor_crc() -> None:
    '''RetroArch identifies disc images it does not read as disc images by the CRC32 of the scanned file.'''
    data = b'[CloneCD]\r\nVersion=3\r\n'
    rom = _Concrete.__new__(_define(_CD))
    rom._parts = {'raw': ROMFile(file=BytesIO(data), name='disc.ccd')}
    libretro = LibRetroDescriptorCRC()
    libretro.update(rom)

    assert libretro.value == f'{zlib.crc32(data):08X}|crc'


@pytest.mark.parametrize('gap', (False, True))
def test_optical_image_and_component_hashes(tmp_path: Path, gap: bool) -> None:
    boot = bytes(2048)
    pregap = b'A' * 2352
    audio = b'B' * 2352
    (tmp_path / 'boot.bin').write_bytes(boot)
    (tmp_path / 'audio.bin').write_bytes(pregap + audio)
    cue = tmp_path / 'disc.cue'
    cd_text = b'sample CD-Text data'
    (tmp_path / 'disc text.cdt').write_bytes(cd_text)
    sheet = (
        'CDTEXTFILE "disc text.cdt"\n'
        'FILE "boot.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'
        'FILE "audio.bin" BINARY\n  TRACK 02 AUDIO\n'
        + ('    PREGAP 00:00:01\n' if gap else '')
        + '    INDEX 00 00:00:00\n    INDEX 01 00:00:01\n'
    ).encode()
    cue.write_bytes(sheet)

    rom = GenericCUE(cue)
    expected = None if gap else boot + pregap + audio
    assert rom.size == (None if expected is None else len(expected))
    assert rom.hashes['sha256'] == (None if expected is None else hashlib.sha256(expected).hexdigest())
    assert {name: hashes['sha256'] for name, hashes in rom.hashes.components.items()} == {
        'disc.cue': hashlib.sha256(sheet).hexdigest(),
        'disc text.cdt': hashlib.sha256(cd_text).hexdigest(),
        'track01': hashlib.sha256(boot).hexdigest(),
        'track02': hashlib.sha256(pregap + audio).hexdigest(),
    }
    assert ('sha256' in rom.hashes.info) is not gap


def test_optical_multi_source_and_single_pregap_hashes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Multiple hash disc sources MUST disable whole-disc hashing and renumber component tracks; single track with pregap wraps in _DiscHashPart.'''
    from frit.core.file import open_file
    from frit.core.rom.optical.base import DiscSource, _DiscHashPart, load_raw_cd
    from frit.core.rom.optical.cue import CUETrack, CUETrackType

    pregap = b'P' * 2352
    body = b'D' * 2352
    track1 = CUETrack(BytesIO(pregap + body), start=2352, size=2352, number=1, track_type=CUETrackType.AUDIO, stored_pregap=1)
    track2 = CUETrack(BytesIO(body), start=0, size=2352, number=1, track_type=CUETrackType.AUDIO)
    src1 = DiscSource(
        raw=ROMFile(file=BytesIO(b'1'), name='d1.cue'), tracks=(track1,), lbas=(1,),
        files=frozendict(), libretro_source='d1.cue', has_raw_sectors=True, separate_files=True,
    )
    src2 = DiscSource(
        raw=ROMFile(file=BytesIO(b'2'), name='d2.cue'), tracks=(track2,), lbas=(0,),
        files=frozendict(), libretro_source='d2.cue', has_raw_sectors=True, separate_files=True,
    )

    single_cls = _define(_CD)
    single_rom = _Concrete.__new__(single_cls)
    single_rom._disc_source = src1
    assert isinstance(single_rom._whole_hash_data, _DiscHashPart)

    monkeypatch.setattr(single_cls, '_hash_disc_sources', property(lambda _self: (src1, src2)))
    multi_rom = _Concrete.__new__(single_cls)
    assert multi_rom._whole_hash_data is None
    assert set(multi_rom._hash_components) == {'d1.cue', 'd2.cue', 'track01', 'track02'}

    # CUE sheet with missing CDTEXTFILE and CDTEXTFILE reusing a track filename.
    (tmp_path / 'a.bin').write_bytes(bytes(2048))
    cue = tmp_path / 'cdtext.cue'
    cue.write_text('CDTEXTFILE "missing.cdt"\nCDTEXTFILE "a.bin"\nFILE "a.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n')
    rom = GenericCUE(cue)
    assert 'missing.cdt' not in rom.hashes.components

    with open_file(tmp_path / 'a.bin') as fobj, pytest.raises(ValueError, match='Unsupported raw CD sector size'):
        load_raw_cd(fobj, sector_size=2048)


@pytest.mark.parametrize(('count', 'sheet', 'endings'), (
    (1, None, ('.iso',)),
    (1, '.cue', ('.bin',)),
    (2, '.gdi', (' (Track 1).bin', ' (Track 2).bin')),
    (10, '.cue', tuple(f' (Track {number:02}).bin' for number in range(1, 11))),
    (2, None, None),
))
def test_canonical_tracks(count: int, sheet: str | None, endings: tuple[str, ...] | None) -> None:
    '''The files MUST be named like those of Redump, with a sheet if the image was made from one.'''
    tracks = tuple(
        CUETrack(BytesIO(bytes(2352)), start=0, size=2352, number=number, track_type=CUETrackType.AUDIO) for number in range(1, count + 1)
    )
    source = DiscSource(
        raw=ROMFile(file=BytesIO(b'1'), name='disc.chd'), tracks=tracks, lbas=(0,) * count, files=frozendict(), libretro_source='disc.chd',
        separate_files=False, exact=True, sheet=sheet,
    )
    views = tuple(ROMView(name=f'{track.number}', role=ROMViewRole.DERIVED, data=track) for track in tracks)
    canonical = canonical_tracks(views, source)

    if endings is None:
        assert canonical is None
    else:
        assert canonical is not None
        assert (tuple(file.ending for file in canonical.files), canonical.sheets) == (endings, () if sheet is None else (sheet,))
        assert tuple(file.view for file in canonical.files) == views

    assert canonical_tracks(views[1:], source) is None
