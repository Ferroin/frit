# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Flat ROM images whose layout is validated within bounds, such as Sinclair and Commodore tape and disk images.'''

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from .flat import FlatROM
from ..file import open_file
from ..file.patch import DEFAULT_LIMITS
from ..types.format import FormatMatch
from ..util import preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, ClassVar, Self

    from .base import ROMFSImage
    from ..file import FileObjectInfo
    from ..file.patch import Patch, PatchLimits
    from ..types.file import ROBinary
    from ..types.info import InfoDict


class _ImageReader(Protocol):
    def __call__(self: Self, source: ROBinary, size: int, /) -> InfoDict: ...


class _FilesystemReader(Protocol):
    def __call__(self: Self, source: ROBinary, /) -> ROMFSImage | tuple[ROMFSImage, ...]: ...


class ValidatedImage(FlatROM, base=True):
    '''Read image metadata while preserving the original dump as its hash input.'''

    __slots__ = ('_image_info',)

    _reader: ClassVar[_ImageReader]
    _signatures: ClassVar[tuple[tuple[int, bytes], ...]] = ()
    _extension_only: ClassVar[bool] = False
    _allow_missing_signature: ClassVar[bool] = False
    _filesystem_reader: ClassVar[_FilesystemReader | None] = None

    @classmethod
    def _inspect(cls: type[ValidatedImage], source: ROBinary) -> InfoDict:
        size = source.seek(0, 2)
        if size not in cls.META.file_size:
            raise ValueError('Invalid image size')
        source.seek(0)
        return cls._reader(source, size)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self['patched']
        with preserve_stream_position(source):
            self._image_info = self._inspect(source)
            if (reader := self._filesystem_reader) is not None:
                try:
                    mounted = reader(source)
                except ValueError:
                    pass
                else:
                    for index, volume in enumerate(mounted if isinstance(mounted, tuple) else (mounted,)):
                        self._parts[f'fs{index}'] = volume

    @property
    def info(self: Self) -> InfoDict:
        return super().info | self._image_info

    @classmethod
    def _match_image(cls: type[ValidatedImage], source: ROBinary, size: int) -> bool:
        '''Validate the layout and report whether the image has the required format evidence.'''
        cls._reader(source, size)
        return True

    @classmethod
    def _match_format(
        cls: type[ValidatedImage],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_patch_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        patch_limits: PatchLimits = DEFAULT_LIMITS,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        # The base ROM check handles archive members and extensions. The layout
        # readers validate complete record framing, which can run beyond a flat header.
        extension = super(FlatROM, cls)._match_format(
            file, *args, skip_container_formats=skip_container_formats, ignore_extensions=ignore_extensions, **kwargs,
        )
        if extension < FormatMatch.NO_MATCH or (extension == FormatMatch.NO_MATCH and not cls._signatures):
            return extension
        if isinstance(file, Path):
            file = open_file(
                file, patches=patches, autopatch=autopatch, skip_patch_formats=skip_patch_formats,
                skip_container_formats=skip_container_formats, patch_limits=patch_limits,
            )
        source = file.file
        with preserve_stream_position(source):
            size = source.seek(0, 2)
            if size not in cls.META.file_size:
                return FormatMatch.INVALID
            if cls._signatures:
                for offset, signature in cls._signatures:
                    source.seek(offset)
                    if source.read(len(signature)) == signature:
                        break
                else:
                    if cls._allow_missing_signature and extension == FormatMatch.NO_MATCH:
                        return FormatMatch.NO_MATCH
                    return FormatMatch.BAD_STRUCTURE
            source.seek(0)
            try:
                if not cls._match_image(source, size):
                    return FormatMatch.NO_MATCH
            except ValueError:
                return FormatMatch.BAD_STRUCTURE
        if cls._signatures:
            return FormatMatch.FULL_MATCH if extension != FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH
        return FormatMatch.EXTENSION_MATCH if cls._extension_only else FormatMatch.HEURISTIC_MATCH
