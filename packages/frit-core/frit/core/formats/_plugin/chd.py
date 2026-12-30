# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for built-in plugins that convert to CHD.'''

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .cache import crossed_release
from ...plugin import FormatPlugin, FormatPluginConfig, PluginKind, ROMInfoCacheAction, active_plugin_config
from ...registry import FORMAT_REGISTRY
from ...rom.optical.chd.cd import DEFAULT_CD_CODECS, DEFAULT_CD_HUNK_SIZE
from ...rom.optical.chd.codec import CD_FRAME_SIZE, CODECS
from ...rom.optical.chd.dvd import DEFAULT_DVD_CODECS, DEFAULT_DVD_HUNK_SIZE, DVD_SECTOR_SIZE

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Self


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
class CHDCDPluginConfig(FormatPluginConfig):
    '''Configuration for plugins that convert disc images to CD-style CHDs.'''

    chd_cd_compression: Sequence[str] = field(default=DEFAULT_CD_CODECS, doc=(
        'Codecs used to compress CD-style CHD images, at most four, or `[]` for uncompressed images.'
    ))
    chd_cd_hunk_size: int = field(default=DEFAULT_CD_HUNK_SIZE, doc=(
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


@dataclass(kw_only=True, frozen=True, slots=True)
class CHDDVDPluginConfig(FormatPluginConfig):
    '''Configuration for plugins that convert disc images to DVD-style CHDs.'''

    chd_dvd_compression: Sequence[str] = field(default=DEFAULT_DVD_CODECS, doc=(
        'Codecs used to compress DVD-style CHD images, at most four, or `[]` for uncompressed images.'
    ))
    chd_dvd_hunk_size: int = field(default=DEFAULT_DVD_HUNK_SIZE, doc=(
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


@dataclass(kw_only=True, frozen=True, slots=True)
class CHDPluginConfig(FormatPluginConfig):
    '''Configuration for plugins that convert disc images to both CD-style and DVD-style CHDs.'''

    chd_cd_compression: Sequence[str] = field(default=DEFAULT_CD_CODECS, doc=(
        'Codecs used to compress CD-style CHD images, at most four, or `[]` for uncompressed images.'
    ))
    chd_cd_hunk_size: int = field(default=DEFAULT_CD_HUNK_SIZE, doc=(
        'Hunk size of CD-style CHD images in bytes, which must be a positive multiple of 2448.'
    ))
    chd_dvd_compression: Sequence[str] = field(default=DEFAULT_DVD_CODECS, doc=(
        'Codecs used to compress DVD-style CHD images, at most four, or `[]` for uncompressed images.'
    ))
    chd_dvd_hunk_size: int = field(default=DEFAULT_DVD_HUNK_SIZE, doc=(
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


def get_cd_options(plugin_id: str) -> tuple[tuple[str, ...], int]:
    '''Return the `(codecs, hunk_size)` for CD-style CHD conversion configured for the built-in plugin `plugin_id`.

       The configuration of the plugin loaded by the active plugin manager is used, or the defaults if it is not loaded.'''
    config = active_plugin_config('frit.core.formats', plugin_id)
    if isinstance(config, (CHDCDPluginConfig, CHDPluginConfig)):
        return tuple(config.chd_cd_compression), config.chd_cd_hunk_size
    return DEFAULT_CD_CODECS, DEFAULT_CD_HUNK_SIZE


def get_dvd_options(plugin_id: str) -> tuple[tuple[str, ...], int]:
    '''Return the `(codecs, hunk_size)` for DVD-style CHD conversion configured for the built-in plugin `plugin_id`.

       The configuration of the plugin loaded by the active plugin manager is used, or the defaults if it is not loaded.'''
    config = active_plugin_config('frit.core.formats', plugin_id)
    if isinstance(config, (CHDDVDPluginConfig, CHDPluginConfig)):
        return tuple(config.chd_dvd_compression), config.chd_dvd_hunk_size
    return DEFAULT_DVD_CODECS, DEFAULT_DVD_HUNK_SIZE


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
    '''Build a FormatPlugin subclass whose configuration holds the CHD write options returned by get_cd_options() and get_dvd_options().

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
