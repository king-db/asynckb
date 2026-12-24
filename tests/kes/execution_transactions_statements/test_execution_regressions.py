"""KES regression tests for execution transactions statements."""
import asyncio
from types import SimpleNamespace
import asynckb
from asynckb import kes
from asynckb.connection import Connection, _StatementCache
from asynckb.transaction import Transaction, TransactionState
import pytest
from tests.kes.support.config import unique_object_name


@pytest.mark.unit
@pytest.mark.case_id("KB-REG-005")
def test_gc_checks_cached_statement_identity():
    async def scenario():
        loop = asyncio.get_running_loop()
        cache = _StatementCache(loop=loop, max_size=2,
                                on_remove=lambda stmt: None, max_lifetime=0)

        class State:
            refs = 0
            record_class = asynckb.Record
            ignore_custom_codec = False
            closed = False
            query = 'SELECT $1'

            def __init__(self, name):
                self.name = name

            def mark_closed(self):
                self.closed = True

        old, current = State('old'), State('current')
        cache.put(('SELECT $1', asynckb.Record, False), current)
        con = SimpleNamespace(_kes_mode='mysql', _stmt_cache=cache,
                              _named_statements={'old': old},
                              _stmts_to_close=set())
        Connection._maybe_gc_stmt(con, old)
        assert old.closed
        assert old in con._stmts_to_close
        assert not current.closed

    asyncio.run(scenario())


@pytest.mark.unit
@pytest.mark.case_id("KB-REG-008")
def test_transaction_start_failure_clears_top_transaction():
    """BEGIN 失败不能遗留 _top_xact，后续事务仍可启动。"""
    async def scenario():
        class Protocol:
            def is_in_transaction(self):
                return False

        class FakeConnection:
            _pool_release_ctr = 0
            _kes_mode = 'sqlserver'
            _top_xact = None

            def __init__(self):
                self.calls = 0

            def is_closed(self):
                return False

            async def execute(self, query):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError('BEGIN failed')

            def transaction(self):
                return Transaction(self, None, False, False)

            _protocol = Protocol()

        con = FakeConnection()
        first = con.transaction()
        with pytest.raises(RuntimeError, match='BEGIN failed'):
            await first.start()
        assert con._top_xact is None
        assert first._state is TransactionState.FAILED
        second = con.transaction()
        await second.start()
        assert con._top_xact is second

    asyncio.run(scenario())


@pytest.mark.unit
@pytest.mark.case_id("KB-REG-009")
def test_batch_savepoint_failure_attempts_rollback_after_server_acceptance():
    async def scenario():
        class Protocol:
            queries_count = 0

            @staticmethod
            def _get_timeout(timeout):
                return timeout

        class FakeConnection:
            _kes_mode = 'sqlserver'
            _protocol = Protocol()
            _stmt_exclusive_section = None
            commands = []

            def _get_unique_id(self, prefix):
                return f'{prefix}_1'

            def is_in_transaction(self):
                return True

            def is_closed(self):
                return False

            def terminate(self):
                raise AssertionError('connection should remain usable')

            async def execute(self, query, *args, **kwargs):
                self.commands.append(query)
                self._protocol.queries_count += 1
                if query.startswith('SAVEPOINT '):
                    # The server accepted the command, then its response was
                    # interrupted before Connection marked setup complete.
                    raise RuntimeError('savepoint response interrupted')

        connection = FakeConnection()
        with pytest.raises(RuntimeError, match='response interrupted'):
            await Connection._bind_execute_many(
                connection, object(), [], timeout=1, return_rows=False)
        assert connection.commands[0].startswith('SAVEPOINT ')
        assert connection.commands[1].startswith('ROLLBACK TO ')

    asyncio.run(scenario())


@pytest.mark.unit
@pytest.mark.parametrize('query,expected', [
    ('DEALLOCATE ALL; -- clear statements\n', True),
    ('DEALLOCATE ALL; SELECT 1', True),
    ('DEALLOCATE demo; SELECT 1 -- keep syntax valid\n', 'demo'),
    ("DEALLOCATE demo; SELECT 'inside; string'", 'demo'),
    ('/* before */ DEALLOCATE /* name */ PREPARE "a"; /* after */', 'a'),
    ('DEALLOCATE "ALL";', 'ALL'),
    ('SELECT 1; DEALLOCATE ALL', None),
    ("SELECT 'DEALLOCATE ALL'", None),
])
@pytest.mark.case_id("KB-REG-014")
def test_deallocate_lexer_handles_comments_without_matching_other_sql(
        query, expected):
    assert kes.deallocated_statement(query) == expected


@pytest.mark.integration
@pytest.mark.parametrize('api', ['executemany', 'fetchmany', 'prepared'])
@pytest.mark.parametrize('interruption', ['timeout', 'cancel'])
@pytest.mark.case_id("KB-REG-021")
def test_batch_execution_interruptions_preserve_rows(
        sqlserver_config, api, interruption):
    async def scenario():
        config = sqlserver_config
        con = await asynckb.connect(**config.connection_kwargs())
        observer = await asynckb.connect(**config.connection_kwargs())
        name = unique_object_name('batch_interrupt', 'sqlserver')
        await con.execute(
            f'CREATE TABLE {name}(id INT PRIMARY KEY, label TEXT)'
        )
        try:
            for nested in (False, True):
                tx = con.transaction() if nested else None
                if tx:
                    await tx.start()
                    await con.execute(f"INSERT INTO {name} VALUES(1, 'outer')")
                query = (f'INSERT INTO {name} VALUES($1, $2); '
                         'SELECT pg_sleep($3)')
                stmt = await con.prepare(query) if api == 'prepared' else None
                records = [(2, 'first', 0.0), (3, 'second', 5.0)]

                async def run_batch():
                    options = {'timeout': 0.2 if interruption == 'timeout'
                               else 10}
                    if stmt:
                        return await stmt.executemany(records, **options)
                    return await getattr(con, api)(query, records, **options)

                task = asyncio.create_task(run_batch())
                try:
                    if interruption == 'cancel':
                        for _ in range(200):
                            waiting = await observer.fetchval(
                                "SELECT wait_event = 'PgSleep' "
                                'FROM pg_stat_activity WHERE pid=$1',
                                con.get_server_pid(),
                            )
                            if waiting:
                                break
                            if task.done():
                                await task
                                pytest.fail('batch completed before cancel')
                            await asyncio.sleep(0.01)
                        else:
                            pytest.fail('batch did not reach pg_sleep')
                        task.cancel()
                    expected_error = (asyncio.CancelledError
                                      if interruption == 'cancel'
                                      else asyncio.TimeoutError)
                    with pytest.raises(expected_error):
                        await task
                    assert con.is_in_transaction() is nested
                    assert con._top_xact is tx
                    rows = await con.fetch(f'SELECT * FROM {name} ORDER BY id')
                    assert [tuple(row) for row in rows] == (
                        [(1, 'outer')] if nested else [])
                    if tx:
                        await tx.commit()
                    assert await con.fetchval('SELECT 987') == 987
                    await con.execute(f'DELETE FROM {name}')
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                    if con.is_in_transaction():
                        await con.execute('ROLLBACK')
        finally:
            await con.execute(f'DROP TABLE {name}')
            await con.close()
            await observer.close()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-022")
def test_batch_finalize_timeout_rolls_back_written_rows(
        sqlserver_config):
    async def scenario():
        class SlowFinalize(asynckb.Connection):
            delay_finalize = False

            async def execute(self, query, *args, **kwargs):
                if (self.delay_finalize
                        and query.startswith(('COMMIT', 'RELEASE SAVEPOINT'))):
                    await asyncio.sleep(1)
                return await super().execute(query, *args, **kwargs)

        con = await asynckb.connect(
            **sqlserver_config.connection_kwargs(),
            connection_class=SlowFinalize,
        )
        name = unique_object_name('finalize_timeout', 'sqlserver')
        await con.execute(f'CREATE TABLE {name}(id INT PRIMARY KEY)')
        try:
            for nested in (False, True):
                tx = con.transaction() if nested else None
                if tx:
                    await tx.start()
                    await con.execute(f'INSERT INTO {name} VALUES(1)')
                con.delay_finalize = True
                with pytest.raises(asyncio.TimeoutError):
                    await con.executemany(f'INSERT INTO {name} VALUES($1)',
                                          [(2,), (3,)], timeout=0.1)
                con.delay_finalize = False
                assert con.is_in_transaction() is nested
                assert con._top_xact is tx
                rows = await con.fetch(f'SELECT id FROM {name}')
                assert [tuple(row) for row in rows] == ([(1,)] if tx else [])
                if tx:
                    await tx.rollback()
                assert await con.fetchval('SELECT 987') == 987
        finally:
            con.delay_finalize = False
            if con.is_in_transaction():
                await con.execute('ROLLBACK')
            await con.execute(f'DROP TABLE {name}')
            await con.close()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-023")
def test_transaction_start_failure_recovers_on_live_connection(kes_config):
    async def scenario():
        class RejectBegin(asynckb.Connection):
            reject_begin = False

            async def execute(self, query, *args, **kwargs):
                if self.reject_begin and query.startswith('BEGIN'):
                    self.reject_begin = False
                    query = 'BEGIN TRANSACTION ISOLATION LEVEL invalid'
                return await super().execute(query, *args, **kwargs)

        con = await asynckb.connect(**kes_config.connection_kwargs(),
                                    connection_class=RejectBegin)
        name = unique_object_name('begin_failure', kes_config.mode)
        await con.execute(f'CREATE TABLE {name}(id INT)')
        try:
            con.reject_begin = True
            failed = con.transaction()
            with pytest.raises(asynckb.PostgresError):
                await failed.start()
            assert con._top_xact is None
            assert not con.is_in_transaction()
            async with con.transaction():
                await con.execute(f'INSERT INTO {name} VALUES(1)')
            tx = con.transaction()
            await tx.start()
            await con.execute(f'INSERT INTO {name} VALUES(2)')
            await tx.rollback()
            assert await con.fetchval(f'SELECT id FROM {name}') == 1
            assert con._top_xact is None
            assert not con.is_in_transaction()
        finally:
            await con.execute(f'DROP TABLE {name}')
            await con.close()

    asyncio.run(scenario())


@pytest.mark.unit
@pytest.mark.parametrize('nested', [False, True])
@pytest.mark.parametrize('cancelled', [False, True])
@pytest.mark.case_id("KB-REG-024")
def test_batch_recovery_timeout_terminates_without_masking_error(
        nested, cancelled):
    async def scenario():
        original = (asyncio.CancelledError() if cancelled
                    else asyncio.TimeoutError())

        class Protocol:
            queries_count = 0

            def _get_timeout(self, timeout):
                return timeout

            async def bind_execute_many(self, *args):
                raise original

        class FakeConnection:
            _kes_mode = 'sqlserver'
            _protocol = Protocol()
            terminated = False

            def _get_unique_id(self, prefix):
                return 'recovery_savepoint'

            def is_in_transaction(self):
                return nested

            def is_closed(self):
                return self.terminated

            def terminate(self):
                self.terminated = True

            async def execute(self, query, *args, **kwargs):
                self._protocol.queries_count += 1
                if query.startswith('ROLLBACK'):
                    assert kwargs['timeout'] == 5
                    raise asyncio.TimeoutError('recovery timed out')

        con = FakeConnection()
        with pytest.raises(type(original)) as caught:
            await Connection._bind_execute_many(
                con, object(), [], timeout=1, return_rows=False)
        assert caught.value is original
        assert con.terminated

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.parametrize('api', ['connection', 'prepared'])
@pytest.mark.case_id("KB-REG-025")
def test_batch_timeout_includes_savepoint_setup(sqlserver_config, api):
    async def scenario():

        class SlowSavepointConnection(asynckb.Connection):
            async def execute(self, query, *args, **kwargs):
                if query.startswith('SAVEPOINT '):
                    await asyncio.sleep(0.15)
                return await super().execute(query, *args, **kwargs)

        con = await asynckb.connect(
            **sqlserver_config.connection_kwargs(),
            connection_class=SlowSavepointConnection)
        try:
            stmt = await con.prepare('SELECT CAST($1 AS INT)')
            async with con.transaction():
                with pytest.raises(asyncio.TimeoutError):
                    if api == 'connection':
                        await con.executemany('SELECT CAST($1 AS INT)',
                                              [(1,)], timeout=0.05)
                    else:
                        await stmt.executemany([(1,)], timeout=0.05)
                assert await con.fetchval('SELECT 42') == 42
        finally:
            await con.close()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-026")
def test_batch_timeout_after_begin_does_not_leave_open_transaction(
        sqlserver_config):
    async def scenario():

        class SlowBeginConnection(asynckb.Connection):
            async def execute(self, query, *args, **kwargs):
                result = await super().execute(query, *args, **kwargs)
                if query == 'BEGIN TRANSACTION':
                    await asyncio.sleep(0.15)
                return result

        con = await asynckb.connect(
            **sqlserver_config.connection_kwargs(),
            connection_class=SlowBeginConnection)
        try:
            with pytest.raises(asyncio.TimeoutError):
                await con.executemany('SELECT CAST($1 AS INT)',
                                      [(1,)], timeout=0.05)
            assert not con.is_in_transaction()
            assert await con.fetchval('SELECT 42') == 42
        finally:
            await con.close()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-027")
def test_batch_cancellation_during_setup_recovers_transaction_state(
        sqlserver_config):
    """取消 SAVEPOINT/BEGIN 后回滚批处理且保留外层事务状态。"""
    async def scenario():

        setup_started = asyncio.Event()

        class SlowSetupConnection(asynckb.Connection):
            async def execute(self, query, *args, **kwargs):
                result = await super().execute(query, *args, **kwargs)
                if query.startswith(('SAVEPOINT ', 'BEGIN TRANSACTION')):
                    setup_started.set()
                    await asyncio.sleep(10)
                return result

        con = await asynckb.connect(
            **sqlserver_config.connection_kwargs(),
            connection_class=SlowSetupConnection)
        try:
            for nested in (False, True):
                setup_started.clear()
                if nested:
                    transaction = con.transaction()
                    await transaction.start()
                task = asyncio.create_task(con.executemany(
                    'SELECT CAST($1 AS INT)', [(1,), (2,)]))
                await asyncio.wait_for(setup_started.wait(), timeout=2)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert con.is_in_transaction() is nested
                assert await con.fetchval('SELECT 42') == 42
                if nested:
                    await transaction.rollback()
        finally:
            await con.close()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-031")
def test_rewritten_cache_eviction_closes_old_server_statement(kes_config):
    async def scenario():
        con = await asynckb.connect(
            **kes_config.connection_kwargs(), statement_cache_size=1)
        marker = {'mysql': '?', 'oracle': ':value',
                  'sqlserver': '@value'}[kes_config.mode]
        try:
            assert await con.fetchval(f'SELECT CAST({marker} AS INT)', 7) == 7
            old = next(con._stmt_cache.iter_statements())
            assert await con.fetchval('SELECT CAST($1 AS INT)', 9) == 9
            assert old.closed
            assert old.name not in con._named_statements
            assert await con.fetchval(
                'SELECT count(*) FROM pg_prepared_statements '
                'WHERE name = $1', old.name) == 0
        finally:
            await con.close()

    asyncio.run(scenario())
