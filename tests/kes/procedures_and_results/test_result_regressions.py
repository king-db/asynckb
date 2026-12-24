"""KES regression tests for procedures and results."""
import asyncio
import asynckb
import pytest
from tests.kes.support.config import unique_object_name


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-018")
def test_multiset_fetch_rejects_merged_business_rows(
        sqlserver_config):
    async def scenario():
        config = sqlserver_config
        con = await asynckb.connect(**config.connection_kwargs())
        try:
            for query in ("SELECT 101 AS id, 'order A' AS label; "
                          "SELECT 101 AS id, 500.00 AS total",
                          'SELECT 1 AS id WHERE 1=0; SELECT 2 AS id'):
                with pytest.raises(asynckb.UnsupportedClientFeatureError,
                                   match='multiple result sets'):
                    await con.fetch(query)
                assert await con.fetchval('SELECT 42') == 42
        finally:
            await con.close()

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.case_id("KB-REG-019")
def test_routine_result_set_boundaries(kes_config):
    """Empty positions and heterogeneous results must never be merged."""
    async def scenario():
        mode = kes_config.mode
        con = await asynckb.connect(**kes_config.connection_kwargs())
        queries = (
            "SELECT 101 AS id, 'order A' AS label",
            "SELECT 101 AS id, CAST(500.00 AS NUMERIC(12,2)) AS amount",
        )
        try:
            for boundary in ('first', 'middle', 'last', 'all',
                             'column_count', 'column_type'):
                first, last = queries
                empty = 'SELECT 101 AS id WHERE 1=0'
                statements = {
                    'first': [empty, first],
                    'middle': [first, empty, last],
                    'last': [first, empty],
                    'all': [empty, empty],
                    'column_count': ['SELECT 101 AS id', first],
                    'column_type': [first, last],
                }[boundary]
                name = unique_object_name('boundary', mode)
                if mode == 'oracle':
                    body = ' '.join(
                        f'OPEN c FOR {query}; DBMS_SQL.RETURN_RESULT(c);'
                        for query in statements)
                    ddl = (f'CREATE PROCEDURE {name} AS '
                           f'c SYS_REFCURSOR; BEGIN {body} END;')
                else:
                    body = '; '.join(statements) + ';'
                    header = (f'CREATE PROCEDURE {name}()' if mode == 'mysql'
                              else f'CREATE PROCEDURE {name} AS')
                    ddl = f'{header} BEGIN {body} END'
                await con.execute(ddl)
                try:
                    query = f'CALL {name}()'
                    stmt = await con.prepare(query)
                    for run in (lambda: con.fetch(query), stmt.fetch,
                                lambda: con.fetchrow(query),
                                lambda: con.fetchval(query)):
                        with pytest.raises(
                            asynckb.UnsupportedClientFeatureError,
                            match='multiple result sets',
                        ):
                            await run()
                        assert await con.fetchval('SELECT 987') == 987
                finally:
                    await con.execute(f'DROP PROCEDURE {name}')
        finally:
            await con.close()

    asyncio.run(scenario())
