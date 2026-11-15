# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the magnetic-media ROM base class and its format metadata.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.registry',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.magnetic',
    'frit.core.types.frozen',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.flat import FlatROM
from frit.core.rom.hash import LibRetroCRC, RAHeaderlessMD5
from frit.core.rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from frit.core.types.frozen import frozendict

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

    from frit.core.types.info import InfoDict

_FLOPPY: Final = frozenset({MagneticMedia.FLOPPY_35})
_FLOPPIES: Final = frozenset({MagneticMedia.FLOPPY_35, MagneticMedia.FLOPPY_525})

_KWARGS: Final = frozendict({
    'name': 'Test Magnetic',
    'id': 'test-magnetic',
    'file_extensions': frozenset({'img'}),
    'platform': 'Test Platform',
    'ra_hash': RAHeaderlessMD5,
    'lr_crc': LibRetroCRC,
})


@pytest.fixture(autouse=True)
def no_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep test-only formats out of the global format registry.'''
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'register', lambda self, fmt: None)


def _define(media_types: frozenset[MagneticMedia], **kwargs: bool) -> type[MagneticROM]:
    class Defined(MagneticROM, meta=_MagneticROMMeta, media_types=media_types, **_KWARGS, **kwargs):
        __slots__ = ()

    return Defined


def test_magnetic_media_values_are_unique_strings() -> None:
    assert len({str(media) for media in MagneticMedia}) == len(MagneticMedia)
    assert str(MagneticMedia.UNKNOWN) == 'Unknown'
    assert str(MagneticMedia.COMPACT_CASSETTE) == 'Compact Cassette Tape'


def test_meta_defaults() -> None:
    fmt = _define(_FLOPPY)

    assert fmt.META.media_types == _FLOPPY
    assert fmt.META.supports_softpatching is True
    assert fmt.META.multi_file is False
    assert fmt.META.multi_image is False
    assert fmt.META.platform == 'Test Platform'
    assert fmt.META.info['media_types'] == _FLOPPY
    assert fmt.META.info['multi_image'] is False
    assert fmt.META.info['name'] == 'Test Magnetic'


@pytest.mark.parametrize('flag', ('supports_softpatching', 'multi_file', 'multi_image'))
@pytest.mark.parametrize('value', (False, True))
def test_meta_flags(flag: str, value: bool) -> None:
    fmt = _define(_FLOPPY, **{flag: value})

    assert getattr(fmt.META, flag) is value
    assert fmt.META.info[flag] is value


def test_base_subclass_without_media_types() -> None:
    class Intermediate(MagneticROM, meta=_MagneticROMMeta, base=True):
        __slots__ = ()

    assert issubclass(Intermediate, MagneticROM)


def test_missing_media_types() -> None:
    with pytest.raises(RuntimeError, match='At least one media type'):
        _define(frozenset())


def test_multiple_media_types_without_media_override() -> None:
    with pytest.raises(RuntimeError, match='must override the `media` property'):
        _define(_FLOPPIES)


def test_unknown_media_type() -> None:
    with pytest.raises(RuntimeError, match='UNKNOWN should not be specified'):
        _define(frozenset({MagneticMedia.UNKNOWN}))


def test_multiple_media_types_with_inherited_media_override(tmp_path: Path) -> None:
    class Detecting(MagneticROM, meta=_MagneticROMMeta, base=True):
        __slots__ = ()

        @property
        def media(self: Self) -> MagneticMedia:
            return MagneticMedia.FLOPPY_525

    class Defined(Detecting, meta=_MagneticROMMeta, media_types=_FLOPPIES, **_KWARGS):
        __slots__ = ()

    path = tmp_path / 'disk.img'
    path.write_bytes(bytes(0x10))

    assert Defined.META.media_types == _FLOPPIES
    assert Defined(path).media == MagneticMedia.FLOPPY_525


def test_instance_media_and_info(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def base_info(self: FlatROM) -> InfoDict:
        return {'format': self.META.name}

    monkeypatch.setattr(FlatROM, 'info', property(base_info))
    path = tmp_path / 'disk.img'
    path.write_bytes(bytes(0x10))
    rom = _define(_FLOPPY)(path)

    assert rom.media == MagneticMedia.FLOPPY_35
    assert rom.info == {
        'format': 'Test Magnetic',
        'media': MagneticMedia.FLOPPY_35,
    }
