"""ServerRuntime orchestrating AnyIO TaskGroup, TickEngine, WSGateway, Admin & OS Writer."""

from __future__ import annotations

import signal
import time
from collections.abc import Callable
from dataclasses import dataclass

import anyio
import anyio.lowlevel

from onelife_server.config import ServerConfig, load_server_world_bundle
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import FlushStats, PersistenceWorker
from onelife_server.world.tick_engine import TickEngine


@dataclass(frozen=True)
class BoundPorts:
    ws_port: int
    admin_port: int


class ServerRuntime:
    """Top-level server runtime enforcing strict ownership across AnyIO and OS Writer thread."""

    def __init__(
        self,
        config: ServerConfig,
        *,
        clock_fn: Callable[[], float] | None = None,
    ) -> None:
        self._config = config
        self._log = get_logger("runtime")
        self._world_bundle = load_server_world_bundle(config)
        self._persistence = PersistenceWorker(
            config.db_path,
            append_capacity=config.append_queue_capacity,
            append_high_watermark=config.append_high_watermark,
            flush_interval_sec=config.writer_flush_interval_sec,
            checkpoint_every_batches=config.checkpoint_every_batches,
            eager_load_chunks=config.eager_load_chunks,
        )
        self._clock_fn = clock_fn
        self.last_flush_stats: FlushStats | None = None
        self.bound_ports: BoundPorts | None = None

    @property
    def persistence(self) -> PersistenceWorker:
        return self._persistence

    async def run(
        self,
        *,
        install_signal_handlers: bool = True,
        external_stop_event: anyio.Event | None = None,
        task_status: anyio.abc.TaskStatus[BoundPorts] = anyio.TASK_STATUS_IGNORED,
    ) -> FlushStats:
        """Start PersistenceWorker, AnyIO services, and cleanly flush via to_thread on stop."""
        from onelife_server.auth.account_store import AccountStore

        account_store = AccountStore(
            tsv_path=self._config.accounts_tsv_path,
            require_local_auth=self._config.require_local_auth,
            hash_keys=True,
        )
        persisted_chunks = await anyio.to_thread.run_sync(self._persistence.start)
        primary_exc: BaseException | None = None
        tick_engine: TickEngine | None = None
        try:
            tick_engine = TickEngine(
                world_bundle=self._world_bundle,
                persistence=self._persistence,
                persisted_chunks=persisted_chunks,
                clock_fn=self._clock_fn if self._clock_fn is not None else time.time,
                seconds_per_year=self._config.seconds_per_year,
                base_hunger_interval_sec=self._config.base_hunger_interval_sec,
                account_store=account_store,
                reconnect_grace_ms=self._config.reconnect_grace_ms,
            )
            ws_gateway = WSGateway(
                host=self._config.ws_host,
                port=self._config.ws_port,
                expected_protocol_version=self._config.expected_protocol_version,
                expected_data_version=(
                    self._config.expected_data_version
                    if self._config.expected_data_version is not None
                    else self._world_bundle.data_version
                ),
                max_connections=self._config.max_connections,
                handshake_timeout_sec=self._config.handshake_timeout_sec,
                max_ws_message_bytes=self._config.max_ws_message_bytes,
                outbound_queue_size=self._config.outbound_queue_size,
                tick_engine=tick_engine,
                persistence=self._persistence,
                world_bundle=self._world_bundle,
                idle_timeout_sec=self._config.idle_timeout_sec,
                allowed_origins=self._config.allowed_origins,
                allowed_paths=self._config.allowed_paths,
                max_tutorial_engines=self._config.max_tutorial_engines,
            )

            def _kick_account(email: str, soul_id: str | None = None) -> None:
                tick_engine.queue_kick_account(email, soul_id)
                ws_gateway.kick_account_sessions(email, soul_id)

            admin_server = InternalAdminServer(
                host=self._config.admin_host,
                port=self._config.admin_port,
                admin_token=self._config.admin_token,
                persistence=self._persistence,
                status_provider=lambda: AdminStatusSnapshot(
                    tick=tick_engine.tick_count,
                    connections=ws_gateway.connection_count(),
                ),
                account_store=tick_engine.account_store,
                kick_account_fn=_kick_account,
            )

            stop_event = anyio.Event()
            ws_scope = anyio.CancelScope()
            tick_scope = anyio.CancelScope()
            admin_scope = anyio.CancelScope()

            async def _run_ws(
                *, task_status: anyio.abc.TaskStatus[int] = anyio.TASK_STATUS_IGNORED
            ) -> None:
                with ws_scope:
                    await ws_gateway.serve(task_status=task_status)

            async def _run_admin(
                *, task_status: anyio.abc.TaskStatus[int] = anyio.TASK_STATUS_IGNORED
            ) -> None:
                with admin_scope:
                    await admin_server.serve(task_status=task_status)

            async def _run_tick() -> None:
                with tick_scope:
                    await self._tick_loop(tick_engine, ws_gateway)

            async def _shutdown_coordinator(tg: anyio.abc.TaskGroup) -> None:
                await stop_event.wait()
                # Ordered graceful shutdown: 1. WS gateway, 2. Tick loop, 3. Admin & watchers
                ws_gateway.mark_shutting_down()
                ws_scope.cancel()
                await anyio.lowlevel.checkpoint()
                tick_scope.cancel()
                admin_scope.cancel()
                tg.cancel_scope.cancel()

            async with anyio.create_task_group() as tg:
                actual_ws_port = int(await tg.start(_run_ws))
                actual_admin_port = int(await tg.start(_run_admin))
                self.bound_ports = BoundPorts(ws_port=actual_ws_port, admin_port=actual_admin_port)
                task_status.started(self.bound_ports)

                tg.start_soon(_run_tick)
                tg.start_soon(_shutdown_coordinator, tg)
                if install_signal_handlers:
                    tg.start_soon(self._signal_watcher, stop_event)
                if external_stop_event is not None:
                    tg.start_soon(self._external_stop_watcher, external_stop_event, stop_event)
        except BaseException as exc:
            primary_exc = exc
            raise
        finally:
            with anyio.CancelScope(shield=True):
                from onelife_server.persistence.sqlite_writer import WriterHealth

                if tick_engine is not None and self._persistence.health == WriterHealth.HEALTHY:
                    try:
                        tick_engine.shutdown_drop_all_players()
                        remaining_snaps = tick_engine.grid.peek_dirty_snapshots()
                        if remaining_snaps:
                            flushed_coords: list[tuple[int, int]] = []
                            try:
                                for coord, raw_snap in remaining_snaps:
                                    self._persistence.enqueue_chunk_snapshot(coord, raw_snap)
                                    flushed_coords.append(coord)
                            finally:
                                if flushed_coords:
                                    tick_engine.grid.clear_dirty(flushed_coords)
                    except Exception as dirty_exc:
                        self._log.error(
                            "runtime_shutdown_dirty_chunk_flush_failed",
                            error=str(dirty_exc),
                        )
                self._log.info("runtime_shutting_down_flushing_sqlite")
                try:
                    stats = await anyio.to_thread.run_sync(self._persistence.shutdown_and_flush)
                    self.last_flush_stats = stats
                    self._log.info(
                        "runtime_shutdown_complete",
                        batches=stats.batches_committed,
                        chunks=stats.chunks_written,
                        events=stats.events_written,
                        checkpoints=stats.checkpoint_runs,
                        clean=stats.clean_shutdown,
                    )
                except Exception as flush_exc:
                    self._log.error(
                        "runtime_shutdown_flush_failed",
                        error=str(flush_exc),
                        has_primary_exc=primary_exc is not None,
                    )
                    if primary_exc is None:
                        raise

        if self.last_flush_stats is None:
            raise RuntimeError("PersistenceWorker flush stats unavailable after shutdown")
        return self.last_flush_stats

    async def _tick_loop(self, tick_engine: TickEngine, ws_gateway: WSGateway) -> None:
        from onelife_server.persistence.sqlite_writer import WriterHealth

        interval = 1.0 / self._config.tick_hz
        next_tick = anyio.current_time()
        while True:
            if self._persistence.health == WriterHealth.FAILED:
                self._log.error("tick_loop_stopping_persistence_failed")
                raise RuntimeError("PersistenceWorker entered FAILED state") from (
                    self._persistence.fatal_error
                )
            t0 = anyio.current_time()
            broadcast = tick_engine.step_once()
            if (
                broadcast.per_session_packets
                or broadcast.disconnect_session_ids
                or ws_gateway.has_pending_disconnects()
            ):
                ws_gateway.dispatch_broadcast(broadcast)
            await ws_gateway.step_tutorial_engines(int(time.time() * 1000))
            now = anyio.current_time()
            elapsed = now - t0
            if elapsed > interval:
                self._log.warning(
                    "tick_overrun",
                    tick=tick_engine.tick_count,
                    elapsed_ms=round(elapsed * 1000.0, 2),
                    budget_ms=round(interval * 1000.0, 2),
                )
            next_tick += interval
            if next_tick < now:
                next_tick = now
            delay = next_tick - now
            if delay > 0.0:
                await anyio.sleep(delay)
            else:
                await anyio.lowlevel.checkpoint()

    async def _signal_watcher(self, stop_event: anyio.Event) -> None:
        try:
            with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
                async for signum in signals:
                    self._log.info("signal_received_stopping", signum=int(signum))
                    stop_event.set()
                    return
        except NotImplementedError:
            self._log.warning("signal_receiver_not_supported_on_platform")
            return

    async def _external_stop_watcher(
        self, external_stop_event: anyio.Event, stop_event: anyio.Event
    ) -> None:
        await external_stop_event.wait()
        stop_event.set()
