# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for built-in plugins that convert to RVZ.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ...plugin import FormatPlugin, FormatPluginConfig, PluginKind, ROMInfoCacheAction, active_plugin_config
from ...registry import FORMAT_REGISTRY
from ...rom.optical.rvz import RVZ_DEFAULT_CHUNK_SIZE, RVZ_DEFAULT_COMPRESSION, RVZCompression, validate_rvz_chunk_size, validate_rvz_compression
lazy from .cache import crossed_release

if TYPE_CHECKING:
    from typing import Self


@dataclass(kw_only=True, frozen=True, slots=True)
class RVZPluginConfig(FormatPluginConfig):
    '''Configuration for plugins that convert disc images to RVZ.'''

    rvz_compression: str | RVZCompression = field(default=RVZ_DEFAULT_COMPRESSION, doc=(
        'Compression algorithm used for RVZ images: `none`, `bzip2`, `lzma`, `lzma2`, or `zstd`, matched ignoring case.'
    ))
    rvz_block_size: int = field(default=RVZ_DEFAULT_CHUNK_SIZE, doc=(
        'Uncompressed block size of RVZ images in bytes. Values below 2MiB must be a power of two of at least 32KiB, and '
        'larger values must be a multiple of 2MiB.'
    ))

    def __post_init__(self: Self) -> None:
        super(RVZPluginConfig, self).__post_init__()
        object.__setattr__(self, 'rvz_compression', validate_rvz_compression(self.rvz_compression))
        object.__setattr__(self, 'rvz_block_size', validate_rvz_chunk_size(self.rvz_block_size))


def get_rvz_options(plugin_id: str) -> tuple[RVZCompression, int]:
    '''Return the ``(compression, block_size)`` for RVZ conversion configured for the built-in plugin `plugin_id`.

       The configuration of the plugin loaded by the active plugin manager is used, or the defaults if it is not loaded.'''
    config = active_plugin_config('frit.core.formats', plugin_id)
    if isinstance(config, RVZPluginConfig):
        return validate_rvz_compression(config.rvz_compression), config.rvz_block_size
    return RVZ_DEFAULT_COMPRESSION, RVZ_DEFAULT_CHUNK_SIZE


class GameCubePlugin(
    FormatPlugin[RVZPluginConfig],
    name='Built-in nintendo gamecube ROM formats',
    config=RVZPluginConfig,
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.nintendo.gamecube',),
):
    '''Provide the GameCube formats, with the RVZ conversion options returned by get_rvz_options() as configuration.'''

    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # Through 0.3.0, the libretro ID of ISZ images was the serial number instead of the CRC32 of the file.
        if format_id == 'nintendo-gamecube-isz' and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        # Before NKit support, compacted disc images could be reported as ISO or GCZ.
        if format_id in ('nintendo-gamecube-iso', 'nintendo-gamecube-gcz', 'nintendo-gamecube') and previous_version != current_version:
            try:
                previous = tuple(map(int, previous_version.split('.')))
                current = tuple(map(int, current_version.split('.')))
            except ValueError:
                return ROMInfoCacheAction.REFRESH_ALL
            if min(previous, current) <= (0, 1, 0) < max(previous, current):
                return ROMInfoCacheAction.REFRESH_ALL
        # GCZ images and ISO images without the .iso extension had a libretro ID based on their serial number.
        if (
            format_id in ('nintendo-gamecube', 'nintendo-gamecube-gcz', 'nintendo-gamecube-iso')
            and crossed_release(previous_version, current_version, (0, 3, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)
