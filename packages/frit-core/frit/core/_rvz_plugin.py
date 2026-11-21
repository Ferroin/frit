# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for built-in plugins that convert to RVZ.'''

from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING

from .plugin import FormatPlugin, FormatPluginConfig, PluginKind
from .registry import FORMAT_REGISTRY
from .rom.optical.rvz import RVZ_DEFAULT_CHUNK_SIZE, RVZ_DEFAULT_COMPRESSION, RVZCompression, validate_rvz_chunk_size, validate_rvz_compression

if TYPE_CHECKING:
    from typing import Final, Self

_OPTIONS_LOCK: Final = Lock()
_RVZ_OPTIONS: Final[dict[str, tuple[RVZCompression, int]]] = {}


@dataclass(kw_only=True, frozen=True, slots=True)
class RVZPluginConfig(FormatPluginConfig):
    '''Configuration for plugins that convert disc images to RVZ.'''

    rvz_compression: str | RVZCompression = RVZ_DEFAULT_COMPRESSION
    rvz_block_size: int = RVZ_DEFAULT_CHUNK_SIZE

    def __post_init__(self: Self) -> None:
        super(RVZPluginConfig, self).__post_init__()
        object.__setattr__(self, 'rvz_compression', validate_rvz_compression(self.rvz_compression))
        object.__setattr__(self, 'rvz_block_size', validate_rvz_chunk_size(self.rvz_block_size))


def register_rvz_options(plugin_id: str, config: RVZPluginConfig) -> None:
    '''Record the active RVZ write options for `plugin_id`.'''
    compression = validate_rvz_compression(config.rvz_compression)
    with _OPTIONS_LOCK:
        _RVZ_OPTIONS[plugin_id] = (compression, config.rvz_block_size)


def unregister_rvz_options(plugin_id: str) -> None:
    '''Remove the active RVZ write options for `plugin_id`.'''
    with _OPTIONS_LOCK:
        _RVZ_OPTIONS.pop(plugin_id, None)


def get_rvz_options(plugin_id: str) -> tuple[RVZCompression, int]:
    '''Return the configured ``(compression, block_size)`` for RVZ conversion for `plugin_id`.'''
    with _OPTIONS_LOCK:
        return _RVZ_OPTIONS.get(plugin_id, (RVZ_DEFAULT_COMPRESSION, RVZ_DEFAULT_CHUNK_SIZE))


class GameCubePlugin(
    FormatPlugin[RVZPluginConfig],
    name='Built-in nintendo gamecube ROM formats',
    config=RVZPluginConfig,
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.nintendo.gamecube',),
):
    '''Manage RVZ conversion options for GameCube disc images while the plugin is loaded.'''

    __slots__ = ()

    def plugin_load(self: Self) -> None:
        register_rvz_options('nintendo_gamecube', self.config)
        try:
            super().plugin_load()
        except BaseException:
            unregister_rvz_options('nintendo_gamecube')
            raise

    def plugin_unload(self: Self) -> None:
        try:
            super().plugin_unload()
        finally:
            unregister_rvz_options('nintendo_gamecube')
