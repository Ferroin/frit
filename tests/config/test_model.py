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
    ROMCacheSettings,
)


def test_defaults() -> None:
    '''Only the version MUST be required, and the log level MUST be left to the frontend by default.'''
    config = Config.model_validate({'version': 1})
    assert config.dats is None
    assert config.logging == LoggingConfig(file=None, level=None)
    assert config.exclude_formats == ExcludeFormatsConfig(rom=(), patch=(), container=(), dat=())
    assert config.mcp == MCPConfig()
    assert config.cli == CliConfig(autopatch=True)
    assert config.plugins == frozendict()


@pytest.mark.parametrize('data', (
    {},
    {'version': 0},
    {'version': 2},
    {'version': '1'},
    {'version': True},
    {'version': 1.0},
    {'version': None},
))
def test_invalid_version(data: dict[str, object]) -> None:
    '''The version MUST be present and MUST be the integer 1.'''
    with pytest.raises(ValidationError):
        Config.model_validate(data)


@pytest.mark.parametrize('data', (
    {'version': 1, 'dats': 123},
    {'version': 1, 'dats': True},
    {'version': 1, 'dats': []},
    {'version': 1, 'logging': {'level': 'VERBOSE'}},
    {'version': 1, 'logging': {'level': 10}},
    {'version': 1, 'logging': []},
    {'version': 1, 'exclude-formats': {'rom': 'gba'}},
    {'version': 1, 'exclude-formats': {'rom': [1]}},
    {'version': 1, 'plugins': []},
    {'version': 1, 'plugins': {'mod': 'yes'}},
    {'version': 1, 'plugins': {'mod': 1}},
    {'version': 1, 'plugins': {'mod': {'plugin': 'yes'}}},
    {'version': 1, 'plugins': {'mod': {'plugin': 0}}},
    {'version': 1, 'plugins': {'mod': {'plugin': []}}},
    {'version': 1, 'plugins': {'': True}},
    {'version': 1, 'plugins': {'.mod': True}},
    {'version': 1, 'plugins': {'mod.': True}},
    {'version': 1, 'plugins': {'mod..sub': True}},
    {'version': 1, 'plugins': {'1mod': True}},
    {'version': 1, 'plugins': {'mod-name': True}},
    {'version': 1, 'plugins': {'mod:attr': True}},
    {'version': 1, 'cli': {'autopatch': 'false'}},
    {'version': 1, 'cli': {'autopatch': 0}},
    {'version': 1, 'cli': {'units': 'invalid'}},
    {'version': 1, 'cli': []},
))
def test_invalid(data: dict[str, object]) -> None:
    '''Invalid values MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate(data)


@pytest.mark.parametrize('level', ('debug', 'INFO', 'Warning', 'error', 'CRITICAL', 'none'))
def test_level(level: str) -> None:
    '''Log levels MUST be matched case-insensitively and normalized to upper case.'''
    config = Config.model_validate({'version': 1, 'logging': {'level': level}})
    assert config.logging.level == level.upper()


def test_file_without_context() -> None:
    '''Log file paths MUST be left unchanged when no base directory is given.'''
    config = Config.model_validate({'version': 1, 'logging': {'file': 'frit.log'}})
    assert config.logging.file == Path('frit.log')


def test_file_relative(tmp_path: Path) -> None:
    '''Relative log file paths MUST be resolved against the base directory.'''
    config = Config.model_validate({'version': 1, 'logging': {'file': 'frit.log'}}, context={BASE_DIR_KEY: tmp_path})
    assert config.logging.file == tmp_path / 'frit.log'


def test_file_absolute(tmp_path: Path) -> None:
    '''Absolute log file paths MUST NOT be changed by the base directory.'''
    log_file = tmp_path / 'logs' / 'frit.log'
    config = Config.model_validate({'version': 1, 'logging': {'file': str(log_file)}}, context={BASE_DIR_KEY: Path('/elsewhere')})
    assert config.logging.file == log_file


def test_file_none_with_context(tmp_path: Path) -> None:
    '''An explicit null log file MUST remain unset when a base directory is given.'''
    config = Config.model_validate({'version': 1, 'logging': {'file': None}}, context={BASE_DIR_KEY: tmp_path})
    assert config.logging.file is None


def test_dats_without_context() -> None:
    '''DAT paths MUST be left unchanged when no base directory is given.'''
    config = Config.model_validate({'version': 1, 'dats': 'dats'})
    assert config.dats == Path('dats')


def test_dats_relative(tmp_path: Path) -> None:
    '''Relative DAT paths MUST be resolved against the base directory.'''
    config = Config.model_validate({'version': 1, 'dats': 'dats'}, context={BASE_DIR_KEY: tmp_path})
    assert config.dats == tmp_path / 'dats'


def test_dats_absolute(tmp_path: Path) -> None:
    '''Absolute DAT paths MUST NOT be changed by the base directory.'''
    dats_dir = tmp_path / 'dats'
    config = Config.model_validate({'version': 1, 'dats': str(dats_dir)}, context={BASE_DIR_KEY: Path('/elsewhere')})
    assert config.dats == dats_dir


def test_dats_none_with_context(tmp_path: Path) -> None:
    '''An explicit null DAT path MUST remain unset when a base directory is given.'''
    config = Config.model_validate({'version': 1, 'dats': None}, context={BASE_DIR_KEY: tmp_path})
    assert config.dats is None


def test_frozen() -> None:
    '''Configuration objects MUST be immutable.'''
    config = Config(version=1)
    with pytest.raises(ValidationError):
        setattr(config, 'version', 0)


def test_exclude_formats() -> None:
    '''Excluded format IDs MUST be kept as given, without being checked against the known formats.'''
    config = Config.model_validate({
        'version': 1,
        'exclude-formats': {'rom': ['GBA', 'bogus'], 'patch': ['IPS'], 'container': ['none'], 'dat': ['custom-dat']},
    })
    assert config.exclude_formats == ExcludeFormatsConfig(rom=('GBA', 'bogus'), patch=('IPS',), container=('none',), dat=('custom-dat',))


def test_exclude_formats_dump() -> None:
    '''Excluded formats MUST be serialized under the `exclude-formats` key, so that dumps can be loaded again.'''
    config = Config.model_validate({'version': 1, 'exclude-formats': {'patch': ['ips']}})
    data = config.model_dump(mode='json')
    assert data['exclude-formats'] == {'rom': [], 'patch': ['ips'], 'container': [], 'dat': []}
    assert Config.model_validate(data) == config


@pytest.mark.parametrize(('raw', 'expected'), (
    (['crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc'], ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc')),
    (['LR_CRC', 'Sha1', 'sha1'], ('sha1', 'lr_crc')),
    (['Libretro_Derived_ID', 'lr_crc'], ('lr_crc', 'libretro_derived_id')),
    (['XXH3_128', 'blake3', 'sha3_256', 'xxh3_64'], ('sha3_256', 'blake3', 'xxh3_64', 'xxh3_128')),
    ([], ()),
))
def test_hashes(raw: list[str], expected: tuple[str, ...]) -> None:
    '''Selected hashes MUST be matched ignoring case and kept once each in their canonical order, and MUST dump as a list.'''
    if 'blake3' in expected:
        pytest.importorskip('blake3')
        pytest.importorskip('xxhash')
    config = Config.model_validate({'version': 1, 'hashes': raw})
    assert config.hashes == expected
    data = config.model_dump(mode='json')
    assert data['hashes'] == list(expected)
    assert Config.model_validate(data) == config


def test_hashes_default() -> None:
    '''The default hashes MUST be selected by default.'''
    assert Config(version=1).hashes == ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')


@pytest.mark.parametrize('raw', ('crc32', 'crc32,md5', ['bogus'], ['default'], ['all'], ['+md5'], ['-md5'], [1], None))
def test_invalid_hashes(raw: object) -> None:
    '''The hashes option MUST be a list of known hash names, without the `default` and `all` values or the prefixes of the
       frontend options.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 1, 'hashes': raw})


@pytest.mark.usefixtures('missing_optional_hashes')
def test_unavailable_hashes() -> None:
    '''The hashes option MUST reject hashes whose optional dependency is missing, naming the extra that provides them.'''
    with pytest.raises(ValidationError, match=r'install frit-core\[blake3\]'):
        Config.model_validate({'version': 1, 'hashes': ['md5', 'blake3']})

    assert Config.model_validate({'version': 1, 'hashes': ['md5']}).hashes == ('md5',)


def test_mcp_config() -> None:
    '''The `mcp` section MUST accept `disabled-tools`, `transport`, `host`, and `port`.'''
    config = Config.model_validate({
        'version': 1,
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
        'local-files': False,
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
    config = Config.model_validate({'version': 1, 'mcp': {'max-cat-size': raw}})
    assert config.mcp is not None
    assert config.mcp.max_cat_size == expected


@pytest.mark.parametrize('data', (
    {'version': 1, 'mcp': {'transport': 'grpc'}},
    {'version': 1, 'mcp': {'port': 'not_an_int'}},
    {'version': 1, 'mcp': {'max-cat-size': -2}},
    {'version': 1, 'mcp': {'max-cat-size': 'invalid'}},
    {'version': 1, 'mcp': {'max-submission-size': -2}},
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
    config = Config.model_validate({'version': 1, 'mcp': {'submission-cache': {'max-disk-usage': raw}}})
    assert config.mcp is not None
    assert config.mcp.submission_cache.max_disk_usage(filesystem) == expected


@pytest.mark.parametrize('data', (
    {'max-entries': -2},
    {'max-entries': '4'},
    {'max-entries': True},
    {'max-disk-usage': -2},
    {'max-disk-usage': 'lots'},
))
def test_invalid_mcp_submission_cache(data: dict[str, object]) -> None:
    '''Invalid `mcp.submission-cache` configurations MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 1, 'mcp': {'submission-cache': data}})


@pytest.mark.parametrize('value', (True, False))
def test_cli_autopatch(value: bool) -> None:
    '''The `cli.autopatch` key MUST accept boolean values and round-trip through a dump.'''
    config = Config.model_validate({'version': 1, 'cli': {'autopatch': value}})
    assert config.cli.autopatch is value
    data = config.model_dump(mode='json')
    assert data['cli'] == {'autopatch': value, 'units': 'iec'}
    assert Config.model_validate(data) == config


@pytest.mark.parametrize(('value', 'expected'), (('8GiB', 8 << 30), (-1, None), (None, None), (0, 0)))
def test_max_expanded_size(value: object, expected: int | None) -> None:
    '''Expanded size limits accept size strings, byte counts, and the disable values.'''
    assert Config(version=1).limits.max_expanded_size == 16 << 30
    config = Config.model_validate({'version': 1, 'limits': {'max-expanded-size': value}})
    assert config.limits.max_expanded_size == expected


def test_limits_patch_defaults() -> None:
    '''The `limits.patch` section MUST default to `PatchLimits()` values and convert to `DEFAULT_LIMITS`.'''
    from frit.core.file.patch import DEFAULT_LIMITS

    config = Config(version=1)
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
        'version': 1,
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
    config = Config.model_validate({'version': 1, 'limits': {'patch': {'max-records': raw}}})
    assert config.limits.patch.max_records == expected
    assert config.limits.patch.to_patch_limits().max_records == expected


@pytest.mark.parametrize('patch_data', (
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
        Config.model_validate({'version': 1, 'limits': {'patch': patch_data}})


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
    for config in (Config.model_validate({'version': 1}).concurrency, ConcurrencyConfig(readers=-1, workers=-1)):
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
    config = Config.model_validate({'version': 1, 'concurrency': {'readers': raw, 'workers': raw}}).concurrency
    assert (config.readers, config.workers) == (raw, raw)
    assert config.reader_threads == readers
    assert config.worker_processes == workers


@pytest.mark.parametrize('option', ('readers', 'workers'))
@pytest.mark.parametrize('raw', (-2, True, 2.0, '2', None))
def test_concurrency_invalid(option: str, raw: object) -> None:
    '''`readers` and `workers` MUST reject values other than integers of at least `-1`.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 1, 'concurrency': {option: raw}})


@pytest.mark.parametrize(('section', 'plugin'), (('libretro', '`libretro` plugin'), ('retroachievements', '`retroachievements` plugin')))
def test_removed_sections(section: str, plugin: str, caplog: pytest.LogCaptureFixture) -> None:
    '''Removed database sections MUST log a warning naming the replacement plugin.'''
    assert Config.model_validate({'version': 1, section: {}}) == Config(version=1)
    assert f'The `{section}` section has been removed.' in caplog.text
    assert f'{plugin} of `frit.core.dat.databases`' in caplog.text



def test_cache_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''The cache MUST default to the platformdirs user cache directory, with the documented DAT cache limits.'''
    import platformdirs
    monkeypatch.setattr(platformdirs, 'user_cache_path', lambda *args: tmp_path)
    config = Config(version=1)

    assert config.cache == CacheConfig(path=tmp_path, dat=DatCacheConfig.model_validate({'disk-entries': 1000, 'mem-entries': 16}))
    assert config.cache.dat_path == tmp_path / 'dat-v1'
    assert config.cache.old_dat_path == tmp_path / 'dats'
    assert config.cache.file_check_interval == 10
    assert config.cache.file_check_seconds == 0.01


@pytest.mark.parametrize('path', ('cache', '/tmp/frit-cache'))
def test_cache(path: str, tmp_path: Path) -> None:
    '''Cache configuration MUST resolve relative paths against the configuration file and preserve aliases.'''
    config = Config.model_validate(
        {'version': 1, 'cache': {'path': path, 'dat': {'disk-entries': 0, 'mem-entries': 1}, 'file-check-interval': 2.5}},
        context={BASE_DIR_KEY: tmp_path},
    )

    assert config.cache.path == tmp_path / path
    assert config.cache.dat_path == tmp_path / path / 'dat-v1'
    assert config.cache.old_dat_path == tmp_path / path / 'dats'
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
))
def test_invalid_cache(dat: dict[str, object]) -> None:
    '''Invalid DAT cache limits MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 1, 'cache': {'dat': dat}})


@pytest.mark.parametrize('interval', (-1, -0.5, '10', True, None))
def test_invalid_file_check_interval(interval: object) -> None:
    '''Negative and non-numeric file check intervals MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 1, 'cache': {'file-check-interval': interval}})


def test_zero_file_check_interval() -> None:
    '''A file check interval of `0` MUST be accepted, to check files on every use.'''
    assert Config.model_validate({'version': 1, 'cache': {'file-check-interval': 0}}).cache.file_check_seconds == 0


def test_temp_files() -> None:
    '''The `temp-files` section MUST default to the core defaults and accept levels and size strings.'''
    default = Config.model_validate({'version': 1}).temp_files
    assert (default.compression_level, default.max_memory_size) == (-16, 128 << 20)
    config = Config.model_validate({'version': 1, 'temp-files': {'compression-level': -7, 'max-memory-size': '16MiB'}})
    assert (config.temp_files.compression_level, config.temp_files.max_memory_size) == (-7, 16 << 20)
    assert Config.model_validate({'version': 1, 'temp-files': {'max-memory-size': 0}}).temp_files.max_memory_size == 0


@pytest.mark.parametrize('temp_files', (
    {'compression-level': 1 << 30},
    {'compression-level': -1 << 30},
    {'compression-level': '3'},
    {'compression-level': True},
    {'max-memory-size': -1},
    {'max-memory-size': -2},
    {'max-memory-size': None},
    {'max-memory-size': True},
    {'max-memory-size': '1 parsec'},
))
def test_invalid_temp_files(temp_files: dict[str, object]) -> None:
    '''Out of range levels and negative or missing sizes MUST be rejected.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 1, 'temp-files': temp_files})


def test_plugins() -> None:
    '''The `plugins` section MUST accept module settings and plugin settings, and MUST store `null` as `false`.'''
    config = Config.model_validate({'version': 1, 'plugins': {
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
        Config.model_validate({'version': 1, 'plugins': {'ok': True, 'a-b': True, 'c:d': True}})


def test_plugins_dump() -> None:
    '''Plugin settings MUST round-trip through a JSON dump that leaves out `None` values, keeping disabled entries.'''
    config = Config.model_validate({'version': 1, 'plugins': {'mod': {'a': {'x': 1}, 'b': None}, 'off': None}})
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
    assert Config(version=1).state_dir == tmp_path / 'default'

    config = Config.model_validate({'version': 1, 'state-dir': path}, context={BASE_DIR_KEY: tmp_path})
    assert config.state_dir == tmp_path / path
    assert config.model_dump(mode='json')['state-dir'] == str(tmp_path / path)


@pytest.mark.parametrize('port', (True, '8000', -1, 0, 65536))
def test_mcp_port_requires_bounded_integer(port: object) -> None:
    with pytest.raises(ValueError):
        MCPConfig.model_validate({'port': port})


@pytest.mark.parametrize('port', (1, 65535))
def test_mcp_port_accepts_boundaries(port: int) -> None:
    assert MCPConfig.model_validate({'port': port}).port == port


@pytest.mark.parametrize('value', ('true', 1))
def test_verify_container_hashes_requires_boolean(value: object) -> None:
    with pytest.raises(ValueError):
        Config.model_validate({'version': 1, 'verify-container-hashes': value})


def test_base_dir(tmp_path: Path) -> None:
    '''The directory relative paths resolve against MUST be recorded, without affecting equality.'''
    loaded = Config.model_validate({'version': 1}, context={BASE_DIR_KEY: tmp_path})
    assert loaded.base_dir == tmp_path
    assert loaded.model_copy().base_dir == tmp_path
    assert Config(version=1).base_dir is None
    assert loaded == Config(version=1)
    assert hash(loaded) == hash(Config(version=1))


def test_sqlite_config() -> None:
    '''The journal mode MUST be unset by default, and SQLite settings MUST accept explicit overrides.'''
    defaults = Config(version=1).sqlite
    assert defaults.journal_mode is None
    assert defaults.journal_size_limit == 0
    config = Config.model_validate({'version': 1, 'sqlite': {'journal_mode': 'WAL', 'journal_size_limit': -1}})
    assert config.sqlite.journal_mode == 'WAL'
    assert config.sqlite.journal_size_limit == -1
    assert Config.model_validate({'version': 1, 'sqlite': {'journal_mode': None}}).sqlite == defaults


@pytest.mark.parametrize('options', ({'journal_mode': 'OFF'}, {'journal_size_limit': -2}, {'journal_size_limit': True}))
def test_sqlite_config_invalid(options: dict[str, object]) -> None:
    '''The SQLite settings MUST reject disabling journaling and invalid size limits.'''
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 1, 'sqlite': options})


def test_raw_fallback_configuration() -> None:
    '''The top-level raw-fallback setting MUST be a boolean that defaults to true.'''
    assert Config(version=1).raw_fallback
    assert not Config.model_validate({'version': 1, 'raw-fallback': False}).raw_fallback
    with pytest.raises(ValidationError):
        Config.model_validate({'version': 1, 'raw-fallback': 'false'})


@pytest.mark.parametrize(('rom', 'filesystem', 'expected'), (
    ({}, 0, 256 << 20),
    ({}, 50 << 30, (50 << 30) // 100),
    ({}, 1 << 40, 1 << 30),
    ({'max-size': -1}, 1 << 40, 1 << 30),
    ({'max-size': None}, 0, 256 << 20),
    ({'max-size': 0}, 1 << 40, 0),
    ({'max-size': '2GiB'}, 0, 2 << 30),
))
def test_rom_cache_max_size(rom: dict[str, object], filesystem: int, expected: int) -> None:
    '''`cache.rom.max-size` MUST default to 1% of the filesystem, but at least 256 MiB and at most 1 GiB.'''
    settings = CacheConfig.model_validate({'rom': rom}).rom_settings(filesystem)
    assert settings == ROMCacheSettings(max_size=expected, min_hash_size=64 << 10, compression='auto', ignored=())


@pytest.mark.parametrize(('cache', 'max_size', 'compression', 'ignored'), (
    ({'rom-info': {'disk-entries': 0}}, 0, 'auto', ()),
    ({'rom-info': {'disk-entries': 5}}, 1 << 30, 'auto', ('disk-entries',)),
    ({'rom-info': {'disk-entries': None, 'compression': None}}, 1 << 30, 'auto', ()),
    ({'rom-info': {'disk-entries': 0}, 'rom': {'max-size': '1MiB'}}, 1 << 20, 'auto', ('disk-entries',)),
    ({'rom-info': {'disk-entries': 0}, 'rom': {'max-size': None}}, 1 << 30, 'auto', ('disk-entries',)),
    ({'rom-info': {'disk-entries': 0}, 'rom': {'max-size': -1}}, 1 << 30, 'auto', ('disk-entries',)),
    ({'rom-info': {'compression': 'never'}}, 1 << 30, 'never', ()),
    ({'rom-info': {'compression': 'never'}, 'rom': {'compression': 'auto'}}, 1 << 30, 'auto', ('compression',)),
))
def test_old_rom_cache_settings(cache: dict[str, object], max_size: int, compression: str, ignored: tuple[str, ...]) -> None:
    '''Old settings MUST only be used if the new ones are not set, and be listed if they have no effect.'''
    settings = CacheConfig.model_validate(cache).rom_settings(1 << 40)
    assert (settings.max_size, settings.compression) == (max_size, compression)
    assert settings.ignored == tuple(f'cache.rom-info.{name}' for name in ignored)


def test_rom_cache_preload() -> None:
    '''The configuration key defaults to reuse and accepts only lowercase mode names.'''
    assert CacheConfig().rom.preload == 'reuse'
    for mode in ('none', 'reuse', 'full'):
        assert CacheConfig.model_validate({'rom': {'preload': mode}}).rom.preload == mode
    for mode in ('FULL', 'unknown'):
        with pytest.raises(ValidationError):
            CacheConfig.model_validate({'rom': {'preload': mode}})


def test_rom_cache_min_hash_size() -> None:
    '''`cache.rom.min-hash-size` MUST accept sizes, including 0.'''
    for value, expected in ((0, 0), ('1MiB', 1 << 20)):
        assert CacheConfig.model_validate({'rom': {'min-hash-size': value}}).rom_settings(0).min_hash_size == expected


@pytest.mark.parametrize('cache', (
    {'rom': {'max-size': -2}},
    {'rom': {'max-size': True}},
    {'rom': {'min-hash-size': None}},
    {'rom': {'min-hash-size': -1}},
    {'rom': {'min-hash-size': 'small'}},
    {'rom': {'compression': None}},
    {'rom-info': {'disk-entries': -1}},
    {'rom-info': {'compression': 'fast'}},
))
def test_invalid_rom_cache(cache: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        CacheConfig.model_validate(cache)


def test_rom_cache_paths(tmp_path: Path) -> None:
    config = CacheConfig(path=tmp_path)
    assert config.rom_path == tmp_path / 'rom' / 'cache-v1.sqlite3'
    assert config.rom_info_path == tmp_path / 'rom-info' / 'cache.sqlite3'
