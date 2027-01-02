# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for built-in plugins that convert to CHD.'''

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .cache import crossed_release
from .conversion import LegacyConversionConfig
from ...plugin import FormatPlugin, FormatPluginConfig, PluginKind, ROMInfoCacheAction
from ...registry import FORMAT_REGISTRY
from ...rom.optical.chd.cd import DEFAULT_CD_CODECS, DEFAULT_CD_HUNK_SIZE
from ...rom.optical.chd.codec import CD_FRAME_SIZE, CODECS
from ...rom.optical.chd.dvd import DEFAULT_DVD_CODECS, DEFAULT_DVD_HUNK_SIZE, DVD_SECTOR_SIZE
lazy from ...rom.optical.convert import OpticalConverter

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any, Final, Self

    from ...rom.base import ROM

_CD_ALIASES: Final = frozendict({'codecs': 'chd_cd_compression', 'hunk-size': 'chd_cd_hunk_size'})
_DVD_ALIASES: Final = frozendict({'codecs': 'chd_dvd_compression', 'hunk-size': 'chd_dvd_hunk_size'})


def _validate_codecs(value: object, *, cd: bool) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(f'CHD compression must be a sequence of codec names, not {value!r}')
    result: list[str] = []
    for tag in value:
        if not isinstance(tag, str):
            raise TypeError(f'CHD codec name must be a string, not {tag!r}')
        if tag not in CODECS or tag == 'avhu':
            raise ValueError(f'Unknown or unsupported CHD codec: {tag!r}')
        if not cd and tag.startswith('cd'):
            raise ValueError(f'CD-only CHD codec {tag!r} cannot be used for DVD CHD images')
        result.append(tag)
    if len(result) > 4:
        raise ValueError('CHD v5 supports at most four compression codecs')
    return tuple(result)


def _validate_hunk_size(value: object, *, unit_bytes: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f'{label} must be an integer, not {value!r}')
    if value <= 0 or value % unit_bytes:
        raise ValueError(f'{label} must be a positive multiple of {unit_bytes} bytes')
    return value


@dataclass(kw_only=True, frozen=True, slots=True)
class _CHDLegacyConfig(LegacyConversionConfig):
    '''Base for the configurations with options that were replaced by the conversion options of the CHD formats.'''

    def _legacy_options(self: Self, fmt: Any, source: ROM | None, options: Mapping[str, object]) -> Mapping[str, str]:
        converter = fmt.META.converter
        match converter.chd_type(source, options) if isinstance(converter, OpticalConverter) else None:
            case 'cd' | 'gd':
                return _CD_ALIASES
            case 'dvd':
                return _DVD_ALIASES
            case _:
                return frozendict()


@dataclass(kw_only=True, frozen=True, slots=True)
class CHDCDPluginConfig(_CHDLegacyConfig):
    '''Configuration for plugins that convert disc images to CD-style CHDs.'''

    chd_cd_compression: Sequence[str] = field(default=DEFAULT_CD_CODECS, doc=(
        'Deprecated, use the `codecs` conversion option. '
        'Codecs used to compress CD-style CHD images, at most four, or `[]` for uncompressed images.'
    ))
    chd_cd_hunk_size: int = field(default=DEFAULT_CD_HUNK_SIZE, doc=(
        'Deprecated, use the `hunk-size` conversion option. '
        'Hunk size of CD-style CHD images in bytes, which must be a positive multiple of 2448.'
    ))

    def __post_init__(self: Self) -> None:
        super(CHDCDPluginConfig, self).__post_init__()
        object.__setattr__(self, 'chd_cd_compression', _validate_codecs(self.chd_cd_compression, cd=True))
        object.__setattr__(
            self,
            'chd_cd_hunk_size',
            _validate_hunk_size(self.chd_cd_hunk_size, unit_bytes=CD_FRAME_SIZE, label='chd_cd_hunk_size'),
        )
        self._warn_legacy('chd_cd_compression', 'chd_cd_hunk_size')


@dataclass(kw_only=True, frozen=True, slots=True)
class CHDDVDPluginConfig(_CHDLegacyConfig):
    '''Configuration for plugins that convert disc images to DVD-style CHDs.'''

    chd_dvd_compression: Sequence[str] = field(default=DEFAULT_DVD_CODECS, doc=(
        'Deprecated, use the `codecs` conversion option. '
        'Codecs used to compress DVD-style CHD images, at most four, or `[]` for uncompressed images.'
    ))
    chd_dvd_hunk_size: int = field(default=DEFAULT_DVD_HUNK_SIZE, doc=(
        'Deprecated, use the `hunk-size` conversion option. '
        'Hunk size of DVD-style CHD images in bytes, which must be a positive multiple of 2048.'
    ))

    def __post_init__(self: Self) -> None:
        super(CHDDVDPluginConfig, self).__post_init__()
        object.__setattr__(self, 'chd_dvd_compression', _validate_codecs(self.chd_dvd_compression, cd=False))
        object.__setattr__(
            self,
            'chd_dvd_hunk_size',
            _validate_hunk_size(self.chd_dvd_hunk_size, unit_bytes=DVD_SECTOR_SIZE, label='chd_dvd_hunk_size'),
        )
        self._warn_legacy('chd_dvd_compression', 'chd_dvd_hunk_size')


@dataclass(kw_only=True, frozen=True, slots=True)
class CHDPluginConfig(_CHDLegacyConfig):
    '''Configuration for plugins that convert disc images to both CD-style and DVD-style CHDs.'''

    chd_cd_compression: Sequence[str] = field(default=DEFAULT_CD_CODECS, doc=(
        'Deprecated, use the `codecs` conversion option. '
        'Codecs used to compress CD-style CHD images, at most four, or `[]` for uncompressed images.'
    ))
    chd_cd_hunk_size: int = field(default=DEFAULT_CD_HUNK_SIZE, doc=(
        'Deprecated, use the `hunk-size` conversion option. '
        'Hunk size of CD-style CHD images in bytes, which must be a positive multiple of 2448.'
    ))
    chd_dvd_compression: Sequence[str] = field(default=DEFAULT_DVD_CODECS, doc=(
        'Deprecated, use the `codecs` conversion option. '
        'Codecs used to compress DVD-style CHD images, at most four, or `[]` for uncompressed images.'
    ))
    chd_dvd_hunk_size: int = field(default=DEFAULT_DVD_HUNK_SIZE, doc=(
        'Deprecated, use the `hunk-size` conversion option. '
        'Hunk size of DVD-style CHD images in bytes, which must be a positive multiple of 2048.'
    ))

    def __post_init__(self: Self) -> None:
        super(CHDPluginConfig, self).__post_init__()
        object.__setattr__(self, 'chd_cd_compression', _validate_codecs(self.chd_cd_compression, cd=True))
        object.__setattr__(
            self,
            'chd_cd_hunk_size',
            _validate_hunk_size(self.chd_cd_hunk_size, unit_bytes=CD_FRAME_SIZE, label='chd_cd_hunk_size'),
        )
        object.__setattr__(self, 'chd_dvd_compression', _validate_codecs(self.chd_dvd_compression, cd=False))
        object.__setattr__(
            self,
            'chd_dvd_hunk_size',
            _validate_hunk_size(self.chd_dvd_hunk_size, unit_bytes=DVD_SECTOR_SIZE, label='chd_dvd_hunk_size'),
        )
        self._warn_legacy('chd_cd_compression', 'chd_cd_hunk_size', 'chd_dvd_compression', 'chd_dvd_hunk_size')


def chd_plugin(
    plugin_id: str,
    *,
    module: str,
    name: str,
    target_module: str,
    cd: bool = False,
    dvd: bool = False,
    changed_formats: Mapping[str, tuple[int, int, int] | frozenset[tuple[int, int, int]]] = frozendict(),
) -> type[FormatPlugin[FormatPluginConfig]]:
    '''Build a FormatPlugin subclass whose configuration holds the deprecated CHD write options for those types of CHD.

       `changed_formats` maps the IDs of formats whose data for hashing changed to the last release before the change, or
       to a frozenset of the last releases before each change if there were several.'''
    changes = {
        format_id: releases if isinstance(releases, frozenset) else frozenset((releases,))
        for format_id, releases in changed_formats.items()
    }
    config_cls: type[FormatPluginConfig]
    if cd and dvd:
        config_cls = CHDPluginConfig
    elif cd:
        config_cls = CHDCDPluginConfig
    elif dvd:
        config_cls = CHDDVDPluginConfig
    else:
        config_cls = FormatPluginConfig

    class _CHDFormatPlugin(
        FormatPlugin[FormatPluginConfig],
        name=name,
        config=config_cls,
        kind=PluginKind.ROM,
        registry=lambda: FORMAT_REGISTRY,
        modules=(target_module,),
    ):
        __slots__ = ()

        def rom_info_cache_action(
            self: Self, format_id: str, previous_version: str, current_version: str,
        ) -> ROMInfoCacheAction:
            if any(crossed_release(previous_version, current_version, release) for release in changes.get(format_id, ())):
                return ROMInfoCacheAction.REFRESH_ALL
            return super().rom_info_cache_action(format_id, previous_version, current_version)

    _CHDFormatPlugin.__module__ = module
    _CHDFormatPlugin.__name__ = f'{plugin_id}_plugin'
    _CHDFormatPlugin.__qualname__ = f'{plugin_id}_plugin'
    return _CHDFormatPlugin
