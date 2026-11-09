# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the optical-media ROM base class and its format metadata.

   Sector sizes are checked against ECMA-130 (CD-ROM, 2352 bytes per raw
   sector) and ECMA-267 (DVD-ROM, 2048 bytes of user data per sector).'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.registry',
    'frit.rom.base',
    'frit.rom.hash',
    'frit.rom.optical',
    'frit.types.format',
    'frit.types.frozen',
    'pathlib',
    'pytest',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from frit.registry import FORMAT_REGISTRY
from frit.rom.base import ROM, ROMPart
from frit.rom.hash import LibRetroCRC, RAHeaderlessMD5
from frit.rom.optical import OPTICAL_MEDIA_TYPES, OpticalMedia, OpticalROM, _OpticalROMMeta
from frit.types.format import FormatMatch
from frit.types.frozen import frozendict

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.file import FileObjectInfo
    from frit.types.info import InfoDict

_CD: Final = frozenset({OpticalMedia.CD})
_CD_DVD: Final = frozenset({OpticalMedia.CD, OpticalMedia.DVD_5})


@pytest.fixture(autouse=True)
def no_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep test-only formats out of the global format registry.'''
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


def _define(media_types: frozenset[OpticalMedia]) -> type[OpticalROM]:
    class Defined(_Concrete, meta=_OpticalROMMeta, media_types=media_types, **_KWARGS):
        __slots__ = ()

    return Defined


def test_optical_media_values_are_unique_strings() -> None:
    assert len({str(media) for media in OpticalMedia}) == len(OpticalMedia)
    assert str(OpticalMedia.CD) == 'CD-ROM'


def test_optical_media_types_cover_every_media() -> None:
    assert set(OPTICAL_MEDIA_TYPES) == set(OpticalMedia) - {OpticalMedia.UNKNOWN}
    assert all(info.max_size > 0 for info in OPTICAL_MEDIA_TYPES.values())


@pytest.mark.parametrize('media, sector_size', (
    (OpticalMedia.CD, 2352),
    (OpticalMedia.DVD_5, 2048),
    (OpticalMedia.DVD_9, 2048),
))
def test_sector_sizes(media: OpticalMedia, sector_size: int) -> None:
    assert OPTICAL_MEDIA_TYPES[media].sector_size == sector_size


def test_meta_values() -> None:
    fmt = _define(_CD)

    assert fmt.META.media_types == _CD
    assert fmt.META.supports_softpatching is False
    assert fmt.META.platform == 'Test Platform'
    assert fmt.META.info['media_types'] == _CD
    assert fmt.META.info['name'] == 'Test Optical'


def test_base_subclass_without_media_types() -> None:
    class Intermediate(OpticalROM, meta=_OpticalROMMeta, base=True):
        __slots__ = ()

    assert issubclass(Intermediate, OpticalROM)


def test_missing_media_types() -> None:
    with pytest.raises(RuntimeError, match='At least one media type'):
        _define(frozenset())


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
        'media': OpticalMedia.CD,
        'serial': 'TEST-00001',
        'tracks': 0,
    }
