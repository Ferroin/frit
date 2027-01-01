# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classes for flat ROMs.

   A flat ROM is one that consists of a single file which is processed
   as is instead of being handled as an archive.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import os

lazy from pathlib import Path

from .base import (
    ROM,
    AuxiliaryFile,
    AuxiliaryRole,
    CanonicalData,
    CanonicalFile,
    FileSizeConstraint,
    ROMConverter,
    ROMFile,
    ROMPart,
    ROMView,
    ROMViewRole,
    ViewDerivation,
    _ROMMeta,
)
from ..file.patch import DEFAULT_LIMITS
lazy from .header.exceptions import BadHeader
lazy from ..file import FileObjectInfo, open_file
lazy from ..file.patch import get_autopatches
lazy from ..types.format import FormatMatch
lazy from ..util import copy_file_data, new_output, preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence
    from typing import Any, ClassVar, Never, Self

    from .hash import DeferredHash, FullHash
    from .header.core import FixedHeader, VariableHeader
    from .trim import Padding
    from ..file.patch import Patch, PatchLimits
    from ..types.file import ROBinary
    from ..types.info import InfoDict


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
       only '.cue' should be listed).

       `platform` is a string describing the platform the ROM is for.

       `file_size` is a FileSizeConstraint instance describing
       constraints on the size of the ROM file.

       `headers` is a tuple of FixedHeader or VariableHeader classes, one for each header
       the ROM format has.

       `supports_softpatching` is a boolean indicating whether frit
       supports softpatching of this ROM format.

       `converter` is an optional frit.core.rom.convert.ROMConverter instance
       describing how to convert other formats to this format.

       `multi_file` is a boolean indicating whether a ROM in this format
       may consist of more than one file. It defaults to False.

       `ra_hash` is a DeferredHash or FullHash class that implements the
       RetroAchievements hash for the ROM format.

       `lr_crc` is a DeferredHash or FullHash class that implements the libretro
       'crc32' ID for the ROM format.

       Other fields, such as `tuning`, are inherited from _ROMMeta and
       are described for the class parameters of ROM.'''
    file_size: FileSizeConstraint = FileSizeConstraint()
    headers: tuple[type[FixedHeader | VariableHeader], ...] | tuple[Never] = tuple()
    supports_softpatching: bool = True

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'size_constraints': self.file_size.info,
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

       - `headers` is a tuple of FixedHeader or VariableHeader classes, one for each header
       the ROM format has. Defaults to an empty tuple.
       - `file_size` is a FileSizeConstraint limiting the sizes of files in the format. Defaults to no constraint.
       - `supports_softpatching` defaults to True for flat ROMs.
       '''
    __slots__ = (
        '__autopatch',
        '__detected_autopatches',
        '__foi',
        '__headers',
        '__skip_patch_formats',
    )

    META: ClassVar[_FlatROMMeta]

    def __init__(
        self: Self,
        path: Path,
        /, *,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_patch_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        patch_limits: PatchLimits = DEFAULT_LIMITS,
        **kwargs: Any,
    ) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        self.__autopatch = autopatch
        self.__skip_patch_formats = frozenset(skip_patch_formats)
        self.__detected_autopatches: tuple[Path, ...] | None = None
        self.__foi = open_file(
            path,
            patches=patches,
            autopatch=autopatch,
            skip_patch_formats=skip_patch_formats,
            skip_container_formats=skip_container_formats,
            patch_limits=patch_limits,
        )

        allow_empty = 0 in self.META.file_size
        self._parts['raw'] = ROMFile(file=self.__foi.unpatched_file, name=path.name, allow_empty=allow_empty)
        self._parts['patched'] = ROMFile(file=self.__foi.file, name=path.name, allow_empty=allow_empty)
        self._parts['data'] = ROMFile(file=self.__foi.file, name='ROM data', allow_empty=allow_empty)

        headers = []
        header_part = self._header_part()

        for hdr in self.META.headers:
            try:
                header = hdr(header_part)
            except BadHeader:
                if hdr.META.required:
                    raise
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
        file_size: FileSizeConstraint = FileSizeConstraint(),
        headers: tuple[type[FixedHeader | VariableHeader], ...] | tuple[Never] = tuple(),
        supports_softpatching: bool = True,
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
            supports_softpatching=supports_softpatching,
            converter=converter,
            file_size=file_size,
            headers=headers,
            **kwargs,
        )

    def _header_part(self: Self) -> ROMPart:
        '''Hook that returns the part that the headers are read from and checked against.

           It is called once, when the parts of the FlatROM class exist, and
           may change them or add others. The default implementation returns
           the `patched` part.'''
        return self._parts['patched']

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['patched']

    @property
    def _stores_whole_hash_data(self: Self) -> bool:
        '''Whether the whole hash data is the unpatched file, which is true if no patches are applied.'''
        return not self.__foi.patches and self._whole_hash_data is self._parts['patched']

    @property
    def info(self: Self) -> InfoDict:
        ret = super().info | {
            'file_size': self._parts['patched'].size,
            'rom_size': self._parts['patched'].size,
        }

        if self.patches:
            ret |= {
                'original_file_size': self._parts['raw'].size,
                'original_rom_size': self._parts['raw'].size,
            }

        patches = []
        for patch in self.patches:
            path = self._info_path(patch.path)
            info = patch.info | {'path': path}
            if str(patch.name) == str(patch.path):
                info['name'] = path
            patches.append(info)

        ret |= {
            'patches': tuple(patches),
            'headers': {k: v.info for k, v in self.headers.items()},
        }

        return ret

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The data of the ROM that may be compared against records of individual files, as described for ROM.

           If patches were applied, the `patched` part is provided as a
           DERIVED view with the derivation `PATCHED`. Otherwise, the
           `raw` part is provided as a STORED view.'''
        if self.patches:
            data = self._parts['patched']
            derivations = frozenset({ViewDerivation.PATCHED})
            return (ROMView(name=data.name, role=ROMViewRole.DERIVED, data=data, part='patched', derivations=derivations),)

        data = self._parts['raw']
        return (ROMView(name=data.name, role=ROMViewRole.STORED, data=data, part='raw', path=self._stored_path(data)),)

    def _headerless_view(self: Self) -> ROMView:
        '''The view of the `data` part, for formats where it is the ROM data without a header or other added structure.'''
        data = self._parts['data']
        derivations = frozenset({ViewDerivation.HEADER_REMOVED})
        if self.patches:
            derivations |= {ViewDerivation.PATCHED}
        return ROMView(
            name=data.name, role=ROMViewRole.DERIVED, data=data, part='data', derivations=derivations,
            header_required=self.META.header_required,
        )

    def padding_candidates(self: Self) -> tuple[Padding, ...]:
        '''Return each padding that could turn the data of this ROM into that of a full dump, as described for ROM.

           Sizes above the maximum of the `file_size` of the format are left out.'''
        rules = self.META.trimming
        return () if rules is None or self.patches else rules.candidates(self, max_size=self.META.file_size.maximum)

    @property
    def patches(self: Self) -> Sequence[Patch]:
        '''A sequence of patch objects for patches applied to the ROM.

           The sequence is in the same order the patches were applied.'''
        return tuple(self.__foi.patches)

    def _auxiliary_files(self: Self) -> tuple[AuxiliaryFile, ...]:
        '''The auxiliary files of the ROM, including the patches detected for automatic softpatching.

           These are the patches that were actually applied when the ROM was
           opened with `autopatch=True`, or those discovered by
           get_autopatches() when it was opened with `autopatch=False` and
           the format supports softpatching.'''
        if self.__autopatch:
            role, paths = AuxiliaryRole.APPLIED_PATCH, tuple(patch.path for patch in self.__foi.autopatches)
        elif self.META.supports_softpatching:
            if self.__detected_autopatches is None:
                self.__detected_autopatches = get_autopatches(
                    self.__foi.node,
                    skip_formats=self.__skip_patch_formats,
                    skip_container_formats=self.skip_container_formats,
                )
            role, paths = AuxiliaryRole.UNAPPLIED_PATCH, self.__detected_autopatches
        else:
            role, paths = AuxiliaryRole.UNAPPLIED_PATCH, ()

        excluded = {self.primary_path, *self.secondary_paths}
        patches = (AuxiliaryFile(path=path, role=role) for path in paths)
        files: dict[Path, AuxiliaryFile] = {}

        for item in (*super()._auxiliary_files(), *patches):
            if item.path not in excluded:
                files.setdefault(item.path, item)

        return tuple(files.values())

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
        check_data = tuple(map(lambda x: x.name, filter(lambda x: (x.validator is not None and (not x.must_validate)), header.META.data)))

        if not check_data:
            return None

        for item in check_data:
            if header[item].valid is not None and not header[item].valid:
                return False

        return True

    @staticmethod
    def _header_size_mismatch_only(header: FixedHeader | VariableHeader) -> bool:
        '''Check whether the only failed validations of a header are ROM size checks.

           Returns True if at least one header data entry marked with
           size_check failed validation, and every other validated entry
           that is not required to validate passed or could not be
           validated.'''
        failed = tuple(filter(
            lambda x: x.validator is not None and not x.must_validate and header[x.name].valid is False,
            header.META.data,
        ))

        return bool(failed) and all(map(lambda x: x.size_check, failed))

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
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        '''Hook for additional validation of the matching of the ROM.

           This is called after all other format matching logic has
           run and will be passed a mapping of header names to parsed ROM headers, the
           ROM file itself, and the evaluation so far of the format
           matching. It should return a final verdict regarding the
           format match status.

           This primarily exists to support format matching where the
           exact format depends on the values of specific header fields,
           but can also be used for other types of extended checks
           as well.'''
        return result

    @classmethod
    def _finish_match(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
        *,
        ignore_extensions: bool,
    ) -> FormatMatch:
        '''Apply the header checks with the caller's extension policy available.'''
        return cls._extra_match_checks(headers, file, result)

    @classmethod
    def _probe_structure(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        '''Screen files for header parsing when the extension supplies no evidence.

           The stream is positioned at the start of the data and locked for the
           duration of the probe. Implementations should bound the amount of
           input they read and any decoding they perform. Returning False
           skips header parsing and rejects the match. Returning True only
           permits normal header validation. The default permits all files.'''
        return True

    @classmethod
    def _heuristic_match(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        '''Hook for heuristic matching of formats without headers.

           This is called only for formats without headers, on files
           whose extension matches the format and whose size is within
           the size constraints of the format. `file` is positioned at
           the start of the data and `size` is its size. Implementations
           need not restore the file position.

           It should return True if the contents of the file indicate
           that it is likely to be of the format, in which case the file
           is reported as a FormatMatch.HEURISTIC_MATCH. Implementations
           should keep their overhead low, and both false positives and
           false negatives are acceptable.

           The default implementation does not check anything and always
           returns False.'''
        return False

    @classmethod
    def _match_data(cls: type[FlatROM], file: ROBinary) -> ROBinary | None:
        '''Hook that returns the data that the headers have to be valid for, or None if the file is not of this format.

           This is called only if the file has all the required headers, so
           implementations can read any part of it. The default
           implementation returns the file. If it is overridden to leave out
           something that follows the ROM, _header_part() MUST return the
           same data.'''
        return file

    @classmethod
    def __parse_headers(
        cls: type[FlatROM], types: Iterable[type[FixedHeader | VariableHeader]], file: ROBinary, /,
    ) -> dict[str, FixedHeader | VariableHeader] | None:
        '''Read headers from a file, leaving out optional ones that are not valid, or return None if a required one is not valid.'''
        headers = {}

        for hdr in types:
            try:
                header = hdr(file)
            except BadHeader:
                if hdr.META.required:
                    return None
                continue

            headers[header.META.name] = header

        return headers

    @classmethod
    def _match_headerless(cls: type[FlatROM], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        '''Combine a headerless format's extension match with content checks.'''
        return FormatMatch.HEURISTIC_MATCH if cls._heuristic_match(file, size) else extension

    @classmethod
    def _match_format(
        cls: type[FlatROM],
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
        base_match = super()._match_format(
            file,
            patches=patches,
            autopatch=autopatch,
            skip_patch_formats=skip_patch_formats,
            skip_container_formats=skip_container_formats,
            patch_limits=patch_limits,
            ignore_extensions=ignore_extensions,
        )

        if base_match < FormatMatch.NO_MATCH:
            return base_match

        # Without headers there is no internal structure to confirm, so a
        # file whose extension does not match cannot match better than
        # NO_MATCH when extensions are considered, and there is no need to
        # open it.
        if not cls.META.headers and base_match == FormatMatch.NO_MATCH and not ignore_extensions:
            return base_match

        optional_headers = tuple(filter(lambda x: (not x.META.required), cls.META.headers))
        required_headers = tuple(filter(lambda x: (x.META.required), cls.META.headers))
        has_headers = True

        if isinstance(file, Path):
            file = open_file(
                file,
                patches=patches if cls.META.supports_softpatching else (),
                autopatch=autopatch and cls.META.supports_softpatching,
                skip_patch_formats=skip_patch_formats,
                skip_container_formats=skip_container_formats,
                patch_limits=patch_limits,
            )

        with preserve_stream_position(file.file):
            size = file.file.seek(0, os.SEEK_END)
            file.file.seek(0, os.SEEK_SET)

            if size not in cls.META.file_size:
                return FormatMatch.INVALID

            # Without headers there is no internal structure to confirm, so
            # the result MUST NOT exceed what the extension check established,
            # except through the heuristic check of the contents.
            if not cls.META.headers:
                return cls._match_headerless(file.file, size, base_match)

            if base_match == FormatMatch.NO_MATCH:
                if not cls._probe_structure(file.file, size):
                    return FormatMatch.NO_MATCH
                file.file.seek(0)

            if (headers := cls.__parse_headers(cls.META.headers, file.file)) is None:
                return FormatMatch.BAD_STRUCTURE

            if (data := cls._match_data(file.file)) is None:
                return FormatMatch.BAD_STRUCTURE

            if data is not file.file:
                # The headers are read again, as the size of the ROM is part of what they check.
                if (headers := cls.__parse_headers((hdr for hdr in cls.META.headers if hdr.META.name in headers), data)) is None:
                    return FormatMatch.BAD_STRUCTURE

            if optional_headers and not required_headers and len(headers) < len(optional_headers):
                has_headers = False

            valid = True
            size_mismatch = False

            for h in headers.values():
                v = cls._header_valid(h, data)

                # Failures of only ROM size checks are less severe than other validation failures.
                if v is False and cls._header_size_mismatch_only(h):
                    size_mismatch = True
                    v = True

                if v is not None:
                    valid = valid and v

            ret = FormatMatch.NO_MATCH

            match (base_match, has_headers, valid, size_mismatch):
                case (_, True, True, True):
                    ret = FormatMatch.SIZE_MISMATCH
                case (m, True, True, False) if m > FormatMatch.NO_MATCH:
                    ret = FormatMatch.FULL_MATCH
                case (_, True, True, False):
                    ret = FormatMatch.STRUCTURE_MATCH
                case (_, True, False, _):
                    ret = FormatMatch.PARTIAL_STRUCTURE_MATCH
                case (FormatMatch.EXTENSION_MATCH, False, False, _):
                    ret = FormatMatch.EXTENSION_MATCH
                case (FormatMatch.POSSIBLE_MATCH, False, False, _):
                    ret = FormatMatch.POSSIBLE_MATCH

            if ret <= FormatMatch.NO_MATCH or not headers:
                return ret

            return cls._finish_match(
                headers,
                file,
                ret,
                ignore_extensions=ignore_extensions,
            )


@dataclass(kw_only=True, frozen=True, slots=True)
class _HeaderROMMeta(_FlatROMMeta):
    '''Dataclass providing information about a HeaderROM format.

       Supports all the properties of the FlatROMMeta class, plus two
       additional properties.

       `copier_header` is a FixedHeader or VariableHeader class describing the actual
       copier header.

       `canonical_extension` is the extension of a file that only has the
       data after the copier header, or None if that data is not promised to
       be an exact dump, as described for ROM.canonical_data.

       The `headers` property should not include the `copier_header`,
       it will be automatically added if not already included.'''
    copier_header: type[FixedHeader | VariableHeader]
    canonical_extension: str | None = None

    def __post_init__(self: Self) -> None:
        if self.copier_header not in self.headers:
            object.__setattr__(self, 'headers', (
                self.copier_header,
            ) + self.headers)

    @property
    def info(self: Self) -> InfoDict:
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
       part contains the ROM data without the copier header.

       In addition to the subclass properties of FlatROM, `copier_header`
       is the FixedHeader or VariableHeader class, one of `headers`, of the
       copier header that the `data` part leaves out, and the optional
       `canonical_extension` the extension of a file without that header.
       Only set it if the `data` part is an exact dump for every ROM, or
       override `canonical_data` to return None for the others.'''
    __slots__ = ()
    META: ClassVar[_HeaderROMMeta]

    def __init__(
        self: Self,
        path: Path,
        /, *,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_patch_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        **kwargs: Any,
    ) -> None:
        super().__init__(
            path,
            patches=patches,
            autopatch=autopatch,
            skip_patch_formats=skip_patch_formats,
            skip_container_formats=skip_container_formats,
            **kwargs,
        )

        copier_name = self.META.copier_header.META.name
        copier_size = len(self.headers[copier_name].raw)
        self._parts['data'] = ROMFile(
            file=self._parts['patched'],
            name='ROM data',
            start=copier_size,
            size=self._parts['patched'].size - copier_size,
        )

    @property
    def _hash_components(self: Self) -> Mapping[str, ROBinary]:
        return {'raw': self._parts['data']}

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
        file_size: FileSizeConstraint = FileSizeConstraint(),
        headers: tuple[type[FixedHeader | VariableHeader], ...] | tuple[Never] = tuple(),
        copier_header: type[FixedHeader | VariableHeader] | None = None,
        canonical_extension: str | None = None,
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
            converter=converter,
            file_size=file_size,
            headers=headers,
            copier_header=copier_header,
            canonical_extension=canonical_extension,
            **kwargs,
        )

    @property
    def info(self: Self) -> InfoDict:
        copier_name = self.META.copier_header.META.name
        copier_size = len(self.headers[copier_name].raw)

        return super().info | {
            'rom_size': self._parts['data'].size,
            'original_rom_size': self._parts['raw'].size - copier_size,
        }

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The data of the ROM that may be compared against records of individual files, as described for ROM.

           In addition to the views provided by FlatROM, the `data` part is
           provided as a DERIVED view if the copier header is not empty.
           Its derivations are `HEADER_REMOVED`, and `PATCHED` if patches
           were applied.'''
        views = super().match_views

        if self._parts['data'].size != self._parts['patched'].size:
            views += (self._headerless_view(),)

        return views

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The data without the copier header, as described for ROM, if the format declares a `canonical_extension` and the header is not empty.'''
        ending = self.META.canonical_extension

        if ending is None or self._parts['data'].size == self._parts['patched'].size:
            return None

        return CanonicalData(files=(CanonicalFile(view=self._headerless_view(), ending=ending),))

    @property
    def copier_header(self: Self) -> FixedHeader | VariableHeader:
        '''Quick reference to the copier header.'''
        return self.headers[self.META.copier_header.META.name]


def convert_strip_header(rom: ROM, target: Path) -> None:
    '''Converter function that writes the `data` part of a ROM.

       It strips copier/emulator headers from HeaderROM instances, and
       restores the full dump of ROMs that Rom Weaver trimmed.'''
    data = rom['data']
    with new_output(target) as t, preserve_stream_position(data):
        data.seek(0, os.SEEK_SET)
        copy_file_data(data, t)
