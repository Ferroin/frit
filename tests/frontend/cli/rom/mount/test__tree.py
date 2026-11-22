# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the platform-independent view of a ROM presented by `rom fs mount`.'''

import errno

from typing import TYPE_CHECKING, cast
lazy import threading

lazy from datetime import datetime, timezone

import pytest

from frit.frontend.cli.rom.mount._tree import Kind, MountTree, link_target, timestamp_ns
lazy from frit.core.rom.fs.access import resolve_entries
lazy from tests.core.rom.fs.helpers import LINKED_TREE, MemoryFile, MemoryImage

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

    from frit.core.rom.base import ROM

DEFAULT_TIME: Final = 123_000_000_000


def make_tree(symlinks: str = 'link', *, casefold: bool = False) -> MountTree:
    return MountTree(cast('ROM', {'fs0': MemoryImage(LINKED_TREE), 'data': object()}), symlinks=symlinks, default_time=DEFAULT_TIME,
                     casefold=casefold)


def metadata_tree(metadata: Mapping[str, object], data: bytes = b'data') -> MountTree:
    '''Build a tree holding a single file `file` with the given metadata.'''
    image = MemoryImage({})
    image._children['file'] = MemoryFile(image, 'file', data, metadata=metadata)
    return MountTree(cast('ROM', {'fs0': image}), symlinks='link', default_time=DEFAULT_TIME)


@pytest.mark.parametrize('value, expected', (
    ('1970-01-01T00:00:01+00:00', 1_000_000_000),
    ('1970-01-01T01:00:00.5+01:00', 500_000_000),
    ('2000-01-02T03:04:05.123456+00:00', 946_782_245_123_456_000),
    ('not a time', None),
    (12345, None),
    (None, None),
))
def test_timestamp_ns(value: object, expected: int | None) -> None:
    '''Timestamps with timezones MUST convert exactly, and invalid values MUST be rejected.'''
    assert timestamp_ns(value) == expected


@pytest.mark.parametrize('value', ('2000-01-02T03:04:05', '2000-01-02'))
def test_timestamp_ns_local(value: str) -> None:
    '''Local times and dates MUST be interpreted in the local timezone of the host.'''
    expected = datetime.fromisoformat(value).astimezone().astimezone(timezone.utc)
    assert timestamp_ns(value) == int(expected.timestamp()) * 1_000_000_000


@pytest.mark.parametrize('path, expected', (
    ('rel', 'dir/f'),
    ('root', '.'),
    ('loop', 'loop'),
    ('dir/up', '..'),
    ('dir/abs', '../dir/f'),
    ('dir/escape', '../dir/f'),
    ('dir/self', '.'),
))
def test_link_target(path: str, expected: str) -> None:
    '''Targets MUST be rewritten so that they cannot leave the filesystem containing the link.'''
    stack = resolve_entries(cast('ROM', {'fs0': MemoryImage(LINKED_TREE)}), f'fs0/{path}', follow=False)
    assert link_target(stack) == expected


@pytest.mark.parametrize('target, expected', (
    ('/', '../..'), ('/a/', '../../a/'), ('../../../../x/../y', '../../x/../y'), ('./a/./b', 'a/./b'), ('', '.'), ('../', '..'),
    ('//a//b', '../../a/b'),
))
def test_link_target_depth(target: str, expected: str) -> None:
    '''Links in nested directories MUST be rewritten relative to their own directory.'''
    stack = resolve_entries(cast('ROM', {'fs0': MemoryImage({'a': {'b': {'link': target}}})}), 'fs0/a/b/link', follow=False)
    assert link_target(stack) == expected


def test_invalid_symlinks() -> None:
    '''Unknown symbolic link handling MUST be rejected.'''
    with pytest.raises(ValueError, match='Unknown symbolic link handling'):
        make_tree('auto')


def test_root() -> None:
    '''The virtual root MUST hold one directory for each filesystem part.'''
    tree = make_tree()
    root = tree.lookup(())
    assert tree.kind(root) is Kind.DIRECTORY
    assert [name for name, _ in tree.entries(root)] == ['fs0']
    attributes = tree.attributes(root)
    assert (attributes.size, attributes.mode, attributes.modified, attributes.accessed, attributes.changed, attributes.created) == (
        0, 0o555, DEFAULT_TIME, DEFAULT_TIME, DEFAULT_TIME, None)


@pytest.mark.parametrize('symlinks, expected', (
    ('link', {'dir': Kind.DIRECTORY, 'rel': Kind.SYMLINK, 'dirlink': Kind.SYMLINK, 'chain': Kind.SYMLINK, 'dangling': Kind.SYMLINK,
              'loop': Kind.SYMLINK, 'root': Kind.SYMLINK, 'through': Kind.SYMLINK}),
    ('contents', {'dir': Kind.DIRECTORY, 'rel': Kind.FILE, 'dirlink': Kind.FILE, 'chain': Kind.FILE, 'dangling': Kind.FILE, 'loop': Kind.FILE,
                  'root': Kind.FILE, 'through': Kind.FILE}),
    ('resolve', {'dir': Kind.DIRECTORY, 'rel': Kind.FILE, 'dirlink': Kind.DIRECTORY, 'chain': Kind.FILE, 'root': Kind.DIRECTORY}),
))
def test_entries(symlinks: str, expected: dict[str, Kind]) -> None:
    '''Symbolic links MUST be presented as selected, hiding links that cannot be resolved.'''
    tree = make_tree(symlinks)
    entries = {name: tree.kind(stack) for name, stack in tree.entries(tree.lookup(('fs0',)))}
    assert entries == expected


def test_resolved_lookup() -> None:
    '''Resolved links MUST be usable as path components, and hidden links MUST not be found.'''
    tree = make_tree('resolve')
    stack = tree.lookup(('fs0', 'dirlink', 'up', 'chain'))
    assert tree.kind(stack) is Kind.FILE
    assert tree.read(tree.open(stack), 0, 10) == b'data'
    with pytest.raises(FileNotFoundError) as error:
        tree.lookup(('fs0', 'dangling'))
    assert error.value.errno == errno.ENOENT


@pytest.mark.parametrize('components, error, code', (
    (('missing',), FileNotFoundError, errno.ENOENT),
    (('fs0', 'dir', 'f', 'x'), NotADirectoryError, errno.ENOTDIR),
    (('fs0', 'rel', 'x'), NotADirectoryError, errno.ENOTDIR),
    (('FS0',), FileNotFoundError, errno.ENOENT),
))
def test_lookup_errors(components: tuple[str, ...], error: type[OSError], code: int) -> None:
    '''Missing entries and files used as directories MUST raise errors with matching error numbers.'''
    with pytest.raises(error) as raised:
        make_tree().lookup(components)
    assert raised.value.errno == code


def test_casefold() -> None:
    '''Names MUST be matched ignoring case only when requested, preferring exact matches.'''
    image = MemoryImage({'Name': b'upper', 'name': b'lower', 'Other': b'other'})
    tree = MountTree(cast('ROM', {'fs0': image}), symlinks='link', default_time=0, casefold=True)
    assert tree.read(tree.open(tree.lookup(('FS0', 'name'))), 0, 10) == b'lower'
    assert tree.read(tree.open(tree.lookup(('fs0', 'NAME'))), 0, 10) == b'upper'
    assert tree.read(tree.open(tree.lookup(('fs0', 'other'))), 0, 10) == b'other'


@pytest.mark.parametrize('unsafe, hidden', (('', {'a\\b'}), ('\\', set())))
def test_unsafe_names(unsafe: str, hidden: set[str]) -> None:
    '''Names that cannot be represented on the host MUST be hidden and not found.'''
    names = ('', '.', '..', 'a/b', 'a\0b', 'a\\b', 'ok')
    image = MemoryImage({name: b'' for name in names})
    tree = MountTree(cast('ROM', {'fs0': image}), symlinks='link', default_time=0, unsafe=unsafe)
    assert {name for name, _ in tree.entries(tree.lookup(('fs0',)))} == {'ok'} | hidden
    for name in set(names) - {'ok'} - hidden:
        with pytest.raises(FileNotFoundError):
            tree.lookup(('fs0', name))


def test_symlink_attributes() -> None:
    '''Symbolic links MUST report their rewritten target and its length.'''
    tree = make_tree()
    stack = tree.lookup(('fs0', 'dir', 'abs'))
    attributes = tree.attributes(stack)
    assert (attributes.kind, attributes.size, attributes.mode) == (Kind.SYMLINK, len('../dir/f'), 0o777)
    assert tree.readlink(stack) == '../dir/f'


@pytest.mark.parametrize('path', (('fs0', 'dir'), ('fs0', 'dir', 'f')))
def test_readlink_not_link(path: tuple[str, ...]) -> None:
    '''Reading the target of an entry that is not a symbolic link MUST fail with EINVAL.'''
    tree = make_tree()
    with pytest.raises(OSError) as error:
        tree.readlink(tree.lookup(path))
    assert error.value.errno == errno.EINVAL


def test_contents() -> None:
    '''Links presented as files MUST hold their recorded targets.'''
    tree = make_tree('contents')
    stack = tree.lookup(('fs0', 'dir', 'abs'))
    assert tree.attributes(stack).size == len('/dir/f')
    handle = tree.open(stack)
    assert tree.read(handle, 1, 3) == b'dir'
    tree.release(handle)


@pytest.mark.parametrize('metadata, mode, times', (
    ({}, 0o444, (DEFAULT_TIME, DEFAULT_TIME, DEFAULT_TIME, None)),
    ({'mode': 0o100755}, 0o555, (DEFAULT_TIME, DEFAULT_TIME, DEFAULT_TIME, None)),
    ({'mode': 0o104622}, 0o400, (DEFAULT_TIME, DEFAULT_TIME, DEFAULT_TIME, None)),
    ({'recorded': '1970-01-01T00:00:01+00:00'}, 0o444, (10 ** 9, 10 ** 9, 10 ** 9, None)),
    ({'recorded': '1970-01-01T00:00:01+00:00', 'modified': '1970-01-01T00:00:02+00:00', 'accessed': '1970-01-01T00:00:03+00:00',
      'changed': '1970-01-01T00:00:04+00:00', 'created': '1970-01-01T00:00:05+00:00'},
     0o444, (2 * 10 ** 9, 3 * 10 ** 9, 4 * 10 ** 9, 5 * 10 ** 9)),
    ({'modified': 'invalid', 'mode': 'invalid'}, 0o444, (DEFAULT_TIME, DEFAULT_TIME, DEFAULT_TIME, None)),
))
def test_file_attributes(metadata: Mapping[str, object], mode: int, times: tuple[int, int, int, int | None]) -> None:
    '''Files MUST report read-only recorded permissions and recorded timestamps, falling back to defaults.'''
    tree = metadata_tree(metadata)
    attributes = tree.attributes(tree.lookup(('fs0', 'file')))
    assert (attributes.kind, attributes.size, attributes.mode) == (Kind.FILE, 4, mode)
    assert (attributes.modified, attributes.accessed, attributes.changed, attributes.created) == times


def test_directory_contents() -> None:
    '''Directories MUST NOT be opened as files.'''
    tree = make_tree()
    with pytest.raises(IsADirectoryError) as error:
        tree.open(tree.lookup(('fs0', 'dir')))
    assert error.value.errno == errno.EISDIR


def test_handles() -> None:
    '''Handles MUST be distinct and nonzero, and closed or unknown handles MUST be rejected with EBADF.'''
    tree = make_tree()
    stack = tree.lookup(('fs0', 'dir', 'f'))
    first, second = tree.open(stack), tree.open(stack)
    assert 0 not in (first, second) and first != second
    assert tree.read(first, 2, 10) == b'ta'
    assert tree.read(second, 10, 10) == b''
    tree.release(first)
    tree.release(first)
    with pytest.raises(OSError) as error:
        tree.read(first, 0, 1)
    assert error.value.errno == errno.EBADF
    assert tree.read(second, 0, 4) == b'data'


def test_concurrent_reads() -> None:
    '''Reads at different offsets through different handles from several threads MUST NOT interfere.'''
    data = bytes(range(256)) * 64
    tree = metadata_tree({}, data)
    stack = tree.lookup(('fs0', 'file'))
    barrier = threading.Barrier(8)
    failures: list[int] = []

    def work(index: int) -> None:
        handle = tree.open(stack)
        barrier.wait()
        for offset in range(index, len(data), 97):
            if tree.read(handle, offset, 13) != data[offset:offset + 13]:
                failures.append(offset)
        tree.release(handle)

    threads = [threading.Thread(target=work, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not failures
