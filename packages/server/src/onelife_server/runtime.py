"""ServerRuntime orchestrating AnyIO TaskGroup, TickEngine, WSGateway, Admin & OS Writer."""

from __future__ import annotations

import signal
import time
from collections.abc import Callable
from dataclasses import dataclass

import anyio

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
            eager_load_chunks=False,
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
        )
        persisted_chunks = await anyio.to_thread.run_sync(self._persistence.start)
        try:
            tick_engine = TickEngine(
                world_bundle=self._world_bundle,
                persistence=self._persistence,
                persisted_chunks=persisted_chunks,
                clock_fn=self._clock_fn if self._clock_fn is not None else time.time,
                seconds_per_year=self._config.seconds_per_year,
                base_hunger_interval_sec=self._config.base_hunger_interval_sec,
                account_store=account_store,
                reconnect_grace_ms=30_000,
            )
            ws_gateway = WSGateway(
                host=self._config.ws_host,
                port=self._config.ws_port,
                expected_protocol_version=self._config.expected_protocol_version,
                expected_data_version=self._config.expected_data_version,
                max_connections=self._config.max_connections,
                handshake_timeout_sec=self._config.handshake_timeout_sec,
                max_ws_message_bytes=self._config.max_ws_message_bytes,
                outbound_queue_size=self._config.outbound_queue_size,
                tick_engine=tick_engine,
                persistence=self._persistence,
            )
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
                kick_account_fn=tick_engine.queue_kick_account,
            )

            async with anyio.create_task_group() as tg:
                actual_ws_port = int(await tg.start(ws_gateway.serve))
                actual_admin_port = int(await tg.start(admin_server.serve))
                self.bound_ports = BoundPorts(ws_port=actual_ws_port, admin_port=actual_admin_port)
                task_status.started(self.bound_ports)

                tg.start_soon(self._tick_loop, tick_engine, ws_gateway)
                if install_signal_handlers:
                    tg.start_soon(self._signal_watcher, tg)
                if external_stop_event is not None:
                    tg.start_soon(self._external_stop_watcher, external_stop_event, tg)
        finally:
            with anyio.CancelScope(shield=True):
                self._log.info("runtime_shutting_down_flushing_sqlite")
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

        assert self.last_flush_stats is not None
        return self.last_flush_stats

    async def _tick_loop(self, tick_engine: TickEngine, ws_gateway: WSGateway) -> None:
        from onelife_server.persistence.sqlite_writer import WriterHealth

        interval = 1.0 / self._config.tick_hz
        while True:
            if self._persistence.health == WriterHealth.FAILED:
                self._log.error("tick_loop_stopping_persistence_failed")
                raise RuntimeError("PersistenceWorker entered FAILED state") from (
                    self._persistence.fatal_error
                )
            t0 = anyio.current_time()
            broadcast = tick_engine.step_once()
            if broadcast.per_session_packets or broadcast.disconnect_session_ids:
                ws_gateway.dispatch_broadcast(broadcast)
            elapsed = anyio.current_time() - t0
            await anyio.sleep(max(0.0, interval - elapsed))

    async def _signal_watcher(self, tg: anyio.abc.TaskGroup) -> None:
        with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
            async for signum in signals:
                self._log.info("signal_received_stopping", signum=int(signum))
                tg.cancel_scope.cancel()
                return

    async def _external_stop_watcher(
        self, stop_event: anyio.Event, tg: anyio.abc.TaskGroup
    ) -> None:
        await stop_event.wait()
        tg.cancel_scope.cancel()
