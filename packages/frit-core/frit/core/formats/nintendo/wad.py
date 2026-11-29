# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared structures and filesystem for installable Wii WAD and DSi TAD archives.'''

import re
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ...rom.base import ROMFSImage
from ...rom.fs._filesystem import _Extent, _FilesystemFile, _Stream
from ...rom.header.core import VariableHeader
from ...rom.header.data import HeaderData, HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta, HeaderFields
lazy from ...rom.header.exceptions import BadHeader
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Any, Final, Self

    from ...rom.header.fields import HeaderFieldMap, HeaderFieldSequence
    from ...types.file import ROBinary

_ENTRY: Final = struct.Struct('>IHHQ20s')
_TMD: Final = struct.Struct('>I256s60x64sBBBBQQIHHH16s12s12s18sIHHHH')
_FIELDS: Final = (
    'Signature Type', 'Signature', 'Issuer', 'TMD Version', 'CA CRL Version', 'Signer CRL Version', 'vWii',
    'System Version', 'Title ID', 'Title Type', 'Group ID', 'Reserved', 'Region', 'Ratings', 'Reserved 2',
    'IPC Mask', 'Reserved 3', 'Access Rights', 'Title Version', 'Content Count', 'Boot Index', 'Padding',
)
_BYTE_FIELDS: Final = frozenset({'Signature', 'Issuer', 'Ratings', 'Reserved 2', 'IPC Mask', 'Reserved 3'})
_TMD_DATA: Final = tuple(HeaderDataMeta(name=name, type=bytes if name in _BYTE_FIELDS else int) for name in _FIELDS)
_LANGUAGES: Final = ('Japanese', 'English', 'German', 'French', 'Spanish', 'Italian', 'Dutch', 'Simplified Chinese',
                     'Traditional Chinese', 'Korean')


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def _align(size: int, boundary: int = 64) -> int:
    return (size + boundary - 1) & -boundary


def _read(file: ROBinary, start: int, size: int) -> bytes:
    with stream_lock(file):
        file.seek(start)
        data = file.read(size)
    if len(data) != size:
        raise BadHeader('Truncated installable archive section')
    return data


@dataclass(slots=True, frozen=True, kw_only=True)
class _Layout:
    ticket: int
    tmd: int
    tmd_size: int
    data: int
    data_size: int
    footer: int
    footer_size: int

    @classmethod
    def read(cls: type[Self], file: ROBinary, *, tad: bool = False) -> Self:
        header, kind, cert, crl, ticket, tmd, data, footer = struct.unpack('>I4s6I', _read(file, 0, 32))
        kinds = (b'Is\0\0',) if tad else (b'Is\0\0', b'ib\0\0')
        if header != 32 or kind not in kinds or ticket < 0x2A4 or not _TMD.size <= tmd <= 0x49E4:
            raise BadHeader('Invalid installable archive header')
        tik = _align(header) + _align(cert) + _align(crl)
        metadata = tik + _align(ticket)
        start = metadata + _align(tmd)
        end = start + _align(data)
        content_size = _align(data, 16) if tad else data
        required = end + footer if footer else start + content_size
        if tad and footer:
            required = min(required, start + _align(footer) + content_size)
        with stream_lock(file):
            length = file.seek(0, 2)
        if required > length:
            raise BadHeader('Installable archive sections exceed file size')
        return cls(ticket=tik, tmd=metadata, tmd_size=tmd, data=start, data_size=data, footer=end, footer_size=footer)


def _is_dsi_title(title_id: int) -> bool:
    return title_id >> 48 == 3


def _parse_contents(raw: bytes, data_size: int) -> HeaderFieldSequence:
    count = int.from_bytes(raw[0x1DE:0x1E0])
    end = _TMD.size + count * _ENTRY.size
    if len(raw) < end:
        raise BadHeader('Truncated title metadata content table')
    entries: HeaderFieldSequence = []
    ids = set()
    offset = 0
    for cid, index, kind, size, digest in _ENTRY.iter_unpack(raw[_TMD.size:end]):
        if cid in ids or offset + _align(size, 16) > data_size:
            raise BadHeader('Invalid installable archive content record')
        ids.add(cid)
        entries.append({'Content ID': cid, 'Index': index, 'Type': kind, 'Size': size, 'SHA-1': digest})
        offset += _align(size)
    return entries


class WiiTMD(VariableHeader, name='Title Metadata', min_offset=0, min_size=_TMD.size, max_size=0x49E4,
             regex=re.compile(rb'(\x00\x01\x00\x01)'), fields=(HeaderFieldMeta(name='Signature Type', type=FieldType.INTEGER, size=4),),
             data=(*_TMD_DATA, HeaderDataMeta(name='Contents', type=tuple))):
    __slots__ = ('layout',)

    def _init_header(self: Self, file: ROBinary) -> None:
        layout = self.layout = _Layout.read(file)
        self._offset = layout.tmd
        self._raw = _read(file, layout.tmd, layout.tmd_size)
        fields: HeaderFieldMap = dict(zip(_FIELDS, _TMD.unpack_from(self._raw), strict=True))
        if fields['Signature Type'] != 0x10001 or _is_dsi_title(int.from_bytes(self._raw[0x18C:0x194])):
            raise BadHeader('Invalid Wii TMD')
        fields['Contents'] = _parse_contents(self._raw, layout.data_size)
        self._fields = HeaderFields(fields)


class WiiFooter(VariableHeader, name='WAD Footer', required=False, min_offset=0, min_size=1, max_size=0xFFFFFFFF,
                regex=re.compile(rb'(.+)', re.DOTALL), fields=(HeaderFieldMeta(name='Size', type=FieldType.INTEGER, size=4),),
                data=(HeaderDataMeta(name='Size', type=int),)):
    __slots__ = ('_decoded', '_file', '_size')

    def _init_header(self: Self, file: ROBinary) -> None:
        layout = _Layout.read(file)
        if not layout.footer_size:
            raise BadHeader('No WAD footer')
        self._offset = layout.footer
        self._file = file
        self._size = layout.footer_size
        raw = _read(file, layout.footer, min(layout.footer_size, 0x9C + len(_LANGUAGES) * 84))
        title = int.from_bytes(_read(file, layout.tmd + 0x18C, 8))
        self._decoded: dict[str, str | int] = {}
        if title == 0x100000002 or title >> 32 in (0x10001, 0x10002, 0x10004, 0x10008):
            if len(raw) >= 0x9C + len(_LANGUAGES) * 84:
                for i, language in enumerate(_LANGUAGES):
                    start = 0x9C + i * 84
                    name = raw[start:start + 84].decode('utf-16-be', errors='replace').partition('\0')[0]
                    if name:
                        self._decoded[language] = name
        if self._size == 64:
            label = raw[:0x20].rstrip(b'\0')
            if re.fullmatch(rb'[ -~]+', label):
                self._decoded['Build Label'] = label.decode('ascii')
                if stamp := re.search(rb'\.(\d{10})$', label):
                    self._decoded['Build Timestamp (YYMMDDhhmm)'] = stamp[1].decode('ascii')
                if int.from_bytes(raw[0x20:0x28]) == title and title:
                    self._decoded['Title ID'] = title
                self._decoded['Version'] = int.from_bytes(raw[0x2C:0x2E])
                builder = raw[0x30:].rstrip(b'\0')
                if re.fullmatch(rb'[ -~]+', builder):
                    self._decoded['Builder'] = builder.decode('ascii')
        self._fields = HeaderFields({'Size': self._size})

    @property
    def raw(self: Self) -> bytes:
        return _read(self._file, self._offset, self._size)

    def __getitem__(self: Self, key: str) -> HeaderData:
        if key in self._decoded:
            return HeaderData(value=self._decoded[key], valid=None)
        return super().__getitem__(key)

    def __iter__(self: Self) -> Iterator[str]:
        yield from super().__iter__()
        yield from self._decoded

    def __len__(self: Self) -> int:
        return super().__len__() + len(self._decoded)

    def __contains__(self: Self, key: Any) -> bool:
        return key in self._decoded or super().__contains__(key)


class _Content(_FilesystemFile['_ContentFS']):
    __slots__ = ('key', 'iv')
    key: bytes
    iv: bytes

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        assert extent.start is not None
        block = offset & -16
        skip = offset - block
        iv = _read(self._source, extent.start + block - 16, 16) if block else self.iv
        encrypted = _read(self._source, extent.start + block, _align(skip + count, 16))
        return _aes_cbc_decrypt(self.key, iv, encrypted)[skip:skip + count]


class _ContentFS(_Stream, ROMFSImage):
    __slots__ = ('_children_map',)

    def __init__(self: Self, file: ROBinary, start: int, size: int, fields: HeaderFields, key: bytes) -> None:
        super().__init__(file, (_Extent(start=start, size=size),), '/')
        children = {}
        offset = start
        for item in fields.get_sequence('Contents'):
            name = f'{item.get_value(int, "Content ID"):08x}.app'
            size = item.get_value(int, 'Size')
            child = _Content(file, self, (_Extent(start=offset, size=size),), name)
            child.key = key
            child.iv = item.get_value(int, 'Index').to_bytes(2) + bytes(14)
            children[name] = child
            offset += _align(size)
        self._children_map = frozendict(children)

    @property
    def children(self: Self) -> frozendict[str, _Content]:
        return self._children_map

    @property
    def fs_image(self: Self) -> Self:
        return self
