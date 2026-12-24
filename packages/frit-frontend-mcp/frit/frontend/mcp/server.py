# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Server creation and management for the frit MCP server frontend.'''

import logging

from typing import TYPE_CHECKING, Any, Literal
lazy import os
lazy import signal

lazy from contextlib import ExitStack
lazy from pathlib import Path
lazy from weakref import WeakSet

lazy import anyio
lazy import watchfiles

lazy from frit.config import (
    CONFIG_FILE_NAMES,
    Config,
    ConfigError,
    MCPConfig,
    config_dir,
    find_config_file,
    load_config,
    load_plugin_modules,
    reload_plugin_modules,
)
lazy from frit.config.model import ConfigChanges
lazy from frit.core.version import VERSION
lazy from mcp.server import MCPServer
lazy from mcp.server.mcpserver import Context
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from .tools import LOCAL_ONLY_TOOLS, TOOL_NAMES, ToolState, create_job_tools, create_tools

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from typing import Final, Self

    from mcp.server.lowlevel.server import ServerRequestContext
    from mcp.server.session import ServerSession

    from .logging import LogManager

_LOGGER: Final = logging.getLogger(__name__)
_NON_RELOADABLE_MCP_FIELDS: Final = ('transport', 'host', 'port')


def _disabled_tools(config: MCPConfig) -> frozenset[str]:
    disabled = frozenset(config.disabled_tools)
    return disabled if config.local_files else disabled | LOCAL_ONLY_TOOLS


def _effective_config(config: Config, *, stdio: bool | None) -> Config:
    mcp = config.mcp
    if stdio is None or 'local_files' in mcp.model_fields_set or mcp.local_files == stdio:
        return config
    return config.model_copy(update={'mcp': mcp.model_copy(update={'local_files': stdio})})


def unknown_disabled_tools(config: MCPConfig, /) -> tuple[str, ...]:
    '''Return the names in `config.disabled_tools` that are not tools of the MCP server, sorted.

       Tools that are only available with local files enabled are known
       tools, so they are never reported, whatever `config.local_files` is.'''
    return tuple(sorted(frozenset(config.disabled_tools) - TOOL_NAMES))


def _warn_unknown_tools(config: MCPConfig, /) -> None:
    if unknown := unknown_disabled_tools(config):
        _LOGGER.warning(f'mcp.disabled-tools lists unknown tools: {", ".join(unknown)}')


def _warn_local_files(config: MCPConfig, *, stdio: bool) -> None:
    if config.local_files and not stdio:
        _LOGGER.warning(
            'mcp.local-files is enabled for a network transport. Anyone with access to the MCP server socket '
            'can access any files that the account running the MCP server can access.'
        )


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
        '__stdio',
        '__tool_state',
        '__tools',
    )

    def __init__(
        self: Self,
        server: MCPServer,
        config: Config,
        tool_state: ToolState,
        tools: dict[str, Callable[..., dict[str, Any] | Awaitable[dict[str, Any]]]],
        sessions: _SessionTracker,
        *,
        config_file: Path | None = None,
        log_manager: LogManager | None = None,
    ) -> None:
        self.__stdio: bool | None = None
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
        return self.__tool_state.snapshot.config

    async def reload(self: Self) -> bool:
        '''Reload configuration and plugins as a single operation.

        A running job is cancelled first, while other tools can still be used. Returns True if the reload succeeded, or
        False if configuration, logging, or plugins could not be prepared.
        '''
        async with self.__reload_lock:
            _LOGGER.info('Reloading configuration and plugins')

            try:
                new_config = load_config(self.__config_file)
            except ConfigError as e:
                _LOGGER.error(f'Failed to reload configuration: {e}')
                return False

            effective_config = _effective_config(new_config, stdio=self.__stdio)
            old_disabled = _disabled_tools(self.config.mcp)
            effective_mcp = effective_config.mcp

            def _apply_reload() -> bool:
                with self.__tool_state.jobs.paused('reload'), self.__tool_state.write_lock(), ExitStack() as stack:
                    apply_logging = None
                    if self.__log_manager is not None:
                        try:
                            apply_logging = stack.enter_context(self.__log_manager.prepare(new_config))
                        except OSError as e:
                            _LOGGER.error(f'Failed to reload logging: {e}')
                            return False

                    reload_plugin_modules(self.__config, new_config)
                    self.__tool_state.update(effective_config)
                    self.__tool_state.start_caching_dats()
                    if apply_logging is not None:
                        apply_logging()
                    return True

            try:
                if not await anyio.to_thread.run_sync(_apply_reload):
                    return False
            except ConfigError as e:
                _LOGGER.error(f'Failed to reload plugins: {e}')
                return False

            old_mcp = self.__config.mcp
            new_mcp = new_config.mcp

            for field in _NON_RELOADABLE_MCP_FIELDS:
                if getattr(old_mcp, field) != getattr(new_mcp, field):
                    _LOGGER.warning(f'Configuration option mcp.{field} changed; a restart is required for this change to take effect')

            _warn_unknown_tools(effective_mcp)
            _warn_local_files(effective_mcp, stdio=self.__stdio if self.__stdio is not None else new_mcp.transport == 'stdio')
            new_disabled = _disabled_tools(effective_mcp)
            self.__update_tools(old_disabled, new_disabled)

            self.__config = new_config

            if (old_disabled ^ new_disabled).intersection(self.__tools):
                for session in list(self.__sessions.sessions):
                    try:
                        await session.send_tool_list_changed()
                    except Exception as e:
                        _LOGGER.debug(f'Failed to notify session of tool list change: {e}')

            return True

    def __update_tools(self: Self, old_disabled: frozenset[str], new_disabled: frozenset[str]) -> None:
        for name in new_disabled - old_disabled:
            if name in self.__tools:
                self.__server.remove_tool(name)

        for name in old_disabled - new_disabled:
            if (tool_func := self.__tools.get(name)) is not None:
                self.__server.add_tool(tool_func, name=name, description=tool_func.__doc__)

    async def run_async(
        self: Self,
        transport: Literal['stdio', 'sse', 'streamable-http'] = 'stdio',
        host: str = '127.0.0.1',
        port: int = 8000,
    ) -> None:
        '''Run the MCP server alongside live config watching and platform signal handlers, stopping worker processes at the end.'''
        stop_event = anyio.Event()

        try:
            async with self.__reload_lock:
                self.__stdio = transport == 'stdio'
                effective_config = _effective_config(self.__config, stdio=self.__stdio)
                effective_mcp = effective_config.mcp
                if effective_config != self.config:
                    old_disabled = _disabled_tools(self.config.mcp)
                    with self.__tool_state.write_lock():
                        self.__tool_state.update(effective_config)
                        self.__tool_state.start_caching_dats()
                    self.__update_tools(old_disabled, _disabled_tools(effective_mcp))
                _warn_local_files(effective_mcp, stdio=self.__stdio)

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
                    await anyio.to_thread.run_sync(log_manager.reopen)
            elif hasattr(signal, 'SIGUSR1') and signum == signal.SIGUSR1:
                await controller.reload()


def create_server_controller(
    config: Config | None = None,
    *,
    config_file: Path | None = None,
    log_manager: LogManager | None = None,
) -> MCPServerController:
    '''Create and configure an MCPServerController for FRIT.

    Storing the DAT files at the configured `dats` path in the DAT disk cache is started in the background, as described
    for ToolState.start_caching_dats().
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

    tool_state = ToolState(resolved_config, config_file=config_file)
    # The configured DATs are cached in the background, and dat_match calls using them wait for it to finish.
    tool_state.start_caching_dats()
    async def config_setup(ctx: Context[Any, Any]) -> dict[str, Any]:
        '''Interactively update the server configuration file. Requires client support for MCP form elicitation.

        Submit configuration changes as a JSON object. Omitted settings are preserved. The configuration is validated
        before the server saves it. If no configuration file exists and no path was given, the server creates config.yaml.
        For TOML files, null clears settings with an equivalent default, and disables
        plugin or module selectors. Do not enter passwords or API keys in the form.

        Returns status saved with the path written and any warnings, or status decline or cancel when the form is not
        submitted.
        '''
        from ._configuration import update_config

        def save(changes: str) -> dict[str, Any]:
            with tool_state.read_lock():
                if not tool_state.snapshot.local_files:
                    raise ToolError('config_setup requires mcp.local-files')
                path = config_file or find_config_file() or (config_dir() / CONFIG_FILE_NAMES[0])
                try:
                    warnings = update_config(path, changes)
                except (ConfigError, OSError, ValueError) as error:
                    raise ToolError(str(error)) from error
                return {'result': {'status': 'saved', 'path': str(path), 'warnings': warnings}}

        with tool_state.read_lock():
            if not tool_state.snapshot.local_files:
                raise ToolError('config_setup requires mcp.local-files')
        response = await ctx.elicit('Enter a JSON object of FRIT configuration changes to save.', ConfigChanges)
        if response.action != 'accept' or response.data is None:
            return {'result': {'status': response.action}}
        return await anyio.to_thread.run_sync(save, response.data.changes)

    tools: dict[str, Callable[..., dict[str, Any] | Awaitable[dict[str, Any]]]] = {
        **create_tools(resolved_config, state=tool_state), **create_job_tools(tool_state), 'config_setup': config_setup,
    }
    disabled = _disabled_tools(resolved_config.mcp)
    _warn_unknown_tools(resolved_config.mcp)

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
