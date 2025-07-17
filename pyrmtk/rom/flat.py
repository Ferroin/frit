# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classes for flat ROMs.

   A flat ROM is one that consists of a single file which is processed
   as is instead of being handled as an archive/filesystem.'''

from __future__ import annotations

import logging
import os

from dataclasses import dataclass
from itertools import chain
from typing import TYPE_CHECKING, Any, ClassVar, Final, Never, Self

from frozendict import frozendict

from .base import ROM, ROMConverter, ROMFile, ROMFileRegion, _ROMMeta
from .exceptions import SoftPatchFailed
from .hash import DeferredHash, FullHash, Hashes
from .header.exceptions import BadHeader
from ..file.patch import REGISTRY as PatchRegistry, Patch, get_autopatches, load_patch
from ..file.tempfile import SpooledCompressedTempFile
from ..types.format import FormatMatch
from ..util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence
    from pathlib import Path

    from .header.core import FixedHeader, VariableHeader
    from ..types.file import ROBinary
    from ..types.info import infodict

_logger: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class _FlatROMMeta(_ROMMeta):
    '''Dataclass providing information about a FlatROM format.

       `name` is a user-friendly name for the format. This should include
       the name of the platform the ROM is for.

       `id` is a unique ID for the format type. The ID may only contain
       lowercase ASCII characters, the ASCII digits 0-9, '-', '_', or
       '.', and the first character must be a letter or digit.

       Format IDs should be kept terse but descriptive. If there is a
       de-facto standard abbreviation for the platform name the ROM is
       for, that should be included in the format name. If more than
       one format exists for a platform, all formats for that platform
       should share a common prefix.

       `aliases` is an optional frozenset of format ID aliases that
       should map to this format. Aliases have the same restrictions
       that format IDs do.

       `file_extensions` is a frozenset of file extensions that are
       used for the ROM format. If the format is a multi-file format,
       then only the extensions for the primary file should be listed
       (for example, for optical media formats that support bin/cue,
       only 'cue' should be listed).

       `platform` is a string describing the platform the ROM is for.

       `minimum_size` is an integer indicating the minimum size that a
       ROM file in this format must be for pyrmtk to recognize it.

       `word_size` indicates the word size of the ROM data. The ROM file
       must be an exact multiple of this size to be considered valid.

       `headers` is a tuple of ROMHeader classes, one for each header
       the ROM format has.

       `supports_softpatching` is a boolean indicating wehether PyRMTK
       supports softpatching of this ROM format.

       `description` is an optional, user-facing, description of the ROM
       format. For platforms that include multiple ROM formats, this
       should explain what makes this format different (and possibly
       why it exists).

       `ra_hash` is a CustomHash class that implements the
       RetroAchievements hash for the ROM format.

       `lr_crc` is a CustomHash class that implements the libretro
       'crc32' ID for the ROM format.'''
    minimum_size: int = 0
    word_size: int = 1
    headers: tuple[type[FixedHeader | VariableHeader], ...] | tuple[Never] = tuple()
    supports_softpatching: bool = True

    @property
    def info(self: Self) -> infodict:
        return super().info | {
            'size_constraints': {
                'minimum': self.minimum_size,
                'alignment': self.word_size,
            },
            'recognized_headers': [
                x.META.info for x in self.headers
            ],
        }


class FlatROM(
    ROM,
    meta=_FlatROMMeta,
    base=True,
):
    '''Base class for flat ROMs.

       Provides three named parts:

       - `raw`: Provides direct access to the underlying file data without any applied softpatches.
       - `patched`: Provides direct access to the underlying file data with any applied softpatches.
       - `data`: Provides access to the actual ROM data. The default FlatROM implementation makes this an alias to
         the `patched` part, but subclasses for ROMs that include copier/emulator headers should override that behavior
         to instead expose the data of the ROM without the header.

       Supports the following subclass properties in addition to those supported by the ROM base class:

       - `minimum_size` is an integer indicating the minimum size
       that a ROM file in this format must be for pyrmtk to recognize
       it. Defaults to 0.

       - `word_size` indicates the word size of the ROM data. The ROM
       file must be an exact multiple of this size to be considered
       valid. Defaults to 1.

       - `headers` is a tuple of ROMHeader classes, one for each header
       the ROM format has. Defaults to an empty tuple.
       '''
    __slots__ = (
        '__hashes',
        '__headers',
        '__patches',
    )

    META: ClassVar[_FlatROMMeta]

    def __init__(
        self: Self,
        path: Path,
        /, *,
        patches: Sequence[str | Path | Patch] = [],
        autopatch: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(path)

        file = path.open('rb')
        patched: ROBinary = file
        self.__patches = []

        if autopatch:
            autopatches = get_autopatches(path)
        else:
            autopatches = []

        if patches or autopatches:
            for patch in chain(autopatches, patches):
                match patch:
                    case str() | Path():
                        match PatchRegistry.detect_format(Path(patch)):
                            case []:
                                raise SoftPatchFailed(f'Could not determine format of {patch} patch file')
                            case [(fmt, _)]:
                                self.__patches.append(load_patch(Path(patch), fmt))
                            case _:
                                raise SoftPatchFailed(f'Multiple patch formats match {patch}')
                    case Patch():
                        self.__patches.append(patch)
                    case _:
                        raise SoftPatchFailed(f'Invalid patch specification: {patch}')

                new_data = SpooledCompressedTempFile()
                _logger.info(f'Softpatching {path} with {self.__patches[-1].name}')
                self.__patches[-1].apply(patched, new_data)
                patched = new_data
                patched.seek(0)

            file.seek(0)

        self._parts['raw'] = ROMFile(file=file, name=path.name)
        self._parts['patched'] = ROMFile(file=patched, name=path.name)
        self._parts['data'] = ROMFile(file=patched, name='ROM data')

        self.__hashes: Hashes | None = None
        headers: list[FixedHeader | VariableHeader] = []

        for hdr in self.META.headers:
            try:
                header = hdr(self._parts['patched'])
            except BadHeader:
                if hdr.META.required:
                    raise BadHeader
                else:
                    continue

            headers.append(header)

        self.__headers = frozendict({
            h.META.name: h for h in headers
        })

    @classmethod
    def __init_subclass__(
        cls: type[FlatROM],
        /, *,
        meta: type[_FlatROMMeta] = _FlatROMMeta,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        platform: str | None = None,
        ra_hash: type[DeferredHash | FullHash] | None = None,
        lr_crc: type[DeferredHash | FullHash] | None = None,
        converter: ROMConverter | None = None,
        minimum_size: int = 0,
        word_size: int = 1,
        headers: tuple[type[FixedHeader | VariableHeader], ...] | tuple[Never] = tuple(),
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            platform=platform,
            ra_hash=ra_hash,
            lr_crc=lr_crc,
            supports_softpatching=True,
            converter=converter,
            **kwargs,
        )

    def _hash_data(self: Self) -> Generator[bytes, None, None]:
        def inner() -> Generator[bytes, None, None]:
            self._parts['patched'].seek(0, 0)
            block = self._parts['patched'].read(1024 * 1024)

            while block:
                yield block
                block = self._parts['patched'].read(1024 * 1024)

        return inner()

    @property
    def info(self: Self) -> infodict:
        ret = super().info | {
            'file_size': self._parts['patched'].size,
            'rom_size': self._parts['patched'].size,
        }

        if self.patches:
            ret |= {
                'original_file_size': self._parts['raw'].size,
                'original_rom_size': self._parts['raw'].size,
            }

        ret |= {
            'patches': [x.info for x in self.patches],
            'headers': {k: v.info for k, v in self.headers.items()},
        }

        return ret

    @property
    def patches(self: Self) -> Sequence[Patch]:
        '''A sequence of patch objects for patches applied to the ROM.

           The sequence is in the same order the patches were applied.'''
        return tuple(self.__patches)

    @property
    def headers(self: Self) -> frozendict[str, FixedHeader | VariableHeader]:
        '''Mapping of header names to headers.'''
        return self.__headers

    @staticmethod
    def _header_valid(header: FixedHeader | VariableHeader, rom: ROBinary) -> bool | None:
        '''Hook for ROM header validation.

           It will be used by the default headers_ok property and the
           default file_match() method to perform header validation.

           The default implementation checks that all header data entries
           that define validators are valid.

           If possible, subclasses should try to have the validation done
           in the header data entries themselves by specifying appropriate
           validation functions instead of overriding this method.'''
        check_data = [
            x.name for x in header.META.data if x.validate is not None and not x.must_validate
        ]

        if not check_data:
            return None

        for item in check_data:
            if header[item].valid is not None and not header[item].valid:
                return False

        return True

    @property
    def headers_ok(self: Self) -> bool | None:
        if not self.headers:
            return None

        ret = None

        for h in self.headers.values():
            v = self._header_valid(h, self['raw'])

            if v is not None:
                if ret is None:
                    ret = v
                else:
                    ret = ret and v

        return ret

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        path: Path,
        result: FormatMatch
    ) -> FormatMatch:
        '''Hook for additional validation of the matching of the ROM.

           This is called after all other format matching logic has
           run and will be passed a list of parsed ROM headers, the
           ROM file itself, and the evaluation so far of the format
           matching. It should return a final verdict regarding the
           format match status.'''
        return result

    @classmethod
    def _match_format(cls: type[FlatROM], path: Path) -> FormatMatch:
        base_match = super()._match_format(path)

        if base_match < FormatMatch.NO_MATCH:
            return base_match

        optional_headers = [x for x in cls.META.headers if not x.META.required]
        required_headers = [x for x in cls.META.headers if x.META.required]
        has_headers = True
        headers: dict[str, FixedHeader | VariableHeader] = dict()

        with path.open('rb') as file:
            cur = file.tell()
            size = file.seek(0, os.SEEK_END)
            file.seek(0, os.SEEK_SET)

            if size < cls.META.minimum_size:
                return FormatMatch.INVALID

            if size % cls.META.word_size != 0:
                return FormatMatch.INVALID

            for hdr in cls.META.headers:
                try:
                    header = hdr(file)
                except BadHeader:
                    if hdr.META.required:
                        return FormatMatch.BAD_STRUCTURE
                    else:
                        continue

                headers[header.META.name] = header

            file.seek(cur)

            if optional_headers and not required_headers and len(headers) < len(optional_headers):
                has_headers = False

            valid = True

            for h in headers.values():
                v = cls._header_valid(h, file)

                if v is not None:
                    valid = valid and v

        ret = FormatMatch.NO_MATCH

        match (base_match, has_headers, valid):
            case (m, True, True) if m > FormatMatch.NO_MATCH:
                ret = FormatMatch.FULL_MATCH
            case (_, True, True):
                ret = FormatMatch.STRUCTURE_MATCH
            case (_, True, False):
                ret = FormatMatch.PARTIAL_STRUCTURE_MATCH
            case (FormatMatch.EXTENSION_MATCH, False, False):
                ret = FormatMatch.EXTENSION_MATCH
            case (FormatMatch.POSSIBLE_MATCH, False, False):
                ret = FormatMatch.POSSIBLE_MATCH

        if ret <= FormatMatch.NO_MATCH:
            return ret

        return cls._extra_match_checks(
            headers,
            path,
            ret,
        )


@dataclass(kw_only=True, frozen=True, slots=True)
class _HeaderROMMeta(_FlatROMMeta):
    '''Dataclass providing information about a HeaderROM format.

       Supports all the properties of the FlatROMMeta class, plus one
       additional property.

       `copier_header` is a ROMHeader instance describing the actual
       copier header.

       The `headers` property should not include the `copier_header`,
       it will be automatically added if not already included.'''
    copier_header: type[FixedHeader | VariableHeader]

    def __post_init__(self: Self) -> None:
        if self.copier_header not in self.headers:
            object.__setattr__(self, 'headers', (
                self.copier_header,
            ) + self.headers)

    @property
    def info(self: Self) -> infodict:
        return super().info | {
            'copier_header': self.copier_header.META.name,
        }


class HeaderROM(
    FlatROM,
    meta=_HeaderROMMeta,
    base=True,
):
    '''ROM class for ROMs with copier/emulator headers.

       Provides the same named parts as FlatROM, except that the `data`
       part contains the ROM data without the copier header.'''
    META: ClassVar[_HeaderROMMeta]

    def __init__(
        self: Self,
        path: Path,
        /, *,
        patches: Sequence[str | Path | Patch] = [],
        autopatch: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            path,
            patches=patches,
            autopatch=autopatch,
        )

        copier_name = self.META.copier_header.META.name
        copier_size = len(self.headers[copier_name].raw)

        self._parts['data'] = ROMFileRegion(
            file=self._parts['patched'],
            name='ROM data',
            start=copier_size,
            size=(self._parts['patched'].size - copier_size),
        )

    @classmethod
    def __init_subclass__(
        cls: type[HeaderROM],
        /, *,
        meta: type[_HeaderROMMeta] = _HeaderROMMeta,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        platform: str | None = None,
        ra_hash: type[DeferredHash | FullHash] | None = None,
        lr_crc: type[DeferredHash | FullHash] | None = None,
        converter: ROMConverter | None = None,
        minimum_size: int = 0,
        word_size: int = 1,
        headers: tuple[type[FixedHeader | VariableHeader], ...] | tuple[Never] = tuple(),
        copier_header: type[FixedHeader | VariableHeader] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            platform=platform,
            ra_hash=ra_hash,
            lr_crc=lr_crc,
            supports_softpatching=True,
            converter=converter,
            copier_header=copier_header,
            **kwargs,
        )

    @property
    def info(self: Self) -> infodict:
        copier_name = self.META.copier_header.META.name
        copier_size = len(self.headers[copier_name].raw)

        return super().info | {
            'rom_size': self._parts['data'].size,
            'original_rom_size': self._parts['raw'].size - copier_size,
        }

    @property
    def copier_header(self: Self) -> FixedHeader | VariableHeader:
        '''Quick reference to the copier header.'''
        return self.headers[self.META.copier_header.META.name]


def convert_strip_header(rom: ROM, target: Path) -> None:
    '''Converter function to strip copier/emulator headers from HeaderROM instances.'''
    cur = rom['data'].tell()
    rom['data'].seek(0, os.SEEK_SET)

    with target.open('xb') as t:
        copy_file_data(rom['data'], t)

    rom['data'].seek(cur, os.SEEK_SET)
