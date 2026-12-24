"""KES regression tests for sqlalchemy dialect."""
import asyncio
import datetime
from decimal import Decimal
import uuid
import asynckb
from asynckb.dialects.sqlalchemy import (
    KESMySQLDialect_asynckb,
    KESOracleDialect_asynckb,
    KESSQLServerDialect_asynckb,
)
import pytest
from sqlalchemy import Boolean, Column, Integer, MetaData, Numeric, Table
from sqlalchemy import inspect, select
from sqlalchemy import exc
from sqlalchemy import event
from sqlalchemy.dialects import mysql, mssql
from sqlalchemy.ext.asyncio import create_async_engine
from tests.kes.support.config import unique_object_name


@pytest.mark.unit
@pytest.mark.case_id("KB-REG-002")
def test_oracle_compiler_retains_explicit_schema():
    table = Table('orders', MetaData(), Column('id', Integer), schema='sales')
    dialect = KESOracleDialect_asynckb()
    assert 'sales.orders' in str(select(table).compile(dialect=dialect))
    translated = dialect.identifier_preparer._with_schema_translate(
        {'sales': 'archive'})
    assert translated.schema_for_object(table) == '__[SCHEMA_sales]'


@pytest.mark.unit
@pytest.mark.parametrize('type_', [Boolean(), mssql.BIT()])
@pytest.mark.case_id("KB-REG-003")
def test_sqlserver_boolean_bind_processor_preserves_bool(type_):
    dialect = KESSQLServerDialect_asynckb()
    process = type_.dialect_impl(dialect).bind_processor(dialect)
    assert process(False) is False
    assert process(True) is True
    assert process(None) is None


@pytest.mark.unit
@pytest.mark.parametrize('expression,expected', [
    ("'A::B'::character varying", "'A::B'"),
    ("coalesce('A::B'::text, 'C::D'::text)", "coalesce('A::B', 'C::D')"),
    ('"A::B"::text', '"A::B"'),
    ("q'[A::B]'::text", "q'[A::B]'"),
    ("'A::B'::pg_catalog.varchar(12)", "'A::B'"),
])
@pytest.mark.case_id("KB-REG-010")
def test_reflection_cast_removal_preserves_literals(expression, expected):
    actual = KESOracleDialect_asynckb._kes_oracle_expression(expression)
    assert actual == expected


@pytest.mark.unit
@pytest.mark.parametrize('dialect_class', [
    KESMySQLDialect_asynckb, KESOracleDialect_asynckb,
    KESSQLServerDialect_asynckb,
])
@pytest.mark.case_id("KB-REG-011")
def test_numeric_processors_preserve_decimal_precision(dialect_class):
    dialect = dialect_class()
    type_ = Numeric(38, 18).dialect_impl(dialect)
    value = Decimal('12345678901234567890.123456789012345678')
    bind = type_.bind_processor(dialect)
    result = type_.result_processor(dialect, None)
    assert (bind(value) if bind else value) == value
    assert (result(value) if result else value) == value


@pytest.mark.unit
@pytest.mark.case_id("KB-REG-012")
def test_mysql_time_processor_preserves_decoded_duration():
    dialect = KESMySQLDialect_asynckb()
    type_ = mysql.TIME(fsp=6).dialect_impl(dialect)
    process = type_.result_processor(dialect, None)
    assert process is None
    for value in (datetime.time(12, 34, 56, 123456), datetime.time(),
                  datetime.timedelta(hours=50, microseconds=123456),
                  datetime.timedelta(hours=-25), None):
        assert (process(value) if process else value) == value


@pytest.mark.unit
@pytest.mark.parametrize('as_uuid', [True, False])
@pytest.mark.case_id("KB-REG-013")
def test_sqlserver_uuid_processor_accepts_decoded_uuid(as_uuid):
    dialect = KESSQLServerDialect_asynckb()
    type_ = mssql.UNIQUEIDENTIFIER(as_uuid=as_uuid).dialect_impl(dialect)
    process = type_.result_processor(dialect, None)
    value = uuid.UUID('12345678-1234-5678-1234-567812345678')
    assert (process(value) if process else value) == (
        value if as_uuid else str(value))


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-015")
def test_sqlalchemy_high_precision_numeric_round_trip(kes_config):
    async def scenario():
        engine = create_async_engine(kes_config.sqlalchemy_dsn())
        try:
            for precision, scale, literal in (
                (18, 2, '1000000000000000.01'),
                (20, 4, '12345678901234.1251'),
                (20, 18, '0.1234567890123456'),
                (38, 18, '12345678901234567890.123456789012345678'),
            ):
                table = Table(
                    unique_object_name('precision', kes_config.mode),
                    MetaData(), Column('id', Integer, primary_key=True,
                                       autoincrement=False),
                    Column('amount', Numeric(precision, scale)),
                )
                value = Decimal(literal)
                negative = value.copy_negate()
                async with engine.begin() as con:
                    await con.run_sync(table.create)
                    try:
                        await con.execute(table.insert(),
                                          {'id': 1, 'amount': value})
                        assert await con.scalar(
                            select(table.c.amount)) == value
                        await con.execute(table.update().values(
                            amount=negative).where(table.c.id == 1))
                        await con.execute(table.insert(), [
                            {'id': 2, 'amount': value},
                            {'id': 3, 'amount': negative},
                        ])
                        raw = await con.get_raw_connection()
                        driver = raw.driver_connection
                        await driver.execute(
                            f'INSERT INTO {table.name} VALUES ($1, $2)',
                            4, value,
                        )
                        expected = [(1, negative), (2, value),
                                    (3, negative), (4, value)]
                        rows = (await con.execute(select(table).order_by(
                            table.c.id))).all()
                        native = await driver.fetch(
                            f'SELECT id, amount FROM {table.name} ORDER BY id')
                        assert [tuple(row) for row in rows] == expected
                        assert [tuple(row) for row in native] == expected
                        assert all(type(row.amount) is Decimal for row in rows)
                        assert all(type(row['amount']) is Decimal
                                   for row in native)
                        columns = await con.run_sync(
                            lambda sync: inspect(sync).get_columns(table.name))
                        column_type = next(c['type'] for c in columns
                                           if c['name'] == 'amount')
                        assert column_type.precision == precision
                        assert column_type.scale == scale
                    finally:
                        await con.run_sync(table.drop)
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.parametrize('first_mode,next_mode', [
    ('mysql', 'oracle'), ('oracle', 'sqlserver'), ('sqlserver', 'mysql'),
])
@pytest.mark.case_id("KB-REG-016")
def test_engine_keeps_dialect_identity_and_rejects_mode_changes(
        first_mode, next_mode, mysql_config, oracle_config, sqlserver_config):
    async def scenario():
        by_mode = {c.mode: c for c in (mysql_config, oracle_config,
                                       sqlserver_config)}
        configs = [by_mode[first_mode], by_mode[next_mode]]
        connections = []

        async def creator():
            config = configs[len(connections)]
            con = await asynckb.connect(**config.connection_kwargs())
            connections.append(con)
            return con

        engine = create_async_engine('kingbase+asynckb://',
                                     async_creator=creator)
        original_type = type(engine.dialect)
        try:
            async with engine.connect() as first:
                result = await first.exec_driver_sql('SELECT 1')
                assert result.scalar_one() == 1
                assert type(engine.dialect) is original_type
                with pytest.raises(exc.InvalidRequestError,
                                   match=f'mode.*{next_mode}.*{first_mode}'):
                    async with engine.connect():
                        pytest.fail('incompatible connection entered the pool')
                assert connections[1].is_closed()
                result = await first.exec_driver_sql('SELECT 2')
                assert result.scalar_one() == 2
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.parametrize('register_before_connect', [True, False])
@pytest.mark.case_id("KB-REG-017")
def test_engine_dialect_events_survive_mode_initialization(
        mysql_config, register_before_connect):
    async def scenario():
        engine = create_async_engine(mysql_config.sqlalchemy_dsn())
        seen = []

        def observe(cursor, statement, parameters, context):
            seen.append(statement)

        try:
            if register_before_connect:
                event.listen(engine.sync_engine, 'do_execute', observe)
            async with engine.connect() as con:
                await con.exec_driver_sql('SELECT 1')
            if not register_before_connect:
                event.listen(engine.sync_engine, 'do_execute', observe)
            seen.clear()
            async with engine.connect() as con:
                result = await con.exec_driver_sql('SELECT 42')
                assert result.scalar_one() == 42
            assert seen == ['SELECT 42']
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-028")
def test_oracle_explicit_schema_prevents_shadow_table_writes(
        oracle_config):
    async def scenario():
        config = oracle_config
        schema = unique_object_name('schema', 'oracle')
        name = unique_object_name('shadow', 'oracle')
        admin = await asynckb.connect(**config.connection_kwargs())
        engine = create_async_engine(config.sqlalchemy_dsn())
        table = Table(name, MetaData(), Column('id', Integer), schema=schema)
        try:
            await admin.execute(f'CREATE SCHEMA {schema}')
            await admin.execute(f'CREATE TABLE public.{name}(id INT)')
            await admin.execute(f'INSERT INTO public.{name} VALUES (101)')
            async with engine.begin() as con:
                await con.run_sync(table.create)
                await con.execute(table.insert(), {'id': 202})
                result = await con.execute(select(table.c.id))
                assert result.scalar_one() == 202
                await con.execute(table.update().values(id=303))
                result = await con.execute(select(table.c.id))
                assert result.scalar_one() == 303
                await con.execute(table.delete())
                assert (await con.execute(select(table.c.id))).all() == []
                await con.run_sync(table.drop)
            assert await admin.fetchval(f'SELECT id FROM public.{name}') == 101
        finally:
            await engine.dispose()
            await admin.execute(f'DROP TABLE IF EXISTS public.{name}')
            await admin.execute(f'DROP SCHEMA IF EXISTS {schema} CASCADE')
            await admin.close()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.parametrize('target_mode', ['mysql', 'sqlserver'])
@pytest.mark.case_id("KB-REG-029")
def test_sqlalchemy_native_time_and_uuid_round_trip(request, target_mode):
    config = request.getfixturevalue(f'{target_mode}_config')
    mode = config.mode

    async def scenario():
        type_ = (mysql.TIME(fsp=6) if mode == 'mysql'
                 else mssql.UNIQUEIDENTIFIER())
        table = Table(unique_object_name('native_type', mode), MetaData(),
                      Column('value', type_))
        values = ([datetime.time(12, 34, 56, 123456),
                   datetime.time(),
                   datetime.timedelta(hours=50, microseconds=123456),
                   datetime.timedelta(hours=-25), None] if mode == 'mysql'
                  else [uuid.UUID('12345678-1234-5678-1234-567812345678'),
                        None])
        engine = create_async_engine(config.sqlalchemy_dsn())
        try:
            async with engine.begin() as con:
                await con.run_sync(table.create)
                for value in values:
                    await con.execute(table.insert(), {'value': value})
                    result = await con.execute(select(table.c.value))
                    sqlalchemy_value = result.scalar_one()
                    assert sqlalchemy_value == value
                    assert type(sqlalchemy_value) is type(value)
                    raw = await con.get_raw_connection()
                    driver_value = await raw.driver_connection.fetchval(
                        f'SELECT value FROM {table.name}')
                    assert driver_value == value
                    assert type(driver_value) is type(value)
                    await con.execute(table.delete())
                    await raw.driver_connection.execute(
                        f'INSERT INTO {table.name} VALUES ($1)', value)
                    read_back = await con.scalar(select(table.c.value))
                    assert read_back == value
                    assert type(read_back) is type(value)
                    await con.execute(table.delete())
                await con.run_sync(table.drop)
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-030")
def test_sqlalchemy_sqlserver_bit_and_uuid_bind_result_types(
        sqlserver_config):
    async def scenario():
        config = sqlserver_config
        engine = create_async_engine(config.sqlalchemy_dsn())
        table = Table(
            unique_object_name('bit_uuid', 'sqlserver'), MetaData(),
            Column('enabled', mssql.BIT),
            Column('identifier', mssql.UNIQUEIDENTIFIER()),
        )
        identifier = uuid.UUID('12345678-1234-5678-1234-567812345678')
        try:
            async with engine.begin() as connection:
                await connection.run_sync(table.create)
                for enabled in (False, True):
                    await connection.execute(table.insert().values(
                        enabled=enabled, identifier=identifier))
                result = await connection.execute(
                    select(table.c.enabled, table.c.identifier)
                    .order_by(table.c.enabled))
                rows = result.all()
                assert rows == [(False, identifier), (True, identifier)]
                assert [type(row[0]) for row in rows] == [bool, bool]
                assert [type(row[1]) for row in rows] == [uuid.UUID, uuid.UUID]

                raw = await connection.get_raw_connection()
                driver = raw.driver_connection
                native_rows = await driver.fetch(
                    'SELECT CAST($1 AS BIT), CAST($2 AS UNIQUEIDENTIFIER)',
                    True, identifier,
                )
                assert native_rows[0][0] is True
                assert native_rows[0][1] == identifier
                assert type(native_rows[0][0]) is bool
                assert type(native_rows[0][1]) is uuid.UUID
                await connection.execute(table.delete())
                await driver.execute(
                    f'INSERT INTO {table.name} VALUES ($1, $2)',
                    False, identifier,
                )
                cross_read = (await connection.execute(select(table))).one()
                assert cross_read == (False, identifier)
                assert type(cross_read.enabled) is bool
                assert type(cross_read.identifier) is uuid.UUID
                await connection.run_sync(table.drop)
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-032")
def test_oracle_reflected_default_preserves_double_colon_literal(
        oracle_config):
    async def scenario():
        config = oracle_config
        name = unique_object_name('literal_default', 'oracle')
        engine = create_async_engine(config.sqlalchemy_dsn())
        try:
            async with engine.begin() as con:
                await con.exec_driver_sql(
                    f"CREATE TABLE {name}(label VARCHAR2(20) DEFAULT 'A::B', "
                    "status VARCHAR2(40) DEFAULT lower('NEW::STATUS'), "
                    f"CONSTRAINT ck_{name} CHECK (status <> 'old::status'))")
                columns = await con.run_sync(
                    lambda sync: inspect(sync).get_columns(name))
                assert columns[0]['default'] == "'A::B'"
                defaults = {column['name']: column['default']
                            for column in columns}
                assert 'NEW::STATUS' in defaults['status']
                checks = await con.run_sync(
                    lambda sync: inspect(sync).get_check_constraints(name))
                assert any('old::status' in item['sqltext'] for item in checks)
                await con.exec_driver_sql(f'INSERT INTO {name} DEFAULT VALUES')
                result = await con.exec_driver_sql(
                    f'SELECT label, status FROM {name}')
                assert result.one() == ('A::B', 'new::status')
                await con.exec_driver_sql(f'DROP TABLE {name}')
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-033")
def test_combined_mode_detection_types_transactions_and_statement_cache(
        kes_config):
    """一条业务流组合验证自动识别、类型、事务和缓存清理。"""
    async def scenario():
        config = kes_config
        mode = config.mode
        engine = create_async_engine(config.sqlalchemy_dsn())
        table = Table(
            unique_object_name('combined_flow', mode), MetaData(),
            Column('id', Integer, primary_key=True),
            Column('amount', Numeric(38, 18)),
        )
        value = Decimal('12345678901234567890.123456789012345678')
        try:
            async with engine.begin() as con:
                await con.run_sync(table.create)
            async with engine.connect() as con:
                raw = await con.get_raw_connection()
                driver_con = raw.driver_connection
                assert driver_con.get_kes_mode() == mode
                async with con.begin():
                    await con.execute(table.insert(),
                                      {'id': 1, 'amount': value})
                try:
                    async with con.begin():
                        await con.execute(table.insert(),
                                          {'id': 2,
                                           'amount': Decimal('2')})
                        raise RuntimeError('rollback test row')
                except RuntimeError as error:
                    assert str(error) == 'rollback test row'
                result = await con.execute(
                    select(table.c.id, table.c.amount).where(
                        table.c.id == 1))
                row = result.one()
                assert row.id == 1
                assert row.amount == value
                assert type(row.amount) is Decimal
                assert await driver_con.fetchval(
                    f'SELECT amount FROM {table.name} WHERE id=$1', 1) == value
                cache_before = tuple(driver_con._stmt_cache.iter_statements())
                assert cache_before
                await con.exec_driver_sql('DEALLOCATE ALL')
                assert all(stmt.closed for stmt in cache_before)
                result = await con.execute(
                    select(table.c.amount).where(table.c.id == 1))
                assert result.scalar_one() == value
                assert await con.scalar(select(table.c.id).where(
                    table.c.id == 2)) is None
            async with engine.begin() as con:
                await con.run_sync(table.drop)
        finally:
            await engine.dispose()

    asyncio.run(scenario())
