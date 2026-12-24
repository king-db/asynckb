"""KES regression tests for pool."""
import asyncio
import asynckb
from asynckb.connection import Connection
from asynckb.pool import Pool
import pytest


@pytest.mark.unit
@pytest.mark.case_id("KB-REG-006")
def test_pool_initialization_cancellation_terminates_established_holders():
    """取消初始化时已建立的连接必须全部终止。"""
    async def scenario():
        started = asyncio.Event()
        allow_second = asyncio.Event()
        connections = []

        class FakeConnection(Connection):
            __slots__ = ('closed', 'terminated')

            def __init__(self):
                self.closed = False
                self.terminated = False

            def is_closed(self):
                return self.closed

            def terminate(self):
                self.terminated = True
                self.closed = True

            async def close(self, timeout=None):
                self.closed = True

        calls = 0

        async def connect(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                started.set()
                await allow_second.wait()
            con = FakeConnection()
            connections.append(con)
            return con

        pool = Pool(min_size=2, max_size=2, max_queries=10,
                    max_inactive_connection_lifetime=0, connect=connect,
                    loop=asyncio.get_running_loop(),
                    connection_class=FakeConnection,
                    record_class=asynckb.Record)
        task = asyncio.create_task(pool._async__init__())
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        allow_second.set()
        assert connections and all(con.terminated for con in connections)
        assert pool.is_closing()

    asyncio.run(scenario())


@pytest.mark.unit
@pytest.mark.case_id("KB-REG-007")
def test_pool_rejects_wrong_connection_type_and_terminates_it():
    """连接回调返回错误的 asynckb Connection 类型时应终止该连接。"""
    async def scenario():
        class Expected(Connection):
            __slots__ = ('closed',)

            def __init__(self):
                self.closed = False
                self._protocol = None
                self._aborted = False

            def is_closed(self):
                return self.closed

            def terminate(self):
                self.closed = True

        class Wrong(Connection):
            __slots__ = ('terminated', 'closed')

            def __init__(self):
                self.terminated = False
                self.closed = False

            def is_closed(self):
                return self.closed

            def terminate(self):
                self.terminated = True
                self.closed = True

        wrong = Wrong()
        connect_calls = 0

        async def connect(**kwargs):
            nonlocal connect_calls
            connect_calls += 1
            return wrong if connect_calls == 1 else Expected()

        pool = Pool(min_size=0, max_size=1, max_queries=10,
                    max_inactive_connection_lifetime=0, connect=connect,
                    loop=asyncio.get_running_loop(),
                    connection_class=Expected,
                    record_class=asynckb.Record)
        with pytest.raises(
                asynckb.InterfaceError, match='expected pool connect'):
            await pool._get_new_connection()
        assert wrong.terminated
        recovered = await pool._get_new_connection()
        assert type(recovered) is Expected

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-020")
def test_pool_wrong_live_connection_type_is_closed_on_server(kes_config):
    async def scenario():
        class Expected(asynckb.Connection):
            pass

        class Wrong(asynckb.Connection):
            pass

        observer = await asynckb.connect(**kes_config.connection_kwargs())
        created = []

        async def connect(*args, **kwargs):
            con = await asynckb.connect(
                **kes_config.connection_kwargs(),
                connection_class=Wrong if not created else Expected,
            )
            created.append((con, con.get_server_pid()))
            return con

        options = kes_config.connection_kwargs()
        options.pop('timeout')
        pool = await asynckb.create_pool(
            **options, min_size=0, max_size=1,
            connection_class=Expected, connect=connect,
        )
        try:
            with pytest.raises(asynckb.InterfaceError,
                               match='expected pool connect'):
                await pool.acquire()
            wrong, pid = created[0]
            assert wrong.is_closed()
            for _ in range(100):
                if await observer.fetchval(
                    'SELECT count(*) FROM pg_stat_activity WHERE pid=$1', pid,
                ) == 0:
                    break
                await asyncio.sleep(0.01)
            else:
                pytest.fail('wrong connection left a server session')
            async with pool.acquire() as recovered:
                assert isinstance(recovered._con, Expected)
                assert await recovered.fetchval('SELECT 987') == 987
        finally:
            await pool.close()
            await observer.close()

    asyncio.run(scenario())
