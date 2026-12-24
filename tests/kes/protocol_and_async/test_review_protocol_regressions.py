"""KES regression tests for protocol and async."""
from asynckb import kes
import pytest


@pytest.mark.unit
@pytest.mark.parametrize('mode,query', [
    ('mysql', 'CALL demo($1) # ignore $9\n'),
    ('mysql', 'SELECT `$9`, $1'),
    ('oracle', "SELECT q'[it\'s $9]', $1"),
    ('sqlserver', 'SELECT [$9], $1'),
])
@pytest.mark.case_id("KB-REG-004")
def test_direction_count_uses_current_mode_lexer(mode, query):
    assert kes.bind_parameter_oids(query, ['in'], mode=mode) == (0x20000000,)
