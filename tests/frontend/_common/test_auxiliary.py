# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the selection of the auxiliary files to copy, shared by the frontends.'''

lazy import pickle

lazy from pathlib import Path

import pytest

lazy from frit.core.rom.base import AuxiliaryFile, AuxiliaryRole
lazy from frit.frontend._common.auxiliary import AuxiliaryFilter, parse_auxiliary_files


def _matched(selected: AuxiliaryFilter) -> set[str]:
    '''Return which of some files a filter selects: two that are not patches, and two patches, one of them numbered.'''
    files = {
        'a.dosc': AuxiliaryRole.OTHER, 'a.txt': AuxiliaryRole.OTHER, 'a.ips': AuxiliaryRole.UNAPPLIED_PATCH,
        'a.IPS1': AuxiliaryRole.UNAPPLIED_PATCH,
    }
    return {name for name, role in files.items() if selected.matches(AuxiliaryFile(path=Path('folder', name), role=role))}


@pytest.mark.parametrize(('tokens', 'expected'), (
    (None, {'a.dosc', 'a.txt'}),
    (('none',), set()),
    (('all',), {'a.dosc', 'a.txt', 'a.ips', 'a.IPS1'}),
    (('+all',), {'a.dosc', 'a.txt', 'a.ips', 'a.IPS1'}),
    (('patch',), {'a.ips'}),
    (('autopatch',), {'a.ips', 'a.IPS1'}),
    (('+autopatch',), {'a.dosc', 'a.txt', 'a.ips', 'a.IPS1'}),
    (('dosc',), {'a.dosc'}),
    ((' .DOSC ', 'Ips1'), {'a.dosc', 'a.IPS1'}),
    (('-dosc',), {'a.txt'}),
    (('all', '-patch', '+.ips'), {'a.dosc', 'a.txt', 'a.ips', 'a.IPS1'}),
    (('all', '-autopatch'), {'a.dosc', 'a.txt'}),
    (('-patch', '+.ips'), {'a.dosc', 'a.txt', 'a.ips'}),
    (('+.ips', '-patch'), {'a.dosc', 'a.txt'}),
    (('-txt', '+all'), {'a.dosc', 'a.txt', 'a.ips', 'a.IPS1'}),
))
def test_filter(tokens: tuple[str, ...] | None, expected: set[str]) -> None:
    '''The items MUST be applied in order, to the default unless the first has no prefix, ignoring case and a missing dot.'''
    selected = parse_auxiliary_files(tokens)

    assert _matched(selected) == expected
    assert selected.is_none == (tokens == ('none',))
    assert pickle.loads(pickle.dumps(selected)) == selected


def test_applied_patch() -> None:
    '''A patch that was applied MUST NOT be selected, whatever the filter is.'''
    item = AuxiliaryFile(path=Path('a.ips'), role=AuxiliaryRole.APPLIED_PATCH)
    assert not any(parse_auxiliary_files(tokens).matches(item) for tokens in (None, ('all',), ('.ips',)))


@pytest.mark.parametrize('group', ('patch', 'autopatch'))
def test_excluded_patch_formats(group: str) -> None:
    '''The groups MUST NOT include the extensions of patch formats that are excluded.'''
    selected = parse_auxiliary_files((group,), skip_patch_formats=('ips',))
    assert '.ips' not in selected.include_extensions
    assert '.bps' in selected.include_extensions


@pytest.mark.parametrize(('tokens', 'message'), (
    ((), 'use none'),
    (('',), 'Empty items'),
    (('dosc', ' '), 'Empty items'),
    (('+dosc', ''), 'Empty items'),
    (('none', ''), 'Empty items'),
    (('+',), 'not an extension'),
    (('.',), 'not an extension'),
    (('+-dosc',), 'not an extension'),
    (('-all',), 'use none instead'),
    (('none', 'dosc'), 'cannot be combined'),
    (('none', 'none'), 'cannot be combined'),
    (('+none',), 'cannot be combined'),
    (('+dosc', 'ips'), 'have to come before'),
    (('a/b',), 'not an extension'),
    (('+a\\b',), 'not an extension'),
))
def test_errors(tokens: tuple[str, ...], message: str) -> None:
    '''Items that are not valid MUST be rejected with the reason.'''
    with pytest.raises(ValueError, match=message):
        parse_auxiliary_files(tokens)
