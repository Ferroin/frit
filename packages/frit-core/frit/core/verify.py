# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Verify container payloads and internal ROM structures.'''

from typing import TYPE_CHECKING, TypedDict
lazy from contextlib import nullcontext

lazy from .file.node import Archive, ArchiveMemberBase, CompressedFile, Container, get_node
lazy from .rom.flat import FlatROM
lazy from .rom.header.exceptions import HeaderValidationError
lazy from .rom.optical.base import OpticalROM

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from contextlib import AbstractContextManager
    from pathlib import Path

    from .rom.base import ROM
    from .rom.hash import ContainerHash
    from .types.file import ROBinary, ROBinaryFile


class Check(TypedDict):
    '''One verification result. None means the check could not be performed.'''

    target: str
    check: str
    passed: bool | None
    detail: str


class Verification(TypedDict):
    '''Results of checking a container or ROM.'''

    format: str | None
    passed: bool
    checks: list[Check]


type Step = Callable[[str], AbstractContextManager[None]]


def _no_progress(_description: str) -> AbstractContextManager[None]:
    return nullcontext()


def _report(format_id: str | None, checks: list[Check]) -> Verification:
    return {'format': format_id, 'passed': all(check['passed'] is not False for check in checks), 'checks': checks}


def failed_verification(format_id: str | None, detail: str) -> Verification:
    '''Report an input that could not be loaded.'''
    return _report(format_id, [Check(target='input', check='Structure', passed=False, detail=detail)])


def failed_rom_verification(format_id: str | None, error: Exception) -> Verification:
    '''Report a ROM rejected while parsing its required structures.'''
    cause = error.__cause__ or error
    if isinstance(cause, HeaderValidationError):
        return _report(format_id, [Check(target=cause.header, check=cause.field, passed=False, detail=cause.detail)])
    return failed_verification(format_id, str(error))


def _digest_checks(target: str, digests: Mapping[str, ContainerHash]) -> list[Check]:
    return [Check(target=target, check=name, passed=value.valid, detail=value.value) for name, value in digests.items()]


def _drain(stream: ROBinary) -> None:
    while stream.read(0x10_0000):
        pass


def _check_payload(
    target: str, digests: Callable[[], Mapping[str, ContainerHash]], open_payload: Callable[[], ROBinaryFile],
) -> list[Check]:
    checks = []
    try:
        checks = _digest_checks(target, digests())
        if not checks:
            with open_payload() as stream:
                _drain(stream)
            checks.append(Check(target=target, check='Read payload and validate decoder integrity checks', passed=True, detail=''))
    except Exception as error:
        # Optional container backends raise distinct exceptions for corrupt or unreadable data.
        checks.append(Check(target=target, check='Read payload', passed=False, detail=str(error) or type(error).__name__))
    return checks


def _container_checks(container: Container, step: Step) -> list[Check]:
    name = container.name
    with step(f'Checking {name} structure'):
        try:
            valid = container.check_structure(container.path)
        except Exception as error:
            checks = [Check(target=name, check='Container structure', passed=False, detail=str(error))]
        else:
            checks = [Check(target=name, check='Container structure', passed=valid, detail='')]
    if isinstance(container, Archive):
        try:
            with step(f'Checking {name} metadata'):
                checks.extend(_digest_checks(name, container._verification_hashes()))
            for member, digests, open_payload in container._verification_entries():
                target = f'{name}/{member}'
                with step(f'Verifying {target}'):
                    checks.extend(_check_payload(target, digests, open_payload))
        except Exception as error:
            checks.append(Check(target=name, check='Archive metadata and member listing', passed=False, detail=str(error)))
        else:
            checks.append(Check(target=name, check='Archive metadata and member listing', passed=True, detail=''))
    elif isinstance(container, CompressedFile):
        with step(f'Verifying {name}'):
            checks.extend(_check_payload(name, container._verification_hashes, lambda: container.open('r')))
    return checks


def verify_container(container: Container, step: Step = _no_progress) -> Verification:
    '''Verify an opened container by checking each payload and its recorded digests.'''
    return _report(container.META.id, _container_checks(container, step))


def verify_rom(rom: ROM, step: Step = _no_progress, *, submitted_path: Path | None = None) -> Verification:
    '''Verify ROM storage and the structures and checksums defined by the loaded ROM format.

       When submitted_path is set, only the submitted file and its virtual
       archive descendants can be checked as ROM storage.
    '''
    checks: list[Check] = []
    containers = set()
    with step('Finding ROM containers'):
        for path in (rom.path, *rom._storage_hash_paths):
            if submitted_path is not None and (not path.is_relative_to(submitted_path) or '..' in path.parts):
                checks.append(Check(target=path.name, check='Open ROM storage', passed=None, detail='Storage was not submitted'))
                continue
            try:
                node = get_node(path, skip_container_formats=rom.skip_container_formats)
            except Exception as error:
                checks.append(Check(target=path.name, check='Open ROM storage', passed=False, detail=str(error)))
                continue
            if isinstance(node, ArchiveMemberBase):
                node = node.archive
            if isinstance(node, Container):
                containers.add(node)
    for container in sorted(containers, key=lambda node: node.path):
        checks.extend(_container_checks(container, step))

    checks.append(Check(target='ROM', check='ROM structure', passed=True, detail=''))
    if isinstance(rom, FlatROM):
        with step('Checking ROM size'):
            size = rom['patched'].size
            checks.append(Check(target='ROM', check='File size', passed=size in rom.META.file_size, detail=f'{size} bytes'))
        for name, header in rom.headers.items():
            with step(f'Checking {name}'):
                for field in header.META.data:
                    if field.validator is None:
                        continue
                    try:
                        data = header[field.name]
                        checks.append(Check(target=name, check=field.name, passed=data.valid, detail=data.validation_status))
                    except Exception as error:
                        checks.append(Check(target=name, check=field.name, passed=False, detail=str(error) or type(error).__name__))

    if isinstance(rom, OpticalROM):
        for index, chd in enumerate(rom._hash_chds, 1):
            target = f'CHD {index}'
            with step(f'Checking {target}'):
                try:
                    hashes = chd.recorded_hashes()
                    if hashes:
                        checks.extend(_digest_checks(target, hashes))
                    else:
                        for offset in range(0, chd.logical_bytes, 0x10_0000):
                            chd.read_logical(offset, min(0x10_0000, chd.logical_bytes - offset))
                        checks.append(Check(target=target, check='Logical data and hunk checksums', passed=True, detail=''))
                except Exception as error:
                    checks.append(Check(target=target, check='Logical data and checksums', passed=False, detail=str(error)))
    return _report(rom.META.id, checks)
