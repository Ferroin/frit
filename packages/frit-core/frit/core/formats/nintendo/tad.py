# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Title metadata and encrypted content for Nintendo DSi installable archives.

   TAD Delivery Tool documents the WAD-style layout used on hardware.
   libTWLPy also supports archives with the metadata block before content.
'''

import re

from typing import TYPE_CHECKING
lazy import hashlib

from .wad import _TMD
from ...rom.header.core import VariableHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMap, HeaderFieldMeta, HeaderFields
lazy from .wad import _aes_cbc_decrypt, _align, _ContentFS, _is_dsi_title, _Layout, _parse_contents, _read
lazy from ...rom.header.exceptions import BadHeader
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Final, Self

    from ...types.file import ROBinary

_NUMERIC_FIELDS: Final = (
    ('Title ID', 0x18C, 8),
    ('Title Type', 0x194, 4),
    ('Group ID', 0x198, 2),
    ('Title Version', 0x1DC, 2),
    ('Content Count', 0x1DE, 2),
    ('Boot Index', 0x1E0, 2),
)


class DSiTMD(
    VariableHeader, name='Title Metadata', min_offset=0, min_size=_TMD.size, max_size=0x49E4,
    regex=re.compile(rb'(\x00\x01\x00\x01)'),
    fields=(HeaderFieldMeta(name='Signature Type', type=FieldType.INTEGER, size=4),),
    data=(
        HeaderDataMeta(name='Issuer', type=bytes),
        *(HeaderDataMeta(name=name, type=int) for name, _, _ in _NUMERIC_FIELDS),
        HeaderDataMeta(name='Contents', type=tuple),
        HeaderDataMeta(name='Metadata Size', type=int),
    ),
):
    '''Title metadata for the DSi variant of the installable archive format.'''

    __slots__ = ('layout', 'ticket')

    def _init_header(self: Self, file: ROBinary) -> None:
        layout = self.layout = _Layout.read(file, tad=True)
        self._offset = layout.tmd
        self._raw = raw = _read(file, layout.tmd, layout.tmd_size)
        self.ticket = ticket = _read(file, layout.ticket, 0x1F2)
        title_id = raw[0x18C:0x194]
        if (raw[:4] != b'\0\1\0\1' or ticket[:4] != b'\0\1\0\1'
                or not _is_dsi_title(int.from_bytes(title_id)) or ticket[0x1DC:0x1E4] != title_id):
            raise BadHeader('Invalid DSi ticket or title metadata')

        entries = _parse_contents(raw, _align(layout.data_size, 16))
        if not entries:
            raise BadHeader('TAD has no content records')

        fields: HeaderFieldMap = {
            'Signature Type': 0x10001,
            'Issuer': raw[0x140:0x180].rstrip(b'\0'),
            **{name: int.from_bytes(raw[offset:offset + size]) for name, offset, size in _NUMERIC_FIELDS},
            'Contents': entries,
            'Metadata Size': layout.footer_size,
        }
        self._fields = HeaderFields(fields)


def open_tad_contents(file: ROBinary, tmd: DSiTMD, common_key: bytes) -> _ContentFS | None:
    '''Create a read-only view of the decrypted contents using the user-supplied common key.'''
    ticket = tmd.ticket
    layout = tmd.layout
    key = _aes_cbc_decrypt(common_key, ticket[0x1DC:0x1E4] + bytes(8), ticket[0x1BF:0x1CF])
    size = _align(layout.data_size, 16)
    if not layout.footer_size:
        return _ContentFS(file, layout.data, size, tmd.fields, key)

    with stream_lock(file):
        length = file_size(file)

    # With metadata present, the header alone cannot distinguish the section order. The smallest nonempty
    # content's digest identifies the correct offset without reading the whole archive.
    items = tmd.fields.get_sequence('Contents')
    item = min(items, key=lambda record: record.get_value(int, 'Size') or float('inf'))
    name = f'{item.get_value(int, "Content ID"):08x}.app'
    digest = item.get_value(bytes, 'SHA-1')
    for start, end in (
        (layout.data, layout.footer + layout.footer_size),
        (layout.data + _align(layout.footer_size), layout.data + _align(layout.footer_size) + size),
    ):
        if max(end, start + size) > length:
            continue
        contents = _ContentFS(file, start, size, tmd.fields, key)
        child = contents.children[name]
        checksum = hashlib.sha1(usedforsecurity=False)
        while chunk := child.read(0x1_0000):
            checksum.update(chunk)
        if checksum.digest() == digest:
            child.seek(0)
            return contents
    return None
