# Copyright (c) 2025-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base ROM type for frit.'''

import sys

from abc import ABC, ABCMeta, abstractmethod
from collections.abc import Collection, Container, Hashable, Iterable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field as dc_field
from enum import StrEnum, unique
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, TypeVar, cast
lazy import os
lazy import types

lazy from pathlib import Path, PurePath
lazy from threading import Lock
lazy from types import TracebackType
lazy from unicodedata import normalize

from .convert import ROMConverter
from ..types.format import PRIORITY_DEFAULT, CompoundFormat, FormatBase, FormatMatch, InvalidFormat, _FormatMeta
from ..types.info import InfoDict, ObjectInfo, SafeInfoProp
lazy from .exceptions import ROMTooSmall
lazy from .hash import DeferredHash, FullHash, Hashes, select_hashes
lazy from ..file import FileObjectInfo, FileSource, file_source
lazy from ..file.naming import REGISTRY as NAME_REGISTRY
lazy from ..file.node import Archive, ArchiveMemberFile, CompressedFile, Node, get_node, join_archive_member, join_sibling
lazy from ..plugin import conversion_defaults
lazy from ..registry import FORMAT_REGISTRY
lazy from ..types.exceptions import FRITException
lazy from ..util import _read_ahead, file_size, has_extension, stream_lock

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

    from .convert import ConversionOptionInput
    from .hash import ContainerHash, RecordedDigest
    from .optical.chd.file import CHDTuning
    from .trim import Padding, TrimRules
    from ..file.patch import Patch
    from ..types.file import ROBinary


_SKIP_INFO_HASHES: Final = ContextVar('frit_skip_rom_info_hashes', default=False)


@unique
class AuxiliaryRole(StrEnum):
    '''What an auxiliary file of a ROM is, as described for ROM.auxiliary_files.

       `APPLIED_PATCH` is a softpatch that was applied to the data of the
       loaded ROM, so a program that also applies it to a copy of that data
       would do so twice. `UNAPPLIED_PATCH` is a softpatch that was found for
       the ROM, but was not applied. `OTHER` is any file that is not a patch,
       such as a configuration overlay.'''
    APPLIED_PATCH = 'applied-patch'
    UNAPPLIED_PATCH = 'unapplied-patch'
    OTHER = 'other'


@dataclass(kw_only=True, frozen=True, slots=True)
class AuxiliaryFile:
    '''An auxiliary file of a ROM: its path, and what it is.'''
    path: Path
    role: AuxiliaryRole


def _auxiliary_key(path: Path, /) -> str:
    '''Return a key that is equal for paths that differ only in case, Unicode normalization, or redundant components.'''
    return normalize('NFD', normalize('NFD', os.path.normpath(path)).casefold())


@unique
class ROMMedia(StrEnum):
    '''Enumeration of standard ROM media types.

       The values are terse user-friendly descriptions of the media types.

       Optical and magnetic media are covered by separate enumerations
       in frit.core.rom.optical.base and frit.core.rom.magnetic.base respectively.

       `UNKNOWN` specifically indicates that the media type cannot be determined.'''
    UNKNOWN = 'Unknown'
    CARTRIDGE = 'Cartridge'
    DIGITAL_FILE = 'Digital File'
    DIGITAL_DIR = 'Digital Directory'
    DIGITAL_ARCHIVE = 'Digital Archive'
    FIRMWARE = 'System Firmware'


@dataclass(kw_only=True, frozen=True, slots=True)
class ROMTuning:
    '''Optional performance settings declared as `tuning` on a ROM format.

       A CHD-backed format can pass `cls.META.tuning.chd` to its CHD loader
       to override the CHDTuning used for reads and logical hashing.'''
    chd: CHDTuning | None = None


@dataclass(kw_only=True, frozen=True, slots=True)
class _ROMMeta(_FormatMeta):
    platform: str
    media: tuple[str, ...]
    ra_hash: type[DeferredHash | FullHash]
    lr_crc: type[DeferredHash | FullHash]
    supports_softpatching: bool
    converter: ROMConverter | None = dc_field(default_factory=ROMConverter)
    multi_file: bool = False
    multi_image: bool = False
    tuning: ROMTuning = ROMTuning()
    libretro_derived_id: type[DeferredHash | FullHash] | None = None
    trimming: TrimRules | None = None
    header_required: bool = True

    @property
    def info(self: Self) -> InfoDict:
        '''User-facing format information.

           `convertible_to` holds the IDs of the registered formats that this
           format can be converted to, and `convertible_from` holds the IDs of
           the formats that can be converted to this format.
           `conversion_options` describes the options accepted when
           converting to this format by name.'''
        return super().info | {
            'platform': self.platform,
            'media': self.media,
            'multi_file': self.multi_file,
            'multi_image': self.multi_image,
            'supports_softpatching': self.supports_softpatching,
            'convertible_to': frozenset(
                fmt.META.id for fmt in FORMAT_REGISTRY.formats.values()
                if fmt.META.converter is not None and self.id in fmt.META.converter.formats
            ),
            'convertible_from': frozenset() if self.converter is None else self.converter.formats,
            'conversion_options': {} if self.converter is None else self.converter.info,
        }


class FileSizeConstraint(ObjectInfo, Container, Hashable):
    '''Represents constraints on file size for a ROM file.

       This is functionally a specialized range() type.

       Checking whether a given file size meets the constraints is done
       by simply testing for membership within the constraint.'''
    __slots__ = (
        '__align',
        '__max',
        '__min',
        '__offset',
    )

    def __init__(
        self: Self,
        /, *,
        minimum: int = 1,
        maximum: int = sys.maxsize,
        alignment: int = 1,
        alignment_offset: int = 0,
    ) -> None:
        self.__min = minimum
        self.__max = maximum
        self.__align = alignment
        self.__offset = alignment_offset

    def __contains__(self: Self, value: Any) -> bool:
        return (
            isinstance(value, int) and
            value >= self.__min and
            value <= self.__max and
            (value - self.__offset) % self.__align == 0
        )

    def __eq__(self: Self, other: Any) -> bool:
        if isinstance(other, FileSizeConstraint):
            if other.minimum == self.minimum and \
               other.maximum == self.maximum and \
               other.alignment == self.alignment and \
               other.alignment_offset == self.alignment_offset:
                return True

        return False

    def __hash__(self: Self) -> int:
        return hash((
            self.__min,
            self.__max,
            self.__align,
            self.__offset,
        ))

    @property
    def minimum(self: Self) -> int:
        return self.__min

    @property
    def maximum(self: Self) -> int:
        return self.__max

    @property
    def alignment(self: Self) -> int:
        return self.__align

    @property
    def alignment_offset(self: Self) -> int:
        return self.__offset

    @property
    def info(self: Self) -> InfoDict:
        return {
            'minimum_size': self.__min,
            'maximum_size': self.__max,
            'alignment': self.__align,
            'alignment_offset': self.__offset,
        }


class ROMPart(ABC):
    '''Base class representing part of a ROM.

       Provides a basic seekable file-like interface for reading the
       data from this part of the ROM.'''
    __slots__ = ()

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        pass

    @abstractmethod
    def read(self: Self, size: int = -1) -> bytes: ...

    @abstractmethod
    def seek(self: Self, offset: int, whence: int = 0) -> int: ...

    @abstractmethod
    def tell(self: Self) -> int: ...

    @property
    @abstractmethod
    def size(self: Self) -> int: ...

    @property
    @abstractmethod
    def name(self: Self) -> str: ...


class ROMFSFile(ROMPart):
    '''Base class representing a file within a ROMFSImage.'''
    __slots__ = ()

    @property
    def metadata(self: Self) -> Mapping[str, object]:
        '''Additional filesystem metadata, with ISO 8601 strings for valid recorded timestamps.

           Missing or invalid timestamps are omitted. Local times have no timezone
           suffix, and date-only values retain their original precision.
        '''
        return frozendict()

    @property
    @abstractmethod
    def fs_image(self: Self) -> ROMFSImage:
        '''The ROMFSImage that contains this file.'''


class ROMFSDir(ABC):
    '''Base class representing a directory within a ROMFSImage.'''
    __slots__ = ()

    @property
    def metadata(self: Self) -> Mapping[str, object]:
        '''Additional filesystem metadata, with ISO 8601 strings for valid recorded timestamps.

           Missing or invalid timestamps are omitted. Local times have no timezone
           suffix, and date-only values retain their original precision.
        '''
        return frozendict()

    @property
    @abstractmethod
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        '''A mapping of names of child objects to ROMFSDir and ROMFSFile objects.'''

    @property
    @abstractmethod
    def fs_image(self: Self) -> ROMFSImage:
        '''The ROMFSImage that contains this directory.'''

    @property
    @abstractmethod
    def name(self: Self) -> str: ...


class ROMFSImage(ROMPart, ROMFSDir):
    '''Base class representing a filesystem embedded in a ROM.

       Implementations are expected to provide the same seekable file-like interface as a regular ROMPart for direct access to the underlying
       filesystem data, and act as the ROMFSDir for the root directory of the filesystem, whose children are ROMFSDir and ROMFSFile
       objects.'''
    __slots__ = ()


class ROMFile(ROMPart):
    '''ROMPart wrapper around a binary file-like object or a region of one.

       Reads never return data outside the region from `start` to
       `start + size` of the underlying file. If the file ends before the
       end of the region, the region is shortened to end with the file.
       Seeking past the end of the region is allowed, and reads there
       return no data. Seeking to a negative position raises ValueError.

       The position of the underlying file is preserved by the
       constructor, but not by reads. Positioning and reading the
       underlying file is done while holding its
       frit.core.util.stream_lock(), so several views of one file can be
       read from different threads. __weakref__ is included in __slots__ so
       that views can be passed to stream_lock() as the file of other views.'''
    __slots__ = (
        '__file',
        '__lock',
        '__name',
        '__size',
        '__start',
        '__offset',
        '__weakref__',
    )

    def __init__(
        self: Self,
        /, *,
        file: ROBinary | ROMPart,
        name: str,
        start: int = 0,
        size: int = -1,
        allow_empty: bool = False,
    ) -> None:
        if start < 0 or (size < 0 and size != -1):
            raise ValueError('Start and size must be nonnegative, or size must be -1')

        self.__file = file
        self.__lock = stream_lock(file)
        self.__name = name
        self.__start = start
        self.__offset = 0

        with self.__lock:
            cur = file.tell()

            try:
                file_sz = file.seek(0, 2)
            finally:
                file.seek(cur, 0)

        if start > file_sz or (start == file_sz and (size > 0 or file_sz == 0 and size != 0 and not allow_empty)):
            raise ROMTooSmall

        max_size = file_sz - start
        if size == -1:
            self.__size = max_size
        else:
            self.__size = min(size, max_size)

    @property
    def _overlap_hashing(self: Self) -> bool:
        return getattr(self.__file, '_overlap_hashing', False) is True

    def _read_ahead(self: Self, *, stop: int | None, keep_threads: int) -> AbstractContextManager[None]:
        end = self.__size if stop is None else min(stop, self.__size)
        return _read_ahead(self.__file, stop=self.__start + end, keep_threads=keep_threads)

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.__size - self.__offset)
        size = remaining if size is None or size < 0 else min(size, remaining)

        if size == 0:
            return b''

        with self.__lock:
            self.__file.seek(self.__start + self.__offset, 0)
            ret = self.__file.read(size)

        self.__offset += len(ret)
        return ret

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                new = offset
            case 1:
                new = self.__offset + offset
            case 2:
                new = self.__size + offset
            case _:
                raise ValueError

        if new < 0:
            raise ValueError('Negative seek position')

        self.__offset = new
        return self.__offset

    def tell(self: Self) -> int:
        return self.__offset

    @property
    def size(self: Self) -> int:
        return self.__size

    @property
    def name(self: Self) -> str:
        return self.__name

    @property
    def data_source(self: Self) -> FileSource | None:
        '''The FileSource of the wrapped file, as described for frit.core.file.SourcedFile.

           A ROMFile presents all of the data of the wrapped file when
           exposing the entire file, so it shares the source of that file.
           Regions that do not cover the whole file have no data source.'''
        if self.__start == 0 and self.__size == self._file_size():
            return file_source(self.__file)

        return None

    def _presents(self: Self, file: ROBinary | ROMPart) -> bool:
        '''Whether this presents exactly the data of `file`, as a view of all of it.'''
        return self.__file is file and self.__start == 0 and self.__size == self._file_size()

    def _file_size(self: Self) -> int:
        return file_size(self.__file)


@unique
class ROMViewRole(StrEnum):
    '''How the data presented by a ROMView relates to the files the ROM was loaded from.

       `STORED` views present the data of a file exactly as it is stored.

       `DERIVED` views present data that is not stored as a file as-is, such
       as the ROM data with a copier header removed, the data with patches
       applied, or files extracted from a compressed disc image. When
       patches are applied, matching uses derived views of the patched
       data.'''
    STORED = 'stored'
    DERIVED = 'derived'


@unique
class ViewDerivation(StrEnum):
    '''How the data presented by a DERIVED ROMView differs from the files the ROM was loaded from.

       `PATCHED` data has patches applied. `HEADER_REMOVED` data leaves out
       a header or other structure added to the ROM data, such as a copier
       header. `EXTRACTED` data comes from inside a disc image or bundle.
       `DECOMPRESSED` data comes from a compressed file that is not a disc
       image. `PADDING_RESTORED` data ends with padding that was trimmed from
       the ROM, as described in frit.core.rom.trim.'''
    PATCHED = 'patched'
    HEADER_REMOVED = 'header_removed'
    EXTRACTED = 'extracted'
    DECOMPRESSED = 'decompressed'
    PADDING_RESTORED = 'padding_restored'


@dataclass(kw_only=True, frozen=True, slots=True)
class ROMView:
    '''Data of a ROM that may be compared against records of individual files, such as those in DAT files.

       `name` is the name of the file holding the data, or of the file it
       would be extracted to, and is informational only. `role` indicates
       how the data relates to the stored files. `data` presents the data
       itself. `part` is the name of the ROM part presenting the data, or
       None if the data is not exposed as a part.

       `derivations` holds every way in which the data differs from the
       stored files, such as both `PATCHED` and `HEADER_REMOVED` for
       patched data without its copier header. It is empty for STORED
       views, and DERIVED views should always state at least one.

       `path` is the path of the file, which may be a member of an archive,
       whose whole contents the view presents unchanged. It is None if
       there is no such file or it is not known, as for DERIVED views and
       for the data of a file in a compressed format such as gzip.

       For HEADER_REMOVED views, header_required defaults to True so a
       writer only strips headers known to be redundant in safe mode.'''
    name: str
    role: ROMViewRole
    data: ROMPart
    part: str | None = None
    derivations: frozenset[ViewDerivation] = frozenset()
    path: Path | None = None
    header_required: bool = True


@dataclass(kw_only=True, frozen=True, slots=True)
class CanonicalFile:
    '''A file of the canonical form of a ROM.

       `view` is one of the ROM.match_views, and presents the data of the
       file. `ending` is what follows the name of the ROM in the name of
       the file, such as `.sfc` or ` (Track 2).bin`.'''
    view: ROMView
    ending: str


@dataclass(kw_only=True, frozen=True, slots=True)
class CanonicalData:
    '''The canonical form of a ROM, as returned by ROM.canonical_data.

       `files` lists its files in order. `sheets` holds the extensions of
       sheets that belong to it, but whose original contents are not known,
       such as `.cue`.'''
    files: tuple[CanonicalFile, ...]
    sheets: tuple[str, ...] = ()


def _is_file_part(name: str) -> bool:
    '''Return True if a ROM part name is one of `file01` through `file99`.'''
    return len(name) == 6 and name.startswith('file') and name[4:].isdigit()


_R = TypeVar('_R')


class _ROMType(ABCMeta):
    '''Metaclass for ROM types.

       When a ROM type is instantiated with the path of an archive as a
       whole as its first positional argument, the path is replaced with
       the path of the member of the archive that holds the ROM, as
       described for ROM._resolve_path().'''

    def __call__(cls: type[_R], *args: Any, **kwargs: Any) -> _R:
        if args and isinstance(args[0], Path):
            args = (cast('type[ROM]', cls)._resolve_path(args[0], **kwargs), *args[1:])

        return cast(_R, type.__call__(cls, *args, **kwargs))


class ROM(
    FormatBase, ObjectInfo, Mapping[str, ROMPart], ABC,
    metaclass=_ROMType,
    meta=_ROMMeta,
    base=True,
):
    '''Base class for ROM types.

       Provides a Mapping of names to associated parts of the
       ROM. Subclasses may choose to provide properties to access
       specific, well-defined, parts of the ROM directly in a typed
       manner.

       Recognized top-level filesystems are also exposed as named parts `fs0`,
       `fs1`, and so on, numbered consecutively from zero in the order in which
       they are organized in the ROM. Disks, partitions, or tracks without a
       recognized filesystem do not consume an index. These parts reference
       the same filesystem objects exposed by any existing parts or properties.
       Nested filesystems do not receive their own `fsX` parts, and ROMs with
       no recognized filesystems have no `fsX` parts.

       The following subclass parameters are supported:

       - `name` is a user-friendly name for the format. This should include
       the name of the platform the ROM is for.

       - `id` is a unique ID for the format type. The ID may only
       contain lowercase ASCII characters, the ASCII digits 0-9, '-',
       '_', or '.', and the first character must be a letter or digit.
       Format IDs should be kept terse but descriptive. If there is a
       de-facto standard abbreviation for the platform name the ROM is
       for, that should be included in the format name. If more than
       one format exists for a platform, all formats for that platform
       should share a common prefix.

       - `aliases` is an optional frozenset of format ID aliases that
       should map to this format. Aliases have the same restrictions
       that format IDs do.

       - `file_extensions` is a frozenset of file extensions that are
       used for the ROM format. If the format is a multi-file format,
       then only the extensions for the primary file should be listed
       (for example, for optical media formats that support bin/cue,
       only '.cue' should be listed).
       An extension may consist of more than one part, such as
       '.p8.png', in which case it only matches file names that end
       with all of its parts.

       - `platform` is a string describing the platform the ROM is for.

       - `media_types` is a tuple of strings describing the media format for the ROM.

       - `ra_hash` is a DeferredHash or FullHash class that implements the
       RetroAchievements hash for the ROM format.

       - `lr_crc` is a DeferredHash or FullHash class that implements the libretro
       'crc32' ID for the ROM format.

       - `libretro_derived_id` is an optional DeferredHash or FullHash class that
       implements the libretro ID that the data of the ROM would have in a
       format that RetroArch's database scanner recognizes for the platform.
       It only has to be given for formats for which this can differ from
       `lr_crc`, which is used if it is None. Like the other parameters, it
       is not inherited by subclasses.

       - `supports_softpatching` is a boolean indicating whether frit
       supports softpatching of this ROM format.

       - `converter` is an optional ROMConverter instance describing conversion from
       other formats to this format.

       - `multi_file` is a boolean indicating whether a ROM in this format
       may consist of more than one file. It defaults to False.

       - `multi_image` is a boolean indicating whether a ROM in this format
       may be part of a collection of multiple ROMs for the same software
       that must be loaded together to run (as opposed to booting off
       of one ROM and then swapping them at runtime). Defaults to False.

       - `tuning` is an optional ROMTuning instance with performance
       settings for the format, such as those for CHD-backed formats.

       - `trimming` is an optional TrimRules instance describing how to restore
       the padding that was trimmed from a ROM in this format. Without it,
       ROMs in the format are never treated as trimmed. Like the other
       parameters, it is not inherited by subclasses.

       - `priority` and `fallback` are passed on to FormatBase, as
       described there.

       A ROM type may be instantiated with the path of an archive as a
       whole instead of the path of a member of it, in which case the
       member holding the ROM is found with _resolve_path() and loaded
       instead. Format detection for single-file formats checks the
       members of an archive with the registry, and their
       _match_format() hooks report FormatMatch.UNDETECTABLE for an
       archive as a whole. For multi-file formats, file_match() checks
       the primary file of the ROM within an archive instead, as found by
       _primary_member(). Whole-set formats keep the archive or directory itself and inspect its member listing.
       '''
    __slots__ = (
        '_parts',
        '__path',
        '__hashes',
        '__hashes_lock',
        '__skip_container_formats',
        '__untrimmed',
        '__untrimmed_lock',
    )

    META: ClassVar[_ROMMeta]
    #: Whole-set formats consume a directory or archive as one ROM. As their matches are cached as described for
    #: FormatBase.file_match(), their _match_format() MUST record every path it reads without get_node(), such as
    #: nested directories it lists, with frit.core.util.record_path_dependency().
    whole_set: ClassVar[bool] = False

    #: How the `data` part differs from the stored files, for the views provided by the default match_views.
    _DATA_DERIVATION: ClassVar[ViewDerivation] = ViewDerivation.EXTRACTED

    def __init__(
        self: Self,
        path: Path,
        *,
        skip_container_formats: Collection[str] = (),
        **kwargs: Any,
    ) -> None:
        self._parts: dict[str, ROMPart] = dict()
        self.__path = path
        self.__hashes: Hashes | None = None
        self.__hashes_lock = Lock()
        self.__skip_container_formats = frozenset(skip_container_formats)
        self.__untrimmed: dict[str, ROMPart] = {}
        self.__untrimmed_lock = Lock()

    @classmethod
    def __init_subclass__(
        cls: type[ROM],
        /, *,
        meta: type[_ROMMeta] = _ROMMeta,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        platform: str | None = None,
        media_types: tuple[str, ...] = (),
        ra_hash: type[DeferredHash | FullHash] | None = None,
        lr_crc: type[DeferredHash | FullHash] | None = None,
        supports_softpatching: bool | None = None,
        converter: ROMConverter | None = None,
        multi_file: bool = False,
        multi_image: bool = False,
        tuning: ROMTuning = ROMTuning(),
        libretro_derived_id: type[DeferredHash | FullHash] | None = None,
        trimming: TrimRules | None = None,
        header_required: bool = True,
        **kwargs: Any,
    ) -> None:
        if not base:
            if not media_types:
                raise RuntimeError('At least one media type must be defined.')
            elif len(media_types) > 1 and cls.media is ROM.media:
                raise RuntimeError('Child classes of ROM must override the `media` property if they specify more than one media type.')
            elif ROMMedia.UNKNOWN in media_types:
                raise RuntimeError('ROMMedia.UNKNOWN should not be specified as a supported media type.')

        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            platform=platform,
            media=media_types,
            ra_hash=ra_hash,
            lr_crc=lr_crc,
            supports_softpatching=supports_softpatching,
            converter=converter,
            multi_file=multi_file,
            multi_image=multi_image,
            tuning=tuning,
            libretro_derived_id=libretro_derived_id,
            trimming=trimming,
            header_required=header_required,
            **kwargs,
        )

    def __contains__(self: Self, key: Any) -> bool:
        return key in self._parts

    def __len__(self: Self) -> int:
        return len(self._parts)

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self._parts)

    def __getitem__(self: Self, key: str) -> ROMPart:
        '''Return the part of the ROM with the given name.

           This includes the parts that hold the full data for the candidates
           that padding_candidates() returns, which are built when they are
           first asked for. They are not included when iterating over the
           names of the parts, or when checking for a name.

           Raises KeyError if there is no such part.'''
        if (part := self._parts.get(key)) is not None:
            return part

        with self.__untrimmed_lock:
            part = self.__untrimmed.get(key)

        if part is None:
            # The lock is not held here, as finding the candidates reads the ROM.
            rules = self.META.trimming
            if rules is None or (part := rules.padded_part(self, key)) is None:
                raise KeyError(key)

            with self.__untrimmed_lock:
                part = self.__untrimmed.setdefault(key, part)

        return part

    def padding_candidates(self: Self) -> tuple[Padding, ...]:
        '''Return each padding that could turn the data of this ROM into that of a full dump.

           The ROM need not be trimmed, so candidates have to be confirmed,
           such as with the hashes in a DAT. There are none if the format has
           no `trimming` rules, or if patches are applied.

           The default implementation returns those of the rules. Formats
           whose files record the padding can override it, but MUST also have
           rules, which give the part of the ROM that lacks the padding.'''
        rules = self.META.trimming
        return () if rules is None or self._has_distinct_patch() else rules.candidates(self)

    def untrimmed_view(self: Self, padding: Padding) -> ROMView:
        '''Return a view of the full data for one of the candidates that padding_candidates() returns.

           It is not one of match_views, as it is not known to be right.
           Raises ValueError if the padding is not one of the candidates.'''
        rules = self.META.trimming
        if rules is None or padding not in self.padding_candidates():
            raise ValueError(f'Not a possible padding for {self.path}: {padding}')

        part = self[padding.part]
        return ROMView(
            name=part.name,
            role=ROMViewRole.DERIVED,
            data=part,
            part=padding.part,
            derivations=rules.derivations | {ViewDerivation.PADDING_RESTORED},
        )

    @property
    @abstractmethod
    def _hash_data(self: Self) -> ROMPart | None:
        '''The format's default byte stream for RetroAchievements and libretro identifiers.'''

    @property
    def _whole_hash_data(self: Self) -> ROMPart | None:
        '''The entire ROM byte stream, if it can be represented as one stream.'''
        meta = getattr(type(self), 'META', None)
        if meta is not None and meta.multi_file:
            return None
        for name in ('patched', 'raw'):
            if name in self._parts:
                return self._parts[name]
        return self._hash_data

    @property
    def _hash_components(self: Self) -> Mapping[str, ROBinary]:
        '''The streams for individually hashed components of this ROM.

           If a patch suppresses the default stored views, still hash
           those components alongside any stored views supplied by the
           format. Format-supplied views take precedence by name.'''
        if not self.META.multi_file:
            return {}

        views = self.match_views
        if self._has_distinct_patch():
            views = (*self._default_views(), *views)
        return {view.name: view.data for view in views if view.role is ROMViewRole.STORED}

    def _has_distinct_patch(self: Self) -> bool:
        '''Whether the patched part is distinct from the raw part.'''
        raw = self._parts.get('raw')
        patched = self._parts.get('patched')
        if patched is None or patched is raw:
            return False

        source = file_source(patched)
        return source is None or source != file_source(raw)

    @property
    def _stores_whole_hash_data(self: Self) -> bool:
        '''Whether the data stored at the path of this ROM, once its containers are decoded, is exactly its whole hash data.

           The default implementation returns False. Formats that return
           True let the standard digests of the ROM be taken from the
           digests recorded by the container that stores it.'''
        return False

    def _member_digests(self: Self, node: Node) -> dict[str, RecordedDigest]:
        '''Return the digests recorded for `node` by its archive, keyed as in the container property of Hashes.'''
        if not isinstance(node, ArchiveMemberFile):
            return {}
        return {f'{node.member_path}:{name}': digest for name, digest in node.archive.member_digests(node.member_path).items()}

    def _stream_storage_digests(self: Self, stream: object) -> dict[str, RecordedDigest]:
        '''Return the digests an archive records for the member whose data `stream` presents unchanged.

           A stream presents a member unchanged if its data source, as
           described for frit.core.file.file_source(), is the whole member
           with no patches requested and autopatching not requested.'''
        source = file_source(stream)
        if source is None or source[2] or source[3]:
            return {}
        return self._member_digests(get_node(source[0], skip_container_formats=source[5]))

    @property
    def _whole_storage_digests(self: Self) -> Mapping[str, RecordedDigest]:
        '''The unverified digests that the container of this ROM records for its whole hash data.

           The keys are the names the digests have in the container
           property of Hashes. These are the digests of the file at the
           path of a single-file ROM for which _stores_whole_hash_data is
           True, or otherwise those of the archive member that the whole
           hash data presents unchanged.'''
        if not self.META.multi_file and self._stores_whole_hash_data:
            return self._member_digests(get_node(self.path, skip_container_formats=self.skip_container_formats))
        whole = self._whole_hash_data
        return {} if whole is None else self._stream_storage_digests(whole)

    @property
    def _component_storage_digests(self: Self) -> Mapping[str, Mapping[str, RecordedDigest]]:
        '''The unverified digests that archives record for the components in _hash_components, by component name.

           Only components whose streams present an archive member
           unchanged are included, as described for
           _stream_storage_digests().'''
        return {
            name: digests for name, stream in self._hash_components.items()
            if (digests := self._stream_storage_digests(stream))
        }

    @property
    def _hash_container(self: Self) -> Mapping[str, ContainerHash]:
        '''The recorded and verified storage checksums for this ROM.

           Archive members with digests in _whole_storage_digests or
           _component_storage_digests are left out, as Hashes reports
           them itself.'''
        result: dict[str, ContainerHash] = {}
        recorded = (self._whole_storage_digests, *self._component_storage_digests.values())
        covered = {key.rpartition(':')[0] for digests in recorded for key in digests}
        for path in self._storage_hash_paths:
            node = get_node(path, skip_container_formats=self.skip_container_formats)
            if isinstance(node, ArchiveMemberFile):
                if node.member_path not in covered:
                    result.update(
                        (f'{node.member_path}:{name}', digest)
                        for name, digest in node.archive.member_hashes(node.member_path).items()
                    )
            elif isinstance(node, CompressedFile):
                result.update((f'{node.name}:{name}', digest) for name, digest in node.recorded_hashes().items())
        return result

    def _sibling_path(self: Self, name: str) -> Path:
        '''The path of a file of the ROM given by its name relative to the directory holding the path of the ROM.

           `.` and `..` components are resolved lexically, as for
           os.path.normpath(), so that the path is the one the file is found
           at when the directory holding it is listed.'''
        return Path(os.path.normpath(join_sibling(self.path.parent, name, self.skip_container_formats)))

    def _stored_path(self: Self, stream: object) -> Path | None:
        '''The path of the file whose whole contents `stream` presents unchanged, or None if there is none or it is not known.

           The file is identified by the data source of the stream, as
           described for frit.core.file.file_source(). Files other than
           the one at the path of the ROM are given as for _sibling_path().'''
        source = file_source(stream)
        if source is None or source[2] or source[3]:
            return None

        path = source[0]
        try:
            node = get_node(path, skip_container_formats=source[5])
        except (FRITException, OSError, ValueError):
            # The file was changed or removed after it was opened.
            return None

        if isinstance(node, CompressedFile):
            return None
        return path if path == self.path else Path(os.path.normpath(path))

    @property
    def _storage_hash_paths(self: Self) -> tuple[Path, ...]:
        '''The source paths of the files that make up the ROM.'''
        if self.META.multi_file:
            if self.whole_set:
                return tuple(self.path / name for name in self)
            return tuple(self._sibling_path(name) for name in self._hash_components)
        return (self.path,)

    @property
    def size(self: Self) -> int | None:
        '''The size in bytes of the data the standard digests are computed over.

           This is None for a ROM with no single byte stream, such as an
           arcade ROM set.'''
        part = self._whole_hash_data
        return None if part is None else part.size

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The data of the ROM that may be compared against records of individual files, such as those in DAT files.

           Views are listed with STORED views first. Views that would
           present the same data as an earlier view should be left out, so
           that the same data does not have to be hashed twice.

           The default implementation provides the `raw` part and the
           `file01` through `file99` parts in order as STORED views. A
           `patched` part with a different data source replaces all of
           these with a DERIVED view. When either source is unknown,
           the parts are distinct if they are different objects.
           The `data` part remains eligible as a DERIVED view.

           STORED views have a `path` if they present a whole file
           unchanged. The derivation of the `data` part is `EXTRACTED`
           unless the format sets another one, together with `PATCHED`
           if there is a distinct `patched` part.

           Absent parts and parts with the same object or known data
           source as an earlier view are omitted (see
           frit.core.file.file_source()). Subclasses should override this
           property where it does not describe their data accurately.'''
        return self._default_views(include_stored=not self._has_distinct_patch())

    def _default_views(self: Self, *, include_stored: bool = True) -> tuple[ROMView, ...]:
        '''Build and deduplicate the views for the default ROM parts.'''
        candidates = []
        if include_stored:
            candidates.append(('raw', ROMViewRole.STORED))
            candidates.extend((name, ROMViewRole.STORED) for name in sorted(filter(_is_file_part, self._parts)))
        candidates.extend((('patched', ROMViewRole.DERIVED), ('data', ROMViewRole.DERIVED)))
        patched = frozenset({ViewDerivation.PATCHED}) if self._has_distinct_patch() else frozenset()
        derivations = {'patched': patched, 'data': patched | {self._DATA_DERIVATION}}
        views: list[ROMView] = []
        seen: set[FileSource] = set()

        for name, role in candidates:
            part = self._parts.get(name)

            if part is None or any(view.data is part for view in views):
                continue

            source = file_source(part)

            if source is not None:
                if source in seen:
                    continue

                seen.add(source)

            views.append(ROMView(
                name=part.name,
                role=role,
                data=part,
                part=name,
                derivations=derivations.get(name, frozenset()),
                path=self._stored_path(part) if role is ROMViewRole.STORED else None,
            ))

        return tuple(views)

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The files of the ROM in their canonical form, or None if its format makes no promise about it.

           This is the data without copier or emulator headers, or unpacked
           from a disc image or compressed file. The data of each file MUST
           be exactly that of the original file, as DATs are generated from
           it, and no check can find wrong data. A format has to return None
           for an individual ROM for which this is not the case, and for one
           that is stored in this form already.

           The default implementation returns None.'''
        return None

    @property
    def match_unreproducible(self: Self) -> frozenset[str]:
        '''Extensions of files that a record of the ROM may include, but that the ROM cannot reproduce exactly.

           For example, a disc image extracted from a CHD file comes with a
           regenerated CUE sheet that need not match the original one, so
           `.cue` is included for such images. Records of files with these
           extensions should not count against the ROM when comparing the
           files of the ROM against the records of a set of files.

           The default implementation returns an empty set.'''
        return frozenset()

    @property
    def libretro_derived_id_first(self: Self) -> bool:
        '''Whether databases are searched for the derived libretro ID of the ROM before its libretro ID.

           Only one of the two is needed if it is found, so this should be
           True for ROMs whose libretro ID is expensive to compute, but
           not expected to be recorded in the databases of libretro, such as
           the CRC32 of a compressed disc image. It has no effect if the
           format has no `libretro_derived_id`.

           The default implementation returns False.'''
        return False

    @property
    def path(self: Self) -> Path:
        '''The path used to load the ROM.'''
        return self.__path

    @property
    def primary_path(self: Self) -> Path:
        '''The path of the file that the ROM is read from first, which is normally the path used to load it.

           Formats whose ROMs can be loaded from a file other than their
           first, such as a later file of a split image, return the path of
           the first file here, so that the ROMs loaded from each of the
           files can be recognized as the same ROM.'''
        return self.path

    @property
    def secondary_paths(self: Self) -> tuple[Path, ...]:
        '''The paths of the files that make up a ROM in a multi-file format, other than primary_path.

           These are the source paths of the files of the ROM, as for the
           storage checksums of the ROM, in order and without duplicates.
           They are empty for ROMs in formats that are not multi-file, and
           for ROMs in whole-set formats, whose files are all held by the
           directory or archive at their path.'''
        if not self.META.multi_file or self.whole_set:
            return ()

        primary = self.primary_path
        return tuple(dict.fromkeys(path for path in self._storage_hash_paths if path != primary))

    @property
    def renamable_files(self: Self) -> Mapping[Path, str]:
        '''The files of a ROM that can be renamed together, and what follows the part of the name that they share.

           The keys are some of primary_path and secondary_paths, and each
           value is the end of the name of the file, such as `.wbf1` or
           `.part02.isz`. The ROM still loads if what comes before it is
           replaced in the names of all of these files at once, and the
           other files of the ROM keep their names. Formats should include
           the files they find by the name of another file, and files whose
           names nothing depends on, such as a CUE sheet, but not files
           whose names are recorded in another file.

           The default implementation returns an empty mapping, which means
           that every file has to keep its name.'''
        return frozendict()

    def _unmovable_files(self: Self, references: Iterable[tuple[Path, Path, Collection[str]]]) -> frozenset[Path]:
        '''Return the files that would not be found in a copy of the ROM, for unmovable_paths.

           Each reference holds the path of a file, that of the file of the
           ROM that refers to it, and the names it gives, any of which is
           enough to find the file. References without names are ignored.'''
        parents = {os.path.abspath(path.parent) for path in (self.primary_path, *self.secondary_paths)}

        try:
            root: str | None = os.path.commonpath(parents)
        except ValueError:
            # The files are on different drives of Windows.
            root = None

        # The folders that a copy has. The one that holds all of the files may get another name.
        folders: set[str] = set()

        for folder in parents:
            while folder not in folders:
                folders.add(folder)
                if folder != root:
                    folder = os.path.dirname(folder)

        def is_found(referrer: Path, name: str) -> bool:
            path = PurePath(name)
            folder = os.path.abspath(referrer.parent)

            if path.anchor:
                return False

            for part in path.parts[:-1]:
                folder = os.path.normpath(os.path.join(folder, part))
                if folder not in folders:
                    return False

            return True

        return frozenset(
            path for path, referrer, names in references if names and not any(is_found(referrer, name) for name in names)
        )

    @property
    def unmovable_paths(self: Self) -> frozenset[Path]:
        '''Those of secondary_paths that would not be found in a copy of the ROM, because of how another of its files refers to them.

           A copy keeps the folders of the files relative to each other, but
           the folder that holds all of them may get another name. Files
           are therefore not found if they are given by an absolute path, or
           by a path through a folder that is not part of the copy, such as
           `../game/track.bin` in a sheet in the folder `game`.

           The default implementation checks the names in match_views, which
           covers the sheets of disc images.'''
        paths = frozenset(self.secondary_paths)

        if not paths:
            return paths

        views = ((self._sibling_path(view.name), view.name) for view in self.match_views)
        return self._unmovable_files((path, self.path, (name,)) for path, name in views if path in paths)

    def _auxiliary_files(self: Self) -> tuple[AuxiliaryFile, ...]:
        '''Hook that returns the auxiliary files of the ROM with their roles, in order.

           Formats that have such files MUST override this rather than
           auxiliary_files, and SHOULD include the files returned by the
           implementation of their base class. Each path SHOULD only be
           listed once.

           The default implementation returns an empty tuple.'''
        return ()

    @property
    def auxiliary_paths(self: Self) -> tuple[Path, ...]:
        '''The paths of auxiliary files associated with the ROM.

           These are the paths of the files returned by _auxiliary_files(),
           in order and without duplicates. Use auxiliary_files to find out
           what each of them is.

           Formats written for plugin API versions before 1.3 override this
           property instead of _auxiliary_files(), which is still supported.'''
        return tuple(dict.fromkeys(item.path for item in self._auxiliary_files()))

    @property
    def auxiliary_files(self: Self) -> tuple[AuxiliaryFile, ...]:
        '''The auxiliary files associated with the ROM, with their roles.

           Auxiliary files are files that should be moved, copied, or linked
           alongside the ROM, but are not part of the ROM itself, such as
           patches detected for automatic softpatching. An exception are
           patches with the role `APPLIED_PATCH`, which MUST NOT be put
           beside a copy of the patched data.

           If a format overrides auxiliary_paths, the paths that only this
           property returns are included with the role `OTHER`. Paths that
           differ only in case or Unicode normalization count as the same
           for this, so that a patch is never listed again as another file.'''
        files = self._auxiliary_files()

        if type(self).auxiliary_paths is ROM.auxiliary_paths:
            return files

        known = {_auxiliary_key(item.path) for item in files}
        extra = []

        for path in self.auxiliary_paths:
            if (key := _auxiliary_key(path)) not in known:
                known.add(key)
                extra.append(AuxiliaryFile(path=path, role=AuxiliaryRole.OTHER))

        return (*files, *extra)

    @property
    def skip_container_formats(self: Self) -> frozenset[str]:
        '''The IDs and aliases of the container formats excluded when loading the ROM.

           Files are opened with these container formats excluded, as
           described for frit.core.file.node.get_node().'''
        return self.__skip_container_formats

    def _info_path(self: Self, path: Path, /) -> Path:
        '''Format a report path relative to the primary file or enclosing archive.'''
        primary = Path(os.path.abspath(self.primary_path))
        absolute = Path(os.path.abspath(path))
        if absolute == primary:
            return primary
        base = primary.parent
        archive = next((parent for parent in primary.parents if parent.is_file()), None)
        if archive is not None and not absolute.is_relative_to(archive):
            base = archive.parent
        try:
            return Path(os.path.relpath(absolute, base))
        except ValueError:
            return absolute

    @property
    def info(self: Self) -> InfoDict:
        '''User-facing ROM information.

           If the resolved loading path is the primary file's directory,
           `path` is reported as `Path('.')`.

           The `filename` key holds the parsed information for the stem of the
           ROM path from each naming format it matches, in the order given
           by NameInfoRegistry.parse_names(), which is empty if it matches
           none of them.'''
        return {
            'path': self._info_path(self.path),
            'paths': {
                'primary_path': Path(os.path.abspath(self.primary_path)),
                'secondary_paths': tuple(map(self._info_path, self.secondary_paths)),
                'auxiliary_paths': tuple(map(self._info_path, self.auxiliary_paths)),
            },
            'filename': tuple(x.info for x in NAME_REGISTRY.parse_names(self.path.stem)),
            'format': self.META.name,
            'platform': self.META.platform,
            'media': self.media,
            'hashes': {} if self._skip_info_hashes else self.hashes.info,
        }

    def serializable_info_without_hashes(self: Self) -> SafeInfoProp:
        '''Return serializable ROM metadata with empty hash mappings.'''
        with _SKIP_INFO_HASHES.set(True):
            return self.serializable_info

    def serializable_info_with_hashes(self: Self, names: Iterable[str]) -> SafeInfoProp:
        '''Return serializable ROM metadata reporting only the hashes named in `names`.

           The names are keys of frit.core.rom.hash.HASH_SELECTORS, and
           limit the reported hashes as described for
           frit.core.rom.hash.select_hashes(). Container checksums are
           always reported.

           Raises ValueError for unknown hash names and for hashes whose
           optional extra, such as that of blake3, xxh3_64, or xxh3_128, is
           not installed.'''
        with select_hashes(names):
            return self.serializable_info

    @property
    def _skip_info_hashes(self: Self) -> bool:
        '''Whether this metadata request should skip computing hashes.'''
        return _SKIP_INFO_HASHES.get()

    @property
    def media(self: Self) -> str:
        '''The physical media type of the ROM.

           The default implementation expects a single type in the `media_types` tuple for the class, and returns that. Subclasses that define more
           than one media type must override this property to report the media type based on the actual media type.

           If the format supports more than one media type and the media type cannot be determined, this should return ROMMedia.UNKNOWN

           Standard names for common media types can be found in the ROMMedia enum class.'''
        return self.META.media[0]

    @classmethod
    def _primary_member(cls: type[ROM], archive: Archive) -> str | None:
        '''Return the member of an archive that is the primary file of a ROM in this format.

           This is the only file in the archive with one of the file
           extensions of the format. If there is no such file, or more
           than one, None is returned.'''
        members = tuple(filter(
            lambda x: not x.endswith('/') and has_extension(Path(x).name, cls.META.file_extensions),
            archive.members,
        ))

        return members[0] if len(members) == 1 else None

    @classmethod
    def _resolve_path(cls: type[ROM], path: Path, /, **kwargs: Any) -> Path:
        '''Return the path of the file to load a ROM in this format from, given the path it was instantiated with.

           Paths that do not refer to an archive as a whole are returned
           unchanged. Whole-set formats also preserve the archive path.

           For multi-file formats and formats without declared extensions,
           the path of the member found by _primary_member() is returned.
           For other formats, archive members are checked with the scan_archive() method of
           frit.core.registry.FORMAT_REGISTRY, passing `kwargs` on to the
           checks, and the path of the member with the strongest match is
           returned, preferring the member listed first in the archive if
           several match equally well.

           Container formats listed in the `skip_container_formats`
           keyword argument are excluded when looking up the path, as
           described for frit.core.file.node.get_node().

           Raises InvalidFormat if no member of the archive can be used.'''
        if cls.whole_set:
            return path

        node = get_node(path, skip_container_formats=kwargs.get('skip_container_formats', ()))

        if not isinstance(node, Archive):
            return path

        if cls.META.multi_file or not cls.META.file_extensions:
            member = cls._primary_member(node)
        else:
            member, _ = FORMAT_REGISTRY.scan_archive(cls, node, first_listed=True, **kwargs)

        if member is None:
            raise InvalidFormat(f'{path} does not contain a file that may be a {cls.META.name} ROM')

        return join_archive_member(path, member)

    @classmethod
    def file_match(cls: type[ROM], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        '''Check a given file against the format, as described for FormatBase.file_match().

           Whole-set formats inspect the archive or directory directly,
           and their results are cached like those of other formats. For
           other multi-file formats, an archive is checked by checking the
           member found by _primary_member() instead, and is reported as
           FormatMatch.UNDETECTABLE if there is no such member. Container
           formats listed in the `skip_container_formats` keyword argument
           are excluded when looking up the file, as described for
           frit.core.file.node.get_node().'''
        if cls.META.multi_file and not cls.whole_set and isinstance(file, Path):
            node = get_node(file, skip_container_formats=kwargs.get('skip_container_formats', ()))

            if isinstance(node, Archive):
                member = cls._primary_member(node)

                if member is None:
                    return FormatMatch.UNDETECTABLE

                file = join_archive_member(file, member)

        return super().file_match(file, *args, **kwargs)

    @classmethod
    def _match_format(
        cls: type[ROM],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        # The extension is determined from the file's node without opening
        # the file, so that checking it never requires decompressing or
        # patching the file contents.
        if isinstance(file, Path):
            node = get_node(file, skip_container_formats=skip_container_formats)
        else:
            node = file.node

        if isinstance(node, Archive):
            # Archives hold no single file to check. A specific member
            # has to be checked instead, as done by the registry.
            return FormatMatch.UNDETECTABLE

        if ignore_extensions:
            return FormatMatch.NO_MATCH

        name = node.file_name

        if '.bin' in cls.META.file_extensions and has_extension(name, ('.bin',)):
            return FormatMatch.POSSIBLE_MATCH

        if has_extension(name, cls.META.file_extensions):
            return FormatMatch.EXTENSION_MATCH

        return FormatMatch.NO_MATCH

    @classmethod
    def convert(
        cls: type[ROM],
        source: ROM,
        target: Path,
        options: Mapping[str, ConversionOptionInput] = frozendict(),
        *,
        use_plugin_defaults: bool = True,
    ) -> None | types.NotImplementedType:
        '''Convert another ROM file to this format.

           `options` holds conversion options, as declared by the converter
           of the format and described by `conversion_options` in
           `META.info`. Options that are not given have the values configured
           for the plugin providing the format, if it is loaded by the active
           plugin manager, unless `use_plugin_defaults` is False, and the
           defaults of the format otherwise. None as the value of an option
           selects the default of the format even if another is configured.

           Returns NotImplemented if the format of `source` cannot be
           converted to this format. Raises ValueError or TypeError for
           options that are not valid, as described for
           ROMConverter.check_options().'''
        converter = cls.META.converter

        if converter is None or source.META.id not in converter.formats:
            return cast(None | types.NotImplementedType, NotImplemented)

        if use_plugin_defaults and converter.options:
            options = {**conversion_defaults(cls, source, options), **options}

        return converter(source, target, options)

    @property
    def hashes(self: Self) -> Hashes:
        '''A mapping of hash names to specific hashes for the ROM.'''
        hashes = self.__hashes

        if hashes is not None:
            return hashes

        with self.__hashes_lock:
            if self.__hashes is None:
                self.__hashes = Hashes(
                    rom=self,
                    ra_hash=self.META.ra_hash,
                    lr_crc=self.META.lr_crc,
                    libretro_derived_id=self.META.libretro_derived_id,
                )

            return self.__hashes


@dataclass(kw_only=True, frozen=True, slots=True)
class _CompoundROMMeta(_FormatMeta):
    platform: str
    supports_softpatching: bool


class CompoundROMFormat(CompoundFormat[ROM, _CompoundROMMeta]):
    '''CompoundFormat class for ROM formats.

       Compound formats are not registered when they are created; they are
       registered by the plugins providing them.'''
    __slots__ = ()

    def __init__(
        self: Self,
        /, *,
        name: str,
        id: str,
        aliases: frozenset[str],
        platform: str,
        formats: Sequence[type[ROM]],
        priority: int = PRIORITY_DEFAULT,
    ) -> None:
        supports_softpatching = any(tuple(map(lambda f: f.META.supports_softpatching, formats)))

        for fmt in formats:
            assert fmt.META.platform == platform
            assert fmt.META.supports_softpatching == supports_softpatching

        super().__init__(
            meta=_CompoundROMMeta,
            name=name,
            id=id,
            aliases=aliases,
            formats=formats,
            platform=platform,
            supports_softpatching=supports_softpatching,
            priority=priority,
        )

    def _format_match(self: Self, fmt: type[ROM], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        '''Check a file against one of the formats with frit.core.registry.FORMAT_REGISTRY.match().

           Archives are checked as they are by format detection, so that
           the members of an archive are checked for single-file formats.'''
        return FORMAT_REGISTRY.match(fmt, file, *args, **kwargs)

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'platform': self.META.platform,
            'supports_softpatching': self.META.supports_softpatching,
        }
