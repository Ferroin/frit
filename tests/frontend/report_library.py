# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''A synthetic ROM collection for recording the full output of the report commands and tools.

   The recorded outputs are the JSON files in `tests/data/reports/`. They
   show that a change to the scan code does not change what the frontends
   report, so they are only meant to be edited together with a change that
   is meant to change the reports.'''

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import json
lazy import os
lazy import zlib

lazy from importlib import import_module
lazy from io import BytesIO
lazy from zipfile import ZipFile

lazy from frit.core.dat.retroachievements.api import Game, GameHash
lazy from frit.core.file.patch.ips import IPSPatch
lazy from tests.core.dat.retroachievements.helpers import seed_cache
lazy from tests.helpers import SYNTHETIC_ROMS

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any, Final, Self

_RECORDED: Final = Path(__file__).parents[1] / 'data' / 'reports'

#: The part of an error message naming the file in the library that a ROM scanned after it claims.
_CLAIMED: Final = '<library>/roms/disc/game.bin: '

#: The RetroAchievements console IDs of the ROMs in the library.
_CONSOLES: Final = frozendict({'atari-2600': 25, 'nes': 7, 'sms': 11})


def _digests(data: bytes) -> dict[str, str]:
    '''Return the lowercase hexadecimal digests of `data` by algorithm.'''
    return {'crc32': f'{zlib.crc32(data):08x}'} | {
        name: hashlib.new(name, data, usedforsecurity=False).hexdigest() for name in ('md5', 'sha1', 'sha256')
    }


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportLibrary:
    '''A directory of ROMs, and the databases to match them against.

       `contents` maps names to the data that hashes in the reports are
       computed from, for normalize().'''
    #: The directory of ROMs to report on.
    roms: Path
    #: A Logiqx DAT listing most of the ROMs, and one that is missing.
    dat: Path
    #: A directory of libretro RDB files listing some of the ROMs.
    rdbs: Path
    contents: frozendict[str, bytes]

    def seed_retroachievements(self: Self, state_dir: Path) -> None:
        '''Store the game lists for the ROMs in the RetroAchievements database kept in `state_dir`.'''
        games = {'nes': ('loose.nes, unheadered',), 'sms': ('inner.sms', 'patched.sms, patched'), 'atari-2600': ()}
        root = state_dir / 'retroachievements' / 'dats'

        for index, (system, names) in enumerate(games.items()):
            console = _CONSOLES[system]
            seed_cache(root, console, *(
                Game(id=10 * index + number, title=name, console_id=console, achievements=5, hashes=(
                    GameHash(md5=_digests(self.contents[name])['md5'], patch_url=None),
                ))
                for number, name in enumerate(names, 1)
            ))

    def normalize(self: Self, value: Any) -> Any:
        '''Return report output with the directory of the library, path separators, and hashes replaced with stable names.

           The names of what matched are sorted, as they are reported in the
           arbitrary order of a set.'''
        names = {
            form: f'<{algorithm} of {name}>'
            for name, data in self.contents.items() for algorithm, digest in _digests(data).items()
            for form in (digest, digest.upper())
        }

        def convert(value: Any) -> Any:
            if isinstance(value, dict):
                return {
                    convert(key): convert(sorted(item) if key in ('identifiers', 'matched') and isinstance(item, (list, tuple)) else item)
                    for key, item in value.items()
                }
            if isinstance(value, (list, tuple)):
                return [convert(item) for item in value]
            if not isinstance(value, str):
                return value

            value = value.replace(str(self.roms.parent), '<library>').replace(os.sep, '/')
            for digest, name in names.items():
                value = value.replace(digest, name)
            return value

        return convert(value)

    def check(self: Self, name: str, output: dict[str, object], *, concurrent: bool = False) -> None:
        '''Check that report output is as recorded in the file with the given name, without its extension.

           `concurrent` MUST be set if worker processes scanned the library.
           The error for the disc image may then be missing, as it is only
           shown if its scan ends before that of the CUE sheet claiming it.'''
        recorded = json.loads((_RECORDED / f'{name}.json').read_text(encoding='utf-8'))
        normalized = self.normalize(output)

        if concurrent and not any(_CLAIMED in error for error in normalized['errors']):
            recorded['errors'] = [error for error in recorded['errors'] if _CLAIMED not in error]

        assert normalized == recorded


def _rdb(*records: dict[str, object]) -> bytes:
    '''Return a libretro database holding `records`.'''
    pack = cast('Callable[[object], bytes]', import_module('msgpack').packb)
    body = b''.join(map(pack, records)) + pack(None)
    return b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + pack({'count': len(records)})


def make_report_library(root: Path) -> ReportLibrary:
    '''Create a library in the new directory `root`.

       It holds loose ROMs, an archive with several ROMs, a disc image with
       a CUE sheet, a playlist, a ROM with a patch beside it, a file that
       several formats match equally well (`tied.bin`), a file that matches
       a format but cannot be loaded (`broken.nbz`), and a file that is not
       a ROM.'''
    roms = root / 'roms'
    sms = SYNTHETIC_ROMS['synthetic.sms']()
    nes = b'NES\x1a' + bytes((1, 1)) + bytes(10 + 24 * 1024)
    contents = {
        'loose.nes': nes,
        'loose.nes, unheadered': nes[0x10:],
        'inner.sms': sms,
        'first.nes': nes[:-1] + b'\x01',
        'first.nes, unheadered': nes[0x10:-1] + b'\x01',
        'second.sms': bytes((sms[0] ^ 1,)) + sms[1:],
        'game.cue': b'FILE "game.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n',
        'game.bin': bytes(2352),
        'list.m3u': b'nested/inner.sms\n',
        'patched.sms': bytes((sms[0] ^ 2,)) + sms[1:],
        'patched.sms, patched': bytes((sms[0] ^ 3,)) + sms[1:],
        'tied.bin': bytes(0x4000),
        'broken.nbz': b'not a disk image',
        'readme.txt': b'not a ROM',
    }

    for directory in ('disc', 'nested'):
        (roms / directory).mkdir(parents=True)

    for path in (
        'broken.nbz', 'disc/game.bin', 'disc/game.cue', 'list.m3u', 'loose.nes', 'nested/inner.sms', 'patched.sms', 'readme.txt', 'tied.bin',
    ):
        (roms / path).write_bytes(contents[Path(path).name])

    (roms / 'patched.ips').write_bytes(
        IPSPatch.generate(BytesIO(contents['patched.sms']), BytesIO(contents['patched.sms, patched'])),
    )

    with ZipFile(roms / 'pack.zip', 'w') as archive:
        for name in ('first.nes', 'second.sms'):
            archive.writestr(name, contents[name])

    games = {
        'Broken': ('broken.nbz',),
        'Disc': ('game.cue', 'game.bin'),
        'First': ('first.nes',),
        'Loose': ('loose.nes',),
        'Lost': (),
        'Patched': ('patched.sms, patched',),
        'Tied': ('tied.bin',),
        'Unpatched': ('patched.sms',),
    }
    entries = []
    for game, files in games.items():
        items = ''.join(
            f'<rom name="{name.partition(',')[0]}" size="{len(contents[name])}" crc="{digests["crc32"]}" sha1="{digests["sha1"]}"/>'
            for name in files for digests in (_digests(contents[name]),)
        )
        entries.append(f'<game name="{game}"><description>{game}</description>{items or '<rom name="lost.bin" size="1" crc="01234567"/>'}</game>')

    dat = root / 'library.dat'
    dat.write_text(
        f'<?xml version="1.0"?><datafile><header><name>Library</name></header>{"".join(entries)}</datafile>', encoding='utf-8',
    )
    rdbs = root / 'rdbs'
    rdbs.mkdir()
    (rdbs / 'Synthetic.rdb').write_bytes(_rdb(*(
        {'name': game, 'rom_name': name.partition(',')[0], 'size': len(contents[name]), 'crc': zlib.crc32(contents[name]).to_bytes(4, 'big')}
        for game, name in (('Inner', 'inner.sms'), ('Patched', 'patched.sms, patched'), ('Unpatched', 'patched.sms'))
    )))
    return ReportLibrary(roms=roms, dat=dat, rdbs=rdbs, contents=frozendict(contents))


__all__: Final = ('ReportLibrary', 'make_report_library')
