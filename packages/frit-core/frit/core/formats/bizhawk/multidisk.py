# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''BizHawk Multidisk Bundler XML playlists.'''

from typing import Final
lazy from xml.parsers.expat import ExpatError, ParserCreate

from ..platform import Platform
from ...rom.base import ROMMedia
from ...rom.hash import RANotSupported
from ...rom.helpers.playlist import LibRetroPlaylistCRC, PlaylistROM
from ...types.format import PRIORITY_HEURISTIC

_ROOT_TAG: Final = 'BizHawk-XMLGame'
_ASSET_PATH: Final = (_ROOT_TAG, 'LoadAssets', 'Asset')


class BizHawkMultiDiskBundle(
    PlaylistROM,
    name='BizHawk Multidisk Bundler XML',
    id='bizhawk-multidisk',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.xml'}),
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroPlaylistCRC,
    supports_softpatching=False,
):
    '''Standalone BizHawk XML playlist with ordered asset references.'''
    __slots__ = ()

    @staticmethod
    def _parse_entries(data: bytes) -> tuple[str, ...]:
        entries: list[str] = []
        elements: list[str] = []

        def start_element(name: str, attributes: dict[str, str]) -> None:
            if not elements and (name != _ROOT_TAG or not {'System', 'Name'} <= attributes.keys()):
                raise ValueError('Invalid BizHawk bundle root')

            elements.append(name)
            if len(elements) == len(_ASSET_PATH) and tuple(elements) == _ASSET_PATH:
                if (path := attributes.get('FileName')) and path.strip():
                    entries.append(path)

        def end_element(name: str) -> None:
            elements.pop()

        def reject_doctype(name: str, system_id: str | None, public_id: str | None, has_internal_subset: int) -> None:
            raise ValueError('Document type declarations are unsupported')

        parser = ParserCreate(namespace_separator='}')
        parser.StartElementHandler = start_element
        parser.EndElementHandler = end_element
        parser.StartDoctypeDeclHandler = reject_doctype

        try:
            parser.Parse(data, True)
        except (ExpatError, LookupError, ValueError):
            return ()

        return tuple(entries)


FORMATS: Final = (BizHawkMultiDiskBundle,)
