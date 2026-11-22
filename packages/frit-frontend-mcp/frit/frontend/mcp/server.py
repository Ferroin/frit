# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Server creation and management for the frit MCP server frontend.'''

import logging

from typing import TYPE_CHECKING, Any, Literal
lazy import os
lazy import signal

lazy from pathlib import Path
lazy from weakref import WeakSet

lazy import anyio
lazy import watchfiles

lazy from frit.config import CONFIG_FILE_NAMES, Config, ConfigError, MCPConfig, config_dir, load_config, load_plugin_modules, reload_plugin_modules
lazy from frit.core.version import VERSION
lazy from mcp.server import MCPServer

lazy from .tools import ToolState, create_tools

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from typing import Final, Self

    from mcp.server.lowlevel.server import ServerRequestContext
    from mcp.server.session import ServerSession

    from .logging import LogManager

_LOGGER: Final = logging.getLogger(__name__)
_NON_RELOADABLE_MCP_FIELDS: Final = ('transport', 'host', 'port')


class _SessionTracker:
    '''MCP middleware that tracks active client sessions weakly so they can be notified on tool changes.'''

    __slots__ = ('sessions',)

    def __init__(self: Self) -> None:
        self.sessions: WeakSet[ServerSession] = WeakSet()

    async def __call__(
        self: Self,
        ctx: ServerRequestContext[Any, Any],
        call_next: Callable[[ServerRequestContext[Any, Any]], Awaitable[Any]],
    ) -> Any:
        self.sessions.add(ctx.session)
        return await call_next(ctx)


def _nearest_existing_dir(path: Path) -> Path:
    '''Return `path` if it exists as a directory, or its nearest existing ancestor directory.'''
    current = path
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def _watch_targets(config_file: Path | None) -> tuple[tuple[Path, ...], frozenset[Path], frozenset[Path]]:
    '''Compute `(watch_dirs, desired_dirs, target_paths)` for `config_file`.

    Handles explicit config paths, auto-discovered config directories that may not exist yet, and symlinked config files
    or directories.
    '''
    candidates: tuple[Path, ...]
    if config_file is not None:
        base_dir = config_file.parent
        candidates = (config_file,)
    else:
        base_dir = config_dir()
        candidates = tuple(base_dir / name for name in CONFIG_FILE_NAMES)

    desired_dirs: set[Path] = {Path(os.path.abspath(base_dir))}
    resolved_base = base_dir.resolve()
    desired_dirs.add(resolved_base)

    target_paths: set[Path] = set()
    for candidate in candidates:
        abs_candidate = Path(os.path.abspath(candidate))
        target_paths.add(abs_candidate)
        resolved = abs_candidate.resolve()
        if resolved != abs_candidate:
            target_paths.add(resolved)
            desired_dirs.add(resolved.parent)

    watch_dirs = tuple(dict.fromkeys(_nearest_existing_dir(d) for d in desired_dirs))
    return (watch_dirs, frozenset(desired_dirs), frozenset(target_paths))


def _is_relevant_change(changed: Path, desired_dirs: frozenset[Path], target_paths: frozenset[Path]) -> bool:
    '''Return True if `changed` is a target config path or an ancestor of a desired directory.'''
    if changed in target_paths:
        return True
    return any(desired == changed or changed in desired.parents for desired in desired_dirs)


def _available_signals() -> tuple[signal.Signals, ...]:
    '''Return the reload/reopen signals supported on the current platform.'''
    signals: list[signal.Signals] = []
    if hasattr(signal, 'SIGHUP'):
        signals.append(signal.SIGHUP)
    if hasattr(signal, 'SIGUSR1'):
        signals.append(signal.SIGUSR1)
    return tuple(signals)


class MCPServerController:
    '''Controller managing a running MCPServer instance, live config/plugin reloads, and log reopening.'''

    __slots__ = (
        '__config',
        '__config_file',
        '__log_manager',
        '__reload_lock',
        '__server',
        '__sessions',
        '__tool_state',
        '__tools',
    )

    def __init__(
        self: Self,
        server: MCPServer,
        config: Config,
        tool_state: ToolState,
        tools: dict[str, Callable[..., dict[str, Any]]],
        sessions: _SessionTracker,
        *,
        config_file: Path | None = None,
        log_manager: LogManager | None = None,
    ) -> None:
        self.__server = server
        self.__config = config
        self.__tool_state = tool_state
        self.__tools = tools
        self.__sessions = sessions
        self.__config_file = config_file
        self.__log_manager = log_manager
        self.__reload_lock = anyio.Lock()

    @property
    def server(self: Self) -> MCPServer:
        '''The managed MCPServer instance.'''
        return self.__server

    @property
    def config(self: Self) -> Config:
        '''The currently active Config instance.'''
        return self.__config

    async def reload(self: Self) -> bool:
        '''Reload configuration and plugins as a single operation.

        Returns True if the reload succeeded, or False if loading configuration or plugins failed.
        '''
        async with self.__reload_lock:
            _LOGGER.info('Reloading configuration and plugins')

            try:
                new_config = load_config(self.__config_file)
            except ConfigError as e:
                _LOGGER.error(f'Failed to reload configuration: {e}')
                return False

            def _apply_reload() -> None:
                with self.__tool_state.write_lock():
                    reload_plugin_modules(self.__config, new_config)
                    self.__tool_state.update(new_config)
                    # Calls wait for the DATs to be cached, as they still wait for the lock.
                    self.__tool_state.cache_dats()

            try:
                await anyio.to_thread.run_sync(_apply_reload)
            except ConfigError as e:
                _LOGGER.error(f'Failed to reload plugins: {e}')
                return False

            old_mcp = self.__config.mcp if self.__config.mcp is not None else MCPConfig()
            new_mcp = new_config.mcp if new_config.mcp is not None else MCPConfig()

            for field in _NON_RELOADABLE_MCP_FIELDS:
                if getattr(old_mcp, field) != getattr(new_mcp, field):
                    _LOGGER.warning(f'Configuration option mcp.{field} changed; a restart is required for this change to take effect')

            old_disabled = frozenset(old_mcp.disabled_tools)
            new_disabled = frozenset(new_mcp.disabled_tools)

            for name in new_disabled - old_disabled:
                if name in self.__tools:
                    self.__server.remove_tool(name)

            for name in old_disabled - new_disabled:
                if (tool_func := self.__tools.get(name)) is not None:
                    self.__server.add_tool(tool_func, name=name, description=tool_func.__doc__)

            if self.__log_manager is not None:
                self.__log_manager.configure(new_config)

            self.__config = new_config

            if old_disabled != new_disabled:
                for session in list(self.__sessions.sessions):
                    try:
                        await session.send_tool_list_changed()
                    except Exception as e:
                        _LOGGER.debug(f'Failed to notify session of tool list change: {e}')

            return True

    async def run_async(
        self: Self,
        transport: Literal['stdio', 'sse', 'streamable-http'] = 'stdio',
        host: str = '127.0.0.1',
        port: int = 8000,
    ) -> None:
        '''Run the MCP server alongside live config watching and platform signal handlers, stopping worker processes at the end.'''
        stop_event = anyio.Event()

        try:
            async with anyio.create_task_group() as tg:
                tg.start_soon(_watch_config, self, self.__config_file, stop_event)
                if signals := _available_signals():
                    tg.start_soon(_watch_signals, self, self.__log_manager, signals)

                try:
                    match transport:
                        case 'stdio':
                            await self.__server.run_stdio_async()
                        case 'sse':
                            await self.__server.run_sse_async(host=host, port=port)
                        case 'streamable-http':
                            await self.__server.run_streamable_http_async(host=host, port=port)
                finally:
                    stop_event.set()
                    tg.cancel_scope.cancel()
        finally:
            # The worker processes are stopped once the calls still running in them finish, even when cancelled.
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self.__tool_state.close)


async def _watch_config(controller: MCPServerController, config_file: Path | None, stop_event: anyio.Event) -> None:
    '''Watch for configuration file or directory changes using watchfiles and trigger reloads.'''
    while not stop_event.is_set():
        watch_dirs, desired_dirs, target_paths = _watch_targets(config_file)

        async for changes in watchfiles.awatch(
            *watch_dirs,
            watch_filter=None,
            debounce=300,
            step=50,
            stop_event=stop_event,
            recursive=False,
        ):
            relevant = False
            for _, path in changes:
                abs_path = await anyio.to_thread.run_sync(os.path.abspath, path)
                if _is_relevant_change(Path(abs_path), desired_dirs, target_paths):
                    relevant = True
                    break

            if not relevant:
                continue

            await controller.reload()
            new_watch_dirs, _, _ = _watch_targets(config_file)
            if new_watch_dirs != watch_dirs:
                break


async def _watch_signals(
    controller: MCPServerController,
    log_manager: LogManager | None,
    signals: tuple[signal.Signals, ...],
) -> None:
    '''Handle SIGHUP (log reopen) and SIGUSR1 (config/plugin reload) on UNIX-like systems.'''
    with anyio.open_signal_receiver(*signals) as signal_stream:
        async for signum in signal_stream:
            if hasattr(signal, 'SIGHUP') and signum == signal.SIGHUP:
                if log_manager is not None:
                    log_manager.reopen()
            elif hasattr(signal, 'SIGUSR1') and signum == signal.SIGUSR1:
                await controller.reload()


def create_server_controller(
    config: Config | None = None,
    *,
    config_file: Path | None = None,
    log_manager: LogManager | None = None,
) -> MCPServerController:
    '''Create and configure an MCPServerController for FRIT.

    The DAT files at the configured `dats` path are stored in the DAT disk cache first, as described for
    ToolState.cache_dats().
    '''
    resolved_config = config if config is not None else load_config(config_file)
    load_plugin_modules(resolved_config)
    sessions = _SessionTracker()
    server = MCPServer(
        name='frit',
        title='FRIT MCP Server',
        description='Model Context Protocol (MCP) server frontend for Ferroin’s ROM Indexing Tool',
        version=VERSION,
        middleware=(sessions,),
    )

    tool_state = ToolState(resolved_config)
    # The configured DATs are cached before the server starts, so that dat_match calls load them from the cache.
    tool_state.cache_dats()
    tools = create_tools(resolved_config, state=tool_state)
    disabled = frozenset(resolved_config.mcp.disabled_tools) if resolved_config.mcp is not None else frozenset()

    for name, tool_func in tools.items():
        if name not in disabled:
            server.add_tool(tool_func, name=name, description=tool_func.__doc__)

    return MCPServerController(
        server,
        resolved_config,
        tool_state,
        tools,
        sessions,
        config_file=config_file,
        log_manager=log_manager,
    )


def create_server(config: Config | None = None) -> MCPServer:
    '''Create and configure an MCPServer instance for FRIT.

    Tools specified in config.mcp.disabled_tools are excluded from registration. The plugin modules selected by the
    configuration are loaded first, raising ConfigError if a configured module cannot be loaded.
    '''
    return create_server_controller(config).server
