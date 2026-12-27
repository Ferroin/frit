# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for live configuration/plugin reloading and log file reopening in frit.frontend.mcp.'''

import sys

from typing import TYPE_CHECKING, Any
lazy import base64
lazy import logging
lazy import os
lazy import signal

import pytest
lazy import anyio

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy import frit.frontend.mcp.logging as logging_module
lazy import frit.frontend.mcp.server as server_module

lazy from frit.config import Config, ConfigError
lazy from frit.frontend._common.logging import NONE_LOG_LEVEL
lazy from frit.frontend.mcp.logging import LogManager
lazy from frit.frontend.mcp.server import (
    MCPServerController,
    _available_signals,
    _is_relevant_change,
    _SessionTracker,
    _watch_config,
    _watch_signals,
    _watch_targets,
    create_server_controller,
)
lazy from frit.frontend.mcp.tools import ToolState
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

_MINIMAL_NES_ROM: Final = b'NES\x1a\x01\x01\x00\x00' + (b'\x00' * 8) + (b'\xff' * (16384 + 8192))


def _file_handlers(tmp_path: Path) -> list[logging.FileHandler]:
    prefix = os.path.abspath(tmp_path)
    return [h for h in logging.getLogger().handlers if isinstance(h, logging.FileHandler) and h.baseFilename.startswith(prefix)]


def test_log_manager_keeps_unchanged_and_switches_changed(tmp_path: Path) -> None:
    '''LogManager MUST keep an unchanged log file open, switch on path change, and close on NONE.'''
    log1 = tmp_path / 'nested' / 'logs' / 'one.log'
    log2 = tmp_path / 'two.log'
    manager = LogManager()

    try:
        cfg1 = Config.model_validate({'version': 1, 'logging': {'level': 'INFO', 'file': str(log1)}})
        manager.configure(cfg1)

        file_handlers = _file_handlers(tmp_path)
        assert len(file_handlers) == 1
        first_handler = file_handlers[0]
        first_stream = first_handler.stream
        assert first_stream is not None
        assert not getattr(first_stream, 'closed')

        # Reconfiguring with the same log file path keeps the handler and stream open.
        cfg1_debug = Config.model_validate({'version': 1, 'logging': {'level': 'DEBUG', 'file': str(log1)}})
        manager.configure(cfg1_debug)
        assert first_handler.stream is first_stream
        assert not getattr(first_stream, 'closed')
        assert first_handler.level == logging.DEBUG

        # Switching to a different log file closes the old stream and opens the new one.
        cfg2 = Config.model_validate({'version': 1, 'logging': {'level': 'INFO', 'file': str(log2)}})
        manager.configure(cfg2)
        assert getattr(first_stream, 'closed')
        file_handlers = _file_handlers(tmp_path)
        assert first_handler not in file_handlers
        assert len(file_handlers) == 1
        second_handler = file_handlers[0]
        second_stream = second_handler.stream
        assert second_handler is not first_handler
        assert second_stream is not None
        assert not getattr(second_stream, 'closed')

        # Switching level to NONE closes the active log file.
        cfg_none = Config.model_validate({'version': 1, 'logging': {'level': 'NONE', 'file': str(log2)}})
        manager.configure(cfg_none)
        assert getattr(second_stream, 'closed')
        assert not _file_handlers(tmp_path)

        # A racing emit on a permanently closed handler MUST NOT reopen the file.
        record = logging.LogRecord('frit.test', logging.INFO, __file__, 1, 'late message', (), None)
        second_handler.handle(record)
        assert second_handler.stream is None
    finally:
        manager.close()


def test_log_manager_logs_after_reopen(tmp_path: Path) -> None:
    '''LogManager.reopen MUST keep writing records to the reopened log file.'''
    log = tmp_path / 'reopened.log'
    manager = LogManager()
    logger = logging.getLogger('frit.test.reopen')

    try:
        manager.configure(Config.model_validate({'version': 1, 'logging': {'level': 'INFO', 'file': str(log)}}))
        logger.warning('before reopen')
        manager.reopen()
        logger.warning('after reopen')
    finally:
        manager.close()

    text = log.read_text()
    assert 'before reopen' in text
    assert 'after reopen' in text


def test_log_manager_reopen_and_cli_overrides(tmp_path: Path) -> None:
    '''LogManager.reopen MUST reopen the active file handle and honor CLI overrides.'''
    cli_log = tmp_path / 'cli.log'
    cfg_log = tmp_path / 'cfg.log'
    manager = LogManager(cli_level='INFO', cli_file=cli_log)

    try:
        manager.reopen()  # No-op before a file handler is configured.

        cfg = Config.model_validate({'version': 1, 'logging': {'level': 'NONE', 'file': str(cfg_log)}})
        manager.configure(cfg)

        file_handlers = _file_handlers(tmp_path)
        assert len(file_handlers) == 1
        handler = file_handlers[0]
        assert handler.baseFilename == os.path.abspath(cli_log)
        old_stream = handler.stream
        assert old_stream is not None

        manager.reopen()
        assert old_stream.closed
        assert handler.stream is not None
        assert handler.stream is not old_stream
        assert not handler.stream.closed

        # Switching config to no file closes when no CLI override was passed.
        plain_manager = LogManager()
        plain_manager.configure(Config.model_validate({'version': 1, 'logging': {'level': 'INFO', 'file': str(cfg_log)}}))
        plain_handlers = _file_handlers(tmp_path)
        plain_stream = plain_handlers[-1].stream
        plain_manager.configure(Config.model_validate({'version': 1, 'logging': {'level': 'INFO', 'file': None}}))
        assert plain_stream is not None and plain_stream.closed
        plain_manager.close()
    finally:
        manager.close()


def test_log_manager_handler_level(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Handlers MUST have their level before they are added, as other threads may be logging already.'''
    root = logging.getLogger()
    add = root.addHandler
    levels: list[int] = []

    def add_handler(handler: logging.Handler) -> None:
        levels.append(handler.level)
        add(handler)

    monkeypatch.setattr(root, 'addHandler', add_handler)
    manager = LogManager()

    try:
        manager.configure(Config.model_validate({'version': 1, 'logging': {'level': 'ERROR'}}))
        manager.configure(Config.model_validate({'version': 1, 'logging': {'level': 'WARNING', 'file': str(tmp_path / 'server.log')}}))
    finally:
        manager.close()

    assert levels == [logging.ERROR, logging.WARNING]


def test_log_manager_destinations(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    '''Changing the settings MUST move messages between stderr, a file, and nowhere, without touching other handlers.'''
    log = tmp_path / 'server.log'
    root = logging.getLogger()
    logger = logging.getLogger('frit.test.destinations')
    handlers = tuple(root.handlers)
    manager = LogManager()

    def configure(**settings: object) -> tuple[list[str], list[str]]:
        '''Apply logging settings, log a message at each level, and return the levels that got to stderr and to the file.'''
        capsys.readouterr()
        log.write_text('')
        manager.configure(Config.model_validate({'version': 1, 'logging': settings}))
        assert set(handlers) <= set(root.handlers)
        for level in ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'):
            # Records from worker processes are handled without checking the level of the logger.
            logger.handle(logging.LogRecord(logger.name, logging.getLevelName(level), __file__, 1, level, None, None))
        return [line.split()[-1] for line in capsys.readouterr().err.splitlines()], [line.split()[-1] for line in log.read_text().splitlines()]

    info = ['INFO', 'WARNING', 'ERROR', 'CRITICAL']
    level = root.level
    try:
        assert configure() == (info, [])
        assert root.level == logging.INFO
        assert configure(file=str(log)) == ([], info)
        assert configure(file=str(log), level='CRITICAL') == ([], ['CRITICAL'])
        assert configure(file=str(log), level='NONE') == ([], [])
        assert root.level == NONE_LOG_LEVEL
        assert configure(level='NONE') == ([], [])
        assert configure(level='WARNING') == (info[1:], [])
        assert configure(level='NONE') == ([], [])
        assert configure(file=str(log), level='INFO') == ([], info)
        assert configure() == (info, [])
        assert configure(level='NONE') == ([], [])
    finally:
        manager.close()
        root.setLevel(level)

    assert tuple(root.handlers) == handlers


def test_tool_state_update_submissions(tmp_path: Path) -> None:
    '''ToolState.update MUST apply the new submission cache settings, keep stored files, and drop loaded ROMs.'''
    state = ToolState(Config.model_validate({'version': 1, 'mcp': {'submission-cache': {'path': str(tmp_path / 'a')}}}))
    b64 = base64.b64encode(b'test-data').decode('ascii')
    roms = state.roms

    with state.submissions.file(b64, 'test.bin') as path:
        pass

    state.update(Config.model_validate({
        'version': 1, 'mcp': {'max-submission-size': 4, 'submission-cache': {'path': str(tmp_path / 'b'), 'max-entries': 1}},
    }))
    assert path.exists()
    assert state.roms is not roms
    assert state.submissions.directory == tmp_path / 'b'
    assert state.submissions.max_entries == 1

    with pytest.raises(ToolError, match='more than the limit of 4 bytes'), state.submissions.file(b64, 'test.bin'):
        pass


def test_controller_reload_config_plugins_tools_and_sessions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    '''MCPServerController.reload MUST reload config & plugins together, update tools, notify sessions, and log at INFO.'''
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text('version: 1\nmcp:\n  disabled-tools:\n    - rom_info\n')

    reload_calls: list[tuple[Config, Config]] = []

    def fake_reload_plugins(old: Config, new: Config, manager: Any = None) -> None:
        reload_calls.append((old, new))

    monkeypatch.setattr(server_module, 'reload_plugin_modules', fake_reload_plugins)

    controller = create_server_controller(config_file=cfg_path)
    registered = {t.name for t in controller.server._tool_manager.list_tools()}
    assert 'rom_info' not in registered
    assert 'patch_info' in registered

    class _FakeSession:
        __slots__ = ('__weakref__', 'fail', 'notified')

        def __init__(self: Any, *, fail: bool = False) -> None:
            self.notified = 0
            self.fail = fail

        async def send_tool_list_changed(self: Any) -> None:
            if self.fail:
                raise RuntimeError('closed')
            self.notified += 1

    good_session = _FakeSession()
    bad_session = _FakeSession(fail=True)
    # Track sessions through the middleware path.
    tracker = controller._MCPServerController__sessions  # type: ignore[attr-defined]
    assert isinstance(tracker, _SessionTracker)
    tracker.sessions.add(good_session)  # type: ignore[arg-type]
    tracker.sessions.add(bad_session)  # type: ignore[arg-type]

    cfg_path.write_text(
        'version: 1\n'
        'mcp:\n'
        '  transport: http\n'
        '  host: 0.0.0.0\n'
        '  port: 9001\n'
        '  disabled-tools:\n'
        '    - patch_info\n'
        '    - no_such_tool\n'
    )

    with caplog.at_level(logging.INFO, logger='frit.frontend.mcp.server'):
        ok = anyio.run(controller.reload)

    assert ok is True
    assert len(reload_calls) == 1
    assert 'Reloading configuration and plugins' in caplog.text
    assert 'mcp.transport' in caplog.text
    assert 'mcp.host' in caplog.text
    assert 'mcp.port' in caplog.text
    assert 'mcp.disabled-tools lists unknown tools: no_such_tool' in caplog.text

    updated_tools = {t.name for t in controller.server._tool_manager.list_tools()}
    assert 'rom_info' in updated_tools
    assert 'patch_info' not in updated_tools
    assert good_session.notified == 1


def test_controller_reload_errors_preserve_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    '''Failed config or plugin reloads MUST log an error and preserve existing configuration.'''
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text('version: 1\n')
    controller = create_server_controller(config_file=cfg_path)
    original_config = controller.config

    # Invalid config file
    cfg_path.write_text('version: 99\n')
    with caplog.at_level(logging.ERROR, logger='frit.frontend.mcp.server'):
        assert anyio.run(controller.reload) is False
    assert controller.config is original_config
    assert 'Failed to reload configuration' in caplog.text

    # Valid config file, failing plugin reload
    cfg_path.write_text('version: 1\nplugins:\n  _missing_mod: true\n')
    with caplog.at_level(logging.ERROR, logger='frit.frontend.mcp.server'):
        assert anyio.run(controller.reload) is False
    assert controller.config is original_config
    assert 'Failed to reload plugins' in caplog.text


def test_reload_logging_failure_preserves_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''A bad log path MUST leave the current log, config, and tools active and allow a successful retry.'''
    cfg_path = tmp_path / 'config.yaml'
    old_path = tmp_path / 'old.log'
    new_path = tmp_path / 'nested' / 'new.log'
    new_path.parent.touch()
    cfg_path.write_text(f'version: 1\nlogging:\n  level: INFO\n  file: {old_path}\n')
    manager = LogManager()
    controller = create_server_controller(config_file=cfg_path, log_manager=manager)
    initial_config = controller.config
    root = logging.getLogger()
    initial_level = root.level

    reloads: list[Config] = []
    monkeypatch.setattr(server_module, 'reload_plugin_modules', lambda old, new: reloads.append(new))
    try:
        manager.configure(initial_config)
        old_handler, = _file_handlers(tmp_path)
        old_stream = old_handler.stream
        cfg_path.write_text(
            f'version: 1\nlogging:\n  level: DEBUG\n  file: {new_path}\nmcp:\n  disabled-tools:\n    - rom_info\n'
        )

        assert anyio.run(controller.reload) is False
        assert 'Failed to reload logging' in caplog.text
        assert controller.config is initial_config
        assert not reloads
        assert 'rom_info' in {tool.name for tool in controller.server._tool_manager.list_tools()}
        assert _file_handlers(tmp_path) == [old_handler]
        assert old_handler.stream is old_stream
        assert root.level == logging.INFO

        new_path.parent.unlink()
        assert anyio.run(controller.reload) is True
        assert reloads == [controller.config]
        assert 'rom_info' not in {tool.name for tool in controller.server._tool_manager.list_tools()}
        new_handler, = _file_handlers(tmp_path)
        assert new_handler.baseFilename == str(new_path)
        assert new_path.is_file()
        assert old_stream is not None and old_stream.closed
    finally:
        manager.close()
        root.setLevel(initial_level)


def test_plugin_reload_failure_closes_staged_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A plugin reload failure MUST close its staged log handler.'''
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text('version: 1\n')
    manager = LogManager()
    controller = create_server_controller(config_file=cfg_path, log_manager=manager)
    initial_config = controller.config
    staged_handlers: list[logging.FileHandler] = []

    class TrackedHandler(logging_module._ManagedFileHandler):
        __slots__ = ()

        def __init__(self: Self, filename: str) -> None:
            super().__init__(filename)
            staged_handlers.append(self)

    def fail_reload(old: Config, new: Config) -> None:
        raise ConfigError('Plugin reload failed')

    monkeypatch.setattr(logging_module, '_ManagedFileHandler', TrackedHandler)
    monkeypatch.setattr(server_module, 'reload_plugin_modules', fail_reload)
    log_path = tmp_path / 'new.log'
    cfg_path.write_text(f'version: 1\nlogging:\n  level: INFO\n  file: {log_path}\n')

    try:
        assert anyio.run(controller.reload) is False
        assert controller.config is initial_config
        staged, = staged_handlers
        assert staged.stream is None
        assert not _file_handlers(tmp_path)
    finally:
        manager.close()


def test_watch_targets_missing_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''_watch_targets MUST resolve missing config directories to an existing ancestor.'''
    missing_dir = tmp_path / 'does' / 'not' / 'exist'
    monkeypatch.setattr(server_module, 'config_dir', lambda: missing_dir)

    watch_dirs, desired_dirs, target_paths = _watch_targets(None)
    assert watch_dirs == (tmp_path,)
    assert missing_dir in desired_dirs
    assert (missing_dir / 'config.yaml') in target_paths
    assert _is_relevant_change(tmp_path / 'does', desired_dirs, target_paths)
    assert not _is_relevant_change(tmp_path / 'unrelated.txt', desired_dirs, target_paths)


def test_watch_targets_symlink(tmp_path: Path) -> None:
    '''_watch_targets MUST include the target of a configuration file that is a symbolic link.'''
    require_symlinks(tmp_path)
    real_dir = tmp_path / 'real'
    link_dir = tmp_path / 'link'
    real_dir.mkdir()
    link_dir.mkdir()
    real_cfg = real_dir / 'target.yaml'
    real_cfg.write_text('version: 1\n')
    link_cfg = link_dir / 'config.yaml'
    link_cfg.symlink_to(real_cfg)

    w_dirs, _, t_paths = _watch_targets(link_cfg)
    assert link_dir in w_dirs
    assert real_dir in w_dirs
    assert link_cfg in t_paths
    assert real_cfg in t_paths


def test_watch_config_triggers_reload_on_change(tmp_path: Path) -> None:
    '''_watch_config MUST trigger controller.reload when the watched config file changes.'''
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text('version: 1\n')
    controller = create_server_controller(config_file=cfg_path)

    async def _run() -> None:
        stop_event = anyio.Event()

        async with anyio.create_task_group() as tg:
            tg.start_soon(_watch_config, controller, cfg_path, stop_event)
            await anyio.sleep(0.2)
            cfg_path.write_text('version: 1\nmcp:\n  max-cat-size: 4096\n')

            for _ in range(40):
                if controller.config.mcp is not None and controller.config.mcp.max_cat_size == 4096:
                    break
                await anyio.sleep(0.1)

            stop_event.set()
            tg.cancel_scope.cancel()

        assert controller.config.mcp is not None
        assert controller.config.mcp.max_cat_size == 4096

    anyio.run(_run)


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX signals SIGHUP and SIGUSR1 are not available on Windows')
def test_watch_signals_sighup_and_sigusr1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''_watch_signals MUST reopen log files on SIGHUP and reload config on SIGUSR1 on UNIX-like systems.'''
    cfg_path = tmp_path / 'config.yaml'
    log_path = tmp_path / 'server.log'
    cfg_path.write_text(f'version: 1\nlogging:\n  level: INFO\n  file: {log_path}\n')

    log_manager = LogManager()
    cfg = Config.model_validate({'version': 1, 'logging': {'level': 'INFO', 'file': str(log_path)}})
    log_manager.configure(cfg)
    controller = create_server_controller(cfg, config_file=cfg_path, log_manager=log_manager)

    reloaded: list[bool] = []
    orig_reload = MCPServerController.reload

    async def tracked_reload(self: MCPServerController) -> bool:
        res = await orig_reload(self)
        reloaded.append(res)
        return res

    monkeypatch.setattr(MCPServerController, 'reload', tracked_reload)

    try:
        async def _run() -> None:
            signals = _available_signals()
            assert signal.SIGHUP in signals
            assert signal.SIGUSR1 in signals

            async with anyio.create_task_group() as tg:
                tg.start_soon(_watch_signals, controller, log_manager, signals)
                await anyio.sleep(0.05)

                handler = _file_handlers(tmp_path)[0]
                old_stream = handler.stream
                os.kill(os.getpid(), signal.SIGHUP)
                for _ in range(20):
                    if handler.stream is not old_stream:
                        break
                    await anyio.sleep(0.05)
                assert old_stream is not None and old_stream.closed
                assert handler.stream is not None and not handler.stream.closed

                cfg_path.write_text(f'version: 1\nlogging:\n  level: DEBUG\n  file: {log_path}\n')
                os.kill(os.getpid(), signal.SIGUSR1)
                for _ in range(20):
                    if reloaded:
                        break
                    await anyio.sleep(0.05)
                assert reloaded == [True]
                tg.cancel_scope.cancel()

        anyio.run(_run)
    finally:
        log_manager.close()


def test_controller_run_async_cancels_background_tasks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''MCPServerController.run_async MUST run the transport, and cancel watcher/signal tasks and stop worker processes on exit.'''
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text('version: 1\n')
    controller = create_server_controller(config_file=cfg_path)
    ran: list[str] = []

    async def fake_stdio() -> None:
        ran.append('stdio')
        await anyio.sleep(0.05)

    monkeypatch.setattr(controller.server, 'run_stdio_async', fake_stdio)
    monkeypatch.setattr(ToolState, 'close', lambda _self: ran.append('close'))
    anyio.run(lambda: controller.run_async(transport='stdio'))
    assert ran == ['stdio', 'close']

    async def failing_stdio() -> None:
        raise RuntimeError('transport failed')

    monkeypatch.setattr(controller.server, 'run_stdio_async', failing_stdio)

    with pytest.RaisesGroup(pytest.RaisesExc(RuntimeError, match='transport failed')):
        anyio.run(lambda: controller.run_async(transport='stdio'))

    assert ran == ['stdio', 'close', 'close']


def test_wii_plugin_key_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''MCP MUST apply key changes, invalid values, and removal through plugin reloads.'''
    import frit.config.plugins as plugins_module

    from frit.core.formats._plugin.wii import WiiPlugin, wii_keys
    from frit.core.plugin import PluginKind, PluginManager
    from frit.core.registry import ROMAutodetectionRegistry

    def configured_key() -> bytes | None:
        with manager.activate():
            return wii_keys()[0]

    manager = PluginManager()
    manager.add_default_module('frit.core.formats')
    registry = ROMAutodetectionRegistry(plugin_manager=manager)
    monkeypatch.setattr(plugins_module, 'PLUGIN_MANAGER', manager)
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: ())
    monkeypatch.setattr(WiiPlugin, 'REGISTRY', lambda: registry)
    cfg = tmp_path / 'wii.yaml'
    cfg.write_text('version: 1\nplugins:\n  frit.core.formats:\n    nintendo_wii:\n'
                   '      wii_common_key: 00112233445566778899aabbccddeeff\n')
    try:
        controller = create_server_controller(config_file=cfg)
        manager.load_plugins(PluginKind.ROM)
        assert configured_key() == bytes.fromhex('00112233445566778899aabbccddeeff')
        cfg.write_text('version: 1\nplugins:\n  frit.core.formats:\n    nintendo_wii:\n      wii_common_key: invalid\n')
        assert anyio.run(controller.reload) is True
        assert configured_key() is None
        assert 'Invalid Wii Common Key' in caplog.text
        cfg.write_text('version: 1\nplugins:\n  frit.core.formats:\n    nintendo_wii:\n'
                       '      wii_common_key: ffeeddccbbaa99887766554433221100\n')
        assert anyio.run(controller.reload) is True
        assert configured_key() == bytes.fromhex('ffeeddccbbaa99887766554433221100')
        cfg.write_text('version: 1\n')
        assert anyio.run(controller.reload) is True
        assert configured_key() is None
    finally:
        manager.shutdown()


def test_reload_waits_for_inflight_tool_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''MCPServerController.reload() MUST wait for in-flight tool calls before mutating plugins and tool state.'''
    from threading import Barrier, Event, Thread

    import frit.frontend.mcp.server as server_module
    import frit.frontend.mcp.tools.rom as tools_module

    cfg = tmp_path / 'config.yaml'
    cfg.write_text('version: 1\nconcurrency:\n  workers: 0\n')
    controller = create_server_controller(config_file=cfg)

    events: list[str] = []
    both_started = Barrier(3)
    allow_first_finish = Event()
    allow_second_finish = Event()
    real_registry = tools_module.FORMAT_REGISTRY
    call_count = 0

    class BlockingRegistry:
        __slots__ = ()

        def keys(self: object) -> object:
            nonlocal call_count
            call_count += 1
            mine = call_count
            events.append(f'tool_{mine}_start')
            both_started.wait(timeout=5.0)
            gate = allow_first_finish if mine == 1 else allow_second_finish
            assert gate.wait(timeout=5.0)
            events.append(f'tool_{mine}_end')
            return real_registry.keys()

    def slow_reload_plugins(old: object, new: object) -> None:
        events.append('reload_plugins')

    monkeypatch.setattr(server_module, 'reload_plugin_modules', slow_reload_plugins)
    monkeypatch.setattr(tools_module, 'FORMAT_REGISTRY', BlockingRegistry())

    async def scenario() -> None:
        async def do_reload() -> None:
            assert await controller.reload() is True

        async def release_tools() -> None:
            await anyio.sleep(0.05)
            # Release one reader while the second is still active; reload MUST still wait.
            allow_first_finish.set()
            await anyio.sleep(0.05)
            assert 'reload_plugins' not in events
            allow_second_finish.set()

        tool_errors: list[BaseException] = []

        def invoke_tool() -> None:
            try:
                anyio.run(lambda: controller.server.call_tool('rom_format_list', {}))
            except BaseException as exc:
                tool_errors.append(exc)

        workers = [Thread(target=invoke_tool), Thread(target=invoke_tool)]
        for worker in workers:
            worker.start()
        both_started.wait(timeout=5.0)

        async with anyio.create_task_group() as tg:
            tg.start_soon(do_reload)
            tg.start_soon(release_tools)

        for worker in workers:
            worker.join(timeout=5.0)
            assert not worker.is_alive()
        assert tool_errors == []

    anyio.run(scenario)
    assert events[-1] == 'reload_plugins'
    assert set(events[:-1]) == {'tool_1_start', 'tool_2_start', 'tool_1_end', 'tool_2_end'}


def test_controller_caches_dats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Caching the configured DATs MUST start when the controller is created, and again after the configuration is reloaded.'''
    events: list[str] = []
    real_update = ToolState.update

    def update(self: ToolState, config: Config) -> None:
        events.append('update')
        real_update(self, config)

    monkeypatch.setattr(ToolState, 'update', update)
    monkeypatch.setattr(ToolState, 'start_caching_dats', lambda _self: events.append('start_caching_dats'))
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text('version: 1\n')
    controller = create_server_controller(config_file=cfg_path)
    assert events == ['start_caching_dats']
    assert anyio.run(controller.reload) is True
    assert events == ['start_caching_dats', 'update', 'start_caching_dats']
