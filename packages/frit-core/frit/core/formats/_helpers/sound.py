# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared ROM and header handling for sound rips.'''

import re

from abc import abstractmethod
from typing import TYPE_CHECKING

from ...rom.base import ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...rom.header.exceptions import BadHeader
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Any, Final, Self

    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

METADATA_LIMIT: Final = 1024 * 1024


def sound_text(data: bytes, encoding: str = 'cp1252') -> str:
    '''Decode a NUL-terminated sound metadata field.'''
    return data.partition(b'\0')[0].decode(encoding, errors='replace').strip()


class SoundRip(FlatROM, base=True):
    '''A single sound rip with its stored bytes available for hashing and matching.'''
    __slots__ = ()

    @classmethod
    def __init_subclass__(cls: type[SoundRip], /, **kwargs: Any) -> None:
        super().__init_subclass__(media_types=(ROMMedia.DIGITAL_FILE,), ra_hash=RANotSupported, lr_crc=LibRetroCRC, **kwargs)


class SoundHeader(FixedHeader, base=True, fields=()):
    '''Fixed signature and header, followed by format-specific metadata parsing.'''
    __slots__ = ('__metadata',)

    @classmethod
    def __init_subclass__(
        cls: type[SoundHeader],
        /, *,
        base: bool = False,
        signature: bytes,
        size: int,
        **kwargs: Any,
    ) -> None:
        fields: tuple[HeaderFieldMeta, ...] = (HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=len(signature)),)
        if size > len(signature):
            fields += (HeaderFieldMeta(name='Header data', type=FieldType.FIXED_STRING, size=size - len(signature)),)

        super().__init_subclass__(
            base=base,
            fields=fields,
            data=(HeaderDataMeta(name='Signature', type=bytes, validator=validate_via_header_regex, must_validate=True),),
            regex=re.compile(re.escape(signature) + rb'.*', re.DOTALL),
            **kwargs,
        )

    def __init__(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            position = file.tell()
            try:
                super().__init__(file)
                self.__metadata = frozendict(self._parse_metadata(file, file_size(file)))
            finally:
                file.seek(position)

    @abstractmethod
    def _parse_metadata(self: Self, file: ROBinary, size: int) -> InfoDict:
        '''Read metadata and raise BadHeader if the structure is invalid.'''

    @property
    def metadata(self: Self) -> frozendict[str | int, InfoProp]:
        '''Parsed sound metadata.'''
        return self.__metadata

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'metadata': self.metadata}


class PSFHeader(SoundHeader, base=True, signature=b'PSF', size=0x10):
    '''Header common to the platform variants of Portable Sound Format.'''
    __slots__ = ()

    @classmethod
    def __init_subclass__(cls: type[PSFHeader], /, *, version: int | None = None, **kwargs: Any) -> None:
        signature = b'PSF' if version is None else b'PSF' + bytes((version,))
        super().__init_subclass__(signature=signature, size=0x10, **kwargs)

    def _parse_metadata(self: Self, file: ROBinary, size: int) -> InfoDict:
        reserved_size = int.from_bytes(self.raw[0x04:0x08], 'little')
        compressed_size = int.from_bytes(self.raw[0x08:0x0C], 'little')
        tag_offset = 0x10 + reserved_size + compressed_size
        if tag_offset > size:
            raise BadHeader('Portable Sound Format sections extend beyond the end of the file')

        tags: InfoDict = {}
        if tag_offset < size:
            file.seek(tag_offset)
            if file.read(5) != b'[TAG]':
                raise BadHeader('Missing Portable Sound Format tag signature')

            if size - file.tell() <= METADATA_LIMIT:
                tags = self._parse_tags(file.read(size - file.tell()))

        return {
            'version': self.raw[3],
            'reserved_size': reserved_size,
            'compressed_size': compressed_size,
            'compressed_crc32': int.from_bytes(self.raw[0x0C:0x10], 'little'),
            'tags': frozendict(tags),
        }

    @staticmethod
    def _parse_tags(data: bytes) -> InfoDict:
        lines: list[tuple[bytes, bytes]] = []
        for line in data.partition(b'\0')[0].splitlines():
            key, separator, value = line.partition(b'=')
            if separator and (key := key.strip().lower()):
                lines.append((key, value.strip()))

        encoding = 'utf-8' if any(key == b'_utf8' and value for key, value in lines) else 'cp1252'
        tags: dict[str, list[str]] = {}
        for key, value in lines:
            tags.setdefault(key.decode('ascii', errors='replace'), []).append(value.decode(encoding, errors='replace'))

        return {key: tuple(values) for key, values in tags.items()}
