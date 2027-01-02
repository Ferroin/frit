# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for built-in plugins that convert to RVZ.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .conversion import LegacyConversionConfig
from ...plugin import FormatPlugin, PluginKind, ROMInfoCacheAction
from ...registry import FORMAT_REGISTRY
from ...rom.optical.rvz import RVZ_DEFAULT_CHUNK_SIZE, RVZ_DEFAULT_COMPRESSION, RVZCompression, validate_rvz_chunk_size, validate_rvz_compression
lazy from .cache import crossed_release

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any, Final, Self

    from ...rom.base import ROM
    from ...types.options import OptionValue

_ALIASES: Final = frozendict({'compression': 'rvz_compression', 'block-size': 'rvz_block_size'})


@dataclass(kw_only=True, frozen=True, slots=True)
class RVZPluginConfig(LegacyConversionConfig):
    '''Configuration for plugins that convert disc images to RVZ.'''

    rvz_compression: str | RVZCompression = field(default=RVZ_DEFAULT_COMPRESSION, doc=(
        'Deprecated, use the `compression` conversion option. '
        'Compression algorithm used for RVZ images: `none`, `bzip2`, `lzma`, `lzma2`, or `zstd`, matched ignoring case.'
    ))
    rvz_block_size: int = field(default=RVZ_DEFAULT_CHUNK_SIZE, doc=(
        'Deprecated, use the `block-size` conversion option. '
        'Uncompressed block size of RVZ images in bytes. Values below 2MiB must be a power of two of at least 32KiB, and '
        'larger values must be a multiple of 2MiB.'
    ))

    def __post_init__(self: Self) -> None:
        super(RVZPluginConfig, self).__post_init__()
        object.__setattr__(self, 'rvz_compression', validate_rvz_compression(self.rvz_compression))
        object.__setattr__(self, 'rvz_block_size', validate_rvz_chunk_size(self.rvz_block_size))
        self._warn_legacy('rvz_compression', 'rvz_block_size')

    def _legacy_value(self: Self, name: str) -> OptionValue:
        value = getattr(self, name)
        return value.name.lower() if isinstance(value, RVZCompression) else value

    def _legacy_options(self: Self, fmt: Any, source: ROM | None, options: Mapping[str, object]) -> Mapping[str, str]:
        converter = fmt.META.converter
        return _ALIASES if converter is not None and _ALIASES.keys() <= converter.options.keys() else frozendict()


class GameCubePlugin(
    FormatPlugin[RVZPluginConfig],
    name='Built-in nintendo gamecube ROM formats',
    config=RVZPluginConfig,
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.nintendo.gamecube',),
):
    '''Provide the GameCube formats, with the deprecated RVZ conversion options as configuration.'''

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
