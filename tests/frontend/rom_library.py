# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''A directory of ROMs and DATs for the tests of the selection and copying of games.'''

from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from dataclasses import replace
lazy from io import BytesIO
lazy from xml.sax.saxutils import quoteattr
lazy from zipfile import ZipFile

import pytest

from frit.frontend._common.auxiliary import AuxiliaryFilter
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.file.patch import DEFAULT_LIMITS
lazy from frit.core.formats.nintendo.n3ds import _to_z3ds
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend._common import selection
lazy from frit.frontend._common.dat_load import DatSources
lazy from frit.frontend._common.scan import ScanOptions

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from concurrent.futures import Executor
    from pathlib import Path
    from typing import Any, Self

    from frit.core.dat.filter import EntryFilter
    from frit.core.rom.base import ROM
    from frit.frontend._common.path_template import PathToken
    from frit.frontend._common.scan import ChooseFormat
    from frit.frontend._common.selection import FindArchive, SelectedGame, SelectionResult

type Items = Mapping[str, bytes | str]


def never_choose(path: Path, formats: tuple[str, ...], /) -> str:
    '''Fail a test in which no format has to be chosen.'''
    pytest.fail(f'Asked to choose between {formats} for {path}')


def _rom(name: str, data: bytes | str) -> str:
    '''Return the XML element of a file with the given data, or of a MAME disk if the SHA-1 is given instead.'''
    if isinstance(data, str):
        return f'<disk name={quoteattr(name)} sha1="{data}"/>'
    return f'<rom name={quoteattr(name)} size="{len(data)}" sha1="{hashlib.sha1(data, usedforsecurity=False).hexdigest()}"/>'


def small_3ds_cartridges(monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    '''Make FRIT know only a single, small size of 3DS cartridges, so that tests do not have to write full dumps of 128 MiB.'''
    for format_id in ('nintendo-3ds-cci', 'nintendo-3ds-zcci'):
        meta = cast('type[ROM]', FORMAT_REGISTRY[format_id]).META
        assert meta.trimming is not None
        monkeypatch.setattr(cast('type[ROM]', FORMAT_REGISTRY[format_id]), 'META', replace(meta, trimming=replace(meta.trimming, sizes=(size,))))


def write_zcci(path: Path, data: bytes) -> Path:
    '''Compress a cartridge image to a new ZCCI, whatever follows the image, such as the footer of Rom Weaver.'''
    _to_z3ds(b'NCSD')(cast('ROM', {'data': BytesIO(data)}), path, frozendict())
    return path


class Library:
    '''A directory of ROMs, `roms`, and one of the DATs written by dat(), `dats`, which select() selects games with.'''
    __slots__ = ('dats', 'roms')

    def __init__(self: Self, directory: Path) -> None:
        self.roms = directory / 'roms'
        self.roms.mkdir()
        self.dats = directory / 'dats'
        self.dats.mkdir()

    def write(self: Self, name: str, data: bytes) -> Path:
        '''Write a file below `roms`.'''
        path = self.roms / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def zip(self: Self, name: str, members: Mapping[str, bytes]) -> Path:
        '''Write a ZIP archive below `roms`.'''
        path = self.roms / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(path, 'w') as archive:
            for member, data in members.items():
                archive.writestr(member, data)
        return path

    def dat(self: Self, name: str, games: Mapping[str, Items], description: str = '') -> Path:
        '''Write a DAT listing games by name, each with its files, whose name sorts it among the other DATs, and may include folders.'''
        entries = ''.join(
            f'<game name={quoteattr(game)}>{"".join(_rom(*item) for item in items.items())}</game>' for game, items in games.items()
        )
        path = self.dats / f'{name}.dat'
        path.parent.mkdir(parents=True, exist_ok=True)
        header = f'<name>{path.stem}</name>{f"<description>{description}</description>" if description else ""}'
        path.write_text(f'<?xml version="1.0"?><datafile><header>{header}</header>{entries}</datafile>', encoding='utf-8')
        return path

    def options(self: Self, *, last_resort: bool, autopatch: bool = True) -> ScanOptions:
        return ScanOptions(
            root=self.roms, autopatch=autopatch, skip_formats=(), skip_patch_formats=(), skip_container_formats=(),
            patch_limits=DEFAULT_LIMITS, last_resort=last_resort,
        )

    def collection(self: Self, entry_filter: EntryFilter | None = None) -> tuple[DatabaseCollection, DatSources]:
        '''Load the DATs, returning them with their description for worker processes.'''
        collection = DatabaseCollection.scan(self.dats).with_filter(entry_filter)
        assert not collection.errors
        return collection, DatSources(
            databases=tuple((cast('Any', database).path, 'logiqx-xml') for database in collection), skip_container_formats=(), mem_entries=None,
            disk_cache=None, entry_filter=entry_filter,
        )

    def select(
        self: Self, *, last_resort: bool = True, choose_format: ChooseFormat = never_choose, entry_filter: EntryFilter | None = None,
        executor: Executor | None = None, find_archive: FindArchive | None = None, convert: Mapping[str, str] = frozendict(),
        tokens: Collection[PathToken] = (), dat_file_names: Sequence[str | None] = (), autopatch: bool = True,
        aux_filter: AuxiliaryFilter = AuxiliaryFilter(), untrim: bool = True,
    ) -> SelectionResult:
        '''Select games with the DATs, recognizing every file unless `last_resort` is False.'''
        collection, sources = self.collection(entry_filter)
        return selection.select_with_dats(
            collection, options=self.options(last_resort=last_resort, autopatch=autopatch), sources=sources, choose_format=choose_format,
            executor=executor, archive_finder=None if find_archive is None else lambda _: find_archive, convert=convert,
            tokens=tokens, dat_file_names=dat_file_names, aux_filter=aux_filter, untrim=untrim,
        )

    def detect(
        self: Self, *, last_resort: bool = False, choose_format: ChooseFormat = never_choose, entry_filter: EntryFilter | None = None,
        executor: Executor | None = None, convert: Mapping[str, str] = frozendict(), tokens: Collection[PathToken] = (),
        untrim: bool = True,
    ) -> SelectionResult:
        '''Select games without DATs.'''
        return selection.select_by_detection(
            options=self.options(last_resort=last_resort), choose_format=choose_format, entry_filter=entry_filter,
            executor=executor, convert=convert, tokens=tokens, untrim=untrim,
        )

    def skipped(self: Self, result: SelectionResult) -> dict[str, list[str]]:
        '''Return the skipped files by reason, relative to `roms`.'''
        return {reason.value: [path.relative_to(self.roms).as_posix() for path in paths] for reason, paths in result.skipped.items()}

    def files(self: Self, game: SelectedGame) -> dict[str, str]:
        '''Map the names of the files of a game to the paths of their preferred sources, with the names of the parts used.'''
        return {
            file.name: file.sources[0].path.relative_to(self.roms).as_posix() + (f'#{file.sources[0].part}' if file.sources[0].part else '')
            for file in game.files
        }
