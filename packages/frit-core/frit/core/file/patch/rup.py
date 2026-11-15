# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Reversible, multi-file RUP / NINJA 2.0 patches with bounded disk storage.

Wire format: https://github.com/vector-man/ninja2/blob/master/README
The 2048-byte header follows the documented field sizes and reference tool.
System-codepage text uses lossless Latin-1; UTF-8 is decoded strictly.
Entry names are metadata and MUST NOT be interpreted as filesystem paths.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses', 'frit.core.file.patch.exceptions', 'frit.core.file.patch.base',
    'frit.core.file.patch.rup_rom', 'frit.core.file.tempfile', 'frit.core.types.format',
    'frit.core.util', 'frit.core.types.frozen', 'hashlib', 'io', 'pathlib', 'typing',
)

from dataclasses import dataclass, replace
from hashlib import md5
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

from .base import DEFAULT_LIMITS, Patch, PatchLimits, Payload, Reader, _Snapshot, check_limit, read_at
from .exceptions import ApplyFailed, InvalidPatch, InvalidSource
from .rup_rom import ROMImage, normalize
from ..tempfile import SpooledCompressedTempFile
from ...types.format import FormatMatch
from ...types.frozen import frozendict
from ...util import file_size, read_exact, write_all

if TYPE_CHECKING:
    from typing import Final, Self

    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile
    from ...types.info import InfoDict

# Translation table inverting every bit of a byte.
_INVERT: Final = bytes(range(0xff, -1, -1))
_FIELDS: Final = (('author', 84), ('version', 11), ('title', 256), ('genre', 48),
                  ('language', 48), ('date', 8), ('website', 512), ('description', 1074))


@dataclass(frozen=True, slots=True, kw_only=True)
class RUPRecord:
    '''An absolute XOR operation; data access materializes its snapshot region.'''
    offset: int
    payload: Payload

    @property
    def data(self: Self) -> bytes:
        return bytes(self.payload)


@dataclass(frozen=True, slots=True, kw_only=True)
class RUPFile:
    '''One independently checksummed transformation; its owner MUST stay open.'''
    name: str
    rom_type: int
    source_size: int
    target_size: int
    source_md5: bytes
    target_md5: bytes
    overflow_payload: Payload
    records: tuple[RUPRecord, ...]

    @property
    def overflow(self: Self) -> bytes:
        return bytes(self.overflow_payload)


def _digest(file: ROBinary) -> bytes:
    position = file.tell()
    try:
        digest = md5(usedforsecurity=False)
        size = file_size(file)
        file.seek(0)
        for offset in range(0, size, 65536):
            digest.update(read_exact(file, min(65536, size - offset)))
        return digest.digest()
    finally:
        file.seek(position)


class RUPPatch(
    Patch, name='RUP / NINJA 2.0 Patch', id='rup', aliases=frozenset({'ninja2'}),
    file_extensions=frozenset({'.rup'}),
):
    '''Read RUP entries, selected automatically or by an explicit entry index/name.

    Ambiguous automatic matches MUST fail. Bound read() produces a snapshot
    on its first nonempty read; subsequent reads use that snapshot without
    consulting a mutable source. verify(file) and apply() always validate anew.
    Container resizes that cannot preserve bank/header metadata MUST fail.
    '''
    __slots__ = ('_files', '_metadata', '_encoding', '_entry')

    def __init__(
        self: Self, patch: Path | FileObjectInfo | _Snapshot, source: ROBinary | None = None, *,
        entry: int | str | None = None, limits: PatchLimits = DEFAULT_LIMITS,
    ) -> None:
        self._entry = entry
        super().__init__(patch, source, limits=limits)

    def _parse(self: Self) -> None:
        reader = Reader(self.storage, 0, self._patch_size)
        reader.read(6)
        self._encoding = reader.read(1)[0]
        if self._encoding not in (0, 1):
            raise InvalidPatch('Unknown RUP text encoding')
        encoding = 'utf-8' if self._encoding else 'latin-1'
        metadata = {}
        for name, size in _FIELDS:
            check_limit(size, self._limits.max_metadata_size, 'RUP metadata field')
            metadata[name] = self._text(reader.read(size), encoding)
        metadata['description'] = metadata['description'].replace('\\n', '\n')
        self._metadata = frozendict(metadata)
        files = []
        current = None
        records: list[RUPRecord] = []
        count = decoded = 0
        while True:
            command = reader.read(1)[0]
            if command in (0, 1):
                if current is not None:
                    files.append(replace(current, records=tuple(records)))
                if command == 0:
                    break
                count += 1
                check_limit(count, self._limits.max_records, 'RUP entry/record count')
                name_size = reader.number()
                check_limit(name_size, self._limits.max_metadata_size, 'RUP filename')
                name = self._text(reader.read(name_size), encoding)
                kind = reader.read(1)[0]
                if kind > 9:
                    raise InvalidPatch('Unknown RUP ROM type')
                source_size, target_size = reader.number(), reader.number()
                check_limit(max(source_size, target_size), self._limits.max_output_size, 'RUP file size')
                source_md5, target_md5 = reader.read(16), reader.read(16)
                length = 0
                if source_size != target_size:
                    if reader.read(1) != (b'M' if source_size > target_size else b'A'):
                        raise InvalidPatch('Inconsistent RUP overflow mode')
                    length = reader.number()
                    if length != abs(source_size - target_size):
                        raise InvalidPatch('Inconsistent RUP overflow length')
                decoded += length
                check_limit(decoded, self._limits.max_decoded_size, 'RUP payload')
                overflow = reader.payload(length)
                current = RUPFile(name=name, rom_type=kind, source_size=source_size, target_size=target_size,
                                  source_md5=source_md5, target_md5=target_md5, overflow_payload=overflow, records=())
                records = []
            elif command == 2 and current is not None:
                count += 1
                check_limit(count, self._limits.max_records, 'RUP entry/record count')
                offset, length = reader.number(), reader.number()
                if offset + length > min(current.source_size, current.target_size):
                    raise InvalidPatch('RUP XOR record exceeds common file region')
                decoded += length
                check_limit(decoded, self._limits.max_decoded_size, 'RUP payload')
                records.append(RUPRecord(offset=offset, payload=reader.payload(length)))
            else:
                raise InvalidPatch('Invalid RUP command or XOR before file header')
        if not files or reader.offset != reader.end:
            raise InvalidPatch('Empty RUP patch or trailing data')
        self._files = tuple(files)
        self._candidates()  # Validate explicit selectors even without a source.
        self._size = files[0].target_size if len(files) == 1 else None

    @staticmethod
    def _text(data: bytes, encoding: str) -> str:
        try:
            return data.split(b'\0', 1)[0].decode(encoding)
        except UnicodeDecodeError as error:
            raise InvalidPatch('Invalid UTF-8 RUP text') from error

    def _attach(self: Self) -> None:
        if self._source is not None:
            entry, reverse, image = self._select(self._source)
            size = entry.source_size if reverse else entry.target_size
            if image is not None:
                image.check_size(size)
                self._size = image.output_size(size)
            else:
                self._size = size

    def _candidates(self: Self) -> tuple[RUPFile, ...]:
        if self._entry is None:
            return self._files
        if isinstance(self._entry, int):
            if self._entry < 0 or self._entry >= len(self._files):
                raise InvalidPatch('RUP entry index is out of range')
            return (self._files[self._entry],)
        matches = tuple(file for file in self._files if file.name == self._entry)
        if len(matches) != 1:
            raise InvalidPatch('RUP entry name is missing or ambiguous; use an index')
        return matches

    @classmethod
    def _match_format(
        cls: type[RUPPatch],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        if isinstance(file, Path):
            with file.open('rb') as stream:
                magic = stream.read(6)
        else:
            position = file.file.tell()
            try:
                magic = read_at(file.file, 0, min(6, file_size(file.file)))
            finally:
                file.file.seek(position)
        if magic != b'NINJA2':
            return FormatMatch.NO_MATCH
        ext_match = super()._match_format(file, ignore_extensions=ignore_extensions)
        return FormatMatch.FULL_MATCH if ext_match > FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def files(self: Self) -> tuple[RUPFile, ...]:
        return self._files

    @property
    def metadata(self: Self) -> frozendict[str, str]:
        return self._metadata

    @property
    def text_encoding(self: Self) -> int:
        return self._encoding

    @property
    def info(self: Self) -> InfoDict:
        result = super().info
        for name, value in self._metadata.items():
            result[name] = value
        result['text_encoding'] = self._encoding
        result['files'] = tuple({'name': file.name, 'rom_type': file.rom_type, 'source_size': file.source_size,
                                 'target_size': file.target_size, 'source_md5': file.source_md5, 'target_md5': file.target_md5,
                                 'records': len(file.records), 'overflow_size': file.overflow_payload.size} for file in self.files)
        return result

    def __eq__(self: Self, other: object) -> bool:
        return isinstance(other, RUPPatch) and (self._files, self._metadata, self._encoding, self._entry) == (
            other._files, other._metadata, other._encoding, other._entry,
        )

    def __hash__(self: Self) -> int:
        return hash((self._files, self._metadata, self._encoding, self._entry))

    def with_source(self: Self, source: ROBinary) -> Self:
        self._check_closed()
        return type(self)(self._snapshot(), source, entry=self._entry, limits=self._limits)

    def _select(self: Self, file: ROBinary) -> tuple[RUPFile, bool, ROMImage | None]:
        position = file.tell()
        try:
            return self._find(file)
        finally:
            file.seek(position)

    def _find(self: Self, file: ROBinary) -> tuple[RUPFile, bool, ROMImage | None]:
        size, digest = file_size(file), _digest(file)
        candidates = self._candidates()
        matches = []
        normalized: dict[tuple[int, bool], tuple[ROMImage, int, bytes] | None] = {}
        data = None
        for entry in candidates:
            images: list[tuple[ROMImage | None, int, bytes]] = [(None, size, digest)]
            if entry.rom_type not in (0, 2) and not self._matches(entry, size, digest):
                if self._limits.max_normalization_size is not None and size > self._limits.max_normalization_size:
                    continue
                if data is None:
                    data = read_at(file, 0, size)
                keys = ((entry.rom_type, False), (entry.rom_type, True)) if entry.rom_type in (6, 7) else ((entry.rom_type, False),)
                for kind, alternate in keys:
                    key = kind, alternate
                    if key not in normalized:
                        try:
                            normalized_image = normalize(data, kind, smd_even_first=alternate, max_chunks=self._limits.max_records)
                            normalized[key] = normalized_image, len(normalized_image.data), _digest(BytesIO(normalized_image.data))
                        except InvalidSource:
                            normalized[key] = None
                    candidate = normalized[key]
                    if candidate is not None:
                        images.append(candidate)
            for image, image_size, image_digest in images:
                if self._matches(entry, image_size, image_digest):
                    reverse = image_digest != entry.source_md5 or image_size != entry.source_size
                    matches.append((entry, reverse, image))
                    break
        if not matches:
            raise InvalidSource('No RUP entry matches source within the configured normalization budget')
        if len(matches) != 1:
            raise InvalidSource('Ambiguous RUP source; select an entry by index or name')
        return matches[0]

    @staticmethod
    def _matches(entry: RUPFile, size: int, digest: bytes) -> bool:
        return (size == entry.source_size and digest == entry.source_md5) or (size == entry.target_size and digest == entry.target_md5)

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        self._check_closed()
        if file is None and self._temp_populated:
            return True
        file = self._source if file is None else file
        if file is None:
            return False
        position = file.tell()
        try:
            entry, reverse, image = self._select(file)
            if image is not None:
                image.check_size(entry.source_size if reverse else entry.target_size)
            return True
        except InvalidSource:
            return False
        finally:
            file.seek(position)

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        position = source.tell()
        try:
            entry, reverse, image = self._select(source)
            size = entry.source_size if reverse else entry.target_size
            if image is not None:
                image.check_size(size)
            # Validation happens entirely in a spooled staging file so
            # failures cannot modify the destination, including in-place use.
            with SpooledCompressedTempFile() as output:
                source_size = len(image.data) if image is not None else file_size(source)
                for offset in range(0, min(size, source_size), 65536):
                    length = min(65536, min(size, source_size) - offset)
                    block = image.data[offset:offset + length] if image is not None else read_at(source, offset, length)
                    write_all(output, block)
                if size > source_size:
                    for block in entry.overflow_payload.chunks():
                        write_all(output, block.translate(_INVERT))
                for record in entry.records:
                    offset = record.offset
                    for delta in record.payload.chunks():
                        xored = int.from_bytes(read_at(output, offset, len(delta))) ^ int.from_bytes(delta)
                        output.seek(offset)
                        write_all(output, xored.to_bytes(len(delta)))
                        offset += len(delta)
                expected = entry.source_md5 if reverse else entry.target_md5
                if _digest(output) != expected:
                    raise ApplyFailed('RUP output MD5 mismatch')
                restored = image.restore(read_at(output, 0, size)) if image is not None and (image.prefix or image.chunks) else None
                target.seek(0)
                target.truncate()
                if restored is not None:
                    write_all(target, restored)
                else:
                    for offset in range(0, size, 65536):
                        write_all(target, read_at(output, offset, min(65536, size - offset)))
                target.seek(0)
        finally:
            source.seek(position)
