# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for built-in plugins that convert to CHD.'''

from collections.abc import Sequence
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING

from .plugin import FormatPlugin, FormatPluginConfig, PluginKind
from .registry import FORMAT_REGISTRY
from .rom.optical.chd.cd import DEFAULT_CD_CODECS, DEFAULT_CD_HUNK_SIZE
from .rom.optical.chd.codec import CD_FRAME_SIZE, CODECS
from .rom.optical.chd.dvd import DEFAULT_DVD_CODECS, DEFAULT_DVD_HUNK_SIZE, DVD_SECTOR_SIZE

if TYPE_CHECKING:
    from typing import Final, Self

_OPTIONS_LOCK: Final = Lock()
_CD_OPTIONS: Final[dict[str, tuple[tuple[str, ...], int]]] = {}
_DVD_OPTIONS: Final[dict[str, tuple[tuple[str, ...], int]]] = {}


def _validate_codecs(value: object, *, cd: bool) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(f'CHD compression must be a sequence of codec names, not {value!r}')
    result: list[str] = []
    for tag in value:
        if not isinstance(tag, str):
            raise TypeError(f'CHD codec name must be a string, not {tag!r}')
        if tag not in CODECS:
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

    chd_cd_compression: Sequence[str] = DEFAULT_CD_CODECS
    chd_cd_hunk_size: int = DEFAULT_CD_HUNK_SIZE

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

    chd_dvd_compression: Sequence[str] = DEFAULT_DVD_CODECS
    chd_dvd_hunk_size: int = DEFAULT_DVD_HUNK_SIZE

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

    chd_cd_compression: Sequence[str] = DEFAULT_CD_CODECS
    chd_cd_hunk_size: int = DEFAULT_CD_HUNK_SIZE
    chd_dvd_compression: Sequence[str] = DEFAULT_DVD_CODECS
    chd_dvd_hunk_size: int = DEFAULT_DVD_HUNK_SIZE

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


def set_dvd_options(plugin_id: str, codecs: tuple[str, ...], hunk_size: int) -> None:
    '''Record the active DVD CHD write options for `plugin_id`.'''
    with _OPTIONS_LOCK:
        _DVD_OPTIONS[plugin_id] = (codecs, hunk_size)


def clear_chd_options(plugin_id: str) -> None:
    '''Remove any active CHD write options for `plugin_id`.'''
    with _OPTIONS_LOCK:
        _CD_OPTIONS.pop(plugin_id, None)
        _DVD_OPTIONS.pop(plugin_id, None)


def get_cd_options(plugin_id: str) -> tuple[tuple[str, ...], int]:
    '''Return the configured `(codecs, hunk_size)` for CD-style CHD conversion for `plugin_id`.'''
    with _OPTIONS_LOCK:
        return _CD_OPTIONS.get(plugin_id, (DEFAULT_CD_CODECS, DEFAULT_CD_HUNK_SIZE))


def get_dvd_options(plugin_id: str) -> tuple[tuple[str, ...], int]:
    '''Return the configured `(codecs, hunk_size)` for DVD-style CHD conversion for `plugin_id`.'''
    with _OPTIONS_LOCK:
        return _DVD_OPTIONS.get(plugin_id, (DEFAULT_DVD_CODECS, DEFAULT_DVD_HUNK_SIZE))


def chd_plugin(
    plugin_id: str,
    *,
    module: str,
    name: str,
    target_module: str,
    cd: bool = False,
    dvd: bool = False,
) -> type[FormatPlugin[FormatPluginConfig]]:
    '''Build a FormatPlugin subclass that publishes CHD write options while loaded.'''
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

        def plugin_load(self: Self) -> None:
            cfg = self.config
            with _OPTIONS_LOCK:
                if isinstance(cfg, (CHDCDPluginConfig, CHDPluginConfig)):
                    _CD_OPTIONS[plugin_id] = (tuple(cfg.chd_cd_compression), cfg.chd_cd_hunk_size)
                if isinstance(cfg, (CHDDVDPluginConfig, CHDPluginConfig)):
                    _DVD_OPTIONS[plugin_id] = (tuple(cfg.chd_dvd_compression), cfg.chd_dvd_hunk_size)
            try:
                super().plugin_load()
            except BaseException:
                clear_chd_options(plugin_id)
                raise

        def plugin_unload(self: Self) -> None:
            try:
                super().plugin_unload()
            finally:
                clear_chd_options(plugin_id)

    _CHDFormatPlugin.__module__ = module
    _CHDFormatPlugin.__name__ = f'{plugin_id}_plugin'
    _CHDFormatPlugin.__qualname__ = f'{plugin_id}_plugin'
    return _CHDFormatPlugin
