# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the plan of the files to write, shared by the frontends.'''

from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

import pytest

from frit.frontend._common.selection import (
    GameKind,
    SelectedAuxiliary,
    SelectedFile,
    SelectedGame,
    SelectionResult,
    SkipReason,
    SourceRef,
    UnselectedGame,
)
lazy from frit.frontend._common.archive_output import Packer, archive_format, glob_pattern
lazy from frit.frontend._common.output_path import PathLayout, TargetRules
lazy from frit.frontend._common.path_template import PathTemplate, PathToken
lazy from frit.frontend._common.plan import Plan, PlannedArchive, PlannedConversion, PlannedOutput, make_plan
lazy from frit.frontend._common.scan import ScanFailure

if TYPE_CHECKING:
    from collections.abc import Mapping


def _file(name: str, source: str, *, size: int = 1, part: str | None = None, others: tuple[str, ...] = (), **digests: str) -> SelectedFile:
    '''Return a file whose data comes from the file named `source`, with `others` holding the same data.'''
    sources = tuple(SourceRef(path=Path(path), format='raw', part=part) for path in (source, *others))
    return SelectedFile(name=name, size=size, sources=sources, digests=frozendict(digests))


def _game(name: str, *files: SelectedFile, group: str = 'DAT') -> SelectedGame:
    paths = tuple(file.sources[0].path for file in files)
    return SelectedGame(group=group, name=name, kind=GameKind.ITEMS, files=files, paths=paths)


def _no_hash(source: SourceRef) -> Mapping[str, str]:
    '''Fail a test in which no data has to be read.'''
    pytest.fail(f'Hashed {source.path}')


def _plan(*games: SelectedGame, warnings: list[str] | None = None, skipped: Mapping[SkipReason, tuple[Path, ...]] | None = None) -> Plan:
    '''Plan games none of whose data has to be read.'''
    unused: list[str] = []
    selection = SelectionResult(games=games, skipped=frozendict(skipped or {}), incomplete=(), errors=())
    return make_plan(selection, TargetRules(), hash_source=_no_hash, warn=(warnings if warnings is not None else unused).append)


def _copied(*games: SelectedGame, template: str = '{region}', warnings: list[str] | None = None, zipped: bool = False) -> Plan:
    '''Plan the copies of games for a template.'''
    packer = Packer(archive_format('zip', {'type': 'zip'})) if zipped else None
    layout = PathLayout(template=PathTemplate.parse(template), dat_name=False)
    skipped = frozendict({SkipReason.DUPLICATE: (Path('other'),)})
    return make_plan(
        SelectionResult(games=games, skipped=skipped), TargetRules(name_limit=60), hash_source=_no_hash,
        warn=pytest.fail if warnings is None else warnings.append, layout=layout, packer=packer,
    )


def _with(game: SelectedGame, **tokens: tuple[str, ...]) -> SelectedGame:
    return replace(game, token_values=frozendict({PathToken(name): values for name, values in tokens.items()}))


def test_copies() -> None:
    '''Each copy of a game MUST be planned, and MUST refer to the game and to the files of the copies before it.'''
    files = _file('a', 'x'), _file('b', 'y')
    plan = _copied(_with(_game('One', *files), region=('USA', 'EUR', 'JPN')), _with(_game('Two', _file('c', 'z')), region=('USA',)))

    assert [str(output.path) for output in plan.outputs] == [
        'USA/One/a', 'USA/One/b', 'EUR/One/a', 'EUR/One/b', 'JPN/One/a', 'JPN/One/b', 'USA/c',
    ]
    assert [(game.source, game.outputs) for game in plan.games] == [(0, (0, 1)), (0, (2, 3)), (0, (4, 5)), (1, (6,))]
    assert plan.copies == {2: (0,), 3: (1,), 4: (0, 2), 5: (1, 3)}
    assert dict(plan.skipped) == {SkipReason.DUPLICATE: (Path('other'),)}


def test_copies_with_same_paths() -> None:
    '''Copies whose paths are the same on some system MUST be planned once.'''
    plan = _copied(_with(_game('One', _file('a', 'x')), category=('Games', 'games', 'Other')), template='{category}')
    assert [str(output.path) for output in plan.outputs] == ['Games/a', 'Other/a']
    assert len(plan.games) == 2


@pytest.mark.parametrize('zipped', (False, True))
def test_clash_of_copies_with_same_paths(zipped: bool) -> None:
    '''A clash of copies whose paths are the same on some system MUST be reported once.'''
    warnings: list[str] = []
    first = _with(_game('Same', _file('a', 'x')), category=('Games',))
    second = _with(_game('Same', _file('a', 'y', size=2), group='More'), category=('Games', 'games', 'Other', 'GAMES'))
    plan = _copied(first, second, template='{category}', warnings=warnings, zipped=zipped)

    name = 'Same.zip' if zipped else 'a'
    assert [str(output.path) for output in plan.outputs] == [f'Games/{name}', f'Other/{name}']
    assert (len(plan.clashes), len(warnings)) == (1, 1)


def test_copies_shared_with_other_game() -> None:
    '''A file that another game already needs MUST be planned once, also if it is a copy.'''
    plan = _copied(_with(_game('One', _file('a', 'x')), region=('EUR',)), _with(_game('Two', _file('a', 'x')), region=('USA', 'EUR')))
    assert [str(output.path) for output in plan.outputs] == ['EUR/a', 'USA/a']
    assert [(game.source, game.outputs) for game in plan.games] == [(0, (0,)), (1, (1,)), (1, (0,))]
    assert plan.copies == {0: (1,)}


def test_copies_shared_by_games() -> None:
    '''An output that is a copy for several games MUST refer to the copies of the first of them, which are written before it.'''
    plan = _copied(_with(_game('One', _file('a', 'x')), region=('USA', 'EUR')), _with(_game('Two', _file('a', 'x')), region=('JPN', 'EUR')))
    assert [str(output.path) for output in plan.outputs] == ['USA/a', 'EUR/a', 'JPN/a']
    assert plan.copies == {1: (0,)}


@pytest.mark.parametrize('zipped', (False, True))
@pytest.mark.parametrize('fails', (False, True))
def test_hashing_for_copies(fails: bool, zipped: bool) -> None:
    '''Each source MUST be hashed once at most for all copies of the games, and an error MUST be reported once.'''
    hashed: list[str] = []

    def hash_source(source: SourceRef) -> Mapping[str, str]:
        hashed.append(source.path.name)
        if fails:
            raise OSError('Unreadable')
        return {'sha256': source.path.name}

    regions = ('USA', 'EUR', 'JPN')
    games = tuple(_with(_game('Same', _file('a', path), group=path), region=regions) for path in ('x', 'y'))
    warnings: list[str] = []
    plan = make_plan(
        SelectionResult(games=games, skipped=frozendict()), TargetRules(), hash_source=hash_source, warn=warnings.append,
        layout=PathLayout(template=PathTemplate.parse('{region}'), dat_name=False),
        packer=Packer(archive_format('zip', {'type': 'zip'})) if zipped else None,
    )

    assert hashed == (['x'] if fails else ['x', 'y'])
    assert plan.errors == ((ScanFailure(path=Path('x'), error='Unreadable'),) if fails else ())
    assert (len(plan.games), len(plan.clashes), len(warnings)) == (3, 3, 3)


@pytest.mark.parametrize('zipped', (False, True))
def test_clash_of_one_copy(zipped: bool) -> None:
    '''A clash MUST only leave out the copy that it affects, which MUST be named, and its files MUST NOT be skipped.'''
    warnings: list[str] = []
    first = _with(_game('Same', _file('a', 'x')), region=('USA',))
    second = _with(_game('Same', _file('a', 'y', size=2, others=('other',)), group='More'), region=('USA', 'EUR'))
    plan = _copied(first, second, warnings=warnings, zipped=zipped)

    name = 'Same.zip' if zipped else 'a'
    assert [str(output.path) for output in plan.outputs] == [f'USA/{name}', f'EUR/{name}']
    assert warnings == [f"Skipping the copy of 'Same' of 'More' in 'USA': 'Same' of 'DAT' already needs the path 'USA/{name}' for other data"]
    assert len(plan.clashes) == 1
    assert dict(plan.skipped) == {SkipReason.DUPLICATE: (Path('other'),)}


def test_unusable_path_of_one_copy() -> None:
    '''A path that cannot be used MUST only leave out its copy, and the game if there is no other.'''
    warnings: list[str] = []
    game = _with(_game('One', _file('a', 'x', others=('other',))), category=('..', 'Games', 'y' * 61))
    plan = _copied(game, template='{category}', warnings=warnings)
    assert [str(output.path) for output in plan.outputs] == ['Games/a']
    assert [warning.partition(':')[0] for warning in warnings] == [
        "Skipping the copy of 'One' of 'DAT' in '..'", f"Skipping the copy of 'One' of 'DAT' in {'y' * 61!r}",
    ]
    assert dict(plan.skipped) == {SkipReason.DUPLICATE: (Path('other'),)}

    warnings.clear()
    plan = _copied(_with(game, category=('..',)), template='{category}', warnings=warnings)
    assert (plan.outputs, dict(plan.skipped)) == ((), {SkipReason.CLASH: (Path('other'), Path('x'))})
    assert warnings[0].startswith("Skipping 'One' of 'DAT':")


@pytest.mark.parametrize('zipped', (False, True))
def test_clash_within_every_copy(zipped: bool) -> None:
    '''Files of a game that need the same path MUST be reported once for the game, not for each copy.'''
    warnings: list[str] = []
    game = _with(_game('One', _file('a', 'x'), _file('A', 'y', size=2)), region=('USA', 'EUR'))
    plan = _copied(game, warnings=warnings, zipped=zipped)
    assert (len(plan.clashes), plan.outputs) == (1, ())
    assert len(warnings) == 1
    assert warnings[0].startswith("Skipping 'One' of 'DAT': several of its files need the path 'USA/One")


def _clashes(plan: Plan) -> list[tuple[str, list[str]]]:
    return [(clash.path, [game.name for game in clash.games]) for clash in plan.clashes]


def _names(plan: Plan) -> list[str]:
    return [game.game.name for game in plan.games]


def test_plan() -> None:
    '''The plan MUST list the outputs in the order of the games, with what the selection found about them.'''
    failure = ScanFailure(path=Path('bad'), error='Broken')
    incomplete = UnselectedGame(group='DAT', name='Partial', missing=('gone',))
    selection = SelectionResult(
        games=(_game('B', _file('2', 'b2', size=2, sha1='x'), _file('1', 'b1')), _game('A', _file('a', 'a'))),
        skipped=frozendict({SkipReason.UNMATCHED: (Path('other'),)}), incomplete=(incomplete,), errors=(failure,),
    )
    plan = make_plan(selection, TargetRules(), hash_source=_no_hash, warn=pytest.fail, layout=PathLayout(dat_name=False))

    outputs = [output for output in plan.outputs if isinstance(output, PlannedOutput)]
    assert [(str(output.path), output.size, output.source.path.name, output.digests) for output in outputs] == [
        ('B/2', 2, 'b2', {'sha1': 'x'}), ('B/1', 1, 'b1', {}), ('a', 1, 'a', {}),
    ]
    assert [game.outputs for game in plan.games] == [(0, 1), (2,)]
    assert (plan.skipped, plan.incomplete, plan.errors, plan.clashes) == (selection.skipped, (incomplete,), (failure,), ())


def test_same_data() -> None:
    '''A file that several games need MUST be planned once, without reading it if the scan already shows that the data is the same.'''
    plan = _plan(
        _game('One', _file('same', 'x', sha1='1')),
        _game('Two', _file('SAME', 'y', sha1='1', md5='2')),
        _game('Three', _file('same', 'x')),
        _game('Four', _file('part', 'z', part='data')),
        _game('Five', _file('part', 'z', part='data')),
    )

    assert _names(plan) == ['One', 'Two', 'Three', 'Four', 'Five']
    assert [game.outputs for game in plan.games] == [(0,), (0,), (0,), (1,), (1,)]
    assert (plan.clashes, plan.skipped) == ((), {})


def test_clash_between_games() -> None:
    '''The first of two games that need a path for different data MUST be kept, and the other MUST be skipped as a whole.'''
    warnings: list[str] = []
    plan = _plan(
        _game('One', _file('Pok\u00e9', 'x', size=1)),
        _game('Two', _file('POKE\u0301', 'y', size=2)),
        _game('Three', _file('a', 'a', sha1='1')),
        _game('Four', _file('a', 'b', sha1='2')),
        warnings=warnings,
    )

    assert _names(plan) == ['One', 'Three']
    assert _clashes(plan) == [('DAT/POKE\u0301', ['One', 'Two']), ('DAT/a', ['Three', 'Four'])]
    assert plan.skipped == {SkipReason.CLASH: (Path('b'), Path('y'))}
    assert len(warnings) == 2
    assert "'Four' of 'DAT'" in warnings[-1]


def test_hashing() -> None:
    '''Data MUST only be read, and only once, if the paths and sizes are the same and no hash that both have decides it.'''
    data = {'x': '1', 'y': '1', 'z': '2'}
    hashed: list[str] = []

    def hash_source(source: SourceRef) -> Mapping[str, str]:
        hashed.append(source.path.name)
        if source.path.name not in data:
            raise EOFError
        return {'sha256': data[source.path.name]}

    selection = SelectionResult(
        games=(
            _game('One', _file('a', 'x', sha1='1')), _game('Same', _file('a', 'y', md5='1')), _game('Other', _file('a', 'z')),
            _game('Size', _file('a', 'x', size=2)), _game('Path', _file('b', 'z')), _game('Broken', _file('a', 'bad')),
        ),
        skipped=frozendict(), incomplete=(), errors=(),
    )
    plan = make_plan(selection, TargetRules(), hash_source=hash_source, warn=lambda _: None)

    assert hashed == ['x', 'y', 'z', 'bad']
    assert _names(plan) == ['One', 'Same', 'Path']
    assert [names for _, names in _clashes(plan)] == [['One', 'Other'], ['One', 'Size'], ['One', 'Broken']]
    # The error has no message of its own.
    assert plan.errors == (ScanFailure(path=Path('bad'), error='EOFError'),)


def test_clash_within_game() -> None:
    '''A game that needs a path for different data MUST be skipped, while a file that it lists twice MUST be written once.'''
    warnings: list[str] = []
    plan = _plan(
        _game('Twice', _file('a', 'x', sha1='1'), _file('A', 'y', sha1='1'), _file('b', 'z')),
        _game('Clash', _file('a', 'v', sha1='1'), _file('A', 'w', sha1='2')),
        _game('Folder', _file('a/b', 't'), _file('A', 'u')),
        warnings=warnings,
    )

    assert _names(plan) == ['Twice']
    assert plan.games[0].outputs == (0, 1)
    assert _clashes(plan) == [('DAT/Clash/A', ['Clash']), ('DAT/Folder/a', ['Folder'])]
    assert all('several of its files' in warning for warning in warnings)


def test_folder_clash() -> None:
    '''A path MUST NOT be used for both a file and a folder, whichever is planned first.'''
    plan = _plan(
        _game('Game', _file('a', '1'), _file('b', '2')), _game('File', _file('game', '3')),
        _game('Single', _file('Name', '4')), _game('name', _file('a', '5'), _file('b', '6')),
    )

    assert _names(plan) == ['Game', 'Single']
    assert _clashes(plan) == [('DAT/game', ['Game', 'File']), ('DAT/name', ['Single', 'name'])]


def test_rejected_game_reserves_nothing() -> None:
    '''The other paths of a game that is skipped MUST stay free for the games after it.'''
    plan = _plan(
        _game('One', _file('a', '1', size=1)),
        _game('Two/x', _file('f/g', '2'), _file('../a', '3')),
        _game('Two', _file('a', '4', size=2)),
        _game('Two', _file('x', '5'), _file('y', '6')),
    )

    assert _names(plan) == ['One', 'Two']
    assert [str(output.path) for output in plan.outputs] == ['DAT/a', 'DAT/Two/x', 'DAT/Two/y']


def test_skipped_files() -> None:
    '''The files of a skipped game MUST be counted once for the first reason, unless another game uses them.'''
    fixed = SelectedFile(name='../x', size=1, sources=(SourceRef(path=Path('fixed'), format='raw'),), fixed=True)
    warnings: list[str] = []
    plan = _plan(
        _game('Kept', _file('a', 'kept')),
        _game('Out', _file('a', 'lost', size=2, others=('other', 'kept'))),
        _game('Fixed', fixed),
        _game('Both', _file('../b', 'both')),
        _game('Both', SelectedFile(name='..', size=1, sources=(SourceRef(path=Path('both'), format='raw'),), fixed=True)),
        warnings=warnings,
        skipped={SkipReason.DUPLICATE: (Path('other'),), SkipReason.UNMATCHED: (Path('none'),)},
    )

    assert {reason: list(map(str, paths)) for reason, paths in plan.skipped.items()} == {
        SkipReason.CLASH: ['both', 'lost', 'other'], SkipReason.FIXED_NAME: ['fixed'], SkipReason.UNMATCHED: ['none'],
    }
    # Unsafe paths are not clashes with another file, but the user is told about them as well.
    assert len(plan.clashes) == 1
    assert len(warnings) == 4


def _packed(*games: SelectedGame, warnings: list[str] | None = None, exclude: tuple[str, ...] = ()) -> Plan:
    '''Plan games that are written to ZIP archives.'''
    packer = Packer(archive_format('zip', {'type': 'zip'}), exclude=map(glob_pattern, exclude))
    selection = SelectionResult(games=games, skipped=frozendict())
    return make_plan(
        selection, TargetRules(), hash_source=_no_hash, warn=pytest.fail if warnings is None else warnings.append, packer=packer,
    )


def _contents(plan: Plan) -> dict[str, list[str] | None]:
    '''Return the names of the files in each archive of a plan by its path, with None for files that are not packed.'''
    return {
        str(output.path): [str(member.path) for member in output.members] if isinstance(output, PlannedArchive) else None
        for output in plan.outputs
    }


def test_archives() -> None:
    '''Each game MUST get one archive with its files in order, in the names that they would have as loose files.'''
    plan = _packed(
        _game('One', _file('a', '1')), _game('Two', _file('x/b', '2'), _file('a', '3', size=7, sha1='x')),
        _game('Loose', _file('a', '4'), _file('b.ISO', '5')), exclude=('*.iso',),
    )

    assert _contents(plan) == {'DAT/One.zip': ['a'], 'DAT/Two.zip': ['x/b', 'a'], 'DAT/Loose/a': None, 'DAT/Loose/b.ISO': None}
    assert [game.outputs for game in plan.games] == [(0,), (1,), (2, 3)]
    archive = plan.outputs[1]
    assert isinstance(archive, PlannedArchive)
    member = archive.members[1]
    assert isinstance(member, PlannedOutput)
    assert (archive.copy, member.size, member.digests) == (None, 7, {'sha1': 'x'})


def test_archive_with_disk() -> None:
    '''MAME disks MUST be written beside the archive, and a game that only has disks MUST NOT get an archive.'''
    disk = replace(_file('disk', '1'), disk=True)
    plan = _packed(_game('Game', _file('rom', '2'), disk), _game('Disk', disk))

    assert _contents(plan) == {'DAT/Game.zip': ['rom'], 'DAT/Game/disk.chd': None, 'DAT/Disk/disk.chd': None}
    assert plan.games[0].outputs == (0, 1)


def test_same_archive() -> None:
    '''An archive MUST be written once for games that need the same files in it, whatever their order is.'''
    first, second = _file('a', 'x', sha1='1'), _file('b', 'y')
    plan = _packed(_game('Game', first, second), _game('GAME', second, _file('A', 'z', sha1='1')))
    assert (_names(plan), len(plan.outputs), plan.clashes) == (['Game', 'GAME'], 1, ())


@pytest.mark.parametrize('files', (
    (_file('a', 'x', sha1='1'),),
    (_file('a', 'x', sha1='1'), _file('c', 'y')),
    (_file('a', 'z', sha1='2'), _file('b', 'y')),
))
def test_archive_clash(files: tuple[SelectedFile, ...]) -> None:
    '''Games that need archives with the same path but other files MUST clash.'''
    warnings: list[str] = []
    plan = _packed(_game('Game', _file('a', 'x', sha1='1'), _file('b', 'y')), _game('game', *files), warnings=warnings)
    assert _clashes(plan) == [('DAT/game.zip', ['Game', 'game'])]
    assert (_names(plan), len(warnings)) == (['Game'], 1)


def test_archive_and_file_clash() -> None:
    '''An archive MUST clash with a loose file at its path, whose data is not compared with it.'''
    warnings: list[str] = []
    plan = _packed(_game('a', _file('x', '1')), _game('Loose', _file('A.zip', '2')), exclude=('*.zip',), warnings=warnings)
    assert _clashes(plan) == [('DAT/A.zip', ['a', 'Loose'])]


def test_clash_in_archive() -> None:
    '''Files of a game that need the same name in its archive MUST be handled as if they were not packed.'''
    warnings: list[str] = []
    plan = _packed(
        _game('Twice', _file('a', 'x', sha1='1'), _file('A', 'y', sha1='1')), _game('Clash', _file('a', 'v', sha1='1'), _file('A', 'w', sha1='2')),
        _game('Folder', _file('a/b', 't'), _file('A', 'u')), _game('Other', _file('a', 's', sha1='3')), warnings=warnings,
    )

    assert _contents(plan) == {'DAT/Twice.zip': ['a'], 'DAT/Other.zip': ['a']}
    assert _clashes(plan) == [('DAT/Clash.zip/A', ['Clash']), ('DAT/Folder.zip/a', ['Folder'])]


def test_unreadable_file_of_archive() -> None:
    '''The error of a file that has to be compared with another in the same archive MUST be reported.'''
    def fail(source: SourceRef) -> Mapping[str, str]:
        raise OSError('Unreadable')

    selection = SelectionResult(games=(_game('Game', _file('a', 'x'), _file('A', 'y')),), skipped=frozendict())
    packer = Packer(archive_format('zip', {'type': 'zip'}))
    plan = make_plan(selection, TargetRules(), hash_source=fail, warn=lambda _: None, packer=packer)
    assert (plan.games, plan.errors) == ((), (ScanFailure(path=Path('x'), error='Unreadable'),))


def _converted(name: str, *originals: SelectedFile, source: str = 'x', target: str = 'new') -> SelectedFile:
    '''Return a file for a ROM that is loaded from the file named `source` and converted.'''
    return SelectedFile(name=name, size=0, sources=(SourceRef(path=Path(source), format='old'),), convert=target, originals=originals)


def test_conversion() -> None:
    '''A ROM to convert MUST be planned once for the games that need the same path and data, also if it is loaded from another file.'''
    plan = _plan(
        _game('One', _converted('a.new', _file('a', 'x', sha1='1'), _file('b', 'y', size=2))),
        _game('Two', _converted('A.new', _file('c', 'z', sha1='1'), _file('d', 'y', size=2), source='z')),
    )
    output, = plan.outputs
    assert isinstance(output, PlannedConversion)
    assert (str(output.path), output.source.path.name, output.format) == ('DAT/a.new', 'x', 'new')
    assert [(str(original.path), original.size) for original in output.originals] == [('a', 1), ('b', 2)]
    assert ([game.outputs for game in plan.games], plan.clashes) == ([(0,), (0,)], ())


@pytest.mark.parametrize('second', (
    _converted('a.new', _file('a', 'z', sha1='2')),
    _converted('a.new', _file('a', 'x', sha1='1'), _file('b', 'y')),
    _converted('a.new', _file('a', 'x', sha1='1'), target='other'),
    _file('a.new', 'x', sha1='1'),
))
def test_conversion_clash(second: SelectedFile) -> None:
    '''ROMs with other data, files, or formats, and files that are not converted, MUST clash with a converted ROM at the same path.'''
    first = _converted('a.new', _file('a', 'x', sha1='1'))
    for files in ((first, second), (second, first)):
        warnings: list[str] = []
        plan = _plan(_game('One', files[0]), _game('Two', files[1]), warnings=warnings)
        assert (_names(plan), len(warnings)) == (['One'], 1)


def test_skipped_originals() -> None:
    '''The files with the data of a converted ROM of a skipped game MUST be skipped with it.'''
    plan = _plan(
        _game('One', _file('a.new', 'other')),
        replace(_game('Two', _converted('a.new', _file('a', 'x', others=('copy',)))), not_converted=(Path('part'),)), warnings=[],
    )
    assert plan.skipped == {SkipReason.CLASH: (Path('copy'), Path('x'))}
    assert plan.not_converted == ()


def test_not_converted() -> None:
    '''The ROMs that are copied though they are in a format to convert MUST be listed once.'''
    paths = (Path('b'), Path('a'))
    plan = _plan(*(replace(_game(name, _file(name, name)), not_converted=paths) for name in ('One', 'Two')))
    assert plan.not_converted == (Path('a'), Path('b'))


def test_conversion_in_archive() -> None:
    '''Converted ROMs MUST be planned as members, and patterns that exclude games MUST apply to their new names.'''
    games = (_game('One', _converted('a.new', _file('a.iso', 'x'))), _game('Two', _converted('b.chd', _file('b.iso', 'y'), source='y')))
    plan = _packed(*games, exclude=('*.chd', '*.iso'))

    assert _contents(plan) == {'DAT/One.zip': ['a.new'], 'DAT/b.chd': None}
    archive = plan.outputs[0]
    assert isinstance(archive, PlannedArchive) and isinstance(archive.members[0], PlannedConversion)


def _auxiliary(name: str, *, size: int = 1, folder: str = '', owner: int | None = 0, state: int = 0, source: str | None = None) -> SelectedAuxiliary:
    '''Return an auxiliary file that keeps its name, and is read from the path with this name unless `source` is given.'''
    path = Path(folder, name) if source is None else Path(source)
    return SelectedAuxiliary(
        source=SourceRef(path=path, format='raw', fingerprints=((path, (path, 0, 0, 0, size, state)),)), size=size,
        rel_dir=PurePosixPath(folder), source_name=name, matches_rom_stem=False, extension=path.suffix, owner_file_index=owner,
    )


def _aided(game: SelectedGame, *auxiliaries: SelectedAuxiliary, skipped: tuple[str, ...] = ()) -> SelectedGame:
    '''Return a game with auxiliary files, and some that the selection left out.'''
    return replace(
        game, auxiliary_files=auxiliaries, auxiliary_skipped_paths=tuple(map(Path, skipped)),
        auxiliary_warnings=tuple(f'Left out {name}' for name in skipped),
    )


def _plan_auxiliaries(
    *games: SelectedGame, hashes: Mapping[str, str] | None = None, skipped: tuple[str, ...] = (), template: str | None = None, zipped: bool = False,
) -> Plan:
    '''Plan games without a folder for the DAT. Hashing a source gives its value in `hashes`, and an error if it has none.'''
    def hash_source(source: SourceRef) -> Mapping[str, str]:
        if hashes is None:
            return _no_hash(source)
        if source.path.name not in hashes:
            raise OSError('Unreadable')
        return {'sha256': hashes[source.path.name]}

    return make_plan(
        SelectionResult(games=games, skipped=frozendict({SkipReason.UNMATCHED: tuple(map(Path, skipped))})), TargetRules(name_limit=60),
        hash_source=hash_source, warn=lambda _: None, packer=Packer(archive_format('zip', {'type': 'zip'})) if zipped else None,
        layout=PathLayout(dat_name=False, template=None if template is None else PathTemplate.parse(template)),
    )


def _auxiliary_paths(plan: Plan) -> list[str]:
    return [str(output.path) for output in plan.auxiliary_outputs]


@pytest.mark.parametrize('zipped', (False, True))
def test_auxiliary_outputs(zipped: bool) -> None:
    '''The auxiliary files of each game MUST be planned apart from the others, and MUST NOT be skipped any more.'''
    first = _aided(_game('One', _file('a', 'x')), _auxiliary('a.txt'), _auxiliary('b.txt', folder='docs'))
    second = _aided(_game('Two', _file('b', 'y')), _auxiliary('c.txt'), skipped=('d.txt',))
    plan = _plan_auxiliaries(first, second, skipped=('a.txt', 'docs/b.txt', 'c.txt', 'd.txt', 'other'), zipped=zipped)

    assert _names(plan) == ['One', 'Two']
    assert _auxiliary_paths(plan) == ['a.txt', 'docs/b.txt', 'c.txt']
    assert [game.auxiliary_outputs for game in plan.games] == [(0, 1), (2,)]
    assert (len(plan.outputs), plan.auxiliary_skipped, plan.auxiliary_warnings) == (2, 1, ('Left out d.txt',))
    assert dict(plan.skipped) == {SkipReason.UNMATCHED: (Path('other'),)}


def test_auxiliary_copies() -> None:
    '''Auxiliary files MUST be planned for each copy, but what the selection left out MUST be counted once.'''
    game = _aided(_with(_game('One', _file('a', 'x')), region=('USA', 'EUR')), _auxiliary('a.txt'), skipped=('b.txt',))
    plan = _plan_auxiliaries(game, template='{region}')

    assert _auxiliary_paths(plan) == ['USA/a.txt', 'EUR/a.txt']
    assert [each.auxiliary_outputs for each in plan.games] == [(0,), (1,)]
    assert (plan.auxiliary_skipped, plan.auxiliary_warnings) == (1, ('Left out b.txt',))


@pytest.mark.parametrize(('auxiliary', 'message'), (
    (_auxiliary('b'), "a file that belongs to a game needs the path 'b'"),
    (_auxiliary('B'), "a file that belongs to a game needs the path 'B'"),
    (_auxiliary('x', folder='b'), "a file that belongs to a game needs the path 'b/x'"),
    (_auxiliary('Two'), "the path 'Two' is needed as both a file and a folder"),
    (_auxiliary('y' * 61), 'is too long for the target'),
))
def test_auxiliary_file_yields(auxiliary: SelectedAuxiliary, message: str) -> None:
    '''An auxiliary file MUST be left out on its own if a file of any game needs its path, or if this is not possible.'''
    first = _aided(_game('One', _file('a', 'x')), auxiliary, _auxiliary('kept.txt'))
    others = _game('Two', _file('a', 'y'), _file('c', 'z')), _game('Three', _file('b', 'b'))
    plan = _plan_auxiliaries(first, *others, skipped=(str(auxiliary.source.path),))

    assert (_names(plan), len(plan.outputs), plan.clashes) == (['One', 'Two', 'Three'], 4, ())
    assert _auxiliary_paths(plan) == ['kept.txt']
    assert plan.auxiliary_skipped == 1
    warning, = plan.auxiliary_warnings
    assert warning.startswith(f"Skipping the auxiliary file {auxiliary.source.path} of 'One' of 'DAT'")
    assert message in warning
    assert dict(plan.skipped) == {}


def test_auxiliary_files_of_refused_game() -> None:
    '''The auxiliary files of a game that is left out MUST be skipped like before, without a warning.'''
    second = _aided(_game('Two', _file('a', 'y', size=2)), _auxiliary('a.txt'), skipped=('b.txt',))
    plan = _plan_auxiliaries(_game('One', _file('a', 'x')), second, skipped=('a.txt', 'b.txt'))

    assert (_names(plan), plan.auxiliary_outputs, plan.auxiliary_skipped, plan.auxiliary_warnings) == (['One'], (), 0, ())
    assert dict(plan.skipped) == {SkipReason.CLASH: (Path('y'),), SkipReason.UNMATCHED: (Path('a.txt'), Path('b.txt'))}


@pytest.mark.parametrize(('second', 'hashes', 'message', 'skipped'), (
    (_auxiliary('N.txt', size=2, source='other'), None, 'with other data', 1),
    (_auxiliary('N.txt', source='other'), {'n.txt': '1', 'other': '2'}, 'with other data', 1),
    (_auxiliary('N.txt', source='other'), {'n.txt': '1', 'other': '1'}, 'is written once', 0),
    (_auxiliary('n.txt'), None, 'is written once', 0),
    # A file that changed during the scan has to be compared.
    (_auxiliary('n.txt', state=1), {'n.txt': '1'}, 'is written once', 0),
    (_auxiliary('x', folder='n.txt'), None, 'as both a file and a folder', 1),
))
def test_auxiliary_clash(second: SelectedAuxiliary, hashes: Mapping[str, str] | None, message: str, skipped: int) -> None:
    '''Two auxiliary files MUST only share a path if they have the same data, which is read only if they may have.'''
    plan = _plan_auxiliaries(
        _aided(_game('One', _file('a', 'x')), _auxiliary('n.txt')), _aided(_game('Two', _file('b', 'y')), second), hashes=hashes,
    )

    assert _auxiliary_paths(plan) == ['n.txt']
    assert [game.auxiliary_outputs for game in plan.games] == [(0,), () if skipped else (0,)]
    assert (plan.auxiliary_skipped, len(plan.auxiliary_warnings), plan.clashes, plan.errors) == (skipped, 1, (), ())
    assert message in plan.auxiliary_warnings[0]
    assert "'Two' of 'DAT'" in plan.auxiliary_warnings[0]


def test_auxiliary_file_in_place_of_folder() -> None:
    '''An auxiliary file MUST NOT have the path of a folder that an earlier one needs.'''
    plan = _plan_auxiliaries(_aided(_game('One', _file('a', 'x')), _auxiliary('n', folder='docs'), _auxiliary('docs')))
    assert (_auxiliary_paths(plan), plan.auxiliary_skipped) == (['docs/n'], 1)


def test_auxiliary_file_twice_in_game() -> None:
    '''A file that several ROMs of a game share MUST be written once without a warning.'''
    plan = _plan_auxiliaries(_aided(_game('One', _file('a', 'x'), _file('b', 'y')), _auxiliary('n.txt'), _auxiliary('n.txt', owner=1)))
    assert (_auxiliary_paths(plan), plan.games[0].auxiliary_outputs) == (['One/n.txt'], (0,))
    assert (plan.auxiliary_skipped, plan.auxiliary_warnings) == (0, ())


def test_unreadable_auxiliary_file() -> None:
    '''An error while two auxiliary files are compared MUST be reported, and MUST only leave out the second one.'''
    games = (
        _aided(_game(name, _file(name, name)), _auxiliary(auxiliary, source=source), _auxiliary(f'{name}.txt'))
        for name, auxiliary, source in (('One', 'n', 'x'), ('Two', 'N', 'y'))
    )
    plan = _plan_auxiliaries(*games, hashes={'x': '1'})

    assert plan.errors == (ScanFailure(path=Path('y'), error='Unreadable'),)
    assert _auxiliary_paths(plan) == ['n', 'One.txt', 'Two.txt']
    assert plan.auxiliary_skipped == 1
