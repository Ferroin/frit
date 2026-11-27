# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the configuration models.'''

from typing import get_args
lazy from pathlib import Path

import pytest

lazy from pydantic import BaseModel, ValidationError

lazy import frit.config.model as model

lazy from frit.config.model import (
    BASE_DIR_KEY,
    CacheConfig,
    CliConfig,
    ConcurrencyConfig,
    Config,
    DatCacheConfig,
    ExcludeFormatsConfig,
    LoggingConfig,
    MCPConfig,
)


def test_defaults() -> None:
    '''Only the version MUST be required, and logging MUST be disabled by default.'''
    config = Config.model_validate({'version': 0})
    assert config.dats is None
    assert config.logging == LoggingConfig(file=None, level='NONE')
    assert config.exclude_formats == ExcludeFormatsConfig(rom=(), patch=(), container=(), dat=())
    assert config.mcp is None
    assert config.cli == CliConfig(autopatch=True)
    assert config.plugins == frozendict()


@pytest.mark.parametrize('data', (
    {},
    {'version': 1},
    {'version': '0'},
    {'version': False},
    {'version': 0.0},
    {'version': None},
))
def test_invalid_version(data: dict[str, object]) -> None:
    '''The version MUST be present and MUST be the integer 0.'''
    with pytest.raises(ValidationError):
        Config.model_validate(data)


@pytest.mark.parametrize('data', (
    {'version': 0, 'unknown': 1},
    {'version': 0, 'dats': 123},
    {'version': 0, 'dats': True},
    {'version': 0, 'dats': []},
    {'version': 0, 'logging': {'unknown': 1}},
    {'version': 0, 'logging': {'level': 'VERBOSE'}},
    {'version': 0, 'logging': {'level': 10}},
    {'version': 0, 'logging': []},
    {'version': 0, 'exclude_formats': {}},
    {'version': 0, 'exclude-formats': {'unknown': []}},
    {'version': 0, 'exclude-formats': {'rom': 'gba'}},
    {'version': 0, 'exclude-formats': {'rom': [1]}},
    {'version': 0, 'plugins': []},
    {'version': 0, 'plugins': {'mod': 'yes'}},
    {'version': 0, 'plugins': {'mod': 1}},
    {'version': 0, 'plugins': {'mod': {'plugin': 'yes'}}},
    {'version': 0, 'plugins': {'mod': {'plugin': 0}}},
    {'version': 0, 'plugins': {'mod': {'plugin': []}}},
    {'version': 0, 'plugins': {'': True}},
    {'version': 0, 'plugins': {'.mod': True}},
    {'version': 0, 'plugins': {'mod.': True}},
    {'version': 0, 'plugins': {'mod..sub': True}},
    {'version': 0, 'plugins': {'1mod': True}},
    {'version': 0, 'plugins': {'mod-name': True}},
    {'version': 0, 'plugins': {'mod:attr': True}},
    {'version': 0, 'cli': {'unknown': 1}},
    {'version': 0, 'cli': {'autopatch': 'false'}},
    {'version': 0, 'cli': {'autopatch': 0}},
    {'version': 0, 'cli': {'units': 'invalid'}},
    {'version': 0, 'cli': []},
    {'version': 0, 'keys': {}},
    {'version': 0, 'keys': {'unknown': 1}},
    {'version': 0, 'keys': {'wii_common_key': '00112233445566778899aabbccddeeff'}},  # pragma: allowlist secret
    {'version': 0, 'keys': {'wii-common-key': 123}},
    {'version': 0, 'keys': {'wii-common-key': ''}},
    {'version': 0, 'keys': {'wii-common-key': '0011'}},
    {'version': 0, 'keys': {'wii-common-key': '00' * 17}},
    {'version': 0, 'keys': {'wii-common-key': 'z' * 32}},
    {'version': 0, 'keys': []},
))
def test_invalid(data: dict[str, object]) -> None:
    '''Unknown keys and invalid values MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate(data)


@pytest.mark.parametrize('level', ('debug', 'INFO', 'Warning', 'error', 'CRITICAL', 'none'))
def test_level(level: str) -> None:
    '''Log levels MUST be matched case-insensitively and normalized to upper case.'''
    config = Config.model_validate({'version': 0, 'logging': {'level': level}})
    assert config.logging.level == level.upper()


def test_file_without_context() -> None:
    '''Log file paths MUST be left unchanged when no base directory is given.'''
    config = Config.model_validate({'version': 0, 'logging': {'file': 'frit.log'}})
    assert config.logging.file == Path('frit.log')


def test_file_relative(tmp_path: Path) -> None:
    '''Relative log file paths MUST be resolved against the base directory.'''
    config = Config.model_validate({'version': 0, 'logging': {'file': 'frit.log'}}, context={BASE_DIR_KEY: tmp_path})
    assert config.logging.file == tmp_path / 'frit.log'


def test_file_absolute(tmp_path: Path) -> None:
    '''Absolute log file paths MUST NOT be changed by the base directory.'''
    log_file = tmp_path / 'logs' / 'frit.log'
    config = Config.model_validate({'version': 0, 'logging': {'file': str(log_file)}}, context={BASE_DIR_KEY: Path('/elsewhere')})
    assert config.logging.file == log_file


def test_file_none_with_context(tmp_path: Path) -> None:
    '''An explicit null log file MUST remain unset when a base directory is given.'''
    config = Config.model_validate({'version': 0, 'logging': {'file': None}}, context={BASE_DIR_KEY: tmp_path})
    assert config.logging.file is None


def test_dats_without_context() -> None:
    '''DAT paths MUST be left unchanged when no base directory is given.'''
    config = Config.model_validate({'version': 0, 'dats': 'dats'})
    assert config.dats == Path('dats')


def test_dats_relative(tmp_path: Path) -> None:
    '''Relative DAT paths MUST be resolved against the base directory.'''
    config = Config.model_validate({'version': 0, 'dats': 'dats'}, context={BASE_DIR_KEY: tmp_path})
    assert config.dats == tmp_path / 'dats'


def test_dats_absolute(tmp_path: Path) -> None:
    '''Absolute DAT paths MUST NOT be changed by the base directory.'''
    dats_dir = tmp_path / 'dats'
    config = Config.model_validate({'version': 0, 'dats': str(dats_dir)}, context={BASE_DIR_KEY: Path('/elsewhere')})
    assert config.dats == dats_dir


def test_dats_none_with_context(tmp_path: Path) -> None:
    '''An explicit null DAT path MUST remain unset when a base directory is given.'''
    config = Config.model_validate({'version': 0, 'dats': None}, context={BASE_DIR_KEY: tmp_path})
    assert config.dats is None


def test_frozen() -> None:
    '''Configuration objects MUST be immutable.'''
    config = Config(version=0)
    with pytest.raises(ValidationError):
        setattr(config, 'version', 0)


def test_exclude_formats() -> None:
    '''Excluded format IDs MUST be kept as given, without being checked against the known formats.'''
    config = Config.model_validate({
        'version': 0,
        'exclude-formats': {'rom': ['GBA', 'bogus'], 'patch': ['IPS'], 'container': ['none'], 'dat': ['custom-dat']},
    })
    assert config.exclude_formats == ExcludeFormatsConfig(rom=('GBA', 'bogus'), patch=('IPS',), container=('none',), dat=('custom-dat',))


def test_exclude_formats_dump() -> None:
    '''Excluded formats MUST be serialized under the `exclude-formats` key, so that dumps can be loaded again.'''
    config = Config.model_validate({'version': 0, 'exclude-formats': {'patch': ['ips']}})
    data = config.model_dump(mode='json')
    assert data['exclude-formats'] == {'rom': [], 'patch': ['ips'], 'container': [], 'dat': []}
    assert Config.model_validate(data) == config


@pytest.mark.parametrize(('raw', 'expected'), (
    (['crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc'], ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc')),
    (['LR_CRC', 'Sha1', 'sha1'], ('sha1', 'lr_crc')),
    (['XXH3_128', 'blake3', 'sha3_256', 'xxh3_64'], ('sha3_256', 'blake3', 'xxh3_64', 'xxh3_128')),
    ([], ()),
))
def test_hashes(raw: list[str], expected: tuple[str, ...]) -> None:
    '''Selected hashes MUST be matched ignoring case and kept once each in their canonical order, and MUST dump as a list.'''
    config = Config.model_validate({'version': 0, 'hashes': raw})
    assert config.hashes == expected
    data = config.model_dump(mode='json')
    assert data['hashes'] == list(expected)
    assert Config.model_validate(data) == config


def test_hashes_default() -> None:
    '''The default hashes MUST be selected by default.'''
    assert Config(version=0).hashes == ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc')


@pytest.mark.parametrize('raw', ('crc32', 'crc32,md5', ['bogus'], ['default'], ['all'], ['+md5'], ['-md5'], [1], None))
def test_invalid_hashes(raw: object) -> None:
    '''The hashes option MUST be a list of known hash names, without the `default` and `all` values or the prefixes of the
       frontend options.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 0, 'hashes': raw})


@pytest.mark.usefixtures('missing_optional_hashes')
def test_unavailable_hashes() -> None:
    '''The hashes option MUST reject hashes whose optional dependency is missing, naming the extra that provides them.'''
    with pytest.raises(ValidationError, match=r'install frit-core\[blake3\]'):
        Config.model_validate({'version': 0, 'hashes': ['md5', 'blake3']})

    assert Config.model_validate({'version': 0, 'hashes': ['md5']}).hashes == ('md5',)


def test_mcp_config() -> None:
    '''The `mcp` section MUST accept `disabled-tools`, `transport`, `host`, and `port`.'''
    config = Config.model_validate({
        'version': 0,
        'mcp': {
            'disabled-tools': ['rom_info', 'patch_info'],
            'transport': 'http',
            'host': '0.0.0.0',
            'port': 9000,
        },
    })
    assert config.mcp == MCPConfig.model_validate({
        'disabled-tools': ['rom_info', 'patch_info'],
        'transport': 'http',
        'host': '0.0.0.0',
        'port': 9000,
    })
    data = config.model_dump(mode='json')
    assert data['mcp'] == {
        'disabled-tools': ['rom_info', 'patch_info'],
        'transport': 'http',
        'host': '0.0.0.0',
        'port': 9000,
        'max-cat-size': 16 << 20,
        'max-submission-size': 16 << 30,
        'submission-cache': {'path': None, 'max-entries': None, 'max-disk-usage': None},
    }
    assert Config.model_validate(data) == config


@pytest.mark.parametrize(('raw', 'expected'), (
    (1024, 1024),
    ('1MiB', 1 << 20),
    (-1, None),
    (None, None),
))
def test_mcp_max_cat_size(raw: object, expected: int | None) -> None:
    '''`mcp.max-cat-size` MUST accept the same size limits as the patch limits.'''
    config = Config.model_validate({'version': 0, 'mcp': {'max-cat-size': raw}})
    assert config.mcp is not None
    assert config.mcp.max_cat_size == expected


@pytest.mark.parametrize('data', (
    {'version': 0, 'mcp': {'unknown': 1}},
    {'version': 0, 'mcp': {'transport': 'grpc'}},
    {'version': 0, 'mcp': {'port': 'not_an_int'}},
    {'version': 0, 'mcp': {'max-cat-size': -2}},
    {'version': 0, 'mcp': {'max-cat-size': 'invalid'}},
    {'version': 0, 'mcp': {'max-submission-size': -2}},
    {'version': 0, 'mcp': {'submission-cache-size': 4}},
))
def test_invalid_mcp_config(data: dict[str, object]) -> None:
    '''Invalid MCP configurations MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate(data)


@pytest.mark.parametrize(('raw', 'filesystem', 'expected'), (
    (None, 100 << 30, 10 << 30),
    (-1, 1 << 40, 64 << 30),
    (-1, 0, 0),
    (0, 1 << 40, 0),
    ('1MiB', 1 << 40, 1 << 20),
))
def test_mcp_submission_disk_usage(raw: object, filesystem: int, expected: int) -> None:
    '''`mcp.submission-cache.max-disk-usage` MUST default to 10% of the filesystem, but at most 64 GiB.'''
    config = Config.model_validate({'version': 0, 'mcp': {'submission-cache': {'max-disk-usage': raw}}})
    assert config.mcp is not None
    assert config.mcp.submission_cache.max_disk_usage(filesystem) == expected


@pytest.mark.parametrize('data', (
    {'max-entries': -2},
    {'max-entries': '4'},
    {'max-entries': True},
    {'max-disk-usage': -2},
    {'max-disk-usage': 'lots'},
    {'size': 4},
))
def test_invalid_mcp_submission_cache(data: dict[str, object]) -> None:
    '''Invalid `mcp.submission-cache` configurations MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 0, 'mcp': {'submission-cache': data}})


@pytest.mark.parametrize('value', (True, False))
def test_cli_autopatch(value: bool) -> None:
    '''The `cli.autopatch` key MUST accept boolean values and round-trip through a dump.'''
    config = Config.model_validate({'version': 0, 'cli': {'autopatch': value}})
    assert config.cli.autopatch is value
    data = config.model_dump(mode='json')
    assert data['cli'] == {'autopatch': value, 'units': 'iec'}
    assert Config.model_validate(data) == config


def test_limits_patch_defaults() -> None:
    '''The `limits.patch` section MUST default to `PatchLimits()` values and convert to `DEFAULT_LIMITS`.'''
    from frit.core.file.patch import DEFAULT_LIMITS

    config = Config(version=0)
    assert config.limits.patch.to_patch_limits() == DEFAULT_LIMITS


@pytest.mark.parametrize(('raw', 'expected'), (
    (0, 0),
    (1024, 1024),
    (-1, None),
    (None, None),
    ('100', 100),
    ('100B', 100),
    (' 2 k ', 2048),
    ('2Ki', 2048),
    ('2KiB', 2048),
    ('2KB', 2000),
    ('4M', 4 << 20),
    ('4MiB', 4 << 20),
    ('4MB', 4_000_000),
    ('1.5GiB', int(1.5 * (1 << 30))),
    ('1G', 1 << 30),
    ('1GB', 1_000_000_000),
    ('1TiB', 1 << 40),
    ('1TB', 1_000_000_000_000),
    ('1PiB', 1 << 50),
    ('1PB', 1_000_000_000_000_000),
    ('1EiB', 1 << 60),
    ('1EB', 1_000_000_000_000_000_000),
))
def test_limits_patch_size_values(raw: object, expected: int | None) -> None:
    '''Byte-size fields in `limits.patch` MUST accept nonnegative ints, size strings, `-1`, and `None`.'''
    config = Config.model_validate({
        'version': 0,
        'limits': {
            'patch': {
                'max-patch-size': raw,
                'max-decoded-size': raw,
                'max-output-size': raw,
                'max-normalization-size': raw,
                'max-metadata-size': raw,
            },
        },
    })
    patch_limits = config.limits.patch
    assert patch_limits.max_patch_size == expected
    assert patch_limits.max_decoded_size == expected
    assert patch_limits.max_output_size == expected
    assert patch_limits.max_normalization_size == expected
    assert patch_limits.max_metadata_size == expected

    dumped = config.model_dump(mode='json')
    assert Config.model_validate(dumped) == config


@pytest.mark.parametrize(('raw', 'expected'), (
    (0, 0),
    (500, 500),
    (-1, None),
    (None, None),
))
def test_limits_patch_max_records(raw: int | None, expected: int | None) -> None:
    '''`limits.patch.max-records` MUST accept nonnegative ints, `-1`, and `None`.'''
    config = Config.model_validate({'version': 0, 'limits': {'patch': {'max-records': raw}}})
    assert config.limits.patch.max_records == expected
    assert config.limits.patch.to_patch_limits().max_records == expected


@pytest.mark.parametrize('patch_data', (
    {'unknown': 1},
    {'max-patch-size': -2},
    {'max-patch-size': True},
    {'max-patch-size': False},
    {'max-patch-size': 1.5},
    {'max-patch-size': ''},
    {'max-patch-size': 'invalid'},
    {'max-patch-size': '10XB'},
    {'max-patch-size': '-1MiB'},
    {'max-records': -2},
    {'max-records': True},
    {'max-records': 1.5},
    {'max-records': '100'},
))
def test_invalid_limits_patch(patch_data: dict[str, object]) -> None:
    '''Invalid `limits.patch` configurations MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 0, 'limits': {'patch': patch_data}})


@pytest.mark.parametrize(('cpus', 'readers', 'workers'), (
    (None, 2, 1),
    (1, 2, 1),
    (2, 2, 2),
    (4, 2, 4),
    (6, 3, 4),
    (16, 8, 4),
    (64, 8, 4),
))
def test_concurrency_defaults(monkeypatch: pytest.MonkeyPatch, cpus: int | None, readers: int, workers: int) -> None:
    '''By default, `readers` MUST be half the CPUs clamped to 2-8, and `workers` MUST be the CPUs up to 4.'''
    monkeypatch.setattr(model.os, 'process_cpu_count', lambda: cpus)
    for config in (Config.model_validate({'version': 0}).concurrency, ConcurrencyConfig(readers=-1, workers=-1)):
        assert (config.readers, config.workers) == (-1, -1)
        assert config.reader_threads == readers
        assert config.worker_processes == workers


@pytest.mark.parametrize(('raw', 'readers', 'workers'), (
    (0, 1, 0),
    (1, 1, 1),
    (2, 2, 2),
    (64, 64, 64),
))
def test_concurrency_values(monkeypatch: pytest.MonkeyPatch, raw: int, readers: int, workers: int) -> None:
    '''`readers` and `workers` MUST accept any nonnegative value, with `0` meaning in-process work.'''
    monkeypatch.setattr(model.os, 'process_cpu_count', lambda: 4)
    config = Config.model_validate({'version': 0, 'concurrency': {'readers': raw, 'workers': raw}}).concurrency
    assert (config.readers, config.workers) == (raw, raw)
    assert config.reader_threads == readers
    assert config.worker_processes == workers


@pytest.mark.parametrize('option', ('readers', 'workers'))
@pytest.mark.parametrize('raw', (-2, True, 2.0, '2', None))
def test_concurrency_invalid(option: str, raw: object) -> None:
    '''`readers` and `workers` MUST reject values other than integers of at least `-1`.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 0, 'concurrency': {option: raw}})


def test_max_threads_removed() -> None:
    '''The removed `max-threads` option MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 0, 'max-threads': 2})


@pytest.mark.parametrize('path', ('ra_db', '/tmp/frit-ra-db'))
def test_retroachievements(path: str, tmp_path: Path) -> None:
    '''RA configuration MUST resolve paths, preserve aliases, and hide keys in repr.'''
    config = Config.model_validate(
        {'version': 0, 'retroachievements': {'api-key': 'synthetic-key', 'local-db': path,
                                            'max-outstanding-requests': 2, 'requests-per-second': 5.5}},
        context={BASE_DIR_KEY: tmp_path},
    )
    assert config.retroachievements.local_db == tmp_path / path
    assert config.retroachievements.api_key == 'synthetic-key'  # pragma: allowlist secret
    assert config.retroachievements.max_outstanding_requests == 2
    assert config.retroachievements.requests_per_second == 5.5
    assert 'synthetic-key' not in repr(config)
    dumped = config.model_dump(mode='json')
    assert dumped['retroachievements']['api-key'] == 'synthetic-key'
    assert Config.model_validate(dumped) == config


@pytest.mark.parametrize(('key', 'value'), (
    ('max-outstanding-requests', 0), ('max-outstanding-requests', True), ('max-outstanding-requests', 1.5),
    ('requests-per-second', 0), ('requests-per-second', 65), ('requests-per-second', float('nan')),
))
def test_retroachievements_invalid_limits(key: str, value: object) -> None:
    '''RA configuration MUST reject invalid outstanding request counts and rates.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 0, 'retroachievements': {key: value}})


def test_ra_default_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''The default RA database MUST be beneath the platformdirs user state directory.'''
    import platformdirs
    monkeypatch.setattr(platformdirs, 'user_state_path', lambda *args: tmp_path)
    assert Config(version=0).retroachievements.local_db == tmp_path / 'ra_db'


@pytest.mark.parametrize('path', ('lr_db', '/tmp/frit-lr-db'))
def test_libretro(path: str, tmp_path: Path) -> None:
    '''Libretro configuration MUST resolve paths and preserve aliases.'''
    config = Config.model_validate(
        {'version': 0, 'libretro': {'local-db': path, 'db-source': 'https://example.com/db.zip'}},
        context={BASE_DIR_KEY: tmp_path},
    )
    assert config.libretro.local_db == tmp_path / path
    assert config.libretro.db_source == 'https://example.com/db.zip'
    dumped = config.model_dump(mode='json')
    assert dumped['libretro']['db-source'] == 'https://example.com/db.zip'
    assert Config.model_validate(dumped) == config


def test_libretro_default_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''The default libretro database MUST fall back to lr_db in the user state directory.'''
    import sys

    import platformdirs

    home = tmp_path / 'home'
    state = tmp_path / 'state'
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(Path, 'home', lambda: home)
    monkeypatch.setattr(platformdirs, 'user_config_path', lambda *args, **kwargs: tmp_path / 'config' / args[0])
    monkeypatch.setattr(platformdirs, 'user_state_path', lambda *args, **kwargs: state)
    config = Config(version=0)
    assert config.libretro.local_db == state / 'lr_db'
    assert config.libretro.db_source == 'https://buildbot.libretro.com/assets/frontend/database-rdb.zip'


@pytest.mark.parametrize(('platform', 'rel_path'), (
    ('linux', ('config', 'retroarch', 'database', 'rdb')),
    ('linux', ('home', '.var', 'app', 'org.libretro.RetroArch', 'config', 'retroarch', 'database', 'rdb')),
    ('darwin', ('home', 'Library', 'Application Support', 'RetroArch', 'database', 'rdb')),
    ('win32', ('config', 'RetroArch', 'database', 'rdb')),
))
def test_libretro_autodetect(
    platform: str,
    rel_path: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    '''The default libretro database MUST autodetect existing RetroArch directories.'''
    import sys

    import platformdirs

    home = tmp_path / 'home'
    target = tmp_path.joinpath(*rel_path)
    target.mkdir(parents=True)
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr(Path, 'home', lambda: home)
    monkeypatch.setattr(platformdirs, 'user_config_path', lambda *args, **kwargs: tmp_path / 'config' / args[0])
    monkeypatch.setattr(platformdirs, 'user_state_path', lambda *args, **kwargs: tmp_path / 'state')
    assert Config(version=0).libretro.local_db == target


def test_cache_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''The cache MUST default to the platformdirs user cache directory, with the documented DAT cache limits.'''
    import platformdirs
    monkeypatch.setattr(platformdirs, 'user_cache_path', lambda *args: tmp_path)
    config = Config(version=0)

    assert config.cache == CacheConfig(path=tmp_path, dat=DatCacheConfig.model_validate({'disk-entries': 1000, 'mem-entries': 16}))
    assert config.cache.dat_path == tmp_path / 'dats'
    assert config.cache.file_check_interval == 10
    assert config.cache.file_check_seconds == 0.01


@pytest.mark.parametrize('path', ('cache', '/tmp/frit-cache'))
def test_cache(path: str, tmp_path: Path) -> None:
    '''Cache configuration MUST resolve relative paths against the configuration file and preserve aliases.'''
    config = Config.model_validate(
        {'version': 0, 'cache': {'path': path, 'dat': {'disk-entries': 0, 'mem-entries': 1}, 'file-check-interval': 2.5}},
        context={BASE_DIR_KEY: tmp_path},
    )

    assert config.cache.path == tmp_path / path
    assert config.cache.dat_path == tmp_path / path / 'dats'
    assert (config.cache.dat.disk_entries, config.cache.dat.mem_entries) == (0, 1)
    dumped = config.model_dump(mode='json')
    assert dumped['cache']['dat'] == {'disk-entries': 0, 'mem-entries': 1}
    assert dumped['cache']['file-check-interval'] == 2.5
    assert config.cache.file_check_seconds == 0.0025
    assert Config.model_validate(dumped, context={BASE_DIR_KEY: tmp_path}) == config


@pytest.mark.parametrize('dat', (
    {'disk-entries': -1},
    {'mem-entries': 0},
    {'disk-entries': True},
    {'mem-entries': '4'},
    {'unknown': 1},
))
def test_invalid_cache(dat: dict[str, object]) -> None:
    '''Invalid DAT cache limits and unknown keys MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 0, 'cache': {'dat': dat}})


@pytest.mark.parametrize('interval', (-1, -0.5, '10', True, None))
def test_invalid_file_check_interval(interval: object) -> None:
    '''Negative and non-numeric file check intervals MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 0, 'cache': {'file-check-interval': interval}})


def test_zero_file_check_interval() -> None:
    '''A file check interval of `0` MUST be accepted, to check files on every use.'''
    assert Config.model_validate({'version': 0, 'cache': {'file-check-interval': 0}}).cache.file_check_seconds == 0


def test_plugins() -> None:
    '''The `plugins` section MUST accept module settings and plugin settings, and MUST store `null` as `false`.'''
    config = Config.model_validate({'version': 0, 'plugins': {
        'pkg.plugins': {'a': {'path': '/x', 'nested': {'k': [1, 2]}}, 'b': True, 'c': False, 'd': None, 'e': {}},
        'other_pkg': True,
        'disabled': False,
        'nulled': None,
        '_private.mod2': {},
    }})

    assert config.plugins == frozendict({
        'pkg.plugins': frozendict({'a': frozendict({'path': '/x', 'nested': {'k': [1, 2]}}), 'b': True, 'c': False, 'd': False,
                                   'e': frozendict()}),
        'other_pkg': True,
        'disabled': False,
        'nulled': False,
        '_private.mod2': frozendict(),
    })
    assert list(config.plugins) == ['pkg.plugins', 'other_pkg', 'disabled', 'nulled', '_private.mod2']


def test_plugins_invalid_message() -> None:
    '''Invalid plugin module names MUST be named in the validation error.'''
    with pytest.raises(ValidationError, match='Invalid plugin module names: a-b, c:d'):
        Config.model_validate({'version': 0, 'plugins': {'ok': True, 'a-b': True, 'c:d': True}})


def test_plugins_dump() -> None:
    '''Plugin settings MUST round-trip through a JSON dump that leaves out `None` values, keeping disabled entries.'''
    config = Config.model_validate({'version': 0, 'plugins': {'mod': {'a': {'x': 1}, 'b': None}, 'off': None}})
    data = config.model_dump(mode='json', exclude_none=True)

    assert data['plugins'] == {'mod': {'a': {'x': 1}, 'b': False}, 'off': False}
    assert Config.model_validate(data) == config


def _models(root: type[BaseModel]) -> list[type[BaseModel]]:
    '''Return `root` and the models of all of its sections, recursively.'''
    found = [root]
    for info in root.model_fields.values():
        for section in (info.annotation, *get_args(info.annotation)):
            if isinstance(section, type) and issubclass(section, BaseModel):
                found.extend(_models(section))
    return found


def test_descriptions() -> None:
    '''Every option MUST have a description for users, which MUST NOT use Python names for configuration values.'''
    for cls in _models(Config):
        for name, info in cls.model_fields.items():
            assert info.description, f'{cls.__name__}.{name}'
            assert '`None`' not in info.description, f'{cls.__name__}.{name}'


@pytest.mark.parametrize('path', ('state', '/tmp/frit-state'))
def test_state_dir(path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The state directory MUST default to the platformdirs user state directory and resolve relative paths.'''
    import platformdirs
    monkeypatch.setattr(platformdirs, 'user_state_path', lambda *args: tmp_path / 'default')
    assert Config(version=0).state_dir == tmp_path / 'default'

    config = Config.model_validate({'version': 0, 'state-dir': path}, context={BASE_DIR_KEY: tmp_path})
    assert config.state_dir == tmp_path / path
    assert config.model_dump(mode='json')['state-dir'] == str(tmp_path / path)
