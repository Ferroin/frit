# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for ROM format classes to inherit from.'''

from __future__ import annotations

import hashlib
import zlib

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import IntEnum, unique
from pathlib import Path
from textwrap import indent, wrap
from typing import TYPE_CHECKING, Any, ClassVar, Never, Self, cast

from ..exceptions import PyRMTKException
from ..file import ROMFile
from ..info import ObjectInfo, infoprop
from ..util import bytes_to_iec

if TYPE_CHECKING:
    import re

    from collections.abc import Callable, Sequence
    from struct import Struct


class BadFile(PyRMTKException):
    '''Raised to indicate that a ROM file does not meet format requirements.'''
    pass


class BadHeader(BadFile):
    '''Raised to indicate that an invalid ROM header was encountered.'''
    pass


@unique
class FormatMatch(IntEnum):
    '''Indicates the degree to which a ROMFile matches a given ROM format.

       BAD_STRUCTURE means that the file does not match the format due
       to required internal structures not existing. For example, if a
       ROM format requires a header and the file does not include the
       required header.

       INVALID means that the file does not match the format due to
       non-internal properties of the ROM being invalid for the
       format. For example, a ROM format that has a hard upper limit on
       ROM size, and the file is larger than that limit.

       NO_MATCH means that the file does not meet any positive
       requirements for a match (for example, a specific file extension),
       but also does not fail any negative requirements (for example,
       it’s the right size). This should generally not be returned
       for formats that have a strict internal structure requirement
       (such as most ROMs for systems that use a standard disk format
       with a specific file layout).

       POSSIBLE_MATCH means that the file may match, but it’s not
       reasonably possible to determine for certain. The canonical
       example of this code is the special case of a `.bin` extension
       for a flat ROM file that cannot match on internal structure.

       EXTENSION_MATCH means that the file extension matches, but no
       other checks can be done to further clarify the match.

       PARTIAL_STRUCTURE_MATCH means that the file structure matches,
       but some parts appear to be incorrect. For example, the ROM has
       a header that matches the expected format, but the ROM size or
       checksum in the header is wrong.

       STRUCTURE_MATCH means that the file structure matches (whether
       the extension matches or not).

       FULL_MATCH means that the file extension and structure match.'''
    BAD_STRUCTURE = -20
    INVALID = -10
    NO_MATCH = 0
    POSSIBLE_MATCH = 10
    EXTENSION_MATCH = 20
    PARTIAL_STRUCTURE_MATCH = 30
    STRUCTURE_MATCH = 40
    FULL_MATCH = 50


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderField(ObjectInfo):
    '''ObjectInfo representing the value of a ROM header field.

       `name` is the name of the field.

       `raw` is the raw value of the field.

       `parsed` is the parsed value of the field.

       `valid` indicates whether the field is valid or not. A value of
       None means that the field is not validated.

       `validation_status` is a string describing why the field is
       invalid or not validated.'''
    name: str
    raw: Any
    parsed: Any
    valid: bool | None
    validation_status: str = ''

    @property
    def info(self: Self) -> dict[str, infoprop]:
        ret = {
            'name': self.name,
            'raw': self.raw,
        }

        if self.parsed != self.raw:
            ret['parsed'] = self.parsed

        if self.valid is not None:
            ret['valid'] = self.valid

            if not self.valid:
                ret['validation_status'] = self.validation_status

        return ret


def validate_magic_number(v: bytes | set[bytes]) -> Callable[[bytes, bytes], tuple[bool, str]]:
    '''Factory function for creating valdiation functions that check magic numbers.'''
    if isinstance(v, bytes):
        def f(b: bytes, _: bytes) -> tuple[bool, str]:
            if b == v:
                return (True, '')

            return (False, 'Invalid magic number')

        return f
    elif isinstance(v, set):
        def f(b: bytes, _: bytes) -> tuple[bool, str]:
            if b in v:
                return (True, '')

            return (False, 'Invalid magic number')

        return f

    raise RuntimeError


def parse_decode(encoding: str) -> Callable[[bytes, bytes], tuple[str | bytes, list[Never]]]:
    '''Factory function for creating text decoding parsing functions.'''
    def f(v: bytes, _: bytes) -> tuple[str | bytes, list[Never]]:
        try:
            return (v.decode(encoding).rstrip('\0 '), [])
        except UnicodeDecodeError:
            return (v, [])

    return f


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderFieldMeta(ObjectInfo):
    '''Dataclass for describing the properties of a field in a ROM header.

       `name` is the name of the field.

       `validate` is a function that validates the value of the field. It
       will be passed the raw value of the field being validated, and the
       raw data of the header.  It must return a 2-tuple of the validation
       status and a validation message. The status should be a boolean
       indicating if the header is valid or not or None if it shouldn’t
       (or can’t) be validated. The validation message is a string
       indicating why the header is invalid or can’t be validated.

       `parse` is a function that converts from the raw value of the
       field to a parsed value. It will be passed the raw value of the
       field being parsed, and the full data of the header.  It should
       return a 2-tuple of the parsed value and a number of additional
       HeaderField objects that represent additional fields parsed out
       of the field. Extra fields should only be generated this way if
       they cannot be cleanly parsed by the usual structure unpacking
       functionality.

       `auto_unpack` is a boolean that indicates whether the field is
       unpacked automatically.

       `must_validate` is a boolean that indicates whether validation
       of the field failing should be treated as failing to parse the
       header.'''
    name: str
    validate: Callable[[Any, bytes], tuple[bool | None, str]] = lambda x, _: (None, '')
    parse: Callable[[Any, bytes], tuple[Any, Sequence[HeaderField]]] = lambda x, _: (x, [])
    auto_unpack: bool = True
    must_validate: bool = False

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'auto_unpack': self.auto_unpack,
            'must_validate': self.must_validate,
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderMeta(ObjectInfo):
    '''Dataclass for describing the general properties of a ROM header.

       `name` is a descriptive name of what the header is.

       `offset` is the offset within the file where the header is found.

       `size` is the size of the header data.

       `required` indicates whether the header is required.

       `structure` is a struct.Struct object to be used for upacking the header.

       `fields` is a sequence of HeaderFieldInfo objects describing the
       fields of the header. It should contain at least as many fields
       with the `auto_unpack` property set to true as there are fields
       in the `structure` property.

       `title_field` is the name of the field that encodes the ROM title.

       `version_field` is the name of the field that encodes the header
       version.

       `rom_size_field` is the name of the field that encodes the ROM
       size.'''
    name: str
    offset: int = 0
    required: bool = True
    structure: Struct
    fields: Sequence[HeaderFieldMeta]
    title_field: str | None
    version_field: str | None
    rom_size_field: str | None

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'offset': self.offset,
            'size': self.size,
            'required': self.required,
            'structure': self.structure.format,
            'fields': [
                x.info for x in self.fields
            ],
        }

    @property
    def size(self: Self) -> int:
        '''The size of the header.'''
        return self.structure.size


class ROMHeader(ObjectInfo):
    '''Base class used to represent the header for a ROM.

       Subclasses should override the META class variable with a valid
       HeaderMeta instance describing the header.

       Each property has a corresponding internal instance variable with
       the same name prefixed by _. Subclasses should prefer populating
       those instance variables in their __init__() method over redefining
       the properties themselves.'''
    META: ClassVar[HeaderMeta]

    def __init__(self: Self, data: bytes) -> None:
        self._data = data
        self._fields: list[HeaderField] = []
        self._header_version: None | str | int = None
        self._title: None | str = None
        self._data_size: None | int = None

        if len(data) != self.META.structure.size:
            raise BadHeader(f'Got {len(data)} bytes of data but expected {self.META.structure.size} bytes instead.')

        for f, v in zip(
            [x for x in self.META.fields if x.auto_unpack],
            self.META.structure.unpack(data),
        ):
            valid, msg = f.validate(v, data)

            if f.must_validate and not valid:
                raise BadHeader(f'Validation of {f.name} failed: {msg}')

            parsed, extra_headers = f.parse(v, data)

            if f.name == self.META.title_field:
                self._title = parsed

            if f.name == self.META.version_field:
                self._header_version = parsed

            if f.name == self.META.rom_size_field:
                self._data_size = parsed

            self._fields.append(HeaderField(
                name=f.name,
                raw=v,
                parsed=parsed,
                valid=valid,
                validation_status=msg,
            ))

            self._fields.extend(extra_headers)

    @property
    def info(self: Self) -> dict[str, infoprop]:
        ret: dict[str, infoprop] = {
            'name': self.META.name,
        }

        if self.header_version is not None:
            ret |= {
                'version': self.header_version,
            }

        if self.title is not None:
            ret |= {
                'rom_title': self.title,
            }

        if self.data_size is not None:
            ret |= {
                'reported_rom_size': self.data_size,
            }

        if self.fields:
            ret |= {
                'fields': [
                    x.info for x in self.fields
                ],
            }

        return ret

    def __getitem__(self: Self, key: str) -> HeaderField:
        for v in self.fields:
            if v.name == key:
                return v

        raise KeyError

    @property
    def data(self: Self) -> bytes:
        '''The raw header data for the ROM header.'''
        return self._data

    @property
    def fields(self: Self) -> Sequence[HeaderField]:
        '''A sequence of HeaderField instances describing the fields in the header.'''
        return tuple(self._fields)

    @property
    def header_version(self: Self) -> None | str | int:
        '''The version of the ROM header, for versioned ROM headers.

           If the ROM header format is not versioned, this should return
           a value of None.'''
        return self._header_version

    @property
    def title(self: Self) -> None | str:
        '''The title of the ROM, as shown in the header.

           If the ROM header format does not include a ROM title, this
           should return a value of None.'''
        return self._title

    @property
    def data_size(self: Self) -> None | int:
        '''The size of the ROM data without the header.

           If the ROM header does not include this value, but it can
           be computed from other values in the header, then this field
           should still be populated with the correct value.

           If there is no way to compute this value based on data in
           the header, then this should return a value of None.'''
        return self._data_size


class CustomHash(ABC):
    '''Base class for custom hash computations.

       This is intended to be used by ROM format classes for handling
       of computation of RetroAchievements hashes and libretro 'crc32' IDs.

       Subclasses should override the NAME class variable to describe
       the hash type being implemented.'''
    NAME: ClassVar[str] = 'Custom'

    @abstractmethod
    def hash(self: Self, rom: BaseROM) -> str:
        '''Dump the internal state of the hash as a string.

           This will be passed the BaseROM instance of the ROM that is
           being hashed.

           This is guaranteed to be called _after_ the CRC32, MD5,
           and SHA1 hashes have been computed, but other hash types may
           not be computed yet. It is safe to manipulate the ROMFile
           instance of the rom in this method (but you _should_ return
           the seek position to it’s previous location if you do).

           This should use the 'standard' output format for the hash type.'''

    @abstractmethod
    def update(self: Self, data: bytes) -> None:
        '''Update the internal state of the hash with the specified data.

           This may be called multiple times, and the internal state
           should reflect the hash of _all_ data that has been passed
           in via this method.'''


class RAUnsupported(CustomHash):
    '''CustomHash class for flagging ROMs as unsupported by RetroAchievements.'''
    NAME = 'Not Supported'

    def hash(self: Self, rom: BaseROM) -> str:
        return 'Not Supported'

    def update(self: Self, data: bytes) -> None:
        pass


class RAMD5(CustomHash):
    '''CustomHash class for using MD5 for ROMs.'''
    NAME = 'MD5'

    def hash(self: Self, rom: BaseROM) -> str:
        return rom.md5

    def update(self: Self, data: bytes) -> None:
        pass


class RAHeaderlessMD5(CustomHash):
    '''CustomHash class for using MD5 of headerless ROM.

       This needs to be subclassed to actually work. Subclasses must
       define the following class variables:

       `HEADER_SIZE`: Specifies how many bytes at the start of the data
       to ignore.

       `HEADER_REGEX`: Specifies a compiled regular expression object
       that will return a match if the data has a header. This has
       it’s match() method called on the data the hash is passed,
       and thus much anchor on the beginning of the file.

       Matching is guranteed to be done on at least twice as many bytes
       as the requested header size.

       This class will intelligently fall back to using the MD5 checksum
       computed on the BaseROM itself if there is no header matched.
       '''
    NAME = 'Custom (MD5 of headerless ROM)'

    HEADER_SIZE: int
    HEADER_REGEX: re.Pattern

    def __init__(self: Self) -> None:
        self.__state = hashlib.md5(usedforsecurity=False)
        self.__has_header = False
        self.__matched = False
        self.__match_data: bytes | None = b''

    def hash(self: Self, rom: BaseROM) -> str:
        if self.__has_header:
            return self.__state.digest().hex()
        else:
            return rom.md5

    def update(self: Self, data: bytes) -> None:
        if not self.__matched:
            if self.__match_data:
                self.__match_data += data
            else:
                self.__match_data = data

            if len(self.__match_data) < 2 * self.HEADER_SIZE:
                return

            if self.HEADER_REGEX.match(self.__match_data):
                data = self.__match_data[self.HEADER_SIZE:]
                self.__has_header = True
            else:
                data = self.__match_data
                self.__has_header = False

            self.__matched = True
            self.__match_data = None

        if self.__has_header:
            self.__state.update(data)


class LibretroCRC(CustomHash):
    '''CustomHash class for using a CRC as a libretro database ID.'''
    NAME = 'CRC32'

    def hash(self: Self, rom: BaseROM) -> str:
        return f'{rom.crc.upper()}|crc'

    def update(self: Self, data: bytes) -> None:
        pass


@dataclass(kw_only=True, frozen=True, slots=True)
class FormatInfo(ObjectInfo):
    '''Dataclass providing information about a ROM format.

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

       `file_extensions` is a frozenset of file extensions that are
       used for the ROM format. If the format uses the `bin` extension and
       is agsingle-file format, flag that with `bin_valid` instead. If
       the format is a multi-file format, then only the extensions for
       the primary file should be listed (for example, for optical media
       formats that support bin/cue, only 'cue' should be listed).

       `preferred_file_extension` is the preferred file extension that
       pyrmtk should use when _writing_ ROMs of this format. This extension
       still needs to be included in the `file_extensions` property.

       `bin_valid` is a boolean indicating whether pyrmtk should try to
       recognize `bin` files as this format. It should only be set if
       this extension is widely used for this type of ROM.

       `platform` is a string describing the platform the ROM is for.

       `minimum_size` is an integer indicating the minimum size that a
       ROM file in this format must be for pyrmtk to recognize it.

       `word_size` indicates the word size of the ROM data. The ROM file
       must be an exact multiple of this size to be considered valid.

       `headers` is a tuple of ROMHeader classes, one for each header
       the ROM format has.

       `description` is an optional, user-facing, description of the ROM
       format. For platforms that include multiple ROM formats, this
       should explain what makes this format different (and possibly
       why it exists).

       `ra_hash` is a CustomHash class that implements the
       RetroAchievements hash for the ROM format.

       `lr_crc` is a CustomHash class that implements the libretro
       'crc32' ID for the ROM format.'''
    name: str
    id: str
    file_extensions: frozenset[str]
    preferred_file_extension: str
    bin_valid: bool
    platform: str
    minimum_size: int = 0
    word_size: int = 1
    headers: tuple[type[ROMHeader], ...] | tuple[Never] = tuple()
    description: str | None = None
    ra_hash: type[CustomHash]
    lr_crc: type[CustomHash]

    @property
    def info(self: Self) -> dict[str, infoprop]:
        ret: dict[str, infoprop] = {
            'name': self.name,
            'id': self.id,
            'file_extensions': cast(list[infoprop], sorted(list(self.file_extensions))),
            'preferred_file_extension': self.preferred_file_extension,
            'bin_recognized': self.bin_valid,
            'size_constraints': {
                'minimum': self.minimum_size,
                'alignment': self.word_size,
            },
            'recognized_headers': [
                x.META.info for x in self.headers
            ],
            'retroachievements_hash_type': self.ra_hash.NAME,
            'libretro_crc32_id_type': self.lr_crc.NAME,
        }

        return ret


class BaseROM(ObjectInfo, ABC):
    '''Base class to be used for all ROM format classes.

       The INFO class variable must be overridden by subclasses to
       contain correct format information.'''
    META: ClassVar[FormatInfo]

    def __init__(self: Self, path: Path) -> None:
        self._path = path
        self._file = ROMFile(path)
        self.__crc: int | None = None
        self.__md5: bytes | None = None
        self.__sha1: bytes | None = None
        self.__ra_hash: str | None = None
        self.__lr_crc: str | None = None

        if not self._size_check(self.file):
            raise BadFile

    @property
    def info(self: Self) -> dict[str, infoprop]:
        ret: dict[str, infoprop] = {
            'name': self.file.path,
            'format': self.META.name,
            'file_info': {
                'canonical_path': self.file.canonical_path,
                'uncompressed_size': self.file.size,
                'title': self.file.title,
                'region': self.file.region,
                'tags': self.file.tags,
            },
            'hashes': {
                'crc32': self.crc,
                'md5': self.md5,
                'sha1': self.sha1,
                'retroachievements_hash': self.ra_hash,
                'libretro_crc32_id': self.lr_crc,
            },
            'headers': [
                x.info for x in self.headers
            ],
        }

        return ret

    @property
    def path(self: Self) -> Path:
        '''The path of the ROM file.'''
        return self._path

    @property
    def file(self: Self) -> ROMFile:
        '''The actual ROM file as a ROMFile object.'''
        return self._file

    @property
    def headers(self: Self) -> Sequence[ROMHeader]:
        '''The headers for the ROM as ROMHeader instances.

           If the ROM format does not provide any headers, this should
           return an empty sequence.'''
        return tuple()

    @property
    def headers_ok(self: Self) -> None | bool:
        '''Indicates the ROM headers are valid.

           If the ROM does not have a header, this should return
           None. Similarly, if the format class does not provide any
           checks for the header, this should also return None.

           Otherwise, this should return a boolean indicating whether
           any information included in the headers (such as the checksum
           or size of the ROM data without the header) is valid.'''
        return None

    @property
    def crc(self: Self) -> str:
        '''The CRC32 of the file as a hexadecimal string.'''
        if self.__crc is None:
            self._compute_hashes()

        assert self.__crc is not None

        return f'{self.__crc:08X}'

    @property
    def md5(self: Self) -> str:
        '''The MD5 hash of the file as a hexadecimal string.'''
        if self.__md5 is None:
            self._compute_hashes()

        assert self.__md5 is not None

        return self.__md5.hex()

    @property
    def sha1(self: Self) -> str:
        '''The SHA-1 hash of the file as a hexadecimal string.'''
        if self.__sha1 is None:
            self._compute_hashes()

        assert self.__sha1 is not None

        return self.__sha1.hex()

    @property
    def ra_hash(self: Self) -> str:
        '''The RetroAchievements hash of the ROM file as a hexadecimal string.

           If the platform of the ROM is not supported, this will produce
           the exact string 'Not Supported'.'''
        if self.__ra_hash is None:
            self._compute_hashes()

        assert self.__ra_hash is not None

        return self.__ra_hash

    @property
    def lr_crc(self: Self) -> str:
        '''The libretro 'crc32' ID of the ROM.

           This is the value that would show up in the 'crc32' key for
           an entry for the ROM in a libretro playlist.

           It consists of an ASCII value unique to the ROM, followed by a
           `|` and then a string identifying the type of ID.

           The two most common formats are:

           - A CRC32 checksum of the full file, with the type being
             `crc`. Mostly used for cartridge ROM formats.
           - An embedded serial number from the ROM image, with the type
             being `serial`. Mostly used for optical media formats.'''
        if self.__lr_crc is None:
            self._compute_hashes()

        assert self.__lr_crc is not None

        return self.__lr_crc

    def _compute_hashes(self: Self) -> None:
        '''Recompute supported hash types.

           This does a single pass over the ROM file to compute all hash
           types, reading using 256 KiB blocks and operating one block
           at a time.

           It will be called automatically the first time any of the
           hash properties is accessed.'''
        blk_sz = 262144
        cur = self.file.tell()
        self.file.seek(0)
        block = self.file.read(blk_sz)
        crc = zlib.crc32(block)
        md5 = hashlib.md5(block, usedforsecurity=False)
        sha1 = hashlib.sha1(block, usedforsecurity=False)
        ra = self.META.ra_hash()
        ra.update(block)
        lr = self.META.lr_crc()
        lr.update(block)

        while len(block) == blk_sz:
            block = self.file.read(blk_sz)
            crc = zlib.crc32(block, crc)
            md5.update(block)
            sha1.update(block)

        self.__crc = crc
        self.__md5 = md5.digest()
        self.__sha1 = sha1.digest()
        self.__ra_hash = ra.hash(self)
        self.__lr_crc = lr.hash(self)

        self.file.seek(cur)

    @classmethod
    def _size_check(cls: type[BaseROM], rom: ROMFile) -> bool:
        '''Check the size of a ROMFile against this format’s size constraints.'''
        if rom.size < cls.META.minimum_size:
            return False

        if rom.size % cls.META.word_size != 0:
            return False

        return True

    @classmethod
    @abstractmethod
    def file_match(cls: type[BaseROM], rom: ROMFile) -> FormatMatch:
        '''Determine if a given ROMFile matches the format of the class.'''


class FlatHeaderROM(BaseROM):
    '''Base class for simple ROM formats that include one or more fixed-size headers in fixed locations.

       This provides handling of the ROM headers based on the HEADERS
       class variable.

       Subclasses should override the HEADERS class variable to be a
       sequence of tuples consisting of:

       - The offset into the ROM file the header is expected to be located at.
       - The size of the header.
       - The class to use for the header.
       - True if the header is mandatory, False if it is optional (an
         optional header will be skipped on load if it cannot be validated).

       Headers will be processed in the order they are listed in the
       HEADERS class variable.

       Also includes a simple implementation of the file_match() method.'''
    def __init__(self: Self, path: Path) -> None:
        super().__init__(path)
        self._headers: list[ROMHeader] = []

        assert self.META.headers

        for hdr in self.META.headers:
            self.file.seek(hdr.META.offset)
            data = self.file.read(hdr.META.size)

            try:
                header = hdr(data)
            except BadHeader:
                if hdr.META.required:
                    raise BadHeader
                else:
                    continue

            self._headers.append(header)

    @property
    def headers(self: Self) -> Sequence[ROMHeader]:
        return tuple(self._headers)

    @staticmethod
    def _header_valid(header: ROMHeader, rom: ROMFile) -> bool | None:
        '''Hook for ROM header validation.

           Subclasses that have some form of header validation should
           override this static method to perform the required validation.

           It will be used by the default headers_ok property and the
           default file_match() method to perform header validation.

           The default implementation simply returns None in all cases,
           which is correct behavior if no header validation can be
           performed.'''
        return None

    @property
    def headers_ok(self: Self) -> bool | None:
        if not self.headers:
            return None

        ret = None

        for h in self.headers:
            v = self._header_valid(h, self.file)

            if v is not None:
                if ret is None:
                    ret = v
                else:
                    ret = ret and v

        return ret

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        '''Hook for additional validation of the matching of the ROM.'''
        return result

    @classmethod
    def file_match(cls: type[FlatHeaderROM], rom: ROMFile) -> FormatMatch:
        if not cls._size_check(rom):
            return FormatMatch.INVALID

        optional_headers = [x for x in cls.META.headers if not x.META.required]
        required_headers = [x for x in cls.META.headers if x.META.required]
        has_headers = True
        headers: list[ROMHeader] = []
        cur = rom.tell()

        for hdr in cls.META.headers:
            rom.seek(hdr.META.offset)
            data = rom.read(hdr.META.size)

            try:
                header = hdr(data)
            except BadHeader:
                if hdr.META.required:
                    return FormatMatch.BAD_STRUCTURE
                else:
                    continue

            headers.append(header)

        rom.seek(cur)

        if optional_headers and not required_headers and len(headers) < len(optional_headers):
            has_headers = False

        valid = None

        for h in headers:
            v = cls._header_valid(h, rom)

            if v is not None:
                if valid is None:
                    valid = v
                else:
                    valid = valid and v

        ret = FormatMatch.NO_MATCH

        match (rom.extension, has_headers, valid):
            case (e, True, True) if e in cls.META.file_extensions:
                ret = FormatMatch.FULL_MATCH
            case (_, True, True):
                ret = FormatMatch.STRUCTURE_MATCH
            case (_, True, False):
                ret = FormatMatch.PARTIAL_STRUCTURE_MATCH
            case (e, False, False) if e in cls.META.file_extensions:
                ret = FormatMatch.EXTENSION_MATCH
            case ('bin', False, False) if cls.META.bin_valid:
                ret = FormatMatch.POSSIBLE_MATCH

        return cls._extra_match_checks(
            headers,
            rom,
            ret,
        )


class FlatSimpleROM(BaseROM):
    '''Base class for simple ROM formats that only match on file extensions.

       This provides a minimal implementation of ra_hash() that
       just returns the MD5 hash of the ROM file, as that is what
       RetroAchievements expects for most ROMS that do not include
       headers.

       It also provides an implementation of the file_match() static
       method that only matches on the size and the file extension.'''
    @classmethod
    def file_match(cls: type[FlatSimpleROM], rom: ROMFile) -> FormatMatch:
        if not cls._size_check(rom):
            return FormatMatch.INVALID

        if rom.extension in cls.META.file_extensions:
            return FormatMatch.EXTENSION_MATCH

        if rom.extension == 'bin' and cls.META.bin_valid:
            return FormatMatch.POSSIBLE_MATCH

        return FormatMatch.NO_MATCH

    @property
    def ra_hash(self: Self) -> str:
        return self.md5
